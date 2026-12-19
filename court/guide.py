"""案卷整理助手：用户以口述与材料说明情况，助手在后台整理当事人、事实、诉求与证据，
只追问影响判断的关键事实，并在用户确认后生成工作台可用的规范案卷。"""
import json
import re
import secrets
import time
from datetime import date
from pathlib import Path, PurePosixPath
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from psycopg.types.json import Jsonb
from pydantic import Field

from .accounts import current_user, hasher, sign_in
from .evidence.models import Evidence
from .evidence.provenance import original_identity
from .law import TOPICS, topics_for
from .limits import limit_request
from .model import config
from .ocr import read_material
from .provider import Provider, ProviderError, chat
from .schemas import Docket, Input
from .storage import attachments, database
from .workspace import MEDIA_TYPES, MAX_UPLOAD

router = APIRouter(prefix="/api/guide")
ROLES_CN = {"judge": "审判长", "clerk": "书记员", "p": "原告", "d": "被告",
            "p_lawyer": "原告代理人", "d_lawyer": "被告代理人", "witness": "证人", "expert": "专家辅助人"}
KIND_NAMES = {"loan": "民间借贷", "general": "一般民事争议", "copyright": "著作权争议"}
MAX_GUIDE_FILES = 12
MAX_FILES_ACTIVE = 6
WELCOME = ("我是听讼的案卷整理助手。请直接陈述事情经过、您希望达到的结果以及手中已有的材料；"
           "我会据此整理当事人、事实、诉求与证据，仅追问影响判断的关键事实，并在您确认后生成规范案卷。")
REPO_ROOT = Path(__file__).resolve().parent.parent
DEMO_DIR = REPO_ROOT / "demo"
DEMO_FILES = ("借条.png", "银行转账电子回单.png", "转账记录.csv", "微信聊天记录.png", "催款函.png")

_ENDINGS = ("可以开始", "开始吧", "开始模拟", "信息够了", "没有了", "没了", "就这样", "信息差不多", "生成案卷", "不用再问")


def _user(request: Request):
    return current_user(request)


@router.post("/guest")
def guest_login(request: Request, response: Response):
    """演示模式：已有有效会话则沿用，否则创建本机演示空间并自动登录。"""
    try:
        return current_user(request)
    except HTTPException as exc:
        if exc.status_code != 401:
            raise
    limit_request(request, "guide-guest", 30, 300)
    user_id = uuid4().hex
    email = f"guest-{user_id[:12]}@guest.local"
    with database() as db:
        db.execute("INSERT INTO court_users (id,email,password_hash) VALUES (%s,%s,%s)",
                   (user_id, email, hasher.hash(secrets.token_urlsafe(24))))
        return sign_in(db, {"id": user_id, "email": email}, request, response)


# ---------------------------------------------------------------- 模型调用
def _llm(system, payload, timeout=120):
    if not config()["available"]:
        raise HTTPException(503, "当前尚未配置可用模型。请在「模型设置」中启用本地开源模型，或填写云端 API 密钥。")
    try:
        result = chat(Provider(server=True, timeout=timeout), system, payload)
    except ProviderError as exc:
        raise HTTPException(502, "模型调用失败：" + str(exc)) from None
    if not isinstance(result, dict):
        raise HTTPException(502, "模型返回内容格式异常，请重试。")
    return result


# ---------------------------------------------------------------- 材料读取
def _read_upload(filename, media_type, data):
    suffix = PurePosixPath(filename).suffix.lower()
    if media_type in ("image/jpeg", "image/png", "image/webp", "image/bmp", "application/pdf"):
        try:
            return read_material(data)["text"], ""
        except ValueError as exc:
            return "", f"未能识别文字：{exc}"
        except Exception:
            return "", "文字识别暂时不可用，这份材料将按文件名与摘要供庭审参考。"
    if suffix == ".csv" or suffix in (".txt", ".md"):
        try:
            return data.decode("utf-8-sig", "replace")[:8000], ""
        except Exception:
            return "", "文件文字读取失败。"
    if media_type.startswith("audio/") or media_type.startswith("video/"):
        return "", "音视频暂不做自动转写，建议在对话里用文字补充它说明了什么。"
    return "", ""


