"""持久化向量缓存（内容寻址，写入增量包专属目录，不修改原项目任何文件）。"""

from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
from typing import Callable

from .loader import PACK_ROOT

DEFAULT_CACHE_DIR = PACK_ROOT / ".cache" / "embeddings"


class EmbeddingCache:
    """按 model_id + text 的 SHA-256 缓存向量，支持批量部分命中与原子落盘。"""

    def __init__(self, cache_dir: Path | str = DEFAULT_CACHE_DIR, namespace: str = "default"):
        self.cache_dir = Path(cache_dir)
        self.namespace = namespace
        self.cache_file = self.cache_dir / f"{self._safe_name(namespace)}.json"
        self._store: dict[str, list[float]] = {}
        self.hits = 0
        self.misses = 0
        self._load()

    @staticmethod
    def _safe_name(value: str) -> str:
        cleaned = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in value.strip())
        return cleaned[:80] or "default"

    def _key(self, text: str) -> str:
        return sha256(f"{self.namespace}\n{text}".encode("utf-8")).hexdigest()

    def _load(self) -> None:
        if not self.cache_file.exists():
            return
        try:
            data = json.loads(self.cache_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self._store = {
                    k: [float(x) for x in v]
                    for k, v in data.items()
                    if isinstance(k, str) and isinstance(v, list)
                }
        except (OSError, ValueError, TypeError):
            self._store = {}

    def save(self) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.cache_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._store, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.cache_file)

    def get(self, text: str) -> list[float] | None:
        vec = self._store.get(self._key(text))
        if vec is not None:
            self.hits += 1
            return list(vec)
        self.misses += 1
        return None

    def put_many(self, pairs: list[tuple[str, list[float]]]) -> None:
        changed = False
        for text, vec in pairs:
            key = self._key(text)
            clean = [float(x) for x in vec]
            if self._store.get(key) != clean:
                self._store[key] = clean
                changed = True
        if changed:
            self.save()

    def stats(self) -> dict:
        size_bytes = self.cache_file.stat().st_size if self.cache_file.exists() else 0
        return {
            "namespace": self.namespace,
            "cache_file": str(self.cache_file),
            "entries": len(self._store),
            "hits": self.hits,
            "misses": self.misses,
            "size_bytes": size_bytes,
        }

    def clear(self) -> int:
        count = len(self._store)
        self._store.clear()
        self.hits = 0
        self.misses = 0
        if self.cache_file.exists():
            self.cache_file.unlink()
        return count


def wrap_embedder_with_cache(
    embed_fn: Callable[[list[str]], list[list[float]]],
    *,
    namespace: str = "default",
    cache_dir: Path | str = DEFAULT_CACHE_DIR,
) -> Callable[[list[str]], list[list[float]]]:
    """为任意向量化函数附加本地磁盘缓存，避免重复请求远程 /embeddings。"""
    cache = EmbeddingCache(cache_dir=cache_dir, namespace=namespace)

    def cached_embed(texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        results: list[list[float] | None] = [None] * len(texts)
        missing_idx: list[int] = []
        missing_texts: list[str] = []
        for idx, txt in enumerate(texts):
            hit = cache.get(txt)
            if hit is not None:
                results[idx] = hit
            else:
                missing_idx.append(idx)
                missing_texts.append(txt)
        if missing_texts:
            fetched = embed_fn(missing_texts)
            if len(fetched) != len(missing_texts):
                raise RuntimeError("向量服务返回数量与请求文本数量不匹配。")
            to_save: list[tuple[str, list[float]]] = []
            for pos, vec in zip(missing_idx, fetched):
                clean = [float(x) for x in vec]
                results[pos] = clean
                to_save.append((texts[pos], clean))
            cache.put_many(to_save)
        return [vec for vec in results if vec is not None]

    cached_embed.cache = cache  # type: ignore[attr-defined]
    return cached_embed
