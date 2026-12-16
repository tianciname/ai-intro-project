"""Store each completed turn before advancing the public revision."""
import threading
import time
from uuid import uuid4
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from psycopg.types.json import Jsonb
from pydantic import Field

from .accounts import current_user
from .live import Move, Room, schedule
from .hearing import simulate
from .provider import Provider, ProviderError, TurnCancelled, generate
from .prompts import skill_versions
from .rag import retrieve_for_turn
from .model import config
from .schemas import Docket, Input
from .storage import database
from .workspace import require_case, validate_docket

router = APIRouter(prefix="/api/cases/{case_id}/runs")

_ACTIVE_RUNS: dict[str, dict] = {}
_ACTIVE_LOCK = threading.Lock()


def _progress_update(run_id, patch=None, **kwargs):
    update = dict(patch or {})
    update.update(kwargs)
    with _ACTIVE_LOCK:
        entry = _ACTIVE_RUNS.get(run_id)
        if entry is not None:
            entry.update(update)
            entry["updated_at"] = time.time()


def _progress_snapshot(run_id):
    with _ACTIVE_LOCK:
        entry = _ACTIVE_RUNS.get(run_id)
        if entry is None:
            return {"state": "idle", "message": "当前没有正在推进的回合。"}
        return {key: value for key, value in entry.items() if not key.startswith("_")}


class StartRun(Input):
    rounds: int | None = Field(default=None, ge=1, le=4)
    use_model: bool = True
    consent: bool = False
    seats: list[Literal["p_lawyer", "d_lawyer", "p", "d"]] = Field(default_factory=list, max_length=4)
    early_stop: bool = True
    swap_order: bool = False
    web_search: bool = False
    code_network: bool = False


class RunMove(Input):
    revision: int = Field(ge=0)
    speech: str = Field(default="", max_length=3000)
    topic: str = Field(default="", max_length=25)
    auto_play: bool = False


class ForkRun(Input):
    revision: int = Field(ge=0)
    mode: Literal["speech", "add_evidence", "exclude_evidence"]
    value: str = Field(min_length=1, max_length=3000)


def model_id(use_model):
    if not use_model:
        raise HTTPException(422, "正式庭审必须使用 DeepSeek 或已配置的自研模型。")
    configured = config()
    if not configured["available"]:
        raise HTTPException(503, "尚未配置模型凭证。请配置 DeepSeek API Key，或接入自研模型。")
    return configured["id"]


def snapshot(room, versions):
    return {
        "docket": room.case.model_dump(mode="json"), "seat": room.seat,
        "seats": list(room.human_seats), "plan": room.plan, "events": room.events,
        "revision": room.index, "result": room.final, "material_versions": versions,
        "adaptive": room.adaptive, "max_rounds": room.max_rounds,
        "debate_decisions": room.debate_decisions,
        "summaries": room.summaries,
        "rag_enabled": room.rag_enabled, "early_stop": room.early_stop,
        "swap_order": room.swap_order, "web_search": room.web_search,
        "code_network": room.code_network, "case_id": room.case_id,
        "converged": room.converged, "stale_debate_turns": room.stale_debate_turns,
        "skills": skill_versions(),
    }


def restore(run_id, data):
    room = Room(Docket.model_validate(data["docket"]), data["seat"], data["plan"], id=run_id,
                rag_enabled=data.get("rag_enabled", True),
                early_stop=data.get("early_stop", False),
                swap_order=data.get("swap_order", False),
                web_search=data.get("web_search", False),
                code_network=data.get("code_network", False),
                case_id=data.get("case_id", ""),
                human_seats=data.get("seats") or [])
    room.events = data["events"]
    room.index = data["revision"]
    room.final = data["result"]
    room.adaptive = data.get("adaptive", data.get("adaptive_limit") is not None)
    room.max_rounds = data.get("max_rounds", data.get("adaptive_limit"))
    room.debate_decisions = data.get("debate_decisions", [])
    room.summaries = data.get("summaries") or {}
    room.converged = data.get("converged", False)
    room.stale_debate_turns = data.get("stale_debate_turns", 0)
    return room


def require_run(db, case_id, run_id):
    row = db.execute("SELECT * FROM court_runs WHERE case_id=%s AND id=%s", (case_id, run_id)).fetchone()
    if row is None:
        raise HTTPException(404, "未找到该次庭审。")
    return row


