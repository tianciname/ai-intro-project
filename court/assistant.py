"""工作台情境助手：结合当前案卷与模拟庭审结果回答追问。

和 `guide.py` 的“建卷助手”不同，这里面向已经进入决策台/已开庭的案件，
把案卷材料、争点评分、法条依据和最近庭审发言压缩后交给模型，只做有依据的
解释和下一步建议，不重新裁判，也不编造事实。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field

from .accounts import current_user
from .case_access import require_case
from .guide import ROLES_CN, _clip
from .limits import limit_request
from .model import config
from .persistent import get_snapshot, require_run
from .provider import OUTCOME_CN, Provider, ProviderError, chat
from .schemas import Input
from .storage import database

router = APIRouter(prefix="/api/cases", tags=["assistant"])


ASSISTANT_SYSTEM = """你是「听讼」工作台内置的案件研判助手。用户正在查看一个案件的多智能体模拟庭审与决策推演；你可以结合给定案卷与模拟结果，说明争点、证据与法条依据，并提示下一步应补强的方向。

要求：
1. 只依据给定信息回答，不编造事实、金额、证据、法条或裁判结果；材料中没有的，应明确说明“案卷中目前未见相关材料”。
2. 先直接回答问题，再用 2-4 句说明依据。语气客观、克制、清晰，避免口语化表达与冗长铺陈。
3. 如果已有模拟结果：解释某一争点为何得分较高或较低时，应引用给定评分维度、有利/不利材料及法条；不得改动系统给出的结论和分数，也不得承诺真实裁判结果。
4. 如果尚未开庭：判断案卷是否准备充分、还缺少哪些材料、现有主张的强项与弱点，并说明补充哪份材料可以证明何种事实。
5. 可以给出 2-3 个值得继续追问或处理的问题，作为 suggestions（每条不超过 24 字），但不要重复回答内容。
6. 不使用“JSON、字段、模型、prompt”等词，不输出 Markdown 代码块。只输出一个 JSON 对象：
{"reply": "给用户的中文回答", "suggestions": ["建议追问1", "建议追问2"]}"""


class AskInput(Input):
    text: str = Field(min_length=1, max_length=1000)
    run_id: str | None = Field(default=None, max_length=64)


def _law_label(item):
    title = str(item.get("title") or "").strip()
    number = item.get("number")
    if title and number:
        return f"《{title}》第{number}条"
    return title or str(item.get("code") or "")


def _payload(docket: dict, snapshot: dict | None, text: str):
    result = (snapshot or {}).get("result") or {}
    evidence = docket.get("evidence") or []
    names = {item.get("id"): item.get("name", item.get("id", "")) for item in evidence}
    named = lambda ids: [names.get(item, item) for item in (ids or [])]

    profile = {
        "标题": docket.get("title", ""),
        "案由": docket.get("kind", ""),
        "原告": docket.get("plaintiff", ""),
        "被告": docket.get("defendant", ""),
        "原告陈述": (docket.get("p_argument") or "")[:1200],
        "被告陈述": (docket.get("d_argument") or "")[:1200],
        "关键事实发生日": docket.get("occurred") or "",
    }
    materials = [{
        "编号": item.get("id", ""),
        "名称": item.get("name", ""),
        "提交方": "原告" if item.get("side") == "p" else "被告",
        "证明目的": (item.get("text") or "")[:420],
        "核验状态": item.get("status", ""),
    } for item in evidence[:16]]

    if snapshot is None:
        stage = "尚未开庭"
    elif not result:
        stage = "模拟庭审进行中，尚无结论"
    else:
        stage = "已有模拟庭审结果"

    summary = None
    if result:
        findings = []
        for finding in (result.get("findings") or [])[:10]:
            score = finding.get("evidence_score") or {}
            laws = []
            for version in finding.get("law_versions") or []:
                label = _law_label(version)
                if label and label not in laws:
                    laws.append(label)
            findings.append({
                "争点": finding.get("title", ""),
                "问题": finding.get("question", ""),
                "状态": finding.get("status") or finding.get("state", ""),
                "判定理由": (finding.get("reason") or "")[:500],
                "证据力评分": score.get("score"),
                "评级": score.get("level", ""),
                "评分维度": score.get("dimensions") or {},
                "有利材料": named(finding.get("positive")),
                "不利材料": named(finding.get("negative")),
                "法条依据": laws,
                "补强建议": finding.get("next", ""),
                "核查提示": finding.get("check", ""),
            })
        verdict = [{
            "请求": item.get("claim", ""),
            "结果": OUTCOME_CN.get(item.get("outcome"), item.get("outcome", "")),
            "理由": (item.get("reason") or "")[:500],
            "引用材料": named(item.get("refs")),
        } for item in (result.get("verdict") or [])]
        events = [{
            "阶段": e.get("phase", ""),
            "角色": ROLES_CN.get(e.get("role", ""), e.get("role", "")),
            "发言": str(e.get("content", ""))[:260],
        } for e in (result.get("events") or snapshot.get("events") or [])
            if e.get("role") != "clerk" and not e.get("procedural")][-10:]
        summary = {
            "一句话结论": result.get("headline", ""),
            "裁判要旨": result.get("verdict_statement") or result.get("opinion", ""),
            "逐项诉请": verdict,
            "争点审查": findings,
            "优先追问": result.get("prioritized_questions") or [],
            "系统提醒": result.get("warnings") or [],
            "是否收敛": bool(result.get("converged")),
            "最近庭审发言": events,
        }
    return {
        "当前阶段": stage,
        "案情概要": profile,
        "案卷材料": materials,
        "模拟庭审结果": summary,
        "用户问题": text,
    }


@router.post("/{case_id}/assistant/ask")
def ask_assistant(case_id: str, data: AskInput, request: Request, user=Depends(current_user)):
    limit_request(request, "case-assistant", 60, 300)
    text = data.text.strip()
    if not text:
        raise HTTPException(422, "请输入需要研判的问题。")
    if not config()["available"]:
        raise HTTPException(503, "当前尚未配置可用模型。请在「模型设置」中启用本地开源模型，或填写云端 API 密钥。")

    with database() as db:
        case = require_case(db, case_id, user["id"])
        run_id = data.run_id
        if not run_id:
            row = db.execute(
                "SELECT id FROM court_runs WHERE case_id=%s ORDER BY created_at DESC LIMIT 1",
                (case_id,)).fetchone()
            run_id = row["id"] if row else None
        snapshot = None
        if run_id:
            run = require_run(db, case_id, run_id)
            snapshot = get_snapshot(db, run_id, run["current_revision"])
    docket = (snapshot or {}).get("docket") or case["docket"] or {}

    try:
        result = chat(Provider(server=True, timeout=90), ASSISTANT_SYSTEM, _payload(docket, snapshot, text))
    except ProviderError as exc:
        raise HTTPException(502, "模型调用失败：" + str(exc)) from None
    if not isinstance(result, dict):
        raise HTTPException(502, "模型返回内容格式异常，请重试。")
    reply = _clip(result.get("reply"), 1400, "暂未整理出有效回答，请调整问题表述后重试。")
    raw_suggestions = result.get("suggestions")
    suggestions = []
    if isinstance(raw_suggestions, list):
        for item in raw_suggestions:
            value = _clip(item, 28) if isinstance(item, str) else ""
            if value and value not in suggestions and value != text:
                suggestions.append(value)
    return {"reply": reply, "suggestions": suggestions[:3]}