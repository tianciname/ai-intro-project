"""听讼（Tingsong）非侵入式 RAG 增量包。"""

from .embed_cache import EmbeddingCache, wrap_embedder_with_cache
from .loader import (
    DELTA_BENCHMARK_PATH,
    DELTA_CASES_PATH,
    DELTA_LAWS_PATH,
    DELTA_MANIFEST_PATH,
    DELTA_VERSIONS_PATH,
    load_delta_pack,
)
from .overlay import apply_overlay, find_project_dir
from .reranker import expand_legal_query, extract_exact_citations, rerank_law_hits

__all__ = [
    "DELTA_BENCHMARK_PATH",
    "DELTA_CASES_PATH",
    "DELTA_LAWS_PATH",
    "DELTA_MANIFEST_PATH",
    "DELTA_VERSIONS_PATH",
    "EmbeddingCache",
    "apply_overlay",
    "expand_legal_query",
    "extract_exact_citations",
    "find_project_dir",
    "load_delta_pack",
    "rerank_law_hits",
    "wrap_embedder_with_cache",
]