def _guess_topics(kind, text):
    allowed = topics_for(kind)
    scores = []
    for order, key in enumerate(allowed):
        spec = TOPICS[key]
        try:
            hits = len(re.findall(spec.cues, text or ""))
        except re.error:
            hits = 0
        scores.append((hits, -order, key))
    best = [key for hits, _, key in sorted(scores, reverse=True) if hits > 0]
    return best[:3] or [allowed[0]]


def _clip(value, limit, default=""):
    if not isinstance(value, str):
        return default
    value = value.strip()
    return value[:limit] if value else default


def _norm_topics(raw, kind, fallback_text, previous=None):
    allowed = topics_for(kind)
    picked = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str) and item in allowed and item not in picked:
                picked.append(item)
    if not picked and isinstance(previous, list):
        picked = [item for item in previous if item in allowed]
    for item in _guess_topics(kind, fallback_text):
        if item not in picked and len(picked) < 3:
            picked.append(item)
    return picked[:5]


def _norm_evidence(raw, files, kind):
    by_id = {}
    if isinstance(raw, list):
        for entry in raw:
            if isinstance(entry, dict) and isinstance(entry.get("file_id"), str):
                by_id[entry["file_id"]] = entry
    for index, item in enumerate(files):
        previous = item.get("evidence") if isinstance(item.get("evidence"), dict) else {}
        entry = by_id.get(item["id"]) or {}
        name = _clip(entry.get("name"), 24) or previous.get("name") or _clip(PurePosixPath(item["filename"]).stem, 24, "未命名材料")
        summary = _clip(entry.get("summary"), 80) or previous.get("summary") or ""
        direction = entry.get("direction") if entry.get("direction") in ("support", "against") else previous.get("direction", "support")
        topics = _norm_topics(entry.get("topics"), kind,
                              " ".join([item["filename"], summary, item.get("excerpt", "")[:1500]]), previous.get("topics"))
        item["evidence"] = {"name": name, "summary": summary, "topics": topics,
                            "direction": direction, "evidence_code": f"E{index + 1:02d}"}


def _evidence_text(item):
    meta = item.get("evidence") or {}
    text = (item.get("excerpt") or "").strip()
    if not text:
        text = f"《{item['filename']}》" + (f"：{meta.get('summary')}" if meta.get("summary") else "（用户提交的材料，未自动识别出文字正文）")
    return text[:8000]


# ---------------------------------------------------------------- 案卷构建
def _profile_complete(profile):
    return bool(profile.get("plaintiff") and profile.get("defendant") and (profile.get("summary") or profile.get("argument")))


def _argument(profile):
    argument = _clip(profile.get("argument"), 1200).strip()
    claims = [str(item).strip().rstrip("。；;，,.") for item in (profile.get("claims") or []) if str(item).strip()]
    if claims:
        prefix = "诉讼请求或抗辩要点：" + "；".join(claims) + "。\n"
        if not argument.startswith("诉讼请求或抗辩要点："):
            argument = (prefix + argument)[:1200]
    return argument


def _build_docket(profile, files):
    kind = profile.get("kind") if profile.get("kind") in KIND_NAMES else "general"
    side = profile.get("side") if profile.get("side") in ("p", "d") else "p"
    evidence = []
    for index, item in enumerate(files[:40], start=1):
        meta = item.get("evidence") or {"name": PurePosixPath(item["filename"]).stem[:24], "topics": _guess_topics(kind, item.get("excerpt", ""))}
        evidence.append(Evidence(
            id=f"E{index:02d}", name=_clip(meta.get("name"), 80, "未命名材料"), side=side,
            text=_evidence_text(item), topics=_norm_topics(meta.get("topics"), kind, item.get("excerpt", "")),
            direction=meta.get("direction") if meta.get("direction") in ("support", "against") else "support",
            status="checked", source=_clip(item["filename"], 180), origin_id=item.get("origin_id", ""),
            submission_state="submitted", text_review="confirmed", category="material",
        ).model_dump(mode="json"))
    argument = _argument(profile)
    data = {
        "title": _clip(profile.get("title"), 80) or _clip(f"{profile.get('plaintiff', '')}与{profile.get('defendant', '')}{KIND_NAMES[kind]}案", 80, "待整理案件"),
        "kind": kind, "plaintiff": _clip(profile.get("plaintiff"), 80, "原告方"),
        "defendant": _clip(profile.get("defendant"), 80, "被告方"),
        "occurred": profile.get("occurred") or None,
        "p_context": ("原告本人" if side == "p" else "对方当事人")[:300],
        "d_context": ("被告本人" if side == "d" else "对方当事人")[:300],
        "p_argument": argument if side == "p" else "",
        "d_argument": argument if side == "d" else "",
        "p_argument_state": "submitted" if (side == "p" and argument) else "private",
        "d_argument_state": "submitted" if (side == "d" and argument) else "private",
        "evidence": evidence, "use_model": False,
    }
    try:
        return Docket.model_validate(data)
    except Exception as exc:
        raise HTTPException(422, "案卷信息还不完整或有冲突，请再补充一些事实。") from exc


