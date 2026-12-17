"""角色自由代码执行审计：只追加写入本地 JSONL，不记录服务端密钥。"""
import hashlib
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

_LOCK = threading.Lock()


def audit_path():
    root = Path(os.getenv("COURT_DATA_DIR") or ".hearing-data")
    return root / "code-audit.jsonl"


def record_code_audit(entry):
    """追加一条代码执行审计；任何写入异常都不应中断庭审本身。"""
    item = {
        "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        **entry,
    }
    line = json.dumps(item, ensure_ascii=False, separators=(",", ":"))
    try:
        path = audit_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK:
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        return True
    except OSError:
        return False


def code_digest(code):
    return hashlib.sha256(code.encode("utf-8")).hexdigest()