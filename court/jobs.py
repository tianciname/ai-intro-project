"""Background evidence tools with a recoverable PostgreSQL queue and Redis wakeups."""
from datetime import date
import json
import os
from pathlib import Path
import subprocess
from threading import Event
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from psycopg import OperationalError
from psycopg.types.json import Jsonb
from pydantic import Field
from pymongo.errors import PyMongoError
from redis.exceptions import RedisError

from .accounts import current_user
from .calculation import calculate
from .law import TOPICS, applicable, topics_for
from .limits import hit
from .ocr import read_material
from .research import (archive, check_source, compare_version, list_research, local_laws,
                       public_search, search_docket)
from .schemas import Input
from .storage import StorageUnavailable, attachments, cache, database, documents
from .workspace import require_case, require_material, validate_docket


router = APIRouter(prefix="/api/cases/{case_id}")
CHANNEL = "court:job-wakeup"


class JobInput(Input):
    kind: Literal["ocr", "transfers", "timeline", "research"]
    material_id: str = Field(default="", max_length=40)
    query: str = Field(default="", max_length=110)
    public_query: bool = False


class SearchInput(Input):
    query: str = Field(min_length=1, max_length=300)
    topic: str = Field(default="", max_length=25)


class Occurred(Input):
    occurred: date | None = None


class Reachability(Input):
    url: str = Field(min_length=8, max_length=500)


class LawDates(Input):
    occurred: date
    effective: date | None = None
    ends: date | None = None


def ping_workers(job_id):
    redis = cache()
    if redis:
        try:
            redis.publish(CHANNEL, job_id)
        except RedisError:
            pass


@router.post("/jobs", status_code=202)
def queue_job(case_id: str, data: JobInput, user=Depends(current_user)):
    hit(f"job:{user['id']}", 120, 600, "后台任务提交过于频繁，请稍后再试。")
    if data.kind == "ocr":
        hit(f"job-ocr:{user['id']}", 30, 600, "文字识别任务提交过于频繁，请稍后再试。")
    elif data.kind == "research":
        hit(f"job-research:{user['id']}", 30, 600, "法律检索任务提交过于频繁，请稍后再试。")
    job_id = uuid4().hex
    with database() as db:
        require_case(db, case_id, user["id"], lock=True)
        if data.kind == "research":
            if not data.public_query or not data.query:
                raise HTTPException(422, "请填写公开法律检索关键词并确认不含私人信息。")
            if not os.getenv("COURT_BRAVE_KEY"):
                raise HTTPException(503, "服务器尚未配置联网法律检索。")
        else:
            material = require_material(db, case_id, data.material_id)
            suffix = Path(material["filename"]).suffix.lower()
            if data.kind == "ocr" and suffix not in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".pdf"}:
                raise HTTPException(422, "文字识别支持图片和 PDF。")
            if data.kind in {"transfers", "timeline"} and (suffix != ".csv" or not material["version"]):
                raise HTTPException(422, "请先确认一份 CSV 材料。")
        db.execute("INSERT INTO court_jobs (id, case_id, kind, input) VALUES (%s,%s,%s,%s)",
                   (job_id, case_id, data.kind, Jsonb(data.model_dump(mode="json"))))
    ping_workers(job_id)
    return {"id": job_id, "status": "queued"}


@router.get("/jobs/{job_id}")
def read_job(case_id: str, job_id: str, user=Depends(current_user)):
    with database() as db:
        require_case(db, case_id, user["id"])
        row = db.execute("SELECT kind,status,result FROM court_jobs WHERE id=%s AND case_id=%s",
                         (job_id, case_id)).fetchone()
    if not row:
        raise HTTPException(404, "未找到该任务。")
    if row["status"] == "done" and row["kind"] in {"ocr", "transfers", "timeline"}:
        result = documents().tool_results.find_one({"_id": job_id, "case_id": case_id})
        row["result"] = result["body"] if result else None
    return row


@router.post("/search")
def local_search(case_id: str, data: SearchInput, user=Depends(current_user)):
    with database() as db:
        case = require_case(db, case_id, user["id"])
    return {"evidence": search_docket(validate_docket(case["docket"]), data.query, data.topic),
            "laws": local_laws(data.topic)}


@router.post("/law-dates")
def law_dates(case_id: str, data: LawDates, user=Depends(current_user)):
    with database() as db:
        require_case(db, case_id, user["id"])
    try:
        status = compare_version(*(value.isoformat() if value else None for value in
                                   (data.occurred, data.effective, data.ends)))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return {"status": status}


