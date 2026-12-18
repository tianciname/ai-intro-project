"""Private cases and versioned evidence."""
import os
import json
import mimetypes
import secrets
import shutil
from pathlib import Path, PurePosixPath
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from psycopg.types.json import Jsonb
from pydantic import Field

from .accounts import current_user, digest
from .schemas import Docket, Evidence, Input, Locator, Side, FactInterpretation
from .evidence.visibility import role_case, public_case
from .evidence.submission import prepare_registration
from .evidence.api import router as evidence_router, add_interpretation, decide_interpretation
from .evidence.models import FactDraft, FactDecision
from .case_access import require_case, require_material, validate_docket
from .storage import attachments, database, documents

router = APIRouter(prefix="/api/cases")
router.include_router(evidence_router)

MEDIA_TYPES = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".webp": "image/webp", ".bmp": "image/bmp", ".pdf": "application/pdf",
    ".csv": "text/csv", ".txt": "text/plain", ".mp3": "audio/mpeg",
    ".wav": "audio/wav", ".m4a": "audio/mp4", ".mp4": "video/mp4",
    ".webm": "video/webm",
}
MAX_UPLOAD = 10 * 1024 * 1024
PRACTICE_CASES = {
    item["key"]: item for item in json.loads(
        (Path(__file__).resolve().parents[1] / "data/practice_cases.json").read_text(encoding="utf-8")
    )
}


class CaseInput(Input):
    seat: Side
    docket: Docket


class LocatorList(Input):
    locators: list[Locator] = Field(default_factory=list, max_length=20)


@router.get("")
def list_cases(user=Depends(current_user)):
    with database() as db:
        return db.execute("""
            SELECT c.id,c.seat,c.practice_key,c.docket->>'title' AS title,
                   c.docket->>'kind' AS kind,c.updated_at,
                   (SELECT count(*) FROM court_runs r WHERE r.case_id=c.id) AS runs
            FROM court_cases c WHERE c.owner_id=%s ORDER BY c.updated_at DESC
        """, (user["id"],)).fetchall()


ROOT = Path(__file__).resolve().parents[1]


def _provision_practice_materials(db, case_id, item):
    """将练习案卷声明的公开演示附件复制到该案卷，供预览、OCR 与代码分析使用。"""
    mapping = item.get("attachments") or {}
    if not mapping:
        return
    manifest = json.loads((ROOT / "data/practice_manifest.json").read_text(encoding="utf-8"))
    existing = {row["evidence_code"] for row in db.execute(
        "SELECT evidence_code FROM court_materials WHERE case_id=%s AND version>0 AND evidence_code IS NOT NULL",
        (case_id,)).fetchall()}
    target_dir = attachments()
    target_dir.mkdir(parents=True, exist_ok=True)
    for code, asset_ids in mapping.items():
        if code in existing:
            continue
        asset = next((manifest[asset_id] for asset_id in asset_ids if asset_id in manifest), None)
        if not asset:
            continue
        relative = asset["path"].removeprefix("/static/")
        source = ROOT / "web" / relative
        if not source.is_file():
            continue
        material_id = uuid4().hex
        target = target_dir / material_id
        media_type = asset.get("media_type") or mimetypes.guess_type(source.name)[0] or "application/octet-stream"
        filename = asset.get("filename") or source.name
        shutil.copyfile(source, target)
        try:
            db.execute("""
                INSERT INTO court_materials (id,case_id,filename,media_type,version,evidence_code)
                VALUES (%s,%s,%s,%s,1,%s)
            """, (material_id, case_id, filename, media_type, code))
        except BaseException:
            target.unlink(missing_ok=True)
            raise


@router.get("/practice")
def practice_library(user=Depends(current_user)):
    keys = ("key", "label", "question", "summary", "seat", "featured", "features")
    return [{key: item.get(key) for key in keys if key in ("key", "label", "question", "summary", "seat") or item.get(key)}
            for item in PRACTICE_CASES.values()]


