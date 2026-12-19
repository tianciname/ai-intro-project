import json
import logging
import os
from pathlib import Path
import subprocess
from contextlib import asynccontextmanager
from threading import Event, Thread
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware
import psycopg
from pymongo.errors import PyMongoError

from . import model, ocr
from .hearing import PHASES, ROLES, counterfactual, simulate
from .law import LAWS, catalog
from .rag import get_case_retriever, get_law_retriever, verify_temporal_validity
from .schemas import Docket, Input
from .live import router
from .accounts import current_user, router as account_router
from .limits import hit, limit_request
from .workspace import MAX_UPLOAD, router as workspace_router
from .persistent import router as persistent_router
from .jobs import router as job_router, run_worker
from .storage import StorageUnavailable, enabled as storage_enabled
from . import model_settings
from .model_settings import router as model_router
from .guide import router as guide_router
from .assistant import router as assistant_router

ROOT = Path(__file__).resolve().parents[1]
_PREEXISTING_MODEL_ENV = {name: os.environ.get(name) for name in model_settings._ENV_KEYS if os.environ.get(name) is not None}
load_dotenv(ROOT / ".env")
model_settings.apply_saved(_PREEXISTING_MODEL_ENV)


@asynccontextmanager
async def lifespan(app):
    stop = Event()
    worker = Thread(target=run_worker, args=(stop,), daemon=True) if storage_enabled() else None
    if worker:
        worker.start()
    try:
        yield
    finally:
        stop.set()
        if worker:
            await run_in_threadpool(worker.join, 3)


app = FastAPI(title="听讼 · 模拟法庭", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=[
    host.strip() for host in os.getenv("COURT_ALLOWED_HOSTS", "127.0.0.1,localhost,[::1]").split(",")
])
app.include_router(router)
app.include_router(account_router)
app.include_router(workspace_router)
app.include_router(persistent_router)
app.include_router(job_router)
app.include_router(model_router)
app.include_router(guide_router)
app.include_router(assistant_router)
app.mount("/static", StaticFiles(directory=ROOT / "web"), name="web")


def load_data(filename):
    return json.loads((ROOT / "data" / filename).read_text(encoding="utf-8"))


EXAMPLES = [Docket.model_validate(c) for c in load_data("examples.json")]
PUBLIC = {c["id"]: c for c in load_data("casebook.json") + load_data("public_cases.json")}


logger = logging.getLogger("uvicorn.error")


def _normalized_host(value):
    host = (value or "").strip().lower()
    if not host:
        return ""
    if host.startswith("["):
        end = host.find("]")
        if end > 0 and host[end + 1:].startswith(":"):
            port = host[end + 2:]
            if port in ("80", "443"):
                return host[:end + 1]
        return host
    name, sep, port = host.rpartition(":")
    if sep and port in ("80", "443") and name:
        return name
    return host


def _is_allowed_tunnel_host(host):
    patterns = [item.strip().lower() for item in os.getenv("COURT_ALLOWED_HOSTS", "").split(",") if item.strip()]
    for pattern in patterns:
        if pattern.startswith("*.") and host.endswith(pattern[1:]) and host != pattern[2:]:
            return True
        if pattern == host:
            return True
    return False


def _trusted_origin(request, origin, host):
    origin = (origin or "").strip()
    if not origin:
        return True
    if origin.lower() == "null":
        # 沙箱 iframe 或隐私浏览器可能发送 Origin: null；必须同时带自定义头才放行。
        return request.headers.get("x-court") == "1"
    parsed = urlsplit(origin)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False
    origin_host = _normalized_host(parsed.netloc)
    host_norm = _normalized_host(host)
    if origin_host and origin_host == host_norm:
        return True
    forwarded = _normalized_host(request.headers.get("x-forwarded-host", "").split(",")[0])
    if forwarded and origin_host == forwarded:
        return True
    # 少数内网穿透或反向代理会把 Host 改写成回环地址；此时才允许来自已配置隧道域名的同站请求。
    loopback = {"127.0.0.1", "localhost", "[::1]"}
    if host_norm in loopback and _is_allowed_tunnel_host(origin_host.split(":")[0]):
        return True
    return False


