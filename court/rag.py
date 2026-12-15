"""轻量混合检索（RAG）模块：支持零依赖离线 BM25 与可选向量检索的 RRF 融合。

设计原则：
1. 默认离线零外部服务依赖：内置中文字符二元组 + 词法 BM25（若环境装有 jieba 自动启用分词）。
2. 可选语义增强：支持传入兼容 OpenAI /embeddings 的配置或自定义嵌入函数，用 numpy 余弦相似度 + RRF 融合。
3. 严格防泄露：类案检索强制按 exclude_case_id 过滤，绝不将当前案卷原判或目标答案混入角色上下文。
4. 动态案卷切片：仅对长证据（> CHUNK_THRESHOLD 字）滑窗切片，支持庭审补证时增量入库。
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import re
from typing import Callable, Iterable
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

try:
    import jieba  # type: ignore
except ImportError:
    jieba = None

try:
    import numpy as np  # type: ignore
except ImportError:
    np = None

from .model import NoRedirect

ROOT = Path(__file__).resolve().parents[1]
LAW_CORPUS_PATH = ROOT / "data" / "law_corpus.jsonl"
PRECEDENT_CORPUS_PATH = ROOT / "data" / "case_precedents.jsonl"

CHUNK_THRESHOLD = 800
CHUNK_SIZE = 420
CHUNK_OVERLAP = 80

_TOKEN_RE = re.compile(r"[a-zA-Z0-9_]+|[\u4e00-\u9fff]+")
_STOPWORDS = frozenset("的了是在我和有不人都一个上也很到说要去你会着没有看自己这那什么把被及与和或等之于以为因由对将从就而但若如".strip())


def tokenize(text: str) -> list[str]:
    """中英混合分词：优先 jieba，离线无 jieba 时使用汉字二元组+单字与英文词组合。"""
    if not text:
        return []
    text = text.lower()
    if jieba is not None:
        return [tok.strip() for tok in jieba.lcut(text) if tok.strip() and tok.strip() not in _STOPWORDS]
    tokens: list[str] = []
    for seg in _TOKEN_RE.findall(text):
        if seg.isascii():
            tokens.append(seg)
            continue
        # 汉字保留单字与相邻二元组，兼顾专有法学术语召回与零依赖要求
        chars = [c for c in seg if c not in _STOPWORDS]
        tokens.extend(chars)
        if len(seg) >= 2:
            tokens.extend(seg[i : i + 2] for i in range(len(seg) - 1))
    return tokens


@dataclass
class Document:
    doc_id: str
    text: str
    meta: dict = field(default_factory=dict)


@dataclass
class Hit:
    doc_id: str
    score: float
    text: str
    meta: dict = field(default_factory=dict)


class BM25Index:
    """纯 Python Okapi BM25 索引，支持元数据过滤与增量添加。"""

    def __init__(self, k1: float = 1.5, b: float = 0.75):
        self.k1 = k1
        self.b = b
        self.docs: list[Document] = []
        self._doc_tfs: list[dict[str, int]] = []
        self._doc_lens: list[int] = []
        self._df: dict[str, int] = {}
        self._avgdl: float = 0.0

    def add(self, doc: Document) -> None:
        toks = tokenize(doc.text)
        tf: dict[str, int] = {}
        for t in toks:
            tf[t] = tf.get(t, 0) + 1
        self.docs.append(doc)
        self._doc_tfs.append(tf)
        self._doc_lens.append(len(toks))
        for t in tf:
            self._df[t] = self._df.get(t, 0) + 1
        self._avgdl = sum(self._doc_lens) / max(len(self._doc_lens), 1)

    def extend(self, docs: Iterable[Document]) -> None:
        for d in docs:
            self.add(d)

    def search(
        self,
        query: str,
        top_k: int = 5,
        predicate: Callable[[Document], bool] | None = None,
    ) -> list[Hit]:
        if not self.docs:
            return []
        q_toks = tokenize(query)
        if not q_toks:
            return []
        n = len(self.docs)
        avgdl = self._avgdl or 1.0
        scored: list[Hit] = []
        for idx, doc in enumerate(self.docs):
            if predicate and not predicate(doc):
                continue
            tf = self._doc_tfs[idx]
            dl = self._doc_lens[idx]
            score = 0.0
            for t in q_toks:
                f = tf.get(t)
                if not f:
                    continue
                df = self._df.get(t, 0)
                idf = math.log(1.0 + (n - df + 0.5) / (df + 0.5))
                denom = f + self.k1 * (1.0 - self.b + self.b * dl / avgdl)
                score += idf * (f * (self.k1 + 1.0)) / denom
            if score > 0:
                scored.append(Hit(doc.doc_id, round(score, 4), doc.text, doc.meta))
        scored.sort(key=lambda x: x.score, reverse=True)
        return scored[:top_k]


def _cosines(query: list[float], vectors: list[list[float]]) -> list[float]:
    q_norm = math.sqrt(math.fsum(value * value for value in query))
    if not q_norm:
        return [0.0] * len(vectors)
    out = []
    for vector in vectors:
        if len(vector) != len(query):
            out.append(0.0)
            continue
        norm = math.sqrt(math.fsum(value * value for value in vector))
        out.append(math.fsum(a * b for a, b in zip(query, vector)) / (norm * q_norm) if norm else 0.0)
    return out


class HybridIndex:
    """BM25 + 可选 Dense 向量（numpy 余弦相似度）+ RRF 倒数排名融合。"""

    def __init__(self, embed_fn: Callable[[list[str]], list[list[float]]] | None = None):
        self.bm25 = BM25Index()
        self.embed_fn = embed_fn
        self._vecs: list[list[float]] = []

    @property
    def mode(self) -> str:
        return "hybrid" if (self.embed_fn is not None and len(self._vecs) == len(self.bm25.docs) > 0) else "bm25"

    def add_documents(self, docs: list[Document]) -> None:
        if not docs:
            return
        self.bm25.extend(docs)
        if self.embed_fn is not None:
            try:
                vecs = self.embed_fn([d.text for d in docs])
                if len(vecs) == len(docs):
                    self._vecs.extend(vecs)
                else:
                    self.embed_fn = None
            except Exception:
                # 向量化失败时自动回退到纯 BM25，保证庭审不中断
                self.embed_fn = None

    def _dense_search(
        self,
        query: str,
        top_k: int,
        predicate: Callable[[Document], bool] | None = None,
    ) -> list[Hit]:
        if self.embed_fn is None or len(self._vecs) != len(self.bm25.docs) or not self._vecs:
            return []
        try:
            raw = self.embed_fn([query])[0]
        except Exception:
            return []
        if np is not None:
            try:
                q_vec = np.asarray(raw, dtype=float)
                q_norm = float(np.linalg.norm(q_vec))
                if q_norm == 0:
                    return []
                mat = np.asarray(self._vecs, dtype=float)
                norms = np.linalg.norm(mat, axis=1)
                sims = np.divide(mat @ q_vec, norms * q_norm, out=np.zeros(len(self._vecs)), where=(norms > 0))
                sims = [float(value) for value in sims]
            except Exception:
                return []
        else:
            # 没有 numpy 时用纯 Python 余弦，保持可选向量不依赖额外安装。
            sims = _cosines([float(value) for value in raw], self._vecs)
        hits: list[Hit] = []
        for idx, sim in enumerate(sims):
            doc = self.bm25.docs[idx]
            if predicate and not predicate(doc):
                continue
            if sim > 0:
                hits.append(Hit(doc.doc_id, round(float(sim), 4), doc.text, doc.meta))
        hits.sort(key=lambda x: x.score, reverse=True)
        return hits[:top_k]

    def search(
        self,
        query: str,
        top_k: int = 5,
        predicate: Callable[[Document], bool] | None = None,
        rrf_k: int = 60,
    ) -> list[Hit]:
        lex_hits = self.bm25.search(query, top_k=max(top_k * 2, 10), predicate=predicate)
        dense_hits = self._dense_search(query, top_k=max(top_k * 2, 10), predicate=predicate)
        if not dense_hits:
            return lex_hits[:top_k]
        # RRF 融合
        scores: dict[str, float] = {}
        by_id: dict[str, Hit] = {}
        for rank, h in enumerate(lex_hits, 1):
            scores[h.doc_id] = scores.get(h.doc_id, 0.0) + 1.0 / (rrf_k + rank)
            by_id[h.doc_id] = h
        for rank, h in enumerate(dense_hits, 1):
            scores[h.doc_id] = scores.get(h.doc_id, 0.0) + 1.0 / (rrf_k + rank)
            by_id.setdefault(h.doc_id, h)
        merged = [
            Hit(doc_id, round(sc, 4), by_id[doc_id].text, by_id[doc_id].meta)
            for doc_id, sc in scores.items()
        ]
        merged.sort(key=lambda x: x.score, reverse=True)
        return merged[:top_k]


def make_openai_embedder(base_url: str, model: str, api_key: str = "", timeout: int = 20) -> Callable[[list[str]], list[list[float]]]:
    """构建兼容 OpenAI /embeddings 的可选向量化函数（复用相同安全校验）。"""
    root = base_url.strip().rstrip("/")
    loc = urlsplit(root)
    loopback = loc.hostname in ("localhost", "127.0.0.1", "::1")
    if loc.scheme != "https" and not (loopback and loc.scheme == "http"):
        raise ValueError("嵌入服务仅支持 HTTPS 或本机回环地址。")
    url = root if root.endswith("/embeddings") else root + "/embeddings"

    def embed(texts: list[str]) -> list[list[float]]:
        headers = {"Content-Type": "application/json"}
        if api_key.strip():
            headers["Authorization"] = "Bearer " + api_key.strip()
        payload = {"model": model.strip(), "input": texts}
        req = Request(url, data=json.dumps(payload, ensure_ascii=False).encode(), headers=headers)
        try:
            with build_opener(NoRedirect(), ProxyHandler({})).open(req, timeout=timeout) as resp:
                decoded = json.loads(resp.read(4 * 1024 * 1024))
            items = sorted(decoded["data"], key=lambda x: x.get("index", 0))
            return [item["embedding"] for item in items]
        except (HTTPError, OSError, KeyError, ValueError, TypeError) as exc:
            raise RuntimeError("向量检索服务暂不可用，已回退为离线 BM25。") from exc

    return embed


def chunk_text(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """按句号/换行边界切分长文本，保留滑动重叠，避免截断关键条款或金额。"""
    text = text.strip()
    if len(text) <= CHUNK_THRESHOLD:
        return [text]
    chunks: list[str] = []
    start = 0
    n = len(text)
    while start < n:
        end = min(start + size, n)
        if end < n:
            cut = max(text.rfind(sep, start + size // 2, end) for sep in ("。", "；", "\n", "！", "？"))
            if cut > start:
                end = cut + 1
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= n:
            break
        start = max(end - overlap, start + 1)
    return chunks


class EvidenceRetriever:
    """案卷长证据动态切片索引，支持开庭构建与真人补证时增量更新。"""

    def __init__(self, embed_fn: Callable[[list[str]], list[list[float]]] | None = None):
        self.index = HybridIndex(embed_fn=embed_fn)
        self.indexed_ids: set[str] = set()
        self.long_evidence_ids: set[str] = set()

    def add_evidence(self, items: Iterable) -> None:
        docs: list[Document] = []
        for ev in items:
            if ev.id in self.indexed_ids:
                continue
            self.indexed_ids.add(ev.id)
            if len(ev.text) > CHUNK_THRESHOLD:
                self.long_evidence_ids.add(ev.id)
            pieces = chunk_text(ev.text)
            for idx, piece in enumerate(pieces, 1):
                chunk_id = f"{ev.id}#{idx}" if len(pieces) > 1 else ev.id
                docs.append(
                    Document(
                        doc_id=chunk_id,
                        text=f"{ev.name} {piece}",
                        meta={
                            "evidence_id": ev.id,
                            "name": ev.name,
                            "side": ev.side,
                            "chunk_index": idx,
                            "total_chunks": len(pieces),
                            "excerpt": piece,
                        },
                    )
                )
        self.index.add_documents(docs)

    def search(self, query: str, top_k: int = 6, only_long: bool = True) -> list[Hit]:
        if only_long and not self.long_evidence_ids:
            return []
        pred = (lambda d: d.meta["evidence_id"] in self.long_evidence_ids) if only_long else None
        return self.index.search(query, top_k=top_k, predicate=pred)


def _load_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


class LawRetriever:
    """法条与司法解释检索器。"""

    def __init__(self, path: Path = LAW_CORPUS_PATH, embed_fn=None):
        self.records: dict[str, dict] = {}
        self.index = HybridIndex(embed_fn=embed_fn)
        docs: list[Document] = []
        for row in _load_jsonl(path):
            code = row["code"]
            self.records[code] = row
            text = f"{row['title']} 第{row['number']}条 {row.get('keywords', '')} {row['summary']}"
            docs.append(Document(doc_id=code, text=text, meta=row))
        self.index.add_documents(docs)

    def search(self, query: str, kind: str = "general", top_k: int = 5) -> list[Hit]:
        allowed_domains = {kind, "procedure"}
        # 严格按案由过滤，避免将民间借贷专属条文误召回至一般民事或著作权案
        hits = self.index.search(
            query,
            top_k=top_k,
            predicate=lambda d: bool(set(d.meta.get("domain", [])) & allowed_domains),
        )
        return hits


class CaseRetriever:
    """脱敏类案裁判要旨检索器，强制排除当前案件 ID 防泄题。"""

    def __init__(self, path: Path = PRECEDENT_CORPUS_PATH, embed_fn=None):
        self.index = HybridIndex(embed_fn=embed_fn)
        docs: list[Document] = []
        for row in _load_jsonl(path):
            text = f"{row['title']} {row.get('issue', '')} {row['rule']}"
            docs.append(Document(doc_id=row["id"], text=text, meta=row))
        self.index.add_documents(docs)

    def search(self, query: str, kind: str = "general", exclude_case_id: str = "", top_k: int = 2) -> list[Hit]:
        def pred(d: Document) -> bool:
            if exclude_case_id and d.meta.get("case_id") == exclude_case_id:
                return False
            domains = set(d.meta.get("domain", []))
            return kind in domains or not domains

        return self.index.search(query, top_k=top_k, predicate=pred)


_DEFAULT_LAW_RETRIEVER: LawRetriever | None = None
_DEFAULT_CASE_RETRIEVER: CaseRetriever | None = None


def get_law_retriever() -> LawRetriever:
    global _DEFAULT_LAW_RETRIEVER
    if _DEFAULT_LAW_RETRIEVER is None:
        _DEFAULT_LAW_RETRIEVER = LawRetriever()
    return _DEFAULT_LAW_RETRIEVER


def get_case_retriever() -> CaseRetriever:
    global _DEFAULT_CASE_RETRIEVER
    if _DEFAULT_CASE_RETRIEVER is None:
        _DEFAULT_CASE_RETRIEVER = CaseRetriever()
    return _DEFAULT_CASE_RETRIEVER


def build_query(case, step: dict, history: list[dict], report: dict) -> str:
    """依据当前回合任务、焦点争点与最近发言构造检索查询。"""
    parts = [case.title, step.get("instruction", "")]
    recent = [e["content"][:220] for e in history[-2:] if e.get("role") != "clerk"]
    parts.extend(recent)
    if not recent:
        parts.append(case.plaintiff[:240])
        parts.append(case.defendant[:240])
    # 补充待核/争议争点标题与问题
    for f in report.get("findings", []):
        if f.get("state") in ("conflict", "missing", "pending"):
            parts.append(f"{f['title']} {f['question']}")
    return " ".join(p for p in parts if p)


def retrieve_for_turn(
    case,
    step: dict,
    history: list[dict],
    report: dict,
    evidence_retriever: EvidenceRetriever | None = None,
    exclude_case_id: str = "",
    top_laws: int = 5,
    top_chunks: int = 6,
    top_cases: int = 2,
) -> dict:
    """为当前庭审回合执行三源 RAG 检索，返回可溯源的结构化检索包。"""
    query = build_query(case, step, history, report)
    law_ret = get_law_retriever()
    case_ret = get_case_retriever()

    law_hits = law_ret.search(query, kind=case.kind, top_k=top_laws)
    ev_hits = evidence_retriever.search(query, top_k=top_chunks, only_long=True) if evidence_retriever else []
    # 类案要旨仅向律师与法官提供，当事人不接收法理类案
    include_cases = step.get("role") in ("judge", "p_lawyer", "d_lawyer")
    case_hits = case_ret.search(query, kind=case.kind, exclude_case_id=exclude_case_id, top_k=top_cases) if include_cases else []

    return {
        "mode": law_ret.index.mode,
        "query": query[:240],
        "laws": [
            {"code": h.doc_id, "title": h.meta["title"], "number": h.meta["number"],
             "summary": h.meta["summary"], "score": h.score}
            for h in law_hits
        ],
        "evidence_chunks": [
            {"chunk_id": h.doc_id, "evidence_id": h.meta["evidence_id"], "name": h.meta["name"],
             "excerpt": h.meta["excerpt"], "score": h.score}
            for h in ev_hits
        ],
        "cases": [
            {"id": h.doc_id, "title": h.meta["title"], "rule": h.meta["rule"], "score": h.score}
            for h in case_hits
        ],
    }