def get_snapshot(db, run_id, revision):
    row = db.execute("SELECT snapshot FROM court_checkpoints WHERE run_id=%s AND revision=%s",
                     (run_id, revision)).fetchone()
    if row is None:
        raise HTTPException(404, "未找到该庭审节点。")
    return row["snapshot"]


def save_snapshot(db, run_id, data):
    db.execute("INSERT INTO court_checkpoints VALUES (%s,%s,%s)", (run_id, data["revision"], Jsonb(data)))


def dry_view(room, run):
    return {
        **room.view(), "model_id": run["model_id"], "parent_id": run["parent_id"],
        "fork_revision": run["fork_revision"], "change": run["change"],
    }


@router.post("", status_code=201)
def start_run(case_id: str, data: StartRun, user=Depends(current_user)):
    selected_model = model_id(data.use_model)
    if config()["external"] and not data.consent:
        raise HTTPException(422, "请确认允许向已配置的模型发送本次案卷文本，再开始模拟。")
    with database() as db:
        case = require_case(db, case_id, user["id"], lock=True)
        docket = Docket.model_validate(case["docket"])
        categories = {evidence.category for evidence in docket.evidence}
        roles = [role for role in ("witness", "expert") if role in categories]
        adaptive = data.rounds is None
        limit = None if adaptive else data.rounds
        human_seats = list(dict.fromkeys(data.seats)) if data.seats else (
            [case["seat"]] if case["seat"] != "court" else [])
        primary_seat = human_seats[0] if human_seats else case["seat"]
        room = Room(docket, primary_seat, schedule(1 if adaptive else limit, roles, swap_order=data.swap_order),
                    adaptive=adaptive, max_rounds=limit, early_stop=data.early_stop,
                    swap_order=data.swap_order, web_search=data.web_search,
                    code_network=data.code_network,
                    case_id=case_id, human_seats=human_seats)
        materials = db.execute("""
            SELECT id,version,evidence_code FROM court_materials
            WHERE case_id=%s AND version>0
        """, (case_id,)).fetchall()
        versions = {material["evidence_code"]: f"{material['id']}:{material['version']}" for material in materials}
        run = db.execute("INSERT INTO court_runs (id,case_id,model_id) VALUES (%s,%s,%s) RETURNING *",
                         (room.id, case_id, selected_model)).fetchone()
        save_snapshot(db, room.id, snapshot(room, versions))
    return dry_view(room, run)


@router.get("/{run_id}")
def read_run(case_id: str, run_id: str, user=Depends(current_user)):
    with database() as db:
        require_case(db, case_id, user["id"])
        run = require_run(db, case_id, run_id)
        current = get_snapshot(db, run_id, run["current_revision"])
    return dry_view(restore(run_id, current), run)


@router.post("/{run_id}/verdict")
def publish_saved_verdict(case_id: str, run_id: str, user=Depends(current_user)):
    """Generate the missing structured decision for an older completed model hearing."""
    with database() as db:
        require_case(db, case_id, user["id"])
        run = require_run(db, case_id, run_id)
        revision = run["current_revision"]
        current = get_snapshot(db, run_id, revision)
        if not current["result"]:
            raise HTTPException(409, "请完成庭审再公布模拟判决。")
        if current["result"].get("verdict"):
            return dry_view(restore(run_id, current), run)
        if run["model_id"] == "local" or model_id(True) != run["model_id"]:
            raise HTTPException(409, "请恢复原庭审的模型配置，或新开一场模型庭审。")
        before = get_snapshot(db, run_id, revision - 1)
    room = restore(run_id, before)
    step = room.view()["next"]
    if not step or step["action"] != "review":
        raise HTTPException(409, "该历史庭审缺少评议节点。")
    try:
        report = simulate(room.case)
        bundle = retrieve_for_turn(room.case, step, room.events, report,
                                   evidence_retriever=room.retriever, exclude_case_id=room.case_id)
        speech = generate(Provider(server=True), step, room.case, room.events, report,
                          require_verdict=True, rag_bundle=bundle)
    except ProviderError as exc:
        raise HTTPException(502, str(exc)) from None
    with database() as db:
        require_case(db, case_id, user["id"], lock=True)
        current = get_snapshot(db, run_id, revision)
        result = current["result"]
        if not result.get("verdict"):
            result["verdict"] = speech["verdict"]
            result["verdict_statement"] = speech["content"]
            db.execute("UPDATE court_checkpoints SET snapshot=%s WHERE run_id=%s AND revision=%s",
                       (Jsonb(current), run_id, revision))
    return dry_view(restore(run_id, current), run)