@app.middleware("http")
async def local(request: Request, call_next):
    if request.method in {"POST", "PUT", "DELETE", "PATCH"}:
        origin = request.headers.get("origin")
        host = request.headers.get("host", "").strip().lower()
        # 内网穿透/反向代理会终止 TLS，Origin 的协议可能是 https 而后端看到 http；
        # 允许默认端口写法差异，并兼容把 Host 改写为回环地址的隧道代理；跨站 Origin 仍会被拒绝。
        origin_ok = _trusted_origin(request, origin, host)
        if not origin_ok or (request.headers.get("x-court") != "1" and not (origin and origin.strip())):
            logger.warning("denied request path=%s origin=%r host=%r xcourt=%r ua=%r",
                           request.url.path, origin, host, request.headers.get("x-court"),
                           request.headers.get("user-agent"))
            return JSONResponse({"detail": "仅接受本地工作台发起的请求。"}, status_code=403)
        length = request.headers.get("content-length", "")
        limit = ocr.MAX_BYTES if request.url.path == "/api/ocr" else 1_500_000
        if request.url.path.startswith("/api/cases/") and request.url.path.endswith("/materials"):
            limit = MAX_UPLOAD
        if request.url.path.startswith("/api/guide/sessions/") and request.url.path.endswith("/upload"):
            limit = MAX_UPLOAD
        if (length and (not length.isdecimal() or len(length) > 9 or int(length) > limit)
                or not length and request.method in {"PUT", "POST", "PATCH"} and limit != MAX_UPLOAD):
            return JSONResponse({"detail": "请检查材料大小。"}, status_code=413)
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' blob: data:; media-src 'self' blob:; "
        "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.exception_handler(StorageUnavailable)
async def missing_storage(request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=503)


@app.exception_handler(psycopg.OperationalError)
@app.exception_handler(PyMongoError)
async def unavailable_storage(request, exc):
    return JSONResponse({"detail": "数据服务暂时不可用，请稍后重试。"}, status_code=503)


@app.exception_handler(RequestValidationError)
async def bad_input(request, exc):
    err = exc.errors()[0]
    field = ".".join(str(x) for x in err["loc"][1:])
    msg = str(err["msg"]).removeprefix("Value error, ")
    detail = msg if any("\u4e00" <= c <= "\u9fff" for c in msg) else f"请检查 {field} 的内容、类型及长度。"
    return JSONResponse({"detail": detail}, status_code=422)


@app.get("/")
def home():
    # 只保留一个入口：工作台就是多智能体法庭决策系统本身。
    return FileResponse(ROOT / "web/workspace.html")


@app.get("/workspace")
def workspace_page():
    return FileResponse(ROOT / "web/workspace.html")


@app.get("/demo")
def demo():
    return FileResponse(ROOT / "web/index.html")


@app.get("/api/config")
def configuration():
    law_retriever = get_law_retriever()
    return {**catalog(), "manifest":load_data("manifest.json"),
            "roles": ROLES | {"witness": "证人", "expert": "专家辅助人"}, "phases": PHASES, "examples": EXAMPLES, "model": model.config(),
            "rag": {"mode": law_retriever.index.mode, "law_count": len(LAWS), "law_corpus": len(law_retriever.records),
                    "chunk_threshold": 800},
            "ocr": ocr.available(), "public": [
                {k:v for k,v in c.items() if k != "target"} | {"title": c["docket"]["title"],
                     "docket": Docket.model_validate(c["docket"]).model_copy(update={"use_model": False}).model_dump()}
                for c in PUBLIC.values()]}


class RagQuery(Input):
    query: str = Field(min_length=1, max_length=600)
    kind: Literal["loan", "general", "copyright"] = "general"
    top_k: int = Field(default=5, ge=1, le=12)
    case_date: str = Field(default="", max_length=20)
    adversarial: bool = True
    exclude_case_id: str = Field(default="", max_length=40)


