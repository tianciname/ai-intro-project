"""逐轮自由发言。凭证只存在单次调用内，服务不保存密钥和请求正文。"""
import ipaddress
import json
import os
import re
import socket
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler

from pydantic import Field, SecretStr

from .code_audit import code_digest, record_code_audit
from .code_runner import run_python
from .law import LAWS, applicable
from .model import NoRedirect, config, connection_settings
from .prompts import VERDICT_OUTCOMES, system_prompt
from .rag import CHUNK_THRESHOLD
from .research import search_docket
from .schemas import Input
from .evidence_policy import public_case, role_case, confirmed_facts
from .hearing import simulate
from .skill_tools import prepare_turn


ELEMENT_STATUSES = {"satisfied", "unsatisfied", "disputed", "unknown"}
MAX_CODE_ROUNDS = 3
CODE_TIMEOUT = 20
CODE_TOTAL_SECONDS = 45
HISTORY_BUDGET_CHARS = 16000
HISTORY_MAX_ITEMS = 24


def _window_history(entries):
    """只保留最近、能放进上下文的连续发言，避免长庭审把早期历史无限带入模型。"""
    selected, used = [], 0
    for item in reversed(entries):
        cost = len(json.dumps(item, ensure_ascii=False)) + 8
        if selected and (len(selected) >= HISTORY_MAX_ITEMS or used + cost > HISTORY_BUDGET_CHARS):
            break
        selected.append(item)
        used += cost
    selected.reverse()
    return selected, len(entries) - len(selected)


class Provider(Input):
    base_url: str = Field(default="", max_length=350)
    model: str = Field(default="", max_length=130)
    key: SecretStr = Field(default=SecretStr(""), max_length=1000)
    server: bool = False
    timeout: int = Field(default=60, ge=5, le=120)


class ProviderError(Exception):
    pass


class TurnCancelled(Exception):
    """用户取消当前推进；本轮不保存，保持原 revision 可继续。"""


_REASONING = threading.local()


def last_reasoning():
    """返回同一线程最近一次 chat 调用返回的思考链（如 DeepSeek reasoning_content）。"""
    value = getattr(_REASONING, "text", "")
    return value if isinstance(value, str) else ""


def reset_reasoning():
    _REASONING.text = ""


def endpoint(url, allow_loopback=True):
    try:
        url = url.strip().rstrip("/")
        loc = urlsplit(url)
        if (not loc.hostname or loc.username is not None or loc.password is not None or
                loc.query or loc.fragment or re.search(r"[\s\\#?]", url) or not url.isascii()):
            raise ValueError()
        loopback = loc.hostname in ("localhost", "127.0.0.1", "::1")
        if loopback and not allow_loopback:
            raise ValueError()
        if loc.scheme != "https" and not (loopback and loc.scheme == "http"):
            raise ValueError()
        addrs = socket.getaddrinfo(loc.hostname, loc.port or (443 if loc.scheme == "https" else 80),
                                   type=socket.SOCK_STREAM)
        for a in addrs:
            ip = ipaddress.ip_address(a[4][0])
            if not (ip.is_loopback if loopback else ip.is_global and not ip.is_multicast):
                raise ValueError()
        return url if url.endswith("/chat/completions") else url + "/chat/completions"
    except (ValueError, OSError, UnicodeError):
        raise ProviderError("请核对服务地址。支持公网 HTTPS（本机回环地址需由管理员开启），不能带密钥或查询参数。") from None