@router.get("/{run_id}/checkpoints/{revision}")
def checkpoint(case_id: str, run_id: str, revision: int, user=Depends(current_user)):
    with database() as db:
        require_case(db, case_id, user["id"])
        require_run(db, case_id, run_id)
        before = get_snapshot(db, run_id, revision)
    return {"evidence": [{"id": entry["id"], "name": entry["name"], "side": entry["side"]}
                         for entry in before["docket"]["evidence"]]}


@router.get("/{run_id}/progress")
def read_progress(case_id: str, run_id: str, user=Depends(current_user)):
    with database() as db:
        require_case(db, case_id, user["id"])
        require_run(db, case_id, run_id)
    return _progress_snapshot(run_id)


@router.post("/{run_id}/cancel")
def cancel_run(case_id: str, run_id: str, user=Depends(current_user)):
    with database() as db:
        require_case(db, case_id, user["id"])
        require_run(db, case_id, run_id)
    with _ACTIVE_LOCK:
        entry = _ACTIVE_RUNS.get(run_id)
        event = entry.get("_cancel") if entry else None
        if entry is not None and event is not None:
            entry["message"] = "正在取消本轮推进…"
            entry["updated_at"] = time.time()
    if event is None:
        return {"cancelled": False, "message": "当前没有正在推进的回合。"}
    event.set()
    return {"cancelled": True, "message": "已请求取消本轮推进。"}


@router.post("/{run_id}/advance")
def advance_run(case_id: str, run_id: str, data: RunMove, user=Depends(current_user)):
    with database() as db:
        require_case(db, case_id, user["id"])
        run = require_run(db, case_id, run_id)
        revisions = (run_id, data.revision)
        if run["current_revision"] != data.revision:
            raise HTTPException(409, "该回合已更新，请刷新记录。")
        before = get_snapshot(db, *revisions)
    room = restore(run_id, before)
    step = room.view()["next"]
    provider = moderator = None
    if step:
        if run["model_id"] == "local":
            raise HTTPException(409, "这场记录使用旧流程。请从案卷新开一场模型庭审。")
        if model_id(True) != run["model_id"]:
            raise HTTPException(409, "本次庭审使用的模型已变更，请恢复原配置或新建庭审。")
        if step["role"] not in room.human_seats or data.auto_play:
            provider = Provider(server=True)
        if room.adaptive:
            moderator = Provider(server=True)
    cancel_event = threading.Event()
    started = time.time()
    with _ACTIVE_LOCK:
        _ACTIVE_RUNS[run_id] = {
            "state": "running", "revision": data.revision, "stage": "starting",
            "message": "正在开始推进本轮庭审…", "code_round": 0, "purpose": "",
            "started_at": started, "updated_at": started, "_cancel": cancel_event,
        }
    try:
        room.advance(Move(revision=data.revision, speech=data.speech, topic=data.topic, provider=provider),
                     moderator=moderator, auto_play=data.auto_play, require_model=True,
                     cancel_event=cancel_event,
                     progress=lambda patch: _progress_update(run_id, patch))
    except TurnCancelled as exc:
        raise HTTPException(409, str(exc)) from None
    except ProviderError as exc:
        raise HTTPException(502, str(exc)) from None
    else:
        _progress_update(run_id, stage="saving", message="本轮发言已生成，正在保存庭审记录…")
    finally:
        with _ACTIVE_LOCK:
            if (_ACTIVE_RUNS.get(run_id) or {}).get("_cancel") is cancel_event:
                _ACTIVE_RUNS.pop(run_id, None)
    with database() as db:
        require_case(db, case_id, user["id"])
        claimed = db.execute("""
            UPDATE court_runs SET current_revision=%s WHERE id=%s AND current_revision=%s RETURNING id
        """, (room.index, *revisions)).fetchone()
        if not claimed:
            raise HTTPException(409, "该回合已由另一个请求完成。")
        save_snapshot(db, run_id, snapshot(room, before["material_versions"]))
    return dry_view(room, run)


