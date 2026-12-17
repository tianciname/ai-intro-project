"""庭审智能体可调用的工具层及可见轨迹。

每个自动发言回合都会留下 trace：阅卷判断、MCP 证据/时间/争点工具、
双路法条检索、可选联网检索、Python 计算与图表步骤。所有摘要都来自实际执行结果，
未配置的能力会如实标为 skipped，不伪造调用结果。
"""
import os

from .calculation import calculate
from .charts import score_chart
from .law import applicable
from .research import public_search, search_docket

STATE_CN = {"covered": "有材料支持", "conflict": "存在争议", "pending": "待核原件",
            "missing": "缺少材料", "idle": "未见明确主张"}
KIND_CN = {"loan": "民间借贷", "general": "民事纠纷", "copyright": "著作权"}
MODE_CN = {"hybrid": "混合检索", "bm25": "关键词检索"}


def _short(value, limit=42):
    value = " ".join(str(value or "").split())
    return value if len(value) <= limit else value[: limit - 1] + "…"


def focus_finding(report, topic=None):
    findings = report.get("findings") or []
    if not findings:
        return None
    if topic:
        for finding in findings:
            if finding.get("key") == topic:
                return finding
    return findings[0]


def thought_step(case, step, history, report):
    """不依赖模型的本地阅卷判断，作为模型思考链缺失时的基本轨迹。"""
    finding = focus_finding(report, step.get("topic"))
    checked = sum(e.status == "checked" for e in case.evidence)
    disputed = sum(e.status == "disputed" for e in case.evidence)
    parts = [f"卷内共 {len(case.evidence)} 份材料（已核对 {checked} 份、存疑 {disputed} 份）"]
    if finding:
        score = finding.get("evidence_score") or {}
        parts.append(f"当前聚焦「{finding['title']}」：{finding.get('status')}"
                     + (f"，证据力 {score.get('score')} 分（{score.get('level')}）" if score else ""))
    action = step.get("action")
    if action == "open":
        parts.append("本步宣布开庭，概述案由、双方陈述与已登记材料")
    elif action == "review":
        parts.append("进入归纳评议：复核全部争点、法条适用与证据力评分")
    elif history and history[-1].get("role") != "clerk":
        last = history[-1]
        parts.append(f"上一条为 #{last.get('seq')} {last.get('role')} 的发言，本轮需要回应或推进")
    return {"kind": "think", "title": "阅卷与争点定位", "detail": "；".join(parts) + "。", "status": "ok"}


def mcp_evidence_step(case, step, report):
    finding = focus_finding(report, step.get("topic"))
    query = finding["question"] if finding else step.get("instruction", "")
    topic = finding.get("key") if finding else step.get("topic")
    hits = search_docket(case, query, topic, limit=3)
    if hits:
        detail = "命中 " + str(len(hits)) + " 段已提交材料：" + "；".join(
            f"{hit['id']} {hit['name']}「{_short(hit['excerpt'])}」" for hit in hits[:2])
    else:
        detail = "未检索到与当前争点直接匹配的已提交材料。"
    return {"kind": "tool", "tool": "mcp.find_submitted_evidence", "title": "MCP · 检索已提交证据",
            "args": {"query": _short(query, 30), "topic": topic or ""}, "detail": detail, "status": "ok"}


def mcp_analyze_step(report, step):
    findings = report.get("findings") or []
    counts = {}
    for finding in findings:
        counts[finding["state"]] = counts.get(finding["state"], 0) + 1
    summary = "、".join(f"{STATE_CN.get(key, key)} {counts[key]} 项" for key in
                       ("covered", "conflict", "pending", "missing") if counts.get(key))
    finding = focus_finding(report, step.get("topic"))
    focus = ""
    if finding and finding.get("evidence_score"):
        score = finding["evidence_score"]
        focus = f"；当前争点证据力 {score['score']} 分（{score['level']}）"
    return {"kind": "tool", "tool": "mcp.analyze_case", "title": "MCP · 复核争点与证据力",
            "args": {"issues": len(findings)}, "detail": f"共审查 {len(findings)} 项争点：{summary or '尚无争点'}{focus}。",
            "status": "ok"}


def mcp_law_dates_step(case, report, bundle):
    codes = []
    for item in (bundle or {}).get("laws", []):
        if item["code"] not in codes:
            codes.append(item["code"])
    if not codes:
        finding = focus_finding(report)
        codes = list(finding.get("laws", [])[:3]) if finding else []
    if not codes:
        return {"kind": "tool", "tool": "mcp.check_law_dates", "title": "MCP · 核对法条时间效力",
                "status": "skipped", "detail": "当前没有需要核验时间效力的候选法条。"}
    if not case.occurred:
        return {"kind": "tool", "tool": "mcp.check_law_dates", "title": "MCP · 核对法条时间效力",
                "status": "skipped", "detail": "案卷未填写案发日期，暂不能核对新旧法衔接。"}
    notes = []
    for code in codes[:3]:
        info = applicable(code, case.occurred)
        state = {"current": "现行有效", "superseded": "已被替代", "not_yet": "当时尚未施行"}.get(
            info.get("status"), "待核对")
        notes.append(f"{info.get('title', code)} {info.get('number', '')}（{state}）")
    return {"kind": "tool", "tool": "mcp.check_law_dates", "title": "MCP · 核对法条时间效力",
            "args": {"occurred": case.occurred.isoformat(), "laws": codes[:3]},
            "detail": f"以案发日 {case.occurred.isoformat()} 核对：" + "；".join(notes) + "。",
            "status": "ok"}


