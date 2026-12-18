"""轻量混合检索（RAG）模块：支持零依赖离线 BM25 与可选向量检索的 RRF 融合。

设计原则：
1. 默认离线零外部服务依赖：内置中文字符二元组 + 词法 BM25（若环境装有 jieba 自动启用分词）。
2. 可选语义增强：支持传入兼容 OpenAI /embeddings 的配置或自定义嵌入函数，用 numpy 余弦相似度 + RRF 融合。
3. 时间感知法条核验：结合 reading.extract_dates 提取的案发时间，自动校验法条施行日期并标注溯及力提示。
4. 对抗式双路检索：在律师与法官回合同步检索支持依据与潜在反驳依据（counter_laws），降低立场与确认偏差。
5. 严格防泄露：类案检索强制按 exclude_case_id 过滤，绝不将当前案卷原判或目标答案混入角色上下文。
6. 动态案卷切片与查询缓存：仅对长证据（> CHUNK_THRESHOLD 字）滑窗切片，支持补证增量入库与同查询缓存去重。
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import date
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
from .reading import extract_dates

ROOT = Path(__file__).resolve().parents[1]
LAW_CORPUS_PATH = ROOT / "data" / "law_corpus.jsonl"
PRECEDENT_CORPUS_PATH = ROOT / "data" / "case_precedents.jsonl"

CHUNK_THRESHOLD = 800
CHUNK_SIZE = 420
CHUNK_OVERLAP = 80
CACHE_MAX_SIZE = 256

_TOKEN_RE = re.compile(r"[a-zA-Z0-9_]+|[\u4e00-\u9fff]+")
_STOPWORDS = frozenset("的了是在我和有不人都一个上也很到说要去你会着没有看自己这那什么把被及与和或等之于以为因由对将从就而但若如".strip())

COUNTER_CUES = {
    "loan": "抗辩 未实际交付 清偿旧债 其他债务 合同无效 利率上限 LPR 四倍 无息 诉讼时效 孤证 存疑证据",
    "copyright": "合理使用 法定例外 许可使用合同 授权 相反证明 孤证 存疑证据",
    "general": "违约金过高 适当减少 减损义务 防止损失扩大 诉讼时效 孤证 存疑证据 抗辩",
}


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


def earliest_case_date(case) -> str:
    """从案卷陈述与证据中提取最早的有效日期（ISO 格式），未提取到返回空字符串。"""
    entries = extract_dates(case)
    if not entries:
        return ""
    return entries[0]["date"]


def verify_temporal_validity(law_meta: dict, case_date: str = "") -> dict:
    """时间感知法条效力核验：比对案发最早日期与法条施行日期。"""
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
    """法条与司法解释检索器：支持缓存、时间效力核验与对抗式双路检索。"""

    def __init__(self, path: Path = LAW_CORPUS_PATH, embed_fn=None):
        self.records: dict[str, dict] = {}
        self.index = HybridIndex(embed_fn=embed_fn)
        self._cache: OrderedDict[tuple, list[Hit]] = OrderedDict()
        docs: list[Document] = []
        for row in _load_jsonl(path):
            code = row["code"]
            self.records[code] = row
            text = f"{row['title']} 第{row['number']}条 {row.get('keywords', '')} {row['summary']}"
            docs.append(Document(doc_id=code, text=text, meta=row))
        self.index.add_documents(docs)

    def _cache_get(self, key: tuple) -> list[Hit] | None:
        if key in self._cache:
            self._cache.move_to_end(key)
            return list(self._cache[key])
        return None

    def _cache_put(self, key: tuple, hits: list[Hit]) -> None:
        self._cache[key] = list(hits)
        self._cache.move_to_end(key)
        while len(self._cache) > CACHE_MAX_SIZE:
            self._cache.popitem(last=False)

    def search(self, query: str, kind: str = "general", top_k: int = 5) -> list[Hit]:
        cache_key = ("primary", self.index.mode, kind, query, top_k)
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached
        allowed_domains = {kind, "procedure"}
        hits = self.index.search(
            query,
            top_k=top_k,
            predicate=lambda d: bool(set(d.meta.get("domain", [])) & allowed_domains),
        )
        self._cache_put(cache_key, hits)
        return hits

    def search_adversarial(
        self,
        query: str,
        primary_hits: list[Hit],
        kind: str = "general",
        role: str = "judge",
        top_k: int = 3,
    ) -> list[Hit]:
        """对抗式反驳检索：结合法条对抗图谱（counter_codes）与反向抗辩查询，召回与主流观点相反的条文。"""
        primary_codes = {h.doc_id for h in primary_hits}
        allowed_domains = {kind, "procedure"}
        candidates: dict[str, tuple[float, str]] = {}

        # 1. 结构化法条对抗图谱召回（精准配对，如 C577 -> C585/C591，C667 -> L15/L16，A10 -> A24）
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

        # 2. 语义/词法对抗路检索：优先检索相反立场（如抗辩/例外条款）
        target_stance = "claim" if role == "d_lawyer" else "defense"
        adv_query = f"{query} {COUNTER_CUES.get(kind, COUNTER_CUES['general'])}"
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
    for f in report.get("findings", []):
        if f.get("state") in ("conflict", "missing", "pending"):
            parts.append(f"{f['title']} {f['question']}")
    return " ".join(p for p in parts if p)


def _format_law_hit(hit: Hit, case_date: str, retrieval_role: str = "support") -> dict:
    temporal = verify_temporal_validity(hit.meta, case_date)
    item = {
        "code": hit.doc_id,
        "title": hit.meta["title"],
        "number": hit.meta["number"],
        "version": hit.meta.get("version", ""),
        "authority_level": hit.meta.get("authority_level", "法律/司法解释"),
        "authority_score": hit.meta.get("authority_score", 0.9),
        "summary": hit.meta["summary"],
        "score": hit.score,
        "retrieval_role": retrieval_role,
        **temporal,
    }
    if hit.meta.get("counter_reason"):
        item["counter_reason"] = hit.meta["counter_reason"]
    return item


def retrieve_for_turn(
    case,
    step: dict,
    history: list[dict],
    report: dict,
    evidence_retriever: EvidenceRetriever | None = None,
    exclude_case_id: str = "",
    top_laws: int = 5,
    top_counter: int = 3,
    top_chunks: int = 6,
    top_cases: int = 2,
) -> dict:
    """为当前庭审回合执行三源 + 时间核验 + 对抗式双路 RAG 检索。"""
    from .evidence_policy import public_case
    case = public_case(case)
    query = build_query(case, step, history, report)
    case_date = earliest_case_date(case)
    law_ret = get_law_retriever()
    case_ret = get_case_retriever()
    role = step.get("role", "judge")

    cache_key = ("primary", law_ret.index.mode, case.kind, query, top_laws)
    cache_hit = cache_key in law_ret._cache

    law_hits = law_ret.search(query, kind=case.kind, top_k=top_laws)
    analytical_role = role in ("judge", "p_lawyer", "d_lawyer")
    counter_hits = (
        law_ret.search_adversarial(query, law_hits, kind=case.kind, role=role, top_k=top_counter)
        if analytical_role
        else []
    )
    ev_hits = evidence_retriever.search(query, top_k=top_chunks, only_long=True) if evidence_retriever else []
    allowed_ids = {e.id for e in case.evidence}
    ev_hits = [hit for hit in ev_hits if hit.meta.get("evidence_id") in allowed_ids]
    case_hits = case_ret.search(query, kind=case.kind, exclude_case_id=exclude_case_id, top_k=top_cases) if analytical_role else []

    laws = [_format_law_hit(h, case_date, "support") for h in law_hits]
    counter_laws = [_format_law_hit(h, case_date, "counter") for h in counter_hits]

    temporal_warnings = list(
        dict.fromkeys(
            x["temporal_note"]
            for x in (laws + counter_laws)
            if x["temporal_status"] == "retroactivity_check"
        )
    )

    return {
        "mode": law_ret.index.mode,
        "cache_hit": cache_hit,
        "case_date": case_date,
        "query": query[:240],
        "laws": laws,
        "counter_laws": counter_laws,
        "temporal_warnings": temporal_warnings,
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
