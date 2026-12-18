"""Common case ownership and contract validation for API adapters."""
from fastapi import HTTPException
from pydantic import ValidationError
from .schemas import Docket

def require_case(db, case_id, user_id, lock=False):
    sql = "SELECT * FROM court_cases WHERE id=%s AND owner_id=%s"
    row = db.execute(sql + (" FOR UPDATE" if lock else ""), (case_id, user_id)).fetchone()
    if row is None:
        raise HTTPException(404, "未找到该案件。")
    return row



def require_material(db, case_id, material_id):
    row = db.execute("SELECT * FROM court_materials WHERE id=%s AND case_id=%s",
                     (material_id, case_id)).fetchone()
    if row is None:
        raise HTTPException(404, "未找到该材料。")
    return row



def validate_docket(data):
    try:
        return Docket.model_validate(data)
    except ValidationError:
        raise HTTPException(422, "请检查案卷中证据编号、争点和材料数量。") from None