def chat(provider, system, body, test=False):
    if provider.server:
        if not config()["available"]:
            raise ProviderError("未在服务端配置模型。")
        root, model, secret, _ = connection_settings()
    else:
        root, model, secret = provider.base_url, provider.model, provider.key.get_secret_value().strip()
    if secret and (not secret.isascii() or not secret.isprintable()):
        raise ProviderError("请检查密钥中是否包含多余空白、换行或非英文字符。")
    if not model.strip():
        raise ProviderError("请输入服务商提供的完整模型名称。")
    allow_loopback = bool(provider.server) or os.getenv("COURT_ALLOW_LOCAL_PROVIDER_TEST") == "1"
    url = endpoint(root, allow_loopback=allow_loopback)
    if not secret and urlsplit(url).hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ProviderError("请填写当前服务的 API Key。")
    headers = {"Content-Type": "application/json"}
    if secret:
        headers["Authorization"] = "Bearer " + secret
    messages = [{"role": "system", "content": system},
                {"role": "user", "content": json.dumps(body, ensure_ascii=False)}]
    payload = {"model": model.strip(), "messages": messages, "stream": False}
    host = urlsplit(url).hostname
    if host == "api.deepseek.com":
        # 思考链与最终 JSON 共用输出预算；复杂案件的评议需逐项写构成要件，
        # 8192 在长思考下会被截断，提高到 16384 留足余量（模型仍只按实际生成计费）。
        payload.update(thinking={"type": "enabled"}, reasoning_effort="low", max_tokens=16384)
        if not test:
            payload["response_format"] = {"type": "json_object"}
    elif host in {"localhost", "127.0.0.1", "::1"}:
        # 本机开源模型（Ollama / LM Studio 等）：关闭思考链并要求 JSON，速度提升一个数量级。
        payload.update(reasoning_effort="none", max_tokens=6144, temperature=0.2)
        if not test:
            payload["response_format"] = {"type": "json_object"}
    try:
        for attempt in range(2):
            try:
                _REASONING.text = ""
                request = Request(url, data=json.dumps(payload, ensure_ascii=False).encode(), headers=headers)
                with build_opener(NoRedirect(), ProxyHandler({})).open(request, timeout=provider.timeout) as resp:
                    decoded = json.loads(resp.read(1024 * 1024))
                message = decoded["choices"][0]["message"]
                text = message["content"]
                if not isinstance(text, str) or not text.strip() or (secret and len(secret) > 5 and secret in text):
                    raise ValueError()
                reasoning = message.get("reasoning_content") or message.get("reasoning") or ""
                if isinstance(reasoning, str) and reasoning.strip() and not (secret and len(secret) > 5 and secret in reasoning):
                    _REASONING.text = reasoning.strip()[:4000]
                if test:
                    return {"ok": True, "model": model, "host": urlsplit(url).hostname}
                parsed = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.I))
                if not isinstance(parsed, dict):
                    raise ValueError()
                return parsed
            except (IndexError, KeyError, ValueError, TypeError):
                # 推理模型偶尔返回空正文或被截断的 JSON；同参数重试一次，HTTP/网络错误不在此重试。
                if attempt == 1:
                    raise
                continue
    except HTTPError as e:
        tip = {401:"请核对 API Key", 402:"模型账户余额或配额不足，请充值或更换模型",
               403:"请核对模型权限", 404:"请核对基础地址和模型名",
               429:"配额不足或请求过快，请稍后重试", 400:"请核对模型名称、上下文长度及兼容格式"}.get(e.code, "请检查服务状态")
        raise ProviderError(f"服务返回 HTTP {e.code}，{tip}。") from None
    except (TimeoutError, OSError):
        raise ProviderError("无法连接模型或等待超时，请检查网络与服务地址。") from None
    except (IndexError, KeyError, ValueError, TypeError):
        raise ProviderError("服务未返回有效的 Chat Completions 内容或 JSON 格式发言，请检查模型。") from None




def validate_elements(raw, valid_refs):
    """构成要件审查表是判决的理由骨架；没有它时仍兼容旧记录。"""
    if not isinstance(raw, list) or not 1 <= len(raw) <= 8:
        raise ProviderError("构成要件审查表格式有误，请重试。")
    result = []
    for entry in raw:
        if not isinstance(entry, dict) or not {"name", "status"} <= entry.keys():
            raise ProviderError("构成要件审查缺少名称或状态，请重试。")
        name, status = entry["name"], entry["status"]
        note = entry.get("note", "")
        evidence = entry.get("evidence", [])
        if not (isinstance(name, str) and 0 < len(name.strip()) <= 60 and
                isinstance(status, str) and status in ELEMENT_STATUSES and
                isinstance(note, str) and len(note.strip()) <= 300):
            raise ProviderError("构成要件审查的名称、状态或说明无效，请重试。")
        if not isinstance(evidence, list) or any(
                not isinstance(item, str) or item not in valid_refs for item in evidence):
            raise ProviderError("构成要件审查引用了不存在的材料，请重试。")
        result.append({"name": name.strip(), "status": status,
                       "evidence": list(dict.fromkeys(evidence)), "note": note.strip()})
    return result