def _draft_view(profile, files):
    kind = profile.get("kind") if profile.get("kind") in KIND_NAMES else "general"
    allowed = topics_for(kind)
    return {
        "title": _clip(profile.get("title"), 80) or "待整理案件",
        "kind": kind, "kind_label": KIND_NAMES[kind],
        "side": profile.get("side", "p"), "side_label": "原告方" if profile.get("side") != "d" else "被告方",
        "plaintiff": profile.get("plaintiff", ""), "defendant": profile.get("defendant", ""),
        "occurred": profile.get("occurred") or "", "claims": profile.get("claims") or [],
        "summary": profile.get("summary", ""), "argument_preview": _argument(profile)[:400],
        "evidence": [{
            "code": f"E{index + 1:02d}", "name": (item.get("evidence") or {}).get("name", item["filename"]),
            "summary": (item.get("evidence") or {}).get("summary", ""), "filename": item["filename"],
            "topics": [TOPICS[key].title for key in (item.get("evidence") or {}).get("topics", []) if key in TOPICS],
        } for index, item in enumerate(files)],
        "topics": [{"key": key, "title": TOPICS[key].title, "question": TOPICS[key].question} for key in allowed],
        "needed_materials": profile.get("needed_materials") or [],
    }


# ---------------------------------------------------------------- 会话存取
def _new_state():
    now = time.time()
    return {
        "stage": "intake", "messages": [{"role": "assistant", "content": WELCOME, "at": now}],
        "profile": {}, "files": [], "draft": None, "case_id": None,
        "created_at": now, "updated_at": now,
    }


def _load(db, sid, user_id, lock=False):
    row = db.execute("SELECT * FROM court_guide_sessions WHERE id=%s AND user_id=%s" + (" FOR UPDATE" if lock else ""),
                     (sid, user_id)).fetchone()
    if row is None:
        raise HTTPException(404, "未找到这次咨询，可能已过期。")
    state = row["state"] or {}
    state["id"] = row["id"]
    return row, state


def _save(db, sid, state):
    state["updated_at"] = time.time()
    state.pop("id", None)
    db.execute("UPDATE court_guide_sessions SET state=%s, case_id=%s, updated_at=now() WHERE id=%s",
               (Jsonb(state), state.get("case_id"), sid))


def _public(state):
    profile = state.get("profile") or {}
    return {
        "id": state.get("id"), "stage": state.get("stage", "intake"),
        "messages": state.get("messages") or [], "profile": profile,
        "files": [{
            "id": item["id"], "filename": item["filename"], "media_type": item.get("media_type", ""),
            "size": item.get("size", 0), "preview": (item.get("excerpt") or "")[:260], "has_text": bool(item.get("excerpt")),
            "note": item.get("note", ""), "evidence_code": (item.get("evidence") or {}).get("evidence_code", ""),
            "evidence_name": (item.get("evidence") or {}).get("name", ""),
            "evidence_summary": (item.get("evidence") or {}).get("summary", ""),
        } for item in (state.get("files") or [])],
        "draft": state.get("draft"), "case_id": state.get("case_id"),
    }


@router.post("/sessions", status_code=201)
def create_session(user=Depends(_user)):
    sid = uuid4().hex
    state = _new_state()
    with database() as db:
        db.execute("INSERT INTO court_guide_sessions (id,user_id,state) VALUES (%s,%s,%s)",
                   (sid, user["id"], Jsonb(state)))
    state["id"] = sid
    return _public(state)