@router.post("/{run_id}/fork", status_code=201)
def fork_run(case_id: str, run_id: str, data: ForkRun, user=Depends(current_user)):
    with database() as db:
        case = require_case(db, case_id, user["id"], lock=True)
        parent = require_run(db, case_id, run_id)
        if parent["model_id"] == "local":
            raise HTTPException(409, "该记录使用旧流程。请先从案卷新开一场模型庭审。")
        if model_id(True) != parent["model_id"]:
            raise HTTPException(409, "补证推演需使用原庭审的模型。请恢复模型配置后重试。")
        moderator = Provider(server=True)
        before = get_snapshot(db, run_id, data.revision)
        child_id = uuid4().hex
        room = restore(child_id, before)
        step = room.view()["next"]
        if not step:
            raise HTTPException(422, "请从庭审结束前的节点开始。")
        change = {"mode": data.mode, "value": data.value, "revision": data.revision}
        versions = dict(before["material_versions"])
        if data.mode == "speech":
            if not room.view()["waiting"]:
                raise HTTPException(422, "请选择自己的陈述节点。")
        else:
            docket = room.case.model_dump(mode="json")
            known = {item["id"] for item in docket["evidence"]}
            if data.mode == "add_evidence":
                entry = next((item for item in case["docket"]["evidence"] if item["id"] == data.value), None)
                sides = {role[0] for role in room.human_seats} or {room.seat[0]}
                if entry is None or entry["side"] not in sides:
                    raise HTTPException(422, "请选择已确认且由己方席位提交的材料。")
                if data.value in known:
                    raise HTTPException(422, "该材料已在这个节点的案卷中。")
                docket["evidence"].append(entry)
                material = db.execute("""
                    SELECT id,version FROM court_materials WHERE case_id=%s AND evidence_code=%s
                """, (case_id, data.value)).fetchone()
                if material:
                    versions[data.value] = f"{material['id']}:{material['version']}"
                room.case = validate_docket(docket)
                room.clerk(f"推演调整：己方补交 {entry['id']}《{entry['name']}》。", step["phase"], [entry["id"]])
            else:
                if data.value not in known:
                    raise HTTPException(422, "该证据在这个节点尚未提交。")
                docket["evidence"] = [item for item in docket["evidence"] if item["id"] != data.value]
                room.case = validate_docket(docket)
                room.clerk(f"推演调整：暂时排除 {data.value}，后续发言以调整后的案卷为准。", step["phase"])
            try:
                room.reconsider_after_evidence_change(moderator, require_model=True)
            except ProviderError as exc:
                raise HTTPException(502, str(exc)) from None
        first_snapshot = snapshot(room, versions)
        save_revision = room.index
        if data.mode == "speech":
            first_snapshot["events"] = list(first_snapshot["events"])
            first_snapshot["debate_decisions"] = list(first_snapshot["debate_decisions"])
            try:
                room.advance(Move(revision=room.index, speech=data.value), moderator=moderator, require_model=True)
            except ProviderError as exc:
                raise HTTPException(502, str(exc)) from None
        child = db.execute("""
            INSERT INTO court_runs (id,case_id,parent_id,fork_revision,change,model_id,current_revision)
            VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *
        """, (child_id, case_id, run_id, data.revision, Jsonb(change), parent["model_id"], room.index)).fetchone()
        save_snapshot(db, child_id, first_snapshot)
        if room.index != save_revision:
            save_snapshot(db, child_id, snapshot(room, versions))
    return dry_view(room, child)


@router.get("/{run_id}/compare")
def compare_run(case_id: str, run_id: str, user=Depends(current_user)):
    with database() as db:
        require_case(db, case_id, user["id"])
        branch = require_run(db, case_id, run_id)
        if not branch["parent_id"]:
            raise HTTPException(422, "该庭审没有原始版本可供对照。")
        parent = require_run(db, case_id, branch["parent_id"])
        original = get_snapshot(db, parent["id"], parent["current_revision"])["result"]
        compared = get_snapshot(db, run_id, branch["current_revision"])["result"]
    if not original or not compared:
        raise HTTPException(409, "请完成两场庭审再查看完整对比。")
    before = {finding["key"]: finding for finding in original["findings"]}
    differences = []
    for finding in compared["findings"]:
        fields = ("status", "state", "reason", "positive", "negative", "next")
        old = {key: before[finding["key"]][key] for key in fields}
        new = {key: finding[key] for key in fields}
        differences.append({
            "title": finding["title"], "before": old, "after": new,
            "changed": old != new,
        })
    return {"parent_id": parent["id"], "change": branch["change"],
            "before": original.get("verdict_statement") or original["opinion"],
            "after": compared.get("verdict_statement") or compared["opinion"], "findings": differences,
            "verdict_before": original.get("verdict"), "verdict_after": compared.get("verdict")}
