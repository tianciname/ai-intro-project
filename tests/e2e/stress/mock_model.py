# -*- coding: utf-8 -*-
"""本地 OpenAI 兼容桩模型：驱动真实引擎跑满目标轮数，验证多轮稳定性与存储极限。"""
import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TARGET = int(os.getenv("MOCK_TARGET_ROUNDS", "30"))
TITLES = {"借款合意": "agreement", "实际交付": "delivery", "期限届满": "term",
          "已还款": "repaid", "借期利息": "interest"}
STATUS_CN = {"conflict": "存在争议", "pending": "待核原件", "missing": "缺少材料"}


def pick_topic(ctx, task):
    match = re.search(r"「([^」]+)」", task)
    if match and match.group(1) in TITLES:
        return TITLES[match.group(1)]
    topics = list((ctx.get("争点") or {}).keys())
    if topics:
        return topics[0]
    return "agreement"


def used_refs(ctx, role):
    used = set()
    for event in ctx.get("已发表") or []:
        if event.get("role") == role:
            used.update(event.get("refs") or [])
        # 也把未指明角色的证据引用计入，尽量让每轮都出现新证据。
        if event.get("role") == role:
            used.update(re.findall(r"E\d{2,4}", event.get("content") or ""))
    return used


def choose_refs(ctx, role, topic):
    materials = ctx.get("材料") or []
    ids = [item["编号"] for item in materials if item.get("编号")]
    used = used_refs(ctx, role)
    preferred = []
    for item in materials:
        mark = item.get("标注") or []
        linked = mark[1] if len(mark) > 1 and isinstance(mark[1], list) else []
        if topic in linked and item["编号"] not in used:
            preferred.append(item["编号"])
    if preferred:
        return [preferred[0]]
    fresh = [i for i in ids if i not in used]
    return [fresh[0]] if fresh else (ids[:1] or [])


def choose_laws(ctx, used_laws=None):
    keys = list((ctx.get("条文") or {}).keys())
    if not keys:
        return []
    if used_laws:
        fresh = [k for k in keys if k not in used_laws]
        if fresh:
            return [fresh[0]]
    return [keys[0]]


def used_laws_for(ctx, role):
    used = set()
    for event in ctx.get("已发表") or []:
        if event.get("role") == role:
            used.update(event.get("laws") or [])
    return used