@router.post("/demo")
def create_demo_session(request: Request, user=Depends(_user)):
    """载入演示案件材料：把 demo/ 下的合成材料装入一个新的整理会话，由用户发送后交给模型整理。"""
    limit_request(request, "guide-demo", 30, 300)
    narration_path = DEMO_DIR / "口述稿.md"
    if not narration_path.is_file():
        raise HTTPException(503, "演示材料尚未准备完成。")
    missing_files = [name for name in DEMO_FILES if not (DEMO_DIR / name).is_file()]
    if missing_files:
        raise HTTPException(503, "演示材料不完整：" + "、".join(missing_files))
    narration = narration_path.read_text(encoding="utf-8").strip()
    target_dir = attachments()
    target_dir.mkdir(parents=True, exist_ok=True)
    files = []
    for filename in DEMO_FILES:
        data = (DEMO_DIR / filename).read_bytes()
        extension = PurePosixPath(filename).suffix.lower()
        media_type = MEDIA_TYPES.get(extension)
        if not media_type:
            continue
        text, note = _read_upload(filename, media_type, data)
        file_id = uuid4().hex
        (target_dir / file_id).write_bytes(data)
        files.append({"id": file_id, "filename": filename, "media_type": media_type,
                      "size": len(data), "excerpt": text[:8000], "note": note,
                      "origin_id": original_identity(data)})
    if not files:
        raise HTTPException(503, "演示材料无法读取。")
    sid = uuid4().hex
    state = _new_state()
    state["files"] = files
    state["demo"] = True
    with database() as db:
        db.execute("INSERT INTO court_guide_sessions (id,user_id,state) VALUES (%s,%s,%s)",
                   (sid, user["id"], Jsonb(state)))
    state["id"] = sid
    return {"session": _public(state), "narration": narration, "file_ids": [item["id"] for item in files]}


@router.get("/sessions/{sid}")
def read_session(sid: str, user=Depends(_user)):
    with database() as db:
        _, state = _load(db, sid, user["id"])
    return _public(state)


@router.delete("/sessions/{sid}")
def delete_session(sid: str, user=Depends(_user)):
    with database() as db:
        _, state = _load(db, sid, user["id"], lock=True)
        if state.get("case_id"):
            raise HTTPException(409, "案卷已生成，请在案件列表中管理。")
        files = [item["id"] for item in state.get("files") or []]
        db.execute("DELETE FROM court_guide_sessions WHERE id=%s", (sid,))
    for file_id in files:
        try:
            (attachments() / file_id).unlink(missing_ok=True)
        except OSError:
            pass
    return {"ok": True}


@router.post("/sessions/{sid}/upload", status_code=201)
async def upload(sid: str, request: Request, user=Depends(_user)):
    limit_request(request, "guide-upload", 60, 300)
    name = request.query_params.get("name", "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    extension = PurePosixPath(name).suffix.lower()
    if not name or len(name) > 180 or any(ord(c) < 32 for c in name) or extension not in MEDIA_TYPES:
        raise HTTPException(422, "请选择图片、PDF、CSV、TXT 或音视频文件。")
    with database() as db:
        _, state = _load(db, sid, user["id"])
    if state.get("stage") in ("running", "done"):
        raise HTTPException(409, "模拟庭审已经开始，不能再添加材料。")
    if len(state.get("files") or []) >= MAX_GUIDE_FILES:
        raise HTTPException(422, f"一次咨询最多上传 {MAX_GUIDE_FILES} 份材料。")
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_UPLOAD:
            raise HTTPException(413, "单个附件不得超过 10 MB。")
        chunks.append(chunk)
    if not size:
        raise HTTPException(422, "附件内容为空。")
    data = b"".join(chunks)
    text, note = _read_upload(name, MEDIA_TYPES[extension], data)
    file_id = uuid4().hex
    target_dir = attachments()
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / file_id).write_bytes(data)
    item = {"id": file_id, "filename": name, "media_type": MEDIA_TYPES[extension], "size": size,
            "excerpt": text[:8000], "note": note, "origin_id": original_identity(data)}
    with database() as db:
        _, state = _load(db, sid, user["id"], lock=True)
        if state.get("stage") in ("running", "done"):
            (target_dir / file_id).unlink(missing_ok=True)
            raise HTTPException(409, "模拟庭审已经开始，不能再添加材料。")
        state.setdefault("files", []).append(item)
        if state.get("draft"):
            state["draft"] = _draft_view(state.get("profile") or {}, state["files"])
        _save(db, sid, state)
        state["id"] = sid
    return _public(state)


