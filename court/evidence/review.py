"""Interpretation validity, review transitions and immutable audit history."""
from datetime import datetime, timezone
from .provenance import fingerprint
from .submission import usable

def current_fact(fact, evidence):
    return (fact.source_hash == fingerprint(evidence) and fact.quote in evidence.text
            and (fact.locator_index is None or fact.locator_index < len(evidence.locators)))



def confirmed_facts(case):
    evidence = {e.id: e for e in case.evidence if usable(e)}
    return [f for f in case.interpretations if f.evidence_id in evidence
            and f.state == "confirmed" and current_fact(f, evidence[f.evidence_id])]



def review_fact(case, fact_id, *, expected_revision, state, interpretation, reviewer):
    if state not in ("confirmed", "rejected", "pending"):
        raise ValueError("核验状态无效")
    fact = next((f for f in case.interpretations if f.id == fact_id), None)
    if fact is None:
        raise LookupError("未找到待核事实解释")
    if fact.revision != expected_revision:
        raise RuntimeError("事实解释已更新，请刷新后重试")
    evidence = next(e for e in case.evidence if e.id == fact.evidence_id)
    if not current_fact(fact, evidence):
        raise ValueError("原文或定位已变化，请重新建立解释与原文关联")
    if state == "confirmed" and evidence.text_review != "confirmed":
        raise ValueError("请先核对材料文字")
    if state == "confirmed" and evidence.source and not evidence.source.lower().endswith((".txt", ".csv")) and fact.locator_index is None:
        raise ValueError("请先为图片、文档或音视频关联具体页码、位置或时间片段")
    if len(fact.review_log) >= 50:
        raise ValueError("该解释已达核验版本上限，请重新建立解释")
    stamp = datetime.now(timezone.utc).isoformat()
    updated = fact.model_copy(update={"state": state, "interpretation": interpretation,
                                     "revision": fact.revision + 1, "reviewed_by": reviewer,
                                     "reviewed_at": stamp,
                                     "review_log": fact.review_log + [{"state": state, "interpretation": interpretation,
                                                                       "reviewer": reviewer, "at": stamp}]})
    return case.model_copy(update={"interpretations": [updated if f.id == fact_id else f for f in case.interpretations]}), updated