@app.post("/api/rag/search", dependencies=[Depends(current_user)])
def rag_search(query: RagQuery, request: Request = None):
    """只读检索：法条双路（支持 + 对抗反驳）、时间效力核验与类案要旨，不含案卷材料。"""
    if request is not None:
        hit(f"rag-search:{request.state.user['id']}", 120, 300, "检索请求过于频繁，请稍后再试。")
    retriever = get_law_retriever()
    law_hits = retriever.search(query.query, kind=query.kind, top_k=query.top_k)
    counter_hits = (retriever.search_adversarial(query.query, law_hits, kind=query.kind, top_k=3)
                    if query.adversarial else [])
    case_hits = get_case_retriever().search(query.query, kind=query.kind,
                                            exclude_case_id=query.exclude_case_id, top_k=3)
    return {"mode": retriever.index.mode, "case_date": query.case_date,
            "laws": [{"code": hit.doc_id, "title": hit.meta["title"], "number": hit.meta["number"],
                      "version": hit.meta.get("version", ""),
                      "authority_level": hit.meta.get("authority_level", ""),
                      "summary": hit.meta["summary"], "score": round(hit.score, 3),
                      **verify_temporal_validity(hit.meta, query.case_date)} for hit in law_hits],
            "counter_laws": [{"code": hit.doc_id, "title": hit.meta["title"], "number": hit.meta["number"],
                              "version": hit.meta.get("version", ""),
                              "authority_level": hit.meta.get("authority_level", ""),
                              "summary": hit.meta["summary"],
                              "counter_reason": hit.meta.get("counter_reason", ""),
                              "score": round(hit.score, 3),
                              **verify_temporal_validity(hit.meta, query.case_date)} for hit in counter_hits],
            "cases": [{"id": hit.doc_id, "title": hit.meta["title"], "rule": hit.meta["rule"],
                       "score": round(hit.score, 3)} for hit in case_hits]}


class Draft(Docket):
    plaintiff: str = Field(default="", max_length=8000)
    defendant: str = Field(default="", max_length=8000)


@app.post("/api/validate", dependencies=[Depends(current_user)])
def validate_draft(draft: Draft, request: Request = None):
    if request is not None:
        hit(f"validate:{request.state.user['id']}", 120, 300)
    return draft.model_copy(update={"use_model": False})


@app.post("/api/hearing", dependencies=[Depends(current_user)])
def hearing(case: Docket, request: Request = None):
    if request is not None:
        hit(f"hearing:{request.state.user['id']}", 30, 300, "模拟分析请求过于频繁，请稍后再试。")
    return simulate(case)


class CounterfactualReq(Input):
    docket: Docket
    target_id: str = Field(pattern=r"^E[0-9]{2,4}$")
    action: Literal["remove", "set_status", "flip_direction"]
    new_status: Literal["", "pending", "checked", "disputed"] = ""


@app.post("/api/counterfactual", dependencies=[Depends(current_user)])
def run_counterfactual(req: CounterfactualReq, request: Request = None):
    """单变量反事实推演：不修改已保存案卷，只返回争点状态与证据力变化。"""
    if request is not None:
        hit(f"counterfactual:{request.state.user['id']}", 60, 300, "反事实推演请求过于频繁，请稍后再试。")
    try:
        return counterfactual(req.docket, req.target_id, req.action, req.new_status)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@app.post("/api/replay/{key}")
def replay(key: str, request: Request = None):
    if request is not None:
        limit_request(request, "replay", 60, 300)
    if key not in PUBLIC:
        raise HTTPException(404, "未找到案例。")
    record = PUBLIC[key]
    # 不将标题以外的元数据、评价目标或原判放入角色上下文。
    case = Docket.model_validate(record["docket"]).model_copy(update={"use_model": False})
    report = simulate(case)
    target = record["target"]
    finding = next((f for f in report["findings"] if f["key"] == target["key"]), None)
    return dict(docket=case, report=report, url=record["url"], source=record["source"],
                target=target, matched=bool(finding and finding["state"] == target["state"]))


@app.get("/api/reference/BJ23.pdf")
def public_judgment():
    """仅开放已核过散列的这一份公开文书，和角色输入完全分离。"""
    return FileResponse(ROOT / "data/reference/BJ23.pdf", media_type="application/pdf",
                        filename="Beijing-Internet-Court-11279-2023.pdf")


@app.post("/api/ocr", dependencies=[Depends(current_user)])
async def recognize(request: Request = None):
    if request is not None:
        hit(f"ocr:{request.state.user['id']}", 20, 600, "文字识别请求过于频繁，请稍后再试。")
        data = await request.body()
    else:
        data = b""
    try:
        return await run_in_threadpool(ocr.read_material, data)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise HTTPException(422, "本机识别失败，请检查文件、语言包或系统脚本权限。可手工填写摘录。") from exc