@router.delete("/sessions/{sid}/files/{file_id}")
def remove_file(sid: str, file_id: str, user=Depends(_user)):
    with database() as db:
        _, state = _load(db, sid, user["id"], lock=True)
        if state.get("stage") in ("running", "done"):
            raise HTTPException(409, "模拟庭审已经开始，不能删除材料。")
        files = state.get("files") or []
        kept = [item for item in files if item["id"] != file_id]
        if len(kept) == len(files):
            raise HTTPException(404, "未找到这份材料。")
        state["files"] = kept
        if state.get("draft"):
            state["draft"] = _draft_view(state.get("profile") or {}, kept) if _profile_complete(state.get("profile") or {}) else None
        _save(db, sid, state)
        state["id"] = sid
    try:
        (attachments() / file_id).unlink(missing_ok=True)
    except OSError:
        pass
    return _public(state)


# ---------------------------------------------------------------- 对话整理
SYSTEM_PROMPT = """你是「听讼」的案卷整理助手，站在用户一方，把用户陈述的事实与提交的材料整理成可以进入模拟庭审的规范案卷。
你必须遵守：
1. 只根据用户提供的信息整理，绝不编造事实、金额、日期、姓名或证据；不确定就留空并在问题里问清楚。
2. 使用严谨、清晰、平实的现代汉语：专业但不晦涩，避免口语化、情绪化或夸张表达；不使用“JSON、字段、争点key、模型”等技术词。
3. 每轮最多问 2 个真正影响结果的关键问题；能从上下文推断的不要问；只问用户自己知道、能回答的事实，不要让用户猜测对方的抗辩理由或提供只有对方才有的材料；尽量为每个问题提供 2-4 个简洁选项（没有合适选项则留空）。
4. 用户上传了材料时，为每一份材料按 file_id 写一条 evidence：name 是证据名称（≤24字），summary 是一句话说明证明目的（≤60字），topics 只能从当前案由允许的争点代号里选 1-3 个，direction 通常为 support（若该材料反而对用户不利才用 against）。
5. 身份 side：用户主张对方还钱、赔偿、停止侵权等 → "p"（原告方）；用户被对方要求或指控 → "d"（被告方）；无法判断时按 "p"。不要弄反原被告：在“朋友向用户借款不还”的场景中，用户本人是出借人、是原告，借款人是被告；用户未说明姓名时，可写“本人（出借人）”或按用户原话，绝不能把借款人写成原告。
6. 案由 kind：借款、还款纠纷 → "loan"；作品、图片、文章被使用或抄袭 → "copyright"；其他 → "general"。
7. 当用户明确表示“信息就是这些、可以开始整理”，或事情经过、双方身份、用户希望达到的结果均已基本清楚时，将 ready 设为 true；否则为 false。用户仅上传材料但尚未陈述经过时 ready=false。
8. reply 用 1-3 句规范、简洁的中文告知下一步安排（尚需补充什么，或已可整理案卷）。问题放在 questions 中，不要在 reply 中逐条重复。
只输出一个 JSON 对象，不要输出解释或代码块。"""

SCHEMA_HINT = {
    "reply": "给用户看的简短中文回复（≤160字）",
    "summary": "第三人称整理的用户一方事实，2-4句（≤350字）",
    "side": "p 或 d",
    "kind": "loan / general / copyright",
    "title": "案卷标题（≤24字）",
    "plaintiff": "原告或申请方称呼（姓名或单位，≤30字）",
    "defendant": "被告或被申请方称呼（≤30字）",
    "occurred": "关键事实发生日期 YYYY-MM-DD，无法确定填 null",
    "claims": ["诉讼请求或抗辩要点，每条≤60字，1-4条"],
    "argument": "以用户一方口吻写的陈述或代理意见（≤900字），只写用户提供的事实",
    "questions": [{"text": "关键问题（≤50字）", "options": ["可点击的简短选项，最多4个"]}],
    "needed_materials": ["建议补充的材料名称，每条≤20字，最多4条"],
    "ready": "true 或 false",
    "evidence": [{"file_id": "材料id", "name": "证据名称", "summary": "一句话证明目的", "topics": ["允许的争点代号1-3个"], "direction": "support 或 against"}],
}


