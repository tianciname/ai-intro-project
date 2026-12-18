"""可选 PYTHONPATH 自动挂载钩子：仅在 TINGSONG_RAG_DELTA=1 时在内存中注入 RAG 增量包。"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import sys

_HOOK_DIR = Path(__file__).resolve().parent
_PACK_ROOT = _HOOK_DIR.parents[1]


def _chain_original_sitecustomize() -> None:
    """若宿主 Python 环境已有 sitecustomize，继续链式加载以避免遮蔽。"""
    for entry in sys.path:
        try:
            if not entry or Path(entry).resolve() == _HOOK_DIR.resolve():
                continue
        except OSError:
            continue
        candidate = Path(entry) / "sitecustomize.py"
        if candidate.is_file():
            spec = importlib.util.spec_from_file_location("_upstream_sitecustomize", candidate)
            if spec is not None and spec.loader is not None:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
            break


_chain_original_sitecustomize()

if os.getenv("TINGSONG_RAG_DELTA") == "1":
    if str(_PACK_ROOT) not in sys.path:
        sys.path.insert(0, str(_PACK_ROOT))
    from rag_pack.overlay import install_import_hook

    install_import_hook()
