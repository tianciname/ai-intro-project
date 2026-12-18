"""零依赖离线 RAG 检索引擎与评测器（对齐原项目 court/rag.py 并提供同义词扩展、精排与长证据切片）。"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import date
import json
import math
import re
from typing import Callable, Iterable
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .reranker import (
    expand_legal_query,
    extract_exact_citations,
    rerank_law_hits,
)

try:
    import jieba  # type: ignore
except ImportError:
    jieba = None

try:
    import numpy as np  # type: ignore
except ImportError:
    np = None


CHUNK_THRESHOLD = 800
CHUNK_SIZE = 420
CHUNK_OVERLAP = 80
CACHE_MAX_SIZE = 256

_TOKEN_RE = re.compile(r"[a-zA-Z0-9_]+|[\u4e00-\u9fff]+")
_STOPWORDS = frozenset("的了是在我和有不人都一个上也很到说要去你会着没有看自己这那什么把被及与和或等之于以为因由对将从就而但若如".strip())

COUNTER_CUES = {
    "loan": "抗辩 未实际交付 清偿旧债 其他债务 合同无效 利率上限 LPR 四倍 无息 诉讼时效 孤证 存疑证据 砍头息 复利 抵销 夫妻共同债务 保证期间",
    "copyright": "合理使用 法定例外 许可使用合同 授权 相反证明 孤证 存疑证据 委托作品 职务作品 水印 公之于众",
    "general": "违约金过高 适当减少 减损义务 防止损失扩大 诉讼时效 孤证 存疑证据 抗辩 先履行 推定未变更 抵销 格式条款 举证妨碍 鉴定",
}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def tokenize(text: str) -> list[str]:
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
        chars = [c for c in seg if c not in _STOPWORDS]
        tokens.extend(chars)
        if len(seg) >= 2:
            tokens.extend(seg[i : i + 2] for i in range(len(seg) - 1))
    return tokens


def _parse_iso_date(value: str) -> date | None:
    if not value or not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None


def verify_temporal_validity(law_meta: dict, case_date: str = "") -> dict:
    eff_str = law_meta.get("effective_from", "")
    eff = _parse_iso_date(eff_str)
    cd = _parse_iso_date(case_date)
    if not eff:
        return {
            "effective_from": "",
            "temporal_status": "unverified",
            "temporal_note": "该条文未标注施行日期，请人工核对适用版本。",
        }
    if not cd:
        return {
            "effective_from": eff_str,
            "temporal_status": "unverified",
            "temporal_note": f"案卷未提取到明确案发日期，请核对是否适用 {eff_str} 施行版本。",
        }
    if cd < eff:
        return {
            "effective_from": eff_str,
            "temporal_status": "retroactivity_check",
            "temporal_note": (
                f"注意：案卷最早日期（{case_date}）早于{law_meta.get('title', '该法条')}现行版本施行日（{eff_str}），"
                "请核对旧法适用或时间效力司法解释衔接规则。"
            ),
        }
    return {
        "effective_from": eff_str,
        "temporal_status": "valid",
        "temporal_note": f"案卷时间（{case_date}）不早于施行日（{eff_str}），时间效力匹配。",
    }


def resolve_version_window(title: str, versions_map: dict, when: str | date | None = None) -> dict:
    """精确匹配（优先全称再最长别名）核对条文适用版本窗口。"""
    matched_name = None
    if title in versions_map:
        matched_name = title
    else:
        best_len = -1
        for name in versions_map:
            for alias in {name, name.replace("司法解释", "")}:
                if alias and (alias == title or alias in title or title in alias):
                    if len(alias) > best_len:
                        matched_name = name
                        best_len = len(alias)
    rows = sorted(versions_map.get(matched_name, []), key=lambda r: r["from"], reverse=True) if matched_name else []
    if not rows:
        return {"source": title, "status": "unknown", "version": "", "effective_from": None}
    latest = rows[0]
    if when is None or when == "":
        return {"source": matched_name, "status": "unknown", "version": latest["version"], "effective_from": latest["from"]}
    day = when if isinstance(when, date) else date.fromisoformat(str(when)[:10])
    for idx, row in enumerate(rows):
        start = date.fromisoformat(row["from"])
        end = date.fromisoformat(row["to"]) if row.get("to") else None
        if day >= start and (end is None or day < end):
            return {
                "source": matched_name,
                "status": "current" if idx == 0 else "superseded",
                "version": row["version"],
                "effective_from": row["from"],
            }
    earliest = rows[-1]
    return {"source": matched_name, "status": "not_yet", "version": earliest["version"], "effective_from": earliest["from"]}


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

    def search(self, query: str, top_k: int = 5, predicate: Callable[[Document], bool] | None = None) -> list[Hit]:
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
                if len(vecs) == len(docs) and all(isinstance(v, (list, tuple)) and len(v) > 0 for v in vecs):
                    self._vecs.extend([list(map(float, v)) for v in vecs])
                else:
                    self.embed_fn = None
            except Exception:
                self.embed_fn = None

    def _dense_search(self, query: str, top_k: int, predicate: Callable[[Document], bool] | None = None) -> list[Hit]:
        if self.embed_fn is None or len(self._vecs) != len(self.bm25.docs) or not self._vecs:
            return []
        try:
            raw = self.embed_fn([query])[0]
        except Exception:
            return []
        if not raw or len(raw) != len(self._vecs[0]):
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
        scores: dict[str, float] = {}
        by_id: dict[str, Hit] = {}
        for rank, h in enumerate(lex_hits, 1):
            scores[h.doc_id] = scores.get(h.doc_id, 0.0) + 1.0 / (rrf_k + rank)
            by_id[h.doc_id] = h
        for rank, h in enumerate(dense_hits, 1):
            scores[h.doc_id] = scores.get(h.doc_id, 0.0) + 1.0 / (rrf_k + rank)
            by_id.setdefault(h.doc_id, h)
        merged = [Hit(doc_id, round(sc, 4), by_id[doc_id].text, by_id[doc_id].meta) for doc_id, sc in scores.items()]
        merged.sort(key=lambda x: x.score, reverse=True)
        return merged[:top_k]


def chunk_text(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """按句号/分号/换行边界切分长材料文本，保留滑动重叠。"""
    text = text.strip()
    if len(text) <= CHUNK_THRESHOLD:
        return [text] if text else []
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


class StandaloneEvidenceRetriever:
    """长证据动态滑窗切片检索器（与原项目 court/rag.py EvidenceRetriever 对齐）。"""

    def __init__(self, embed_fn: Callable[[list[str]], list[list[float]]] | None = None):
        self.index = HybridIndex(embed_fn=embed_fn)
        self.indexed_ids: set[str] = set()
        self.long_evidence_ids: set[str] = set()

    def add_evidence(self, items: Iterable[dict]) -> None:
        docs: list[Document] = []
        for ev in items:
            ev_id = ev["id"] if isinstance(ev, dict) else ev.id
            ev_name = ev["name"] if isinstance(ev, dict) else ev.name
            ev_side = ev["side"] if isinstance(ev, dict) else ev.side
            ev_text = ev["text"] if isinstance(ev, dict) else ev.text
            if ev_id in self.indexed_ids:
                continue
            self.indexed_ids.add(ev_id)
            if len(ev_text) > CHUNK_THRESHOLD:
                self.long_evidence_ids.add(ev_id)
            pieces = chunk_text(ev_text)
            for idx, piece in enumerate(pieces, 1):
                chunk_id = f"{ev_id}#{idx}" if len(pieces) > 1 else ev_id
                docs.append(
                    Document(
                        doc_id=chunk_id,
                        text=f"{ev_name} {piece}",
                        meta={
                            "evidence_id": ev_id,
                            "name": ev_name,
                            "side": ev_side,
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


def make_openai_embedder(base_url: str, model: str, api_key: str = "", timeout: int = 20) -> Callable[[list[str]], list[list[float]]]:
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
            with build_opener(_NoRedirect(), ProxyHandler({})).open(req, timeout=timeout) as resp:
                decoded = json.loads(resp.read(4 * 1024 * 1024))
            items = sorted(decoded["data"], key=lambda x: x.get("index", 0))
            return [item["embedding"] for item in items]
        except (HTTPError, OSError, KeyError, ValueError, TypeError) as exc:
            raise RuntimeError("向量检索服务暂不可用，已回退为离线 BM25。") from exc

    return embed


class StandaloneLawRetriever:
    def __init__(self, rows: list[dict], embed_fn=None, *, expand_synonyms: bool = True, rerank: bool = True):
        self.records: dict[str, dict] = {}
        self.index = HybridIndex(embed_fn=embed_fn)
        self.expand_synonyms = expand_synonyms
        self.rerank = rerank
        self._cache: OrderedDict[tuple, list[Hit]] = OrderedDict()
        self.add_rows(rows)

    def add_rows(self, rows: list[dict]) -> int:
        docs: list[Document] = []
        added = 0
        for row in rows:
            code = row["code"]
            if code in self.records:
                continue
            self.records[code] = row
            text = f"{row['title']} 第{row['number']}条 {row.get('keywords', '')} {row['summary']}"
            docs.append(Document(doc_id=code, text=text, meta=row))
            added += 1
        if docs:
            self.index.add_documents(docs)
            self._cache.clear()
        return added

    def search(self, query: str, kind: str = "general", top_k: int = 5) -> list[Hit]:
        eff_query = expand_legal_query(query) if self.expand_synonyms else query
        cache_key = ("primary", self.index.mode, self.rerank, kind, eff_query, top_k)
        if cache_key in self._cache:
            self._cache.move_to_end(cache_key)
            return list(self._cache[cache_key])
        allowed_domains = {kind, "procedure"}
        pool_k = max(top_k * 4, 24) if self.rerank else top_k
        raw_hits = self.index.search(
            eff_query,
            top_k=pool_k,
            predicate=lambda d: bool(set(d.meta.get("domain", [])) & allowed_domains),
        )
        if self.rerank:
            hits = rerank_law_hits(
                eff_query,
                raw_hits,
                self.records,
                tokenize,
                kind=kind,
                top_k=top_k,
                hit_factory=Hit,
            )
        else:
            hits = raw_hits[:top_k]
        self._cache[cache_key] = list(hits)
        if len(self._cache) > CACHE_MAX_SIZE:
            self._cache.popitem(last=False)
        return hits

    def search_adversarial(
        self,
        query: str,
        primary_hits: list[Hit],
        kind: str = "general",
        role: str = "judge",
        top_k: int = 3,
    ) -> list[Hit]:
        primary_codes = {h.doc_id for h in primary_hits}
        allowed_domains = {kind, "procedure"}
        candidates: dict[str, tuple[float, str]] = {}

        for rank, hit in enumerate(primary_hits[:3], 1):
            for ccode in hit.meta.get("counter_codes", []):
                if ccode in primary_codes or ccode not in self.records:
                    continue
                rec = self.records[ccode]
                if not (set(rec.get("domain", [])) & allowed_domains):
                    continue
                boost = round(1.0 / rank + 0.5 * rec.get("authority_score", 0.9), 4)
                prev = candidates.get(ccode)
                reason = f"针对 {hit.doc_id}（{hit.meta['title']} 第{hit.meta['number']}条）的对抗/例外条文"
                if prev is None or boost > prev[0]:
                    candidates[ccode] = (boost, reason)

        target_stance = "claim" if role == "d_lawyer" else "defense"
        eff_query = expand_legal_query(query) if self.expand_synonyms else query
        adv_query = f"{eff_query} {COUNTER_CUES.get(kind, COUNTER_CUES['general'])}"
        lex_hits = self.index.search(
            adv_query,
            top_k=top_k * 2,
            predicate=lambda d: (
                d.doc_id not in primary_codes
                and bool(set(d.meta.get("domain", [])) & allowed_domains)
                and d.meta.get("stance") in (target_stance, "defense")
            ),
        )
        for hit in lex_hits:
            if hit.doc_id not in candidates:
                candidates[hit.doc_id] = (
                    round(hit.score * 0.15, 4),
                    "基于案情抗辩线索检索的潜在反驳/限制依据",
                )

        ordered = sorted(candidates.items(), key=lambda kv: kv[1][0], reverse=True)[:top_k]
        result: list[Hit] = []
        for code, (score, reason) in ordered:
            rec = dict(self.records[code])
            rec["counter_reason"] = reason
            result.append(Hit(code, score, rec["summary"], rec))
        return result


class StandaloneCaseRetriever:
    def __init__(self, rows: list[dict], embed_fn=None, *, expand_synonyms: bool = True):
        self.index = HybridIndex(embed_fn=embed_fn)
        self.expand_synonyms = expand_synonyms
        docs: list[Document] = []
        for row in rows:
            text = f"{row['title']} {row.get('issue', '')} {row['rule']}"
            docs.append(Document(doc_id=row["id"], text=text, meta=row))
        self.index.add_documents(docs)

    def search(self, query: str, kind: str = "general", exclude_case_id: str = "", top_k: int = 2) -> list[Hit]:
        eff_query = expand_legal_query(query) if self.expand_synonyms else query

        def pred(d: Document) -> bool:
            if exclude_case_id and d.meta.get("case_id") == exclude_case_id:
                return False
            domains = set(d.meta.get("domain", []))
            return kind in domains or not domains

        return self.index.search(eff_query, top_k=top_k, predicate=pred)


def evaluate_queries(retriever, queries: list[dict], top_k: int = 5) -> dict:
    hits_at_k = 0
    reciprocal_rank = 0.0
    details = []
    for item in queries:
        kind = item["kind"]
        query = item["query"]
        expected = set(item["expected"])
        codes = [h.doc_id for h in retriever.search(query, kind=kind, top_k=top_k)]
        rank = next((idx for idx, code in enumerate(codes, 1) if code in expected), None)
        if rank is not None:
            hits_at_k += 1
            reciprocal_rank += 1.0 / rank
        details.append({"kind": kind, "query": query, "expected": sorted(expected), "top": codes, "rank": rank})
    total = max(1, len(queries))
    return {
        "mode": retriever.index.mode,
        "total": len(queries),
        "recall_at_k": round(hits_at_k / total, 4),
        "mrr": round(reciprocal_rank / total, 4),
        "details": details,
    }