def _topic_menu():
    return {kind: [{"key": key, "title": TOPICS[key].title, "question": TOPICS[key].question} for key in topics_for(kind)]
            for kind in ("loan", "general", "copyright")}


def _prompt_files(files, new_ids, budget=7000):
    entries = []
    fresh = [item for item in files if item["id"] in new_ids]
    older = [item for item in files if item["id"] not in new_ids]
    used = 0
    for item in fresh:
        text = (item.get("excerpt") or "")[:2400]
        if used + len(text) > budget:
            text = text[:max(200, budget - used)]
        used += len(text)
        entries.append({"file_id": item["id"], "filename": item["filename"], "excerpt": text, "new": True})
    for item in older:
        if used >= budget:
            break
        text = (item.get("excerpt") or "")[:500]
        if used + len(text) > budget:
            text = text[:max(0, budget - used)]
        used += len(text)
        entries.append({"file_id": item["id"], "filename": item["filename"], "excerpt": text, "new": False})
    return entries


def _norm_questions(raw):
    questions = []
    if isinstance(raw, list):
        for entry in raw[:2]:
            if isinstance(entry, dict):
                text = _clip(entry.get("text"), 80)
                options = entry.get("options") if isinstance(entry.get("options"), list) else []
                options = [_clip(option, 30) for option in options if isinstance(option, str) and option.strip()][:4]
                if text:
                    questions.append({"text": text, "options": options})
    return questions


def _merge_profile(previous, raw):
    profile = dict(previous or {})
    for key, limit in (("summary", 400), ("title", 24), ("plaintiff", 30), ("defendant", 30), ("argument", 1200), ("reply", 400)):
        value = _clip(raw.get(key), limit + (40 if key in ("summary", "argument", "reply") else 0))
        if value:
            profile[key] = value
    if raw.get("kind") in KIND_NAMES:
        profile["kind"] = raw["kind"]
    if raw.get("side") in ("p", "d"):
        profile["side"] = raw["side"]
    occurred = raw.get("occurred") if isinstance(raw.get("occurred"), str) else None
    if occurred and re.fullmatch(r"\d{4}-\d{2}-\d{2}", occurred):
        try:
            date.fromisoformat(occurred)
            profile["occurred"] = occurred
        except ValueError:
            pass
    if raw.get("occurred") is None and "occurred" in raw:
        profile.pop("occurred", None)
    if isinstance(raw.get("claims"), list):
        claims = [_clip(item, 60) for item in raw["claims"] if isinstance(item, str) and item.strip()][:4]
        if claims:
            profile["claims"] = claims
    if isinstance(raw.get("needed_materials"), list):
        mats = [_clip(item, 20) for item in raw["needed_materials"] if isinstance(item, str) and item.strip()][:4]
        profile["needed_materials"] = mats
    profile.setdefault("kind", "general")
    profile.setdefault("side", "p")
    return profile


def _missing_requirement(profile):
    missing = []
    if not profile.get("plaintiff"):
        missing.append("请补充您本人的姓名或名称。")
    if not profile.get("defendant"):
        missing.append("请补充对方当事人的姓名或名称。")
    if not profile.get("summary") and not profile.get("argument"):
        missing.append("请补充案件的基本事实经过。")
    return missing