@router.post("/practice/{practice_key}", status_code=201)
def create_practice(practice_key: str, user=Depends(current_user)):
    item = PRACTICE_CASES.get(practice_key)
    if not item:
        raise HTTPException(404, "未找到该体验案例。")
    with database() as db:
        db.execute("SELECT id FROM court_users WHERE id=%s FOR UPDATE", (user["id"],))
        row = db.execute("""
            SELECT id FROM court_cases WHERE owner_id=%s AND practice_key=%s ORDER BY updated_at DESC LIMIT 1
        """, (user["id"], practice_key)).fetchone()
        if row:
            _provision_practice_materials(db, row["id"], item)
            return row
        case_id = uuid4().hex
        docket = validate_docket(item["docket"]).model_dump(mode="json")
        db.execute("""
            INSERT INTO court_cases (id,owner_id,seat,docket,practice_key) VALUES (%s,%s,%s,%s,%s)
        """, (case_id, user["id"], item["seat"], Jsonb(docket), practice_key))
        _provision_practice_materials(db, case_id, item)
    return {"id": case_id}


@router.post("", status_code=201)
def create_case(data: CaseInput, user=Depends(current_user)):
    case_id = uuid4().hex
    docket = data.docket.model_copy(update={"use_model": False}).model_dump(mode="json")
    with database() as db:
        db.execute("INSERT INTO court_cases (id,owner_id,seat,docket) VALUES (%s,%s,%s,%s)",
                   (case_id, user["id"], data.seat, Jsonb(docket)))
    return {"id": case_id, "seat": data.seat,
            "docket": role_case(validate_docket(docket), data.seat).model_dump(mode="json")}


@router.get("/{case_id}")
def get_case(case_id: str, user=Depends(current_user)):
    with database() as db:
        row = require_case(db, case_id, user["id"])
        materials = db.execute("""
            SELECT id,filename,media_type,version,evidence_code FROM court_materials
            WHERE case_id=%s ORDER BY filename,id
        """, (case_id,)).fetchall()
        runs = db.execute("""
            SELECT r.id,r.parent_id,r.fork_revision,r.change,r.current_revision,r.model_id,r.created_at,r.title,
                   (c.snapshot->>'result' IS NOT NULL) AS completed,
                   CASE WHEN jsonb_array_length(COALESCE(c.snapshot->'seats','[]'::jsonb)) > 0
                        THEN jsonb_build_array(c.snapshot->'seats'->>0) ELSE '[]'::jsonb END AS seats,
                   CASE WHEN jsonb_array_length(COALESCE(c.snapshot->'seats','[]'::jsonb)) > 0
                        THEN c.snapshot->'seats'->>0 ELSE 'court' END AS seat,
                   CASE WHEN jsonb_array_length(COALESCE(c.snapshot->'seats','[]'::jsonb)) > 0
                        THEN c.snapshot->'seats'->>0 ELSE NULL END AS human_role,
                   jsonb_array_length(c.snapshot->'events') AS events,
                   (c.snapshot->'plan'->r.current_revision)->>'role' AS next_role,
                   (c.snapshot->'plan'->r.current_revision)->>'phase' AS next_phase,
                   (c.snapshot->'plan'->r.current_revision)->>'action' AS next_action,
                   c.snapshot->'adaptive' AS adaptive
            FROM court_runs r JOIN court_checkpoints c ON c.run_id=r.id AND c.revision=r.current_revision
            WHERE r.case_id=%s ORDER BY r.created_at DESC
        """, (case_id,)).fetchall()
    item = PRACTICE_CASES.get(row["practice_key"])
    visible = role_case(validate_docket(row["docket"]), row["seat"]).model_dump(mode="json")
    visible_ids = {e["id"] for e in visible["evidence"]}
    materials = [m for m in materials if not m["evidence_code"] or m["evidence_code"] in visible_ids]
    return {"id": case_id, "seat": row["seat"], "docket": visible, "materials": materials, "runs": runs,
            "practice": {"key": row["practice_key"], "supplement": {"id": item["supplement"]["id"]}}
            if item else None}


@router.post("/{case_id}/practice-supplement")
def unlock_practice_supplement(case_id: str, user=Depends(current_user)):
    with database() as db:
        row = require_case(db, case_id, user["id"], lock=True)
        item = PRACTICE_CASES.get(row["practice_key"])
        if not item:
            raise HTTPException(404, "这个案件没有练习补充材料。")
        done = db.execute("""
            SELECT 1 FROM court_runs r JOIN court_checkpoints c
            ON c.run_id=r.id AND c.revision=r.current_revision
            WHERE r.case_id=%s AND r.parent_id IS NULL AND c.snapshot->>'result' IS NOT NULL LIMIT 1
        """, (case_id,)).fetchone()
        if not done:
            raise HTTPException(409, "请先完成一段原对话，再解锁补充材料。")
        evidence = item["supplement"]
        docket = row["docket"]
        if not any(entry["id"] == evidence["id"] for entry in docket["evidence"]):
            docket["evidence"].append(evidence)
            normalized = validate_docket(docket).model_dump(mode="json")
            db.execute("UPDATE court_cases SET docket=%s,updated_at=now() WHERE id=%s",
                       (Jsonb(normalized), case_id))
    return {"id": evidence["id"], "name": evidence["name"]}


