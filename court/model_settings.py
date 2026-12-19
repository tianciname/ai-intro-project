"""模型设置：页面里切换本地开源模型或填写云端 API Key，保存在本机运行目录。"""
import json
import os
import time
from typing import Literal
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, SecretStr

from .accounts import current_user
from .limits import hit
from .model import DEEPSEEK_MODEL, DEEPSEEK_ROOT, config, connection_settings
from .provider import Provider, ProviderError, chat, endpoint
from .schemas import Input

router = APIRouter(prefix="/api/model")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SETTINGS_PATH = os.path.join(ROOT, ".hearing-data", "runtime", "model-settings.json")
LOCAL_URL = "http://127.0.0.1:11434/v1"
LOCAL_MODEL = "qwen3.5:4b"
OLLAMA_TAGS = "http://127.0.0.1:11434/api/tags"

_ENV_KEYS = ("COURT_BASE_URL", "COURT_MODEL", "COURT_MODEL_PROFILE", "COURT_MODEL_VERSION", "COURT_API_KEY", "COURT_TIMEOUT")
_FIELDS = {"base_url": "COURT_BASE_URL", "model": "COURT_MODEL", "profile": "COURT_MODEL_PROFILE",
           "version": "COURT_MODEL_VERSION", "api_key": "COURT_API_KEY", "timeout": "COURT_TIMEOUT"}


def saved_settings():
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as file:
            data = json.load(file)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def apply_saved(preexisting=None):
    """启动时把页面保存过的模型设置写入环境变量；启动命令里显式给出的变量优先。"""
    preexisting = preexisting or {}
    data = saved_settings()
    for field, name in _FIELDS.items():
        if field in data and preexisting.get(name) is None:
            os.environ[name] = str(data.get(field) or "")


def _apply_now(data):
    for field, name in _FIELDS.items():
        if field in data:
            os.environ[name] = str(data.get(field) or "")


def ollama_status(timeout=1.5):
    info = {"running": False, "models": [], "url": "http://127.0.0.1:11434"}
    try:
        request = Request(OLLAMA_TAGS, headers={"Accept": "application/json"})
        with build_opener(ProxyHandler({})).open(request, timeout=timeout) as response:
            payload = json.loads(response.read(200000))
        names = []
        for item in payload.get("models") or []:
            name = item.get("name") or item.get("model")
            if isinstance(name, str) and name and name not in names:
                names.append(name)
        info.update(running=True, models=names)
    except Exception:
        pass
    return info


def public_status():
    c = config()
    root, model, key, profile = connection_settings()
    local = not c["external"]
    return {
        **c, "base_url": root, "has_key": bool(key), "local": local,
        "key_hint": ("••••" + key[-4:]) if len(key) >= 4 else "",
        "saved": bool(saved_settings()), "ollama": ollama_status(),
        "presets": {
            "local": {"base_url": LOCAL_URL, "model": LOCAL_MODEL,
                      "note": "开源预训练模型 Qwen3.5-4B（Apache 2.0 许可），本机推理，数据不出本机"},
            "deepseek": {"base_url": DEEPSEEK_ROOT, "model": DEEPSEEK_MODEL, "note": "云端 API，需要填写 DeepSeek API 密钥"},
            "zhipu": {"base_url": "https://open.bigmodel.cn/api/paas/v4", "model": "glm-4.7-flash",
                      "note": "智谱开放平台提供的 GLM 模型，注册后获取 API 密钥即可使用"},
        },
    }


class SettingsInput(Input):
    preset: Literal["local", "deepseek", "custom"] = "custom"
    base_url: str = Field(default="", max_length=350)
    model: str = Field(default="", max_length=130)
    api_key: str | None = Field(default=None, max_length=1000)


def build_settings(data: SettingsInput):
    preset = data.preset
    existing_root, _, existing_key, _ = connection_settings()
    if preset == "local":
        base_url = data.base_url.strip() or LOCAL_URL
        model = data.model.strip() or LOCAL_MODEL
        api_key = ""
        profile = "compatible"
    else:
        if preset == "deepseek":
            base_url = data.base_url.strip() or DEEPSEEK_ROOT
            model = data.model.strip() or DEEPSEEK_MODEL
            profile = "deepseek"
        else:
            base_url = data.base_url.strip()
            model = data.model.strip()
            profile = "deepseek" if urlsplit(base_url).hostname == "api.deepseek.com" else "compatible"
        same_host = urlsplit(existing_root).hostname == urlsplit(base_url).hostname
        if data.api_key is None:
            api_key = existing_key if same_host else ""
        else:
            api_key = data.api_key.strip() or (existing_key if same_host else "")
    if not base_url or not model:
        raise HTTPException(422, "请填写服务地址和模型名称。")
    try:
        endpoint(base_url, allow_loopback=True)
    except ProviderError as exc:
        raise HTTPException(422, str(exc)) from None
    host = urlsplit(base_url).hostname
    local = host in ("localhost", "127.0.0.1", "::1")
    if not local and not api_key:
        raise HTTPException(422, "请填写 API 密钥。")
    if base_url.startswith("http://") and not local:
        raise HTTPException(422, "云端服务地址必须使用 https。")
    return {"base_url": base_url.rstrip("/"), "model": model, "api_key": api_key, "profile": profile,
            "version": os.getenv("COURT_MODEL_VERSION", "").strip()}


@router.get("/public")
def read_public_settings():
    """未登录时也能看到的模型状态（不含密钥片段）。"""
    status = public_status()
    status.pop("key_hint", None)
    return status


@router.get("/settings")
def read_settings(user=Depends(current_user)):
    return public_status()


@router.post("/settings")
def save_settings(data: SettingsInput, user=Depends(current_user)):
    hit(f"model-save:{user['id']}", 30, 600, "模型设置修改过于频繁，请稍后再试。")
    values = build_settings(data)
    os.makedirs(os.path.dirname(SETTINGS_PATH), exist_ok=True)
    temporary = SETTINGS_PATH + ".tmp"
    with open(temporary, "w", encoding="utf-8") as file:
        json.dump(values, file, ensure_ascii=False, indent=2)
    os.replace(temporary, SETTINGS_PATH)
    _apply_now(values)
    return {"ok": True, **public_status()}


@router.post("/test")
def test_settings(user=Depends(current_user)):
    hit(f"model-test:{user['id']}", 20, 300, "连接测试过于频繁，请稍后再试。")
    c = config()
    if not c["available"]:
        raise HTTPException(409, "当前还没有可用的模型配置。")
    try:
        result = chat(Provider(server=True, timeout=120), "只回答 OK。", {"message": "连接测试"}, test=True)
    except ProviderError as exc:
        raise HTTPException(502, str(exc)) from None
    except Exception:
        raise HTTPException(502, "模型未返回有效响应，请检查模型服务是否已启动、模型是否已下载。") from None
    return {"ok": True, **result}