"""Evidence interpretation HTTP adapter. Mounted by the case router."""
from uuid import uuid4
from fastapi import APIRouter, Depends, HTTPException
from psycopg.types.json import Jsonb
from ..accounts import current_user
from ..case_access import require_case, validate_docket
from ..storage import database
from ..hearing import simulate
from .models import FactDraft, FactDecision, FactInterpretation
from .provenance import fingerprint
from .review import review_fact
from .visibility import role_case

router = APIRouter()

@router.post("/{case_id}/interpretations")
def add_interpretation(case_id: str, data: FactDraft, user=Depends(current_user)):
    with database() as db:
        row = require_case(db, case_id, user["id"], lock=True)
        case = validate_docket(row["docket"])
        visible = role_case(case, row["seat"])
        evidence = next((e for e in visible.evidence if e.id == data.evidence_id), None)
        if evidence is None:
            raise HTTPException(404, "未找到当前视角可查看的材料。")
        if data.quote not in evidence.text:
            raise HTTPException(422, "原文片段必须与材料中的文字一致。")
        if data.locator_index is not None and data.locator_index >= len(evidence.locators):
            raise HTTPException(422, "定位不存在，请先标注原件位置。")
        if len(case.interpretations) >= 100:
            raise HTTPException(422, "已达事实解释数量上限。")
        fact = FactInterpretation(id="F" + uuid4().hex, **data.model_dump(), source_hash=fingerprint(evidence))
        case = case.model_copy(update={"interpretations": case.interpretations + [fact]})
        db.execute("UPDATE court_cases SET docket=%s,updated_at=now() WHERE id=%s", (Jsonb(case.model_dump(mode="json")), case_id))
    return {"interpretation": fact, "report": simulate(case)}



@router.post("/{case_id}/interpretations/{fact_id}/review")
def decide_interpretation(case_id: str, fact_id: str, data: FactDecision, user=Depends(current_user)):
    with database() as db:
        row = require_case(db, case_id, user["id"], lock=True)
        case = validate_docket(row["docket"])
        visible_ids = {f.id for f in role_case(case, row["seat"]).interpretations}
        if fact_id not in visible_ids:
            raise HTTPException(404, "未找到当前视角可核验的解释。")
        try:
            case, fact = review_fact(case, fact_id, **data.model_dump(), reviewer=user["id"])
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        db.execute("UPDATE court_cases SET docket=%s,updated_at=now() WHERE id=%s", (Jsonb(case.model_dump(mode="json")), case_id))
    return {"interpretation": fact, "report": simulate(case),
            "message": "案卷核验已更新；历史对话保持原版本，新对话使用最新结果。"}