@router.put("/{case_id}")
def update_case(case_id: str, data: CaseInput, user=Depends(current_user)):
    with database() as db:
        row = require_case(db, case_id, user["id"], lock=True)
        old = validate_docket(row["docket"])
        docket = data.docket.model_copy(update={
            "evidence": old.evidence, "interpretations": old.interpretations, "use_model": False,
        })
        other = "d" if row["seat"] == "p" else "p"
        key = "defendant" if other == "d" else "plaintiff"
        preserved = {other + "_context": getattr(old, other + "_context")}
        for key_name in ("p_context", "d_context", "p_argument", "d_argument", "p_argument_state", "d_argument_state"):
            if key_name not in data.docket.model_fields_set:
                preserved[key_name] = getattr(old, key_name)
        if getattr(old, key + "_state") == "private":
            preserved.update({key: getattr(old, key), key + "_state": "private"})
        if getattr(old, other + "_argument_state") == "private":
            preserved.update({other + "_argument": getattr(old, other + "_argument"),
                              other + "_argument_state": "private"})
        docket = docket.model_copy(update=preserved)
        docket = validate_docket(docket.model_dump(mode="json")).model_dump(mode="json")
        db.execute("UPDATE court_cases SET seat=%s,docket=%s,updated_at=now() WHERE id=%s",
                   (data.seat, Jsonb(docket), case_id))
    return {"id": case_id, "seat": data.seat,
            "docket": role_case(validate_docket(docket), data.seat).model_dump(mode="json")}


@router.delete("/{case_id}")
def remove_case(case_id: str, user=Depends(current_user)):
    with database() as db:
        require_case(db, case_id, user["id"], lock=True)
        files = db.execute("SELECT id FROM court_materials WHERE case_id=%s", (case_id,)).fetchall()
        # SQL 删除成功后再清理文件和检索文档；删除失败时不提前破坏附件。
        db.execute("DELETE FROM court_cases WHERE id=%s", (case_id,))
    if os.getenv("COURT_MONGO_URL"):
        try:
            documents().material_versions.delete_many({"case_id": case_id})
            documents().tool_results.delete_many({"case_id": case_id})
        except Exception:
            pass
    for file in files:
        try:
            (attachments() / file["id"]).unlink(missing_ok=True)
        except OSError:
            pass
    return {"ok": True}


@router.get("/{case_id}/export")
def export_case(case_id: str, user=Depends(current_user)):
    case = get_case(case_id, user)
    with database() as db:
        revisions = db.execute("""
            SELECT c.run_id,c.revision,c.snapshot FROM court_checkpoints c
            JOIN court_runs r ON r.id=c.run_id WHERE r.case_id=%s ORDER BY c.run_id,c.revision
        """, (case_id,)).fetchall()
    for revision in revisions:
        snap = dict(revision["snapshot"])
        snap["docket"] = role_case(validate_docket(snap["docket"]), case["seat"]).model_dump(mode="json")
        revision["snapshot"] = snap
    return {"case": case, "checkpoints": revisions}


@router.post("/{case_id}/mcp-token")
def mcp_token(case_id: str, user=Depends(current_user)):
    token = secrets.token_urlsafe(32)
    with database() as db:
        require_case(db, case_id, user["id"], lock=True)
        db.execute("DELETE FROM court_mcp_tokens WHERE case_id=%s", (case_id,))
        db.execute("INSERT INTO court_mcp_tokens VALUES (%s,%s,now()+interval '1 hour')",
                   (digest(token), case_id))
    return {"token": token, "expires_in": 3600}