def validate_verdict(raw, valid_refs, valid_laws):
    if not isinstance(raw, list) or not 1 <= len(raw) <= 8:
        raise ProviderError("法官未给出逐项模拟判决结果，请重试宣布判决。")
    result = []
    for entry in raw:
        if not isinstance(entry, dict) or not {"claim", "outcome", "reason", "refs", "laws"} <= entry.keys():
            raise ProviderError("模拟判决结果格式有误，请重试。")
        claim, outcome, reason = (entry[key] for key in ("claim", "outcome", "reason"))
        if not (isinstance(claim, str) and 0 < len(claim.strip()) <= 200 and
                isinstance(reason, str) and 0 < len(reason.strip()) <= 800 and
                isinstance(outcome, str) and outcome in VERDICT_OUTCOMES):
            raise ProviderError("模拟判决缺少有效的诉请、结果或理由，请重试。")
        cites = {}
        for field, allowed in (("refs", valid_refs), ("laws", valid_laws)):
            values = entry[field]
            if not isinstance(values, list) or any(not isinstance(item, str) or item not in allowed for item in values):
                raise ProviderError("模拟判决引用了不存在的材料或条文，请重试。")
            cites[field] = list(dict.fromkeys(values))
        item = {"claim": claim.strip(), "outcome": outcome, "reason": plain_outcomes(reason.strip()), **cites}
        if "elements" in entry:
            item["elements"] = validate_elements(entry["elements"], valid_refs)
        result.append(item)
    return result


def law_text(code, occurred=None):
    """条文摘要随附适用版本，模型引用时能带上版本而不是只念条号。"""
    entry = LAWS[code]
    text = entry["title"] + " · " + entry["summary"]
    info = applicable(code, occurred)
    if info["status"] in ("current", "superseded", "not_yet"):
        text += " · 适用版本：" + info["version"] + ("（现行）" if info["status"] == "current" else "（非现行）")
    return text


def law_display(code):
    entry = LAWS.get(code)
    if not entry:
        return None
    title = str(entry.get("title", "")).strip("《》")
    number = entry.get("number")
    return f"《{title}》第{number}条" if number else f"《{title}》"


def display_code(code, materials):
    if code in materials:
        name = str(materials[code]).strip("《》")
        return f"《{name}》"
    return law_display(code)


def naturalize_text(value, materials):
    """把旧习惯里的内部编号换成材料名、法律名称和条号，保证用户看到的是人话。"""
    if not isinstance(value, str):
        return value
    text = plain_outcomes(value)

    def replace(match):
        return display_code(match.group(1), materials) or match.group(0)

    text = re.sub(r"《\s*([ACPZL]\d+|E93|E\d+)\s*》", replace, text)
    return re.sub(r"(?<![A-Za-z0-9])([ACPZL]\d+|E93|E\d+)(?![0-9A-Za-z])", replace, text)


def infer_citations(text, ctx, materials):
    """模型在正文说了具体名称却漏填 refs/laws 时，自动补上对应的内部代码。"""
    refs, laws = [], []
    for material_id, name in materials.items():
        clean = str(name).strip("《》 ")
        stem = re.sub(r"\.[A-Za-z0-9]{1,6}$", "", clean)
        if (clean and clean in text) or (len(stem) >= 2 and stem in text):
            refs.append(material_id)
    for code in ctx.get("条文") or {}:
        entry = LAWS.get(code)
        if not entry:
            continue
        title = str(entry.get("title", "")).strip("《》")
        number = str(entry.get("number", ""))
        if title and number and title in text and re.search(r"第\s*" + re.escape(number) + r"\s*条", text):
            laws.append(code)
    return refs, laws