def build_message(ctx, system):
    task = ctx.get("庭审任务") or ""
    topics = list((ctx.get("争点") or {}).keys()) or ["agreement"]
    materials = ctx.get("材料") or []
    refs_valid = [m["编号"] for m in materials if m.get("编号")]
    # 庭审阶段小结：没有庭审任务，回显规则摘要即可。
    if "investigation" in ctx and "debate" in ctx:
        result = {}
        for key in ("investigation", "debate"):
            part = ctx.get(key) or {}
            count = len(part.get("发言") or [])
            result[key] = {
                "summary": f"本阶段共记录 {count} 条发言，双方围绕借款合意、实际交付、期限、还款与利息逐项质证；关键金额、日期及证据编号均已登记，仍待评议核实。",
                "points": ["双方对 3500 万元本金及 19 笔付款金额存在争议。", "借据、展期、担保与债权转让材料均已出现。", "争议焦点保持开放，交由法官评议。"],
            }
        return result

    # 法官主持决策：按最少主持次数轮换争点，达到目标轮数后进入评议。
    if "待核争点" in ctx and "已完成辩论轮次" in ctx:
        rounds = int(ctx.get("已完成辩论轮次") or 0)
        pending = ctx.get("待核争点") or []
        if rounds >= TARGET or not pending:
            return {"action": "review", "focus": None}
        focus = min(pending, key=lambda item: (item.get("已作为重点次数", 0), pending.index(item)))["编号"]
        return {"action": "continue", "focus": focus}

    action = "review" if "宣布对原告各项诉请" in task else (
        "open" if "宣布审理范围" in task else
        "statement" if "直接陈述事实" in task or "回应对方陈述" in task else
        "present" if "逐项说明你方证据" in task else
        "challenge" if "逐项发表真实性" in task else
        "source_review" if "核对已登记来源" in task else
        "ask" if "法庭调查阶段。依据双方陈述的分歧" in task else
        "answer" if "回应法官的具体问题" in task or "回应法官及原告的补充意见" in task else
        "debate" if "只回应对方上一轮新提出的论点" in task else
        "supplement" if "处理庭后补充证据申请" in task else
        "final" if "作最后陈述" in task else
        "generic")

    judge_system = "模拟审判长" in (system or "")
    role = "judge" if judge_system else (
        "p_lawyer" if "原告律师" in (system or "") or "原告代理人" in (system or "") else
        "d_lawyer" if "被告律师" in (system or "") or "被告代理人" in (system or "") else
        "lay")

    topic = pick_topic(ctx, task)
    if topic not in topics:
        topic = topics[0]
    refs = choose_refs(ctx, role, topic) if action == "debate" else refs_valid[:2]
    laws = choose_laws(ctx, used_laws_for(ctx, role) if action == "debate" else None)
    basis = "结合卷内材料逐项核对。"

    if action == "review":
        verdict = [{
            "claim": "三被告连带偿还借款本金3500万元、利息及律师费",
            "outcome": "partially_supported",
            "reason": "借据、展期及担保材料可以证明结算和担保事实，但交付金额与还款抵扣仍有争议，应结合审计意见及流水进一步核算。",
            "refs": refs_valid[:4],
            "laws": laws,
            "elements": [
                {"name": "借款合意与结算确认", "status": "disputed", "evidence": refs_valid[:2],
                 "note": "借据有签章，但被告主张存在项目投资款混同。"},
                {"name": "实际交付与余额", "status": "disputed", "evidence": refs_valid[2:4],
                 "note": "关联账户流水存在重复列示及款项性质争议。"},
            ],
        }]
        speech = ("经合议庭评议，原告请求三被告连带偿还借款本金、利息及律师费，部分请求有借据、展期及担保材料支持；"
                  "但实际交付金额、还款抵扣与债权抵销仍存在争议，需按证据规则进一步核算，现作出模拟判决。")
        return {"speech": speech, "points": ["借据与担保签章构成初步依据。", "交付及余额争议尚未消除。", "利息与抵销请求需分项审查。"],
                "topic": topic, "refs": refs, "laws": laws, "reply": None, "basis": basis, "verdict": verdict}

    if action == "debate":
        title = next((k for k, v in TITLES.items() if v == topic), "争点")
        speech = (f"关于{title}，我方引用 {('、'.join(refs) or '卷内材料')} 说明现有记录与对方主张并不一致；"
                  f"对方应就材料来源、款项性质及计算口径逐项解释，不能以单一摘录替代完整核对。")
    elif action == "open":
        speech = "现在开庭。请双方围绕借款合意、实际交付、期限届满、已还款及借期利息五项争点，依次陈述事实与证据。"
    elif action == "statement":
        speech = "我方坚持起诉状及答辩状所列事实与请求：重点争议在于 3500 万元结算是否对应实际交付，以及 19 笔付款的性质和债权抵销效力。"
    elif action == "present":
        speech = "我方提交的借据、银行流水、展期确认、付款回单、和解方案及债权转让材料均已登记；请对来源与证明目的逐项质证。"
    elif action == "challenge":
        speech = "对对方证据的真实性部分认可，但对其证明范围有异议：复印件、单方汇总表和未注明用途的转账不能单独证明待证事实。"
    elif action == "source_review":
        speech = "证人及专家意见已登记在卷，其陈述范围限于亲历或审计所见；未记载的形成过程与完整语境仍需结合原始材料核对。"
    elif action == "ask":
        speech = "法庭调查阶段，请双方分别说明：3500 万元结算金额如何由历史往来形成，1000 万元重复记录与 19 笔付款又如何对应？"
    elif action == "answer":
        speech = "我方补充说明：结算金额基于双方滚动对账形成，单笔用途需结合同期聊天记录及银行回单核对；对重复记录保留解释意见。"
    elif action == "supplement":
        speech = "双方均未提出新的庭后补证申请；如后续提交新材料，应在三日内说明来源与证明目的，并经对方书面质证后再行评议。"
    elif action == "final":
        speech = "我方最后陈述：请求法庭按借据、展期与担保材料审查本金及利息，并结合付款回单与债权转让通知处理已还款及抵销抗辩。"
    else:
        speech = "请双方围绕卷内材料所载事实、金额与日期逐项核对，区分原始证据、单方汇总与尚待核实的主张。"

    return {"speech": speech[:290], "points": ["先核对卷内原始材料。", "再区分单方汇总与有签章文件。", "对争议金额逐项说明计算依据。"],
            "topic": topic, "refs": refs, "laws": laws, "reply": None, "basis": basis}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        messages = payload.get("messages") or []
        system = messages[0].get("content", "") if messages else ""
        try:
            ctx = json.loads(messages[1].get("content", "{}")) if len(messages) > 1 else {}
        except Exception:
            ctx = {}
        content = build_message(ctx, system)
        body = json.dumps({
            "id": "mock-chatcmpl", "object": "chat.completion", "model": payload.get("model", "mock-stress"),
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": json.dumps(content, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": len(json.dumps(ctx, ensure_ascii=False)) // 2, "completion_tokens": 120,
                      "total_tokens": len(json.dumps(ctx, ensure_ascii=False)) // 2 + 120},
        }, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    port = int(os.getenv("MOCK_PORT", "8788"))
    print(f"mock model listening on 127.0.0.1:{port}, target rounds={TARGET}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()