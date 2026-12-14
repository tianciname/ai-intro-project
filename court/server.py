import json
from pathlib import Path
import subprocess

from pydantic import Field
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import model, ocr
from .hearing import PHASES, ROLES, simulate
from .law import catalog
from .schemas import Docket
from .live import router

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
app = FastAPI(title="听讼 · 模拟法庭", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]"])
app.include_router(router)
app.mount("/static", StaticFiles(directory=ROOT / "web"), name="web")


def load_data(filename):
    return json.loads((ROOT / "data" / filename).read_text(encoding="utf-8"))


EXAMPLES = [Docket.model_validate(c) for c in load_data("examples.json")]
PUBLIC = {c["id"]: c for c in load_data("casebook.json") + load_data("public_cases.json")}


@app.middleware("http")
async def local(request: Request, call_next):
    if request.method == "POST":
        origin = request.headers.get("origin")
        if (origin and origin != str(request.base_url).rstrip("/")) or request.headers.get("x-court") != "1":
            return JSONResponse({"detail": "仅接受本地工作台发起的请求。"}, status_code=403)
        length = request.headers.get("content-length", "")
        limit = ocr.MAX_BYTES if request.url.path == "/api/ocr" else 1_500_000
        if not length.isdecimal() or len(length) > 9 or int(length) > limit:
            return JSONResponse({"detail": "请检查材料大小。"}, status_code=413)
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' blob: data:; media-src 'self' blob:; "
        "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.exception_handler(RequestValidationError)
async def bad_input(request, exc):
    err = exc.errors()[0]
    field = ".".join(str(x) for x in err["loc"][1:])
    msg = str(err["msg"]).removeprefix("Value error, ")
    detail = msg if any("\u4e00" <= c <= "\u9fff" for c in msg) else f"请检查 {field} 的内容、类型及长度。"
    return JSONResponse({"detail": detail}, status_code=422)


@app.get("/")
def home():
    return FileResponse(ROOT / "web/index.html")


@app.get("/api/config")
def configuration():
    return {**catalog(), "manifest":load_data("manifest.json"), "roles": ROLES, "phases": PHASES, "examples": EXAMPLES, "model": model.config(),
            "ocr": ocr.available(), "public": [
                {k:v for k,v in c.items() if k != "target"} | {"title": c["docket"]["title"],
                     "docket": Docket.model_validate(c["docket"]).model_copy(update={"use_model": False}).model_dump()}
                for c in PUBLIC.values()]}


class Draft(Docket):
    plaintiff: str = Field(default="", max_length=8000)
    defendant: str = Field(default="", max_length=8000)


@app.post("/api/validate")
def validate_draft(draft: Draft):
    return draft.model_copy(update={"use_model": False})


@app.post("/api/hearing")
def hearing(case: Docket):
    return simulate(case)


@app.post("/api/replay/{key}")
def replay(key: str):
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


@app.post("/api/ocr")
async def recognize(request: Request):
    data = await request.body()
    try:
        return await run_in_threadpool(ocr.read_material, data)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise HTTPException(422, "本机识别失败，请检查文件、语言包或系统脚本权限。可手工填写摘录。") from exc