def clock(milliseconds):
    seconds = int(milliseconds // 1000)
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def locator_text(item):
    """把定位压成一句可读描述，模型可以在发言里指到页或时间段。"""
    parts = []
    if item.asset:
        parts.append(item.asset)
    if item.page:
        parts.append(f"第 {item.page} 页")
    if item.start_ms is not None:
        span = clock(item.start_ms) + ("–" + clock(item.end_ms) if item.end_ms else " 起")
        parts.append(span)
    if item.label:
        parts.append(item.label)
    return " ".join(parts)


def material_entry(evidence):
    entry = {"编号": evidence.id, "名称": evidence.name, "摘要": evidence.text[:1600],
             "提交方": evidence.side, "标注": [evidence.direction, evidence.topics, evidence.status]}
    if evidence.locators:
        entry["定位"] = "；".join(locator_text(item) for item in evidence.locators)
    return entry


def context_for(case, step, history, report, rag_bundle=None, summaries=None, web_results=None):
    case = role_case(case, step["role"])
    public = public_case(case)
    report = simulate(public)
    topics = {f["key"]: f["question"] for f in report["findings"]}
    keys = set(k for f in report["findings"] for k in f["laws"])
    chunks_by_evidence = {}
    if rag_bundle:
        for item in rag_bundle.get("laws", []) + rag_bundle.get("counter_laws", []):
            if item["code"] in LAWS:
                keys.add(item["code"])
        for chunk in rag_bundle.get("evidence_chunks", []):
            chunks_by_evidence.setdefault(chunk["evidence_id"], []).append(
                {"片段": chunk["chunk_id"], "内容": chunk["excerpt"]})
    if step["action"] == "source_review":
        return {"庭审任务": step["instruction"], "争点": topics, "条文": {},
                "材料": [{"编号": e.id, "名称": e.name, "摘要": e.text[:1600]}
                         for e in public.evidence if e.category == step["role"]],
                "已发表": [{"seq": e["seq"], "role": e["role"], "topic": e["topic"], "content": e["content"]}
                           for e in history if e["role"] == "judge" and e["phase"] == "法庭询问"][-1:]}
    # 每轮只传该案的公开陈述、材料摘录、本方代理意见及已经发表的历史。
    side = step["role"].split("_")[0]
    materials = []
    for evidence in public.evidence:
        entry = material_entry(evidence)
        if len(evidence.text) > CHUNK_THRESHOLD and evidence.id in chunks_by_evidence:
            # 长材料换成摘要加检索片段，避免整段挤占上下文。
            entry["摘要"] = evidence.text[:240] + "…"
            entry["检索片段"] = chunks_by_evidence[evidence.id]
        materials.append(entry)
    history_entries = [{k: e[k] for k in ("seq","role","topic","content","refs","laws","reply")} for e in history]
    history_window, omitted = _window_history(history_entries)
    data = {"庭审任务": step["instruction"], "争点": topics,
            "原告陈述": case.plaintiff, "被告陈述": case.defendant,
            "材料": materials,
            "条文": {k: law_text(k, case.occurred) for k in sorted(keys)},
            "已发表": history_window}
    if omitted:
        data["历史裁剪说明"] = f"更早的 {omitted} 条发言已省略；如需回顾可结合庭审阶段小结、双方陈述和争点状态。"
    if summaries:
        data["庭审阶段小结"] = {
            key: {"小结": summaries[key]["summary"], "要点": summaries[key].get("points", [])}
            for key in ("investigation", "debate") if summaries.get(key)
        }
    if rag_bundle and rag_bundle.get("counter_laws"):
        data["对抗反驳参考"] = [
            {"代码": c["code"], "说明": c.get("counter_reason", "潜在反驳或限制条款"), "要旨": c["summary"]}
            for c in rag_bundle["counter_laws"]
        ]
    if rag_bundle and rag_bundle.get("temporal_warnings"):
        data["时间效力提示"] = rag_bundle["temporal_warnings"]
    if rag_bundle and rag_bundle.get("cases"):
        data["参考类案"] = [{"标题": c["title"], "裁判要旨": c["rule"]} for c in rag_bundle["cases"]]
    if web_results:
        data["公开检索参考"] = {
            "说明": "联网检索到的公开法律资料标题与摘要，仅作背景参考，正文引用不要写网址。",
            "支持方向": [{"标题": h.get("title", ""), "摘要": h.get("snippet", "")[:180]}
                       for h in web_results.get("support", [])[:3]],
            "反方向": [{"标题": h.get("title", ""), "摘要": h.get("snippet", "")[:180]}
                     for h in web_results.get("against", [])[:3]],
        }
    if side in ("p", "d"):
        data["本方背景"] = getattr(case, side + "_context")
        data["本方代理意见"] = getattr(case, side + "_argument")
    prior_topic = next((event["topic"] for event in reversed(history) if event["topic"]), None)
    if prior_topic:
        data["争点相关证据摘录"] = search_docket(case, topics.get(prior_topic, ""), prior_topic)
    if step["action"] == "review":
        data["证据复核摘要"] = [{"争点": f["key"], "依据": f["reason"]} for f in report["findings"]]
    data["含义待核提示"] = [{"材料编号": f.evidence_id, "提示": "有关原文的语义解释尚未确认或已失效，不得描述为已确认事实。"}
                            for f in public.interpretations if f.id not in {v.id for v in confirmed_facts(public)}]
    data["已核对事实解释"] = [{k: f.model_dump(mode="json")[k] for k in ("id", "evidence_id", "quote", "interpretation", "locator_index")} for f in confirmed_facts(public)]
    preparation = prepare_turn(case, step, history, report)
    if preparation:
        data["技能辅助整理"] = preparation
    return data


def topic_key(value, topics):
    """把模型返回的争点还原成编号。偶尔会带引号、空白或直接回抄争点原问句。"""
    if not isinstance(value, str):
        return None
    text = value.strip().strip("\"'“”‘’「」").strip().lower()
    if text in topics:
        return text
    if not text:
        return None
    matches = [key for key, question in topics.items()
               if text == question.strip().lower() or text in question]
    return matches[0] if len(matches) == 1 else None


OUTCOME_CN = {
    "supported": "支持",
    "partially_supported": "部分支持",
    "not_supported": "不支持",
    "undetermined": "暂无法判断",
}


def plain_outcomes(text):
    """判决代码只用于结构化字段，正文里统一显示中文，避免出现 undetermined。"""
    if not isinstance(text, str):
        return text
    return re.sub(r"(?<![A-Za-z_])(partially_supported|not_supported|supported|undetermined)(?![A-Za-z_])",
                  lambda match: OUTCOME_CN[match.group(1)], text)


def split_points(text, limit=5):
    """模型没给 points 时，按句号、分号拆成可读的短句。"""
    chunks = [item.strip() for item in re.split(r"(?<=[。；！？])", text or "") if item.strip()]
    if not chunks:
        return []
    if len(chunks) > limit:
        size = (len(chunks) + limit - 1) // limit
        chunks = ["".join(chunks[index:index + size]) for index in range(0, len(chunks), size)]
    return chunks[:limit]


def clean_points(raw, content):
    if isinstance(raw, list):
        points = [item.strip() for item in raw
                  if isinstance(item, str) and 1 <= len(item.strip()) <= 220]
        if len(points) >= 2:
            return points[:6]
    return split_points(content)


SUMMARY_INSTRUCTION = (
    "你是庭审记录员，不是裁判。把同一次庭审的两个阶段分别整理成中性小结，供法官后续评议使用。"
    "只保留：双方明确主张、承认或否认的事实；关键金额、日期、履行行为；"
    "已经提交并质证的具体材料名称；仍未查明或需要补证的问题。"
    "不要评价证据真伪或强弱，不要预测判决，不要添加发言中没有的事实。"
    "正文提到材料时写《材料名称》，不要出现 E01、C667 等内部编号。"
    "返回 JSON：{\"investigation\":{\"summary\":\"法庭调查阶段 180 至 400 字小结\","
    "\"points\":[\"按发言次序的 2 至 5 条要点\"]},"
    "\"debate\":{\"summary\":\"法庭辩论阶段 180 至 400 字小结\","
    "\"points\":[\"按发言次序的 2 至 5 条要点\"]}}。"
    "某阶段没有实质发言时，summary 写“本阶段没有形成可记录的实质发言。”，points 为空数组。"
)


def _summary_events(events):
    return [event for event in events
            if event.get("content") and not event.get("procedural") and event.get("role") != "clerk"]


def _local_summary(events):
    labels = {"p_lawyer": "原告代理人", "d_lawyer": "被告代理人",
              "judge": "法官", "p": "原告", "d": "被告"}
    usable = _summary_events(events)
    if len(usable) > 5:
        # 规则摘录也要覆盖调查开头和结尾，不能只截取前五条。
        usable = [usable[round(index * (len(usable) - 1) / 4)] for index in range(5)]
    points = []
    for event in usable:
        sentence = split_points(event["content"], 1)
        if not sentence:
            continue
        points.append(f"{labels.get(event.get('role'), event.get('role', '发言'))}：{sentence[0][:100]}")
    summary = "；".join(points)[:900] or "本阶段没有形成可记录的实质发言。"
    return {"summary": summary, "points": points, "source": "rules"}


def summarize_stages(provider, stages):
    """一次调用压缩调查与辩论；模型失败或格式不符时整批退回规则摘录。"""
    prepared = {key: _summary_events(events) for key, _, events in stages}
    if provider is not None and any(prepared.values()):
        body = {key: {"阶段": label,
                      "发言": [{"序号": event.get("seq"), "角色": event.get("role"),
                               "内容": event["content"], "材料": event.get("refs", [])}
                              for event in prepared[key]]}
                for key, label, _ in stages}
        try:
            raw = chat(provider, SUMMARY_INSTRUCTION, body)
        except ProviderError:
            raw = None
        if isinstance(raw, dict):
            result = {}
            for key, _, events in stages:
                item = raw.get(key)
                if not prepared[key]:
                    result[key] = _local_summary(events)
                    continue
                if not isinstance(item, dict):
                    break
                summary = item.get("summary")
                if not isinstance(summary, str) or not 20 <= len(summary.strip()) <= 900:
                    break
                summary = plain_outcomes(summary.strip())
                points = clean_points(item.get("points"), summary)[:5]
                if not points:
                    break
                result[key] = {"summary": summary, "points": points, "source": "model"}
            if len(result) == len(stages):
                return result
    return {key: _local_summary(events) for key, _, events in stages}


def python_request(raw):
    """识别角色智能体的自由代码工具调用：{"python": "...", "purpose": "..."}。"""
    if not isinstance(raw, dict):
        return None
    code = raw.get("python")
    if not isinstance(code, str) or not code.strip():
        code = raw.get("python_code")
    if (not isinstance(code, str) or not code.strip()) and raw.get("tool") in {"python", "python.run", "code"}:
        code = raw.get("code")
    if not isinstance(code, str) or not code.strip():
        return None
    purpose = raw.get("purpose") or raw.get("目的") or raw.get("note") or "自由分析"
    if not isinstance(purpose, str) or not purpose.strip():
        purpose = "自由分析"
    return code.strip(), purpose.strip()[:120]


def _code_output(result):
    parts = []
    if (result.get("stdout") or "").strip():
        parts.append(result["stdout"].strip())
    if (result.get("stderr") or "").strip():
        parts.append("[stderr]\n" + result["stderr"].strip())
    files = result.get("files") or []
    if files:
        parts.append("[生成文件] " + "、".join(
            f"{item['name']}（{item.get('size', 0)} 字节）" for item in files[:8]))
    return "\n\n".join(parts) or "（代码运行完成，无标准输出）"


def code_trace_step(code, purpose, result, index, timeout=None):
    status = "ok" if result.get("status") == "ok" else result.get("status", "error")
    detail = f"自由编写并运行 Python（第 {index} 次）· {purpose}；退出码 {result.get('exit_code')}，用时 {result.get('duration_ms', 0)} ms"
    if result.get("error"):
        detail += "；" + str(result["error"])
    network = result.get("network", "blocked")
    detail += f"；联网策略：{'允许' if network == 'allowed' else '禁止'}"
    if result.get("network_attempts"):
        detail += f"（拦截 {result['network_attempts']} 次联网尝试）"
    step = {
        "kind": "code",
        "tool": "python.run",
        "title": "自由编写 Python · " + purpose,
        "args": {"round": index, "timeout_sec": timeout or CODE_TIMEOUT, "exit_code": result.get("exit_code")},
        "detail": detail,
        "code": code[:12000],
        "output": _code_output(result)[:8000],
        "status": "ok" if status == "ok" else "error",
        "policy": {"network": network, "network_attempts": result.get("network_attempts", 0)},
    }
    if result.get("svg"):
        step["svg"] = result["svg"]
    return step


def code_record(purpose, result, index):
    """回传给模型的精简代码执行结果，避免把整段 SVG 或超长日志塞进上下文。"""
    files = [{
        "名称": item["name"], "字节": item.get("size", 0),
        **({"内容": item.get("text", "")[:1500]} if item.get("text") else {}),
    } for item in (result.get("files") or [])[:4]]
    return {
        "轮次": index,
        "目的": purpose,
        "状态": result.get("status"),
        "退出码": result.get("exit_code"),
        "标准输出": (result.get("stdout") or "")[:4000],
        "标准错误": (result.get("stderr") or "")[:2000],
        "错误": result.get("error") or "",
        "生成文件": files,
        "SVG已生成": bool(result.get("svg")),
        "联网策略": result.get("network", "blocked"),
        "联网尝试": result.get("network_attempts", 0),
    }


def _notify(progress, **update):
    if progress is None:
        return
    try:
        progress(update)
    except Exception:
        pass


def _turn_event(raw, ctx, history, require_verdict, reasoning, code_steps):
    """把模型返回的 JSON 校验并整理成一条可入卷的发言。"""
    required = {"topic", "speech", "refs", "laws", "reply"}
    # 多出的键（模型偶尔附加解释字段）忽略即可，缺少必需键才视为结构错误。
    if not isinstance(raw, dict):
        raise ProviderError("模型发言结构不正确（不是 JSON 对象）。请重试本轮。")
    missing = sorted(required - raw.keys())
    if missing:
        raise ProviderError(f"模型发言结构不正确（缺少：{'、'.join(missing)}）。请重试本轮。")
    content = raw.get("speech")
    if not isinstance(content, str) or not content.strip() or len(content) > 1600:
        raise ProviderError("模型缺少有效的发言正文。")
    # 模型偶尔把回应序号写进正文开头，序号已单列，正文里去掉。
    content = re.sub(r"^\s*#\s*\d+\s*[，,。:：]?\s*", "", content)
    if re.search(r"<think>|https?://", content, re.I):
        raise ProviderError("模型未遵守发言格式（不能包含网址或内部标记），已阻止该发言。请重试。")
    materials = {item["编号"]: item["名称"] for item in ctx.get("材料") or []}
    spoken = naturalize_text(content.strip(), materials)
    valid_refs = {item["编号"] for item in ctx["材料"]}
    topics = ctx["争点"]
    topic = topic_key(raw.get("topic"), topics)
    reply = raw.get("reply")
    if not topic:
        raise ProviderError("模型没有选择本案允许的争点，请重试。")
    if reply is not None and (type(reply) is not int or not 1 <= reply <= len(history)):
        raise ProviderError("模型回应了不存在的发言，已拦截。")
    points = [naturalize_text(item, materials) for item in clean_points(raw.get("points"), content)]
    event = dict(content=spoken, topic=topic, reply=reply, points=points)
    facts = raw.get("fact_refs", [])
    valid_facts = {f["id"] for f in ctx.get("已核对事实解释", [])}
    if not isinstance(facts, list) or any(not isinstance(f, str) or f not in valid_facts for f in facts):
        raise ProviderError("引用了未核对、已失效或不在当前案卷的事实解释。")
    if facts:
        event["fact_refs"] = list(dict.fromkeys(facts))
    basis = raw.get("basis", "")
    if isinstance(basis, str) and basis.strip() and len(basis) <= 600:
        event["analysis_summary"] = naturalize_text(basis.strip(), materials)
    if reasoning:
        # 模型返回的思考链（如 DeepSeek reasoning_content）只用于界面展示，不回灌历史上下文。
        event["thinking"] = reasoning[:2000]
    inferred_refs, inferred_laws = infer_citations(spoken, ctx, materials)
    for field, label, valid, pattern, inferred in [
            ("refs", "证据", valid_refs, r"E\d+(?!\d)", inferred_refs),
            ("laws", "法条", set(ctx["条文"]), r"(?:[ACPZL]\d+|E93)(?!\d)", inferred_laws)]:
        values = raw.get(field, [])
        if not isinstance(values, list) or any(not isinstance(v, str) for v in values):
            raise ProviderError("引用结构有误，请重试。")
        found = re.findall(pattern, content)
        if field == "refs":
            found = [x for x in found if x != "E93" or x in valid_refs]
        combined = list(dict.fromkeys(values + found + list(inferred)))
        invalid = sorted(set(combined) - valid)
        if invalid:
            raise ProviderError(f"模型引用了案卷外的{label}（{'、'.join(invalid[:8])}），已拦截。可重试。")
        event[field] = combined
    if require_verdict:
        verdict = validate_verdict(raw.get("verdict"), valid_refs, set(ctx["条文"]))
        for item in verdict:
            item["claim"] = naturalize_text(item["claim"], materials)
            item["reason"] = naturalize_text(item["reason"], materials)
            for element in item.get("elements", []):
                element["name"] = naturalize_text(element["name"], materials)
                element["note"] = naturalize_text(element["note"], materials)
        event["verdict"] = verdict
    if code_steps:
        event["code_steps"] = code_steps
    return event


def _repair_note(message, ctx):
    """构造一次带明确允许范围的纠正提示，避免盲目重试重复同一错误引用。"""
    refs = "、".join(item["编号"] for item in ctx.get("材料") or [])
    laws = "、".join(ctx.get("条文") or {})
    topics = "、".join(ctx.get("争点") or {})
    return ("上一次输出未通过程序校验：" + message +
            " 请重新输出完整 JSON，必须包含 topic、speech、refs、laws、reply 五个字段；"
            f"topic 只能取：{topics or '无'}；refs 填这些材料编号：{refs or '无'}；"
            f"laws 填这些法条代码：{laws or '无'}。"
            "speech 正文要像自然说话：引用材料写《材料名称》，引用法律写《法律名称》第X条；"
            "禁止在正文出现 E01、C667 等内部编号或网址，避免编造清单外的材料与法条。")


def generate(provider, step, case, history, report, *, require_verdict=False, rag_bundle=None,
             summaries=None, web_results=None, allow_code_network=False, cancel_event=None,
             progress=None, audit_context=None):
    base_ctx = context_for(case, step, history, report, rag_bundle=rag_bundle, summaries=summaries,
                           web_results=web_results)
    code_steps, code_records = [], []
    code_started = time.monotonic()
    repair_note = None
    repaired = False
    for attempt in range(MAX_CODE_ROUNDS + 1):
        if cancel_event is not None and cancel_event.is_set():
            raise TurnCancelled("本轮推进已取消。")
        while True:
            ctx = {
                **base_ctx,
                "代码工具策略": {
                    "联网": "允许" if allow_code_network else "禁止",
                    "单次超时秒": CODE_TIMEOUT,
                    "单轮总预算秒": CODE_TOTAL_SECONDS,
                    "说明": "默认禁止联网；联网尝试会被拦截并记入执行结果。",
                },
            }
            if code_records:
                ctx["代码执行记录"] = code_records
            if repair_note:
                ctx["上次输出校验未通过"] = repair_note
            if repair_note:
                message = "上次发言未通过校验，正在带纠正提示重新生成"
            elif not code_records:
                message = "正在请求模型生成发言"
            else:
                message = "已获得代码执行结果，模型正在整理发言"
            _notify(progress, stage="model_call" if not code_records else "model_after_code",
                    message=message, attempt=attempt + 1 + (1 if repair_note else 0),
                    code_round=len(code_steps))
            reset_reasoning()
            raw = chat(provider, system_prompt(step["role"], step["action"], verdict=require_verdict), ctx)
            if cancel_event is not None and cancel_event.is_set():
                raise TurnCancelled("本轮推进已取消。")
            request = python_request(raw)
            if request is not None:
                break
            reasoning = last_reasoning()
            _notify(progress, stage="validating", message="正在校验引用与发言格式", code_round=len(code_steps))
            try:
                return _turn_event(raw, ctx, history, require_verdict, reasoning, code_steps)
            except ProviderError as exc:
                # 对偶发的结构错误/引用越界自动带纠正提示重试一次；仍失败则交回上层让用户重试。
                if repaired:
                    raise
                repaired = True
                repair_note = _repair_note(str(exc), ctx)
        if attempt >= MAX_CODE_ROUNDS:
            raise ProviderError(f"模型连续请求执行代码超过上限（{MAX_CODE_ROUNDS} 次），请重试本轮。")
        remaining = CODE_TOTAL_SECONDS - (time.monotonic() - code_started)
        if remaining < 1:
            raise ProviderError(f"本轮连续代码执行已用完 {CODE_TOTAL_SECONDS} 秒总预算，请重试本轮。")
        code, purpose = request
        run_timeout = min(CODE_TIMEOUT, max(1, int(remaining)))
        round_no = len(code_steps) + 1
        _notify(progress, stage="code_running",
                message=f"正在运行角色编写的 Python（第 {round_no} 次）· {purpose}",
                code_round=round_no, purpose=purpose)
        try:
            result = run_python(code, ctx, timeout=run_timeout,
                                allow_network=allow_code_network, cancel_event=cancel_event)
        except (ValueError, OSError) as exc:
            result = {"status": "error", "exit_code": None, "stdout": "", "stderr": str(exc),
                      "duration_ms": 0, "files": [], "svg": "", "network": "allowed" if allow_code_network else "blocked",
                      "network_attempts": 0, "error": str(exc)}
        context = audit_context or {}
        record_code_audit({
            "case_id": context.get("case_id", ""), "role": step.get("role", ""),
            "action": step.get("action", ""), "round": round_no, "purpose": purpose,
            "code_sha256": code_digest(code), "code_chars": len(code),
            "status": result.get("status"), "exit_code": result.get("exit_code"),
            "duration_ms": result.get("duration_ms", 0), "timeout_sec": run_timeout,
            "network": result.get("network", "blocked"),
            "network_attempts": result.get("network_attempts", 0),
            "files": [item["name"] for item in (result.get("files") or [])[:12]],
            "svg": bool(result.get("svg")),
        })
        if result.get("status") == "cancelled" or (cancel_event is not None and cancel_event.is_set()):
            raise TurnCancelled("本轮推进已取消。")
        code_steps.append(code_trace_step(code, purpose, result, round_no, run_timeout))
        code_records.append(code_record(purpose, result, round_no))
        repair_note = None
        repaired = False
    raise ProviderError("模型发言生成失败，请重试本轮。")