@router.post("/{case_id}/materials", status_code=201)
async def upload_material(case_id: str, request: Request, user=Depends(current_user)):
    name = request.query_params.get("name", "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    extension = PurePosixPath(name).suffix.lower()
    if not name or len(name) > 180 or any(ord(c) < 32 for c in name) or extension not in MEDIA_TYPES:
        raise HTTPException(422, "请选择支持的图片、文档、流水或音视频。")
    with database() as db:
        require_case(db, case_id, user["id"])
    material_id = uuid4().hex
    target = attachments() / material_id
    size = 0
    try:
        with target.open("xb") as file:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise HTTPException(413, "单个附件不得超过 10 MB。")
                file.write(chunk)
        if not size:
            raise HTTPException(422, "附件内容为空。")
        with database() as db:
            require_case(db, case_id, user["id"], lock=True)
            db.execute("INSERT INTO court_materials (id,case_id,filename,media_type) VALUES (%s,%s,%s,%s)",
                       (material_id, case_id, name, MEDIA_TYPES[extension]))
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return {"id": material_id, "filename": name, "version": 0}


@router.get("/{case_id}/materials/{material_id}/file")
def material_file(case_id: str, material_id: str, user=Depends(current_user)):
    with database() as db:
        case = require_case(db, case_id, user["id"])
        row = require_material(db, case_id, material_id)
        allowed = {e.id for e in role_case(validate_docket(case["docket"]), case["seat"]).evidence}
        if row["evidence_code"] and row["evidence_code"] not in allowed:
            raise HTTPException(404, "未找到当前视角可访问的原件。")
    path = attachments() / row["id"]
    if not path.is_file():
        raise HTTPException(404, "附件文件已不可用。")
    return FileResponse(path, media_type=row["media_type"], filename=row["filename"])


@router.post("/{case_id}/materials/{material_id}/confirm")
def confirm_material(case_id: str, material_id: str, evidence: Evidence, user=Depends(current_user)):
    with database() as db:
        case = require_case(db, case_id, user["id"], lock=True)
        row = require_material(db, case_id, material_id)
        if row["evidence_code"] and row["evidence_code"] != evidence.id:
            raise HTTPException(409, "已登记材料的证据编号不能变更。")
        other = db.execute("""
            SELECT id FROM court_materials WHERE case_id=%s AND evidence_code=%s AND id<>%s
        """, (case_id, evidence.id, material_id)).fetchone()
        existing = any(entry["id"] == evidence.id for entry in case["docket"]["evidence"])
        if other or (existing and not row["evidence_code"]):
            raise HTTPException(409, "证据编号已被使用。")
        docket = case["docket"]
        try:
            normalized = prepare_registration(evidence, filename=row["filename"],
                                              original=(attachments() / row["id"]).read_bytes())
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        entry = normalized.model_dump(mode="json")
        docket["evidence"] = [item for item in docket["evidence"] if item["id"] != evidence.id] + [entry]
        validate_docket(docket)
        version = row["version"] + 1
        doc_id = f"{material_id}:{version}"
        # A document is visible to the workspace only after its SQL version is committed.
        db.execute("UPDATE court_materials SET version=%s,evidence_code=%s WHERE id=%s",
                   (version, evidence.id, material_id))
        db.execute("UPDATE court_cases SET docket=%s,updated_at=now() WHERE id=%s", (Jsonb(docket), case_id))
    try:
        documents().material_versions.replace_one({"_id": doc_id}, {
            "_id": doc_id, "case_id": case_id, "material_id": material_id, "version": version,
            "evidence": entry,
        }, upsert=True)
    except Exception:
        pass
    return {"version": version, "evidence": entry}


@router.put("/{case_id}/evidence/{evidence_id}/locators")
def update_locators(case_id: str, evidence_id: str, data: LocatorList, user=Depends(current_user)):
    """单独维护材料定位，避免每次补页码都要重走一次确认。"""
    with database() as db:
        case = require_case(db, case_id, user["id"], lock=True)
        docket = case["docket"]
        updated = None
        for item in docket["evidence"]:
            if item["id"] == evidence_id:
                item["locators"] = [entry.model_dump(mode="json") for entry in data.locators]
                updated = item
                break
        if updated is None:
            raise HTTPException(404, "未找到该证据。")
        validate_docket(docket)
        db.execute("UPDATE court_cases SET docket=%s,updated_at=now() WHERE id=%s",
                   (Jsonb(docket), case_id))
    return {"evidence": updated}