@router.post("/applicability")
def applicability(case_id: str, data: Occurred, user=Depends(current_user)):
    """按案卷关键事实发生日，逐条给出该案争点涉及条文的适用版本。"""
    with database() as db:
        case = require_case(db, case_id, user["id"])
    docket = validate_docket(case["docket"])
    when = data.occurred or docket.occurred
    codes = sorted({code for key in topics_for(docket.kind) for code in TOPICS[key].laws})
    return {"kind": docket.kind, "occurred": when.isoformat() if when else None,
            "laws": [applicable(code, when) for code in codes]}


@router.get("/research")
def research_history(case_id: str, limit: int = 20, user=Depends(current_user)):
    with database() as db:
        require_case(db, case_id, user["id"])
    return {"records": list_research(case_id, limit)}


@router.post("/research/{record_id}/check")
def research_check(case_id: str, record_id: str, data: Reachability, user=Depends(current_user)):
    with database() as db:
        require_case(db, case_id, user["id"])
    try:
        return check_source(case_id, record_id, data.url)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except LookupError:
        raise HTTPException(404, "未找到该检索记录。") from None


def claim():
    with database() as db:
        return db.execute("""
            WITH candidate AS (
              SELECT id FROM court_jobs
              WHERE available_at<=now() AND (status='queued' OR
                    (status='running' AND updated_at < now()-interval '3 minutes'))
              ORDER BY available_at FOR UPDATE SKIP LOCKED LIMIT 1
            )
            UPDATE court_jobs j SET status='running',updated_at=now(),attempts=j.attempts+1
            FROM candidate WHERE j.id=candidate.id RETURNING j.*
        """).fetchone()


def calculate_file(material_id, kind):
    path = attachments() / material_id
    with path.open("rb") as content:
        data = content.read(250_001)
    if len(data) > 250_000:
        raise ValueError("CSV 超过 250 KB，请缩小范围。")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeError:
        raise ValueError("请把 CSV 保存为 UTF-8 格式。") from None
    return calculate(kind, text)


def process(job):
    data = job["input"]
    kind = job["kind"]
    try:
        if kind == "research":
            result = public_search(data["query"])
            record = archive(job["case_id"], data["query"], result)
            if record:
                result["record_id"] = record
        elif kind == "ocr":
            with (attachments() / data["material_id"]).open("rb") as source:
                result = read_material(source.read(10 * 1024 * 1024 + 1))
        else:
            result = calculate_file(data["material_id"], kind)
        status = "done"
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        status = "failed"
        result = {"error": str(exc) if isinstance(exc, ValueError) else "材料处理失败，请稍后重试。"}
    with database() as db:
        case = db.execute("SELECT id FROM court_cases WHERE id=%s FOR UPDATE", (job["case_id"],)).fetchone()
        if not case:
            return
        latest = db.execute("SELECT attempts FROM court_jobs WHERE id=%s", (job["id"],)).fetchone()
        if not latest or latest["attempts"] != job["attempts"]:
            return
        if kind != "research" and status == "done":
            documents().tool_results.replace_one({"_id": job["id"]}, {
                "_id": job["id"], "case_id": job["case_id"], "body": result,
            }, upsert=True)
            result = {"document": job["id"]}
        db.execute("UPDATE court_jobs SET status=%s,result=%s,updated_at=now() WHERE id=%s",
                   (status, Jsonb(result), job["id"]))


def run_worker(stop: Event):
    subscriber = None
    try:
        while not stop.is_set():
            try:
                job = claim()
                if job:
                    try:
                        process(job)
                    except (PyMongoError, StorageUnavailable):
                        with database() as db:
                            db.execute("""
                                UPDATE court_jobs SET status='failed',result=%s,updated_at=now()
                                WHERE id=%s AND attempts=%s
                            """, (Jsonb({"error": "材料数据服务暂时不可用。"}), job["id"], job["attempts"]))
                    continue
            except (OperationalError, StorageUnavailable):
                stop.wait(2)
                continue
            try:
                if subscriber is None and cache():
                    subscriber = cache().pubsub(ignore_subscribe_messages=True)
                    subscriber.subscribe(CHANNEL)
                if subscriber is not None:
                    subscriber.get_message(timeout=0.75)
                else:
                    stop.wait(0.75)
            except RedisError:
                if subscriber:
                    subscriber.close()
                subscriber = None
                stop.wait(0.75)
    finally:
        if subscriber:
            subscriber.close()