def _turn(sid, user_id, text, new_ids):
    with database() as db:
        _, state = _load(db, sid, user_id, lock=True)
        if state.get("stage") in ("running", "done"):
            raise HTTPException(409, "这次咨询已经进入模拟庭审，请查看进度或结果。")
        files = state.get("files") or []
        known = {item["id"] for item in files}
        new_ids = [file_id for file_id in dict.fromkeys(new_ids or []) if file_id in known]
        text = _clip(text, 4000)
        if not text and not new_ids:
            raise HTTPException(422, "请陈述案件情况，或上传相关材料。")
        user_message = text or "（我上传了材料）"
        previous = state.get("profile") or {}
        payload = {
            "当前已整理的信息": previous or None,
            "已有材料": _prompt_files(files, new_ids),
            "本轮新上传材料的file_id": new_ids,
            "用户本轮消息": text,
            "可选案由与争点（evidence.topics 只能取对应 kind 的 key）": _topic_menu(),
            "输出JSON结构": SCHEMA_HINT,
        }
        state.setdefault("messages", []).append({
            "role": "user", "content": user_message, "at": time.time(),
            "files": [item["filename"] for item in files if item["id"] in new_ids],
        })
        _save(db, sid, state)

    result = _llm(SYSTEM_PROMPT, payload)
    reply = _clip(result.get("reply"), 300, "已记录上述信息。")
    questions = _norm_questions(result.get("questions"))
    profile = _merge_profile(previous, result)

    with database() as db:
        _, state = _load(db, sid, user_id, lock=True)
        files = state.get("files") or []
        # 方案可能在等待模型时被修改：按最新材料重新分配证据信息
        _norm_evidence(result.get("evidence"), files, profile.get("kind", "general"))
        state["profile"] = profile
        state["files"] = files
        ready = bool(result.get("ready"))
        if not ready and text and any(marker in text for marker in _ENDINGS) and _profile_complete(profile):
            ready = True
        missing = _missing_requirement(profile)
        if ready and missing:
            ready = False
            reply = "案卷已初步整理，仍需确认以下信息：" + "；".join(missing)
            if not questions:
                questions = [{"text": item, "options": []} for item in missing[:2]]
        if ready and not _profile_complete(profile):
            ready = False
        new_names = [item["filename"] for item in files if item["id"] in new_ids]
        if new_names and not any(name in reply for name in new_names):
            reply = "已收到材料 " + "、".join("《" + name + "》" for name in new_names) + "。" + reply
        if result.get("needed_materials") and not isinstance(result.get("needed_materials"), list):
            profile["needed_materials"] = []
        state.setdefault("messages", []).append({
            "role": "assistant", "content": reply, "questions": questions,
            "materials_needed": profile.get("needed_materials") or [], "at": time.time(),
        })
        if ready:
            state["stage"] = "confirm"
            state["draft"] = _draft_view(profile, files)
        else:
            state["stage"] = "intake"
            state["draft"] = None
        _save(db, sid, state)
        state["id"] = sid
        return _public(state)


class TurnInput(Input):
    text: str = Field(default="", max_length=4000)
    file_ids: list[str] = Field(default_factory=list, max_length=MAX_GUIDE_FILES)


@router.post("/sessions/{sid}/turn")
def turn(sid: str, data: TurnInput, request: Request, user=Depends(_user)):
    limit_request(request, "guide-turn", 80, 300)
    return _turn(sid, user["id"], data.text, data.file_ids)


@router.post("/sessions/{sid}/case")
def materialize_case(sid: str, user=Depends(_user)):
    """只把助手整理好的案卷落成工作台里的案件，不自动开庭。

    供工作台内嵌助手使用：确认卡点“打开案卷”后，用户先进入决策台查看/
    补充材料，再由自己点击“开始 AI 模拟庭审”。
    """
    with database() as db:
        _, state = _load(db, sid, user["id"], lock=True)
        profile = state.get("profile") or {}
        files = state.get("files") or []
        if not _profile_complete(profile):
            raise HTTPException(409, "现有信息尚不完整，请补充案件经过后再整理案卷。")
        if state.get("stage") in ("running", "done") and state.get("case_id"):
            return {"case_id": state["case_id"], "existing_run": True}
        docket = _build_docket(profile, files)
        case_id = state.get("case_id")
        existing = db.execute("SELECT id FROM court_cases WHERE id=%s AND owner_id=%s",
                              (case_id, user["id"])).fetchone() if case_id else None
        if existing:
            db.execute("UPDATE court_cases SET seat=%s, docket=%s, updated_at=now() WHERE id=%s",
                       (profile.get("side", "p"), Jsonb(docket.model_dump(mode="json")), case_id))
        else:
            case_id = uuid4().hex
            db.execute("INSERT INTO court_cases (id,owner_id,seat,docket) VALUES (%s,%s,%s,%s)",
                       (case_id, user["id"], profile.get("side", "p"), Jsonb(docket.model_dump(mode="json"))))
        db.execute("DELETE FROM court_materials WHERE case_id=%s", (case_id,))
        for index, item in enumerate(files, start=1):
            code = f"E{index:02d}"
            db.execute("INSERT INTO court_materials (id,case_id,filename,media_type,version,evidence_code) VALUES (%s,%s,%s,%s,1,%s)",
                       (item["id"], case_id, item["filename"], item["media_type"], code))
            item["evidence_code"] = code
        state["case_id"] = case_id
        _save(db, sid, state)
    return {"case_id": case_id, "existing_run": False}