def rag_step(bundle):
    if not bundle:
        return None
    laws = bundle.get("laws", [])
    counters = bundle.get("counter_laws", [])
    warnings = bundle.get("temporal_warnings", [])
    cases = bundle.get("cases", [])
    if not (laws or counters or cases):
        return None
    detail = (f"{MODE_CN.get(bundle.get('mode'), bundle.get('mode', '检索'))}：支持法条 {len(laws)} 条"
              f"（{'、'.join(item['code'] for item in laws[:3]) or '无'}）；对抗反驳 {len(counters)} 条"
              f"（{'、'.join(item['code'] for item in counters[:3]) or '无'}）")
    if warnings:
        detail += f"；时间效力提醒 {len(warnings)} 条"
    if cases:
        detail += f"；参考类案 {len(cases)} 件"
    return {"kind": "tool", "tool": "rag.search_laws", "title": "双路检索法条与类案",
            "args": {"mode": bundle.get("mode", "bm25")},
            "detail": detail + "。", "status": "ok"}


def web_search_step(case, step, report, cache=None):
    """按争点做一次公开法律资料检索；同一场庭审内同主题复用缓存。"""
    if step.get("role") not in ("judge", "p_lawyer", "d_lawyer") or step.get("action") not in ("debate", "supplement", "review"):
        return None, None
    finding = focus_finding(report, step.get("topic"))
    if not finding:
        return None, None
    key = finding["key"] if step.get("action") != "review" else "review"
    cache = cache if cache is not None else {}
    if key in cache:
        return cache[key]
    query = f"{KIND_CN.get(case.kind, '')} {finding.get('title', '')} {finding.get('question', '')}".strip()[:80]
    if not os.getenv("COURT_BRAVE_KEY"):
        result = ({"kind": "tool", "tool": "web.search", "title": "联网检索公开法律资料",
                   "args": {"query": _short(query, 40)}, "status": "skipped",
                   "detail": "未配置公开法律资料检索服务（COURT_BRAVE_KEY），本轮未联网。"}, None)
        cache[key] = result
        return result
    try:
        data = public_search(query)
    except ValueError as exc:
        result = ({"kind": "tool", "tool": "web.search", "title": "联网检索公开法律资料",
                   "args": {"query": _short(query, 40)}, "status": "error", "detail": str(exc)}, None)
        cache[key] = result
        return result
    links = [{"title": hit.get("title", ""), "url": hit.get("url", "")}
             for hit in (data.get("support", []) + data.get("against", []))[:3]]
    detail = (f"公开法律检索：支持方向 {len(data.get('support', []))} 条、反方向 "
              f"{len(data.get('against', []))} 条；已作为背景参考注入本轮上下文。")
    result = ({"kind": "tool", "tool": "web.search", "title": "联网检索公开法律资料",
               "args": {"query": _short(query, 40)}, "status": "ok", "detail": detail, "links": links}, data)
    cache[key] = result
    return result


def code_step(case):
    """遇到 CSV 材料时运行隔离的 Python 计算配方，并记录可复现的结果摘要。"""
    for evidence in case.evidence:
        text = evidence.text or ""
        if "," not in text[:300] or "\n" not in text:
            continue
        for recipe in ("transfers", "timeline"):
            try:
                result = calculate(recipe, text)
            except ValueError:
                continue
            output = result.get("output", {})
            if recipe == "transfers":
                detail = (f"隔离进程运行 Python 流水核对（{evidence.id}）：计入 {len(output.get('included', []))} 笔，"
                          f"合计 {output.get('total', '0')} 元，待核对 {len(output.get('pending', []))} 条，"
                          f"排除重复 {len(output.get('duplicates', []))} 条。")
            else:
                detail = (f"隔离进程运行 Python 时间线整理（{evidence.id}）：识别日期事件 "
                          f"{len(output.get('events', []))} 条，待核对 {len(output.get('pending', []))} 条。")
            return {"kind": "code", "tool": "python.calculate", "title": "Python 计算 · " + (
                "流水核对" if recipe == "transfers" else "时间线整理"),
                "args": {"recipe": recipe, "evidence": evidence.id}, "detail": detail,
                "code": result.get("code", "")[:1200], "status": "ok"}
    return None


def chart_step(report):
    svg = score_chart(report)
    if not svg:
        return None
    return {"kind": "chart", "tool": "chart.score_chart", "title": "绘制争点证据力图表",
            "detail": f"已将 {len(report.get('findings', []))} 项争点的证据力评分绘成 SVG 横向条形图，随宣判结果展示。",
            "status": "ok"}


def build_tool_steps(case, step, history, report, bundle=None, web_search=False, web_cache=None):
    """生成当前回合的完整可见轨迹，并返回可注入上下文的联网检索结果。"""
    steps = [thought_step(case, step, history, report),
             mcp_evidence_step(case, step, report),
             mcp_analyze_step(report, step),
             mcp_law_dates_step(case, report, bundle)]
    rag_item = rag_step(bundle)
    if rag_item:
        steps.append(rag_item)
    web_data = None
    if web_search:
        web_item, web_data = web_search_step(case, step, report, web_cache)
        if web_item:
            steps.append(web_item)
    code_item = code_step(case)
    if code_item:
        steps.append(code_item)
    if step.get("action") == "review":
        chart_item = chart_step(report)
        if chart_item:
            steps.append(chart_item)
    return steps, web_data