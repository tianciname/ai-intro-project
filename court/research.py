"""Read-only retrieval over the current docket and public legal sources."""
from collections import Counter
from datetime import date, datetime, timezone
from hashlib import sha256
from html import unescape
import json
import math
import os
import re
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener

from pymongo.errors import PyMongoError
from redis.exceptions import RedisError

from .law import LAWS, TOPICS
from .model import NoRedirect
from .storage import StorageUnavailable, cache, documents

SOURCES = ("flk.npc.gov.cn", "court.gov.cn", "gov.cn")


def words(text):
    tokens = re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", text.lower())
    return [token for span in tokens for token in (
        [span] if span.isascii() or len(span) == 1
        else [span[i:i + 2] for i in range(len(span) - 1)]
    )]


def search_docket(case, query, topic=None, limit=6):
    """Return original bounded excerpts, never text from another case or private strategy."""
    from .evidence_policy import public_case
    case = public_case(case)
    terms = set(words(query))
    documents = []
    for evidence in case.evidence:
        for offset in range(0, len(evidence.text), 420):
            excerpt = evidence.text[max(0, offset - 30):offset + 420]
            counts = Counter(words(evidence.name + " " + excerpt))
            documents.append((evidence, max(0, offset - 30), excerpt, counts))
    frequency = Counter(term for *_, counts in documents for term in terms & counts.keys())
    ranked = []
    for evidence, offset, excerpt, counts in documents:
        weight = sum(math.log1p(len(documents) / (1 + frequency[term])) * min(counts[term], 3)
                     for term in terms & counts.keys())
        if topic and topic in evidence.topics:
            weight += 3
        if weight:
            ranked.append((weight, evidence.id, offset, excerpt, evidence))
    return [
        {"id": e.id, "name": e.name, "source": e.source, "offset": offset, "excerpt": excerpt, "side": e.side}
        for _, _, offset, excerpt, e in sorted(ranked, key=lambda item: (-item[0], item[1], item[2]))[:limit]
    ]


def local_laws(topic):
    entry = TOPICS.get(topic)
    return [{"id": key, **LAWS[key]} for key in entry.laws] if entry else []


def compare_version(occurred, effective, ends=None):
    if not occurred or not effective:
        return "待核对施行时间"
    when, begins = date.fromisoformat(occurred), date.fromisoformat(effective)
    expiry = date.fromisoformat(ends) if ends else None
    if expiry and expiry <= begins:
        raise ValueError("失效日期必须晚于施行日期。")
    if when < begins or expiry and when >= expiry:
        return "案件日期不在所填版本的施行区间"
    return "案件日期落在所填区间，适用规则仍需核查"


def public_search(query):
    token = os.getenv("COURT_BRAVE_KEY")
    if not token:
        raise ValueError("未配置公开法律资料检索服务。")
    key = "court:public-search:" + sha256(query.encode()).hexdigest()
    redis = cache()
    if redis:
        try:
            raw = redis.get(key)
            if raw:
                return json.loads(raw)
        except RedisError:
            pass
    result = {}
    scope = " OR ".join("site:" + domain for domain in SOURCES)
    for direction, hint in (("support", "法律依据 适用 支持"), ("against", "反驳 例外 限制 不适用")):
        parameters = urlencode({"q": f"{query} {hint} ({scope})", "count": 8, "search_lang": "zh-hans",
                                "text_decorations": "false"})
        req = Request("https://api.search.brave.com/res/v1/web/search?" + parameters,
                      headers={"X-Subscription-Token": token, "Accept": "application/json"})
        try:
            with build_opener(NoRedirect()).open(req, timeout=12) as response:
                body = json.loads(response.read(500_000))
        except (OSError, ValueError):
            raise ValueError("公开法律资料检索暂时不可用。") from None
        hits = []
        seen = set()
        for row in body.get("web", {}).get("results", []):
            url = str(row.get("url", ""))
            parsed = urlsplit(url)
            host = parsed.hostname or ""
            if parsed.scheme != "https" or url in seen or not any(
                host == allowed or host.endswith("." + allowed) for allowed in SOURCES
            ):
                continue
            seen.add(url)
            clean = lambda value: unescape(re.sub(r"<[^>]+>", "", str(value)))
            hits.append({"title": clean(row.get("title", "")), "url": url,
                         "snippet": clean(row.get("description", "")), "version": "待核验"})
        result[direction] = hits
    result["retrieved_at"] = datetime.now(timezone.utc).isoformat()
    if redis:
        try:
            redis.setex(key, 1800, json.dumps(result, ensure_ascii=False))
        except RedisError:
            pass
    return result


def _records():
    return documents().research_records


def archive(case_id, query, result):
    """把一次公开检索连同来源链接存证。Mongo 不可用时只跳过存证，不影响检索结果。"""
    try:
        row = _records().insert_one({
            "case_id": case_id, "query": query, "provider": "brave",
            "retrieved_at": result.get("retrieved_at") or datetime.now(timezone.utc).isoformat(),
            "support": result.get("support", []), "against": result.get("against", []),
            "checks": [],
        })
        return str(row.inserted_id)
    except (StorageUnavailable, PyMongoError):
        return ""


def list_research(case_id, limit=20):
    try:
        limit = max(1, min(int(limit), 50))
    except (TypeError, ValueError):
        limit = 20
    fields = ("query", "retrieved_at", "provider", "support", "against", "checks")
    try:
        rows = _records().find({"case_id": case_id}).sort("retrieved_at", -1).limit(limit)
        return [{"id": str(row["_id"])} | {key: row.get(key) for key in fields} for row in rows]
    except (StorageUnavailable, PyMongoError):
        return []


def _probe(url):
    """只做可达性检查：先 HEAD，被拒时用最小 GET 复核。"""
    for method in ("HEAD", "GET"):
        try:
            request = Request(url, method=method, headers={"User-Agent": "tingsong-source-check/1"})
            with build_opener().open(request, timeout=6) as response:
                return int(response.status), True
        except HTTPError as exc:
            if method == "HEAD" and exc.code in (403, 405, 501):
                continue
            return int(exc.code), False
        except (OSError, ValueError):
            if method == "HEAD":
                continue
            return 0, False
    return 0, False


def check_source(case_id, record_id, url):
    """复查单条来源是否仍可打开，并把结果写回存证记录。"""
    from bson import ObjectId

    if not ObjectId.is_valid(record_id):
        raise LookupError(record_id)
    row = _records().find_one({"_id": ObjectId(record_id), "case_id": case_id})
    if row is None:
        raise LookupError(record_id)
    known = {hit.get("url") for hit in (row.get("support", []) + row.get("against", []))}
    if url not in known:
        raise ValueError("只能复查该次检索记录中已有的来源链接。")
    status, reachable = _probe(url)
    entry = {"url": url, "status": status, "reachable": reachable,
             "checked_at": datetime.now(timezone.utc).isoformat()}
    _records().update_one({"_id": row["_id"]}, {"$push": {"checks": entry}})
    return entry
