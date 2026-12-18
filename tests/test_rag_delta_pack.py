"""听讼 RAG 增量包完整测试：数据结构、无冲突去重、时间效力、同义词检索、对抗召回与零源码修改挂接验证。"""

from __future__ import annotations

from datetime import date
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

PACK_ROOT = Path(__file__).resolve().parents[1]
if str(PACK_ROOT) not in sys.path:
    sys.path.insert(0, str(PACK_ROOT))

from rag_pack.embed_cache import EmbeddingCache, wrap_embedder_with_cache  # noqa: E402
from rag_pack.loader import load_base_corpus, load_delta_pack, load_project_dockets, merge_corpora  # noqa: E402
from rag_pack.overlay import apply_overlay  # noqa: E402
from rag_pack.reranker import extract_exact_citations  # noqa: E402
from rag_pack.standalone_rag import (  # noqa: E402
    Document,
    HybridIndex,
    StandaloneCaseRetriever,
    StandaloneEvidenceRetriever,
    StandaloneLawRetriever,
    evaluate_queries,
    expand_legal_query,
    resolve_version_window,
    verify_temporal_validity,
)


def _find_base_zip_or_dir() -> Path | None:
    candidates = [
        PACK_ROOT if (PACK_ROOT / "court" / "rag.py").is_file() and (PACK_ROOT / "data" / "law_corpus.jsonl").is_file() else None,
        PACK_ROOT / "ai-intro-project-main",
        PACK_ROOT / "ai-intro-project-main.zip",
        Path(
            r"C:\Users\24247\.gemini\antigravity\brain\3f695f4b-093e-4800-a307-fd6bd756d48f\.user_uploaded\media_1797573532957_831be492.zip"
        ),
    ]
    for cand in candidates:
        if cand is not None and cand.exists():
            return cand
    return None


def _dir_hashes(root: Path) -> dict[str, str]:
    hashes = {}
    for p in sorted(root.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            hashes[str(p.relative_to(root))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return hashes


class DeltaPackTest(unittest.TestCase):
    def setUp(self) -> None:
        self.delta = load_delta_pack()
        base_path = _find_base_zip_or_dir()
        self.base = load_base_corpus(base_path) if base_path else None
        self.merged = merge_corpora(self.base, self.delta)

    def test_schema_no_collisions_and_referential_integrity(self):
        self.assertGreaterEqual(len(self.delta["laws"]), 130)
        self.assertGreaterEqual(len(self.delta["cases"]), 20)

        if self.base:
            base_codes = {r["code"] for r in self.base["laws"]}
            delta_codes = {r["code"] for r in self.delta["laws"]}
            self.assertEqual(base_codes & delta_codes, set(), "增量法条不应覆盖原项目法条编号")

            base_case_ids = {r["id"] for r in self.base["cases"]}
            delta_case_ids = {r["id"] for r in self.delta["cases"]}
            self.assertEqual(base_case_ids & delta_case_ids, set(), "增量类案不应覆盖原项目类案编号")

        all_codes = {r["code"] for r in self.merged["laws"]}
        for row in self.delta["laws"]:
            if row["code"].startswith("L"):
                self.assertEqual(row["domain"], ["loan"])
            for target in row.get("counter_codes", []):
                self.assertIn(target, all_codes, f"{row['code']} 的 counter_codes 引用了不存在的条文 {target}")
            win = resolve_version_window(row["title"], self.merged["versions"], date(2026, 10, 1))
            self.assertNotEqual(win["status"], "unknown", f"{row['code']} 缺少版本窗口映射")

    def test_precedents_anti_leakage(self):
        forbidden_tokens = ("BJ23", "DS25", "DH24", "SM24", "LU25", "QH01", "QH02", "SD01", "218号")
        for row in self.delta["cases"]:
            self.assertEqual(row["case_id"], "")
            joined = row["title"] + row["rule"]
            for tok in forbidden_tokens:
                self.assertNotIn(tok, joined)

    def test_temporal_versions_and_longest_source_match(self):
        versions = self.merged["versions"]
        old_zz = resolve_version_window("著作权民事纠纷司法解释", versions, date(2023, 2, 24))
        cur_zz = resolve_version_window("著作权民事纠纷司法解释", versions, date(2026, 10, 1))
        self.assertEqual(old_zz["status"], "superseded")
        self.assertIn("2020", old_zz["version"])
        self.assertEqual(cur_zz["status"], "current")
        self.assertIn("2026", cur_zz["version"])

        sj_win = resolve_version_window("民法典时间效力规定", versions, date(2024, 1, 1))
        self.assertEqual(sj_win["source"], "民法典时间效力规定")
        self.assertIn("法释〔2020〕15号", sj_win["version"])

        dz_win = resolve_version_window("电子签名法", versions, date(2025, 1, 1))
        self.assertEqual(dz_win["status"], "current")
        self.assertIn("2019", dz_win["version"])

        ht65 = next(r for r in self.delta["laws"] if r["code"] == "HT65")
        warn = verify_temporal_validity(ht65, "2022-06-23")
        ok = verify_temporal_validity(ht65, "2024-01-05")
        self.assertEqual(warn["temporal_status"], "retroactivity_check")
        self.assertEqual(ok["temporal_status"], "valid")

    def test_retrieval_benchmarks_colloquial_and_adversarial(self):
        law_ret = StandaloneLawRetriever(self.merged["laws"], expand_synonyms=True)
        bench = self.delta["benchmark"]

        if self.base:
            base_res = evaluate_queries(law_ret, bench["baseline_queries"], top_k=5)
            self.assertEqual(base_res["recall_at_k"], 1.0)
            self.assertEqual(base_res["mrr"], 1.0)

        delta_res = evaluate_queries(law_ret, bench["delta_queries"], top_k=5)
        self.assertEqual(delta_res["recall_at_k"], 1.0)
        self.assertGreaterEqual(delta_res["mrr"], 0.95)

        no_syn_ret = StandaloneLawRetriever(self.merged["laws"], expand_synonyms=False)
        col_no = evaluate_queries(no_syn_ret, bench["colloquial_queries"], top_k=5)
        col_yes = evaluate_queries(law_ret, bench["colloquial_queries"], top_k=5)
        self.assertEqual(col_yes["recall_at_k"], 1.0)
        self.assertGreaterEqual(col_yes["mrr"], col_no["mrr"])
        self.assertIn("夫妻共同债务", expand_legal_query("老公借钱老婆不知道"))

        gen_hits = law_ret.search("违约金过分高于实际损失请求适当减少", kind="general", top_k=5)
        gen_codes = [h.doc_id for h in gen_hits]
        self.assertIn("C585", gen_codes)
        self.assertFalse(any(c.startswith("L") for c in gen_codes))

        primary = law_ret.search("借据载明本金及违约责任", kind="loan", top_k=3)
        adv = law_ret.search_adversarial("预先在本金中扣除利息 砍头息", primary, kind="loan", role="judge", top_k=3)
        self.assertTrue(adv)

        case_ret = StandaloneCaseRetriever(self.merged["cases"])
        c_hits = case_ret.search("图片水印与单方权利声明能否证明著作权归属", kind="copyright", top_k=2)
        self.assertTrue(any(h.doc_id == "PRE15" for h in c_hits))

    def test_long_evidence_chunking_and_project_dockets_loader(self):
        long_text = ("普通合同背景描述。" * 75) + "特别条款：逾期交付按日千分之一计付违约金。" + ("送达地址附则。" * 45)
        self.assertGreater(len(long_text), 800)
        ev_ret = StandaloneEvidenceRetriever()
        ev_ret.add_evidence([{"id": "E01", "name": "采购合同", "side": "p", "text": long_text}])
        self.assertIn("E01", ev_ret.long_evidence_ids)
        hits = ev_ret.search("逾期交付 违约金 千分之一", top_k=3, only_long=True)
        self.assertTrue(any("千分之一" in h.meta["excerpt"] for h in hits))

        base_path = _find_base_zip_or_dir()
        if base_path:
            dockets = load_project_dockets(base_path)
            self.assertGreaterEqual(len(dockets), 15)

    def test_hybrid_rrf_and_dimension_guard(self):
        def fake_embed(texts):
            return [[1.0 if "抵销" in t else 0.1, 1.0 if "委托" in t else 0.1] for t in texts]

        idx = HybridIndex(embed_fn=fake_embed)
        idx.add_documents([
            Document("D1", "当事人互负到期债务主张法定抵销"),
            Document("D2", "受委托创作美术作品著作权归属约定"),
        ])
        self.assertEqual(idx.mode, "hybrid")
        hits = idx.search("法定抵销", top_k=2)
        self.assertEqual(hits[0].doc_id, "D1")

    def test_zero_source_modification_overlay_hook_chaining_and_provider_fixes(self):
        """验证延迟导入拦截、中文法条编号解析、全称别名识别、幻觉拦截、sitecustomize 链式加载与零修改。"""
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "mock_tingsong"
            upstream_site_dir = Path(tmp) / "upstream_site"
            (proj / "court").mkdir(parents=True)
            (proj / "data").mkdir(parents=True)
            upstream_site_dir.mkdir(parents=True)

            # 宿主环境原有 sitecustomize.py，验证不会被遮蔽
            (upstream_site_dir / "sitecustomize.py").write_text(
                "import os\nos.environ['UPSTREAM_SITECUSTOMIZE_RAN'] = 'yes'\n",
                encoding="utf-8",
            )

            (proj / "data" / "law_versions.json").write_text(
                json.dumps({"民法典": [{"version": "2021-01-01 施行", "from": "2021-01-01", "to": None}]}, ensure_ascii=False),
                encoding="utf-8",
            )
            (proj / "data" / "law_corpus.jsonl").write_text(
                json.dumps(
                    {
                        "code": "C585",
                        "title": "民法典",
                        "number": 585,
                        "version": "2021-01-01 施行",
                        "url": "https://www.stats.gov.cn/gk/tjfg/xgfxfg/202503/t20250312_1958939.html",
                        "domain": ["general"],
                        "keywords": "违约金 过高调整",
                        "summary": "约定的违约金过分高于造成的损失的，可请求适当减少。",
                        "effective_from": "2021-01-01",
                        "authority_level": "法律",
                        "authority_score": 1.0,
                        "stance": "defense",
                        "counter_codes": ["C577"],
                    },
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )
            (proj / "data" / "case_precedents.jsonl").write_text(
                json.dumps(
                    {
                        "id": "PRE01",
                        "domain": ["loan"],
                        "case_id": "",
                        "title": "示例类案",
                        "issue": "delivery",
                        "rule": "自然人之间借款应核查实际交付。",
                    },
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )
            (proj / "court" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "court" / "law.py").write_text(
                """from datetime import date
from functools import lru_cache
import json
from pathlib import Path

VERSIONS_PATH = Path(__file__).resolve().parents[1] / "data" / "law_versions.json"
LAWS = {}
for line in (Path(__file__).resolve().parents[1] / "data" / "law_corpus.jsonl").read_text(encoding="utf-8").splitlines():
    if line.strip():
        row = json.loads(line)
        LAWS[row["code"]] = dict(title=row["title"], source=row["title"], number=row["number"], version=row["version"], url=row["url"], summary=row["summary"])

@lru_cache
def _sources():
    return {k: sorted(v, key=lambda r: r["from"], reverse=True) for k, v in json.loads(VERSIONS_PATH.read_text(encoding="utf-8")).items()}

def source_of(entry):
    return entry.get("source") or entry["title"]

def applicable(code, when=None):
    entry = LAWS[code]
    rows = _sources().get(source_of(entry)) or []
    latest = rows[0] if rows else None
    if not rows:
        return dict(code=code, version=entry["version"], status="unknown")
    day = when if isinstance(when, date) else date.fromisoformat(str(when))
    for i, r in enumerate(rows):
        if day >= date.fromisoformat(r["from"]) and (not r.get("to") or day < date.fromisoformat(r["to"])):
            return dict(code=code, version=r["version"], status="current" if i == 0 else "superseded")
    return dict(code=code, version=latest["version"], status="not_yet")
""",
                encoding="utf-8",
            )
            (proj / "court" / "rag.py").write_text(
                """import json
from pathlib import Path
from rag_pack.standalone_rag import Document, Hit, HybridIndex, tokenize

ROOT = Path(__file__).resolve().parents[1]
LAW_CORPUS_PATH = ROOT / "data" / "law_corpus.jsonl"
PRECEDENT_CORPUS_PATH = ROOT / "data" / "case_precedents.jsonl"
EMBED_CALLS = 0

def make_openai_embedder(base_url, model, api_key="", timeout=20):
    def _embed(texts):
        global EMBED_CALLS
        EMBED_CALLS += 1
        return [[1.0 if "违约金" in t else 0.1, float(len(t) % 7)] for t in texts]
    return _embed

class LawRetriever:
    def __init__(self, path=LAW_CORPUS_PATH, embed_fn=None):
        self.records = {}
        self.index = HybridIndex(embed_fn=embed_fn)
        self._cache = {}
        docs = []
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                self.records[row["code"]] = row
                docs.append(Document(row["code"], f"{row['title']} 第{row['number']}条 {row.get('keywords', '')} {row['summary']}", row))
        self.index.add_documents(docs)

    def search(self, query, kind="general", top_k=5):
        return self.index.search(query, top_k=top_k)

    def search_adversarial(self, query, primary_hits, kind="general", role="judge", top_k=3):
        return []

class CaseRetriever:
    def __init__(self, path=PRECEDENT_CORPUS_PATH, embed_fn=None):
        self.index = HybridIndex(embed_fn=embed_fn)
        docs = []
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                docs.append(Document(row["id"], f"{row['title']} {row.get('issue', '')} {row['rule']}", row))
        self.index.add_documents(docs)

    def search(self, query, kind="general", exclude_case_id="", top_k=2):
        return self.index.search(query, top_k=top_k)

_DEFAULT_LAW_RETRIEVER = None
_DEFAULT_CASE_RETRIEVER = None

def get_law_retriever():
    global _DEFAULT_LAW_RETRIEVER
    if _DEFAULT_LAW_RETRIEVER is None:
        _DEFAULT_LAW_RETRIEVER = LawRetriever()
    return _DEFAULT_LAW_RETRIEVER

def get_case_retriever():
    global _DEFAULT_CASE_RETRIEVER
    if _DEFAULT_CASE_RETRIEVER is None:
        _DEFAULT_CASE_RETRIEVER = CaseRetriever()
    return _DEFAULT_CASE_RETRIEVER
""",
                encoding="utf-8",
            )
            (proj / "court" / "provider.py").write_text(
                """import re
from .law import LAWS

class ProviderError(Exception):
    pass

def plain_outcomes(v):
    return v

def display_code(code, materials):
    if code in materials:
        return f"《{materials[code]}》"
    e = LAWS.get(code)
    return f"《{e['title']}》第{e['number']}条" if e else None

def naturalize_text(value, materials):
    return re.sub(r"(?<![A-Za-z0-9])([ACPZL]\\d+|E\\d+)(?![0-9A-Za-z])", lambda m: display_code(m.group(1), materials) or m.group(0), value)

def infer_citations(text, ctx, materials):
    laws = []
    for code in ctx.get("条文") or {}:
        e = LAWS.get(code)
        if e and e["title"] in text and re.search(r"第\\s*" + re.escape(str(e["number"])) + r"\\s*条", text):
            laws.append(code)
    return [], laws

def _turn_event(raw, ctx, history, require_verdict, reasoning, code_steps):
    spoken = naturalize_text(raw["speech"], materials={})
    _, inferred = infer_citations(spoken, ctx, {})
    return {"content": spoken, "laws": list(dict.fromkeys(raw.get("laws", []) + inferred))}
""",
                encoding="utf-8",
            )

            before_hashes = _dir_hashes(proj)

            # 1) 验证 PYTHONPATH sitecustomize.py 链式加载 + 延迟导入 provider 补丁 + 缓存/重排器挂接
            env = dict(os.environ)
            cache_dir = Path(tmp) / "embed_cache"
            env["TINGSONG_RAG_DELTA"] = "1"
            env["TINGSONG_EMBED_CACHE_DIR"] = str(cache_dir)
            env["PYTHONPATH"] = os.pathsep.join([
                str(PACK_ROOT / "rag_pack" / "hook"),
                str(upstream_site_dir),
                str(PACK_ROOT),
                str(proj),
            ])
            script = (
                "from datetime import date; import json, os; "
                "import court.law as law, court.rag as rag, court.provider as prov; "
                "emb = rag.make_openai_embedder('http://local', 'test-embed'); "
                "v1 = emb(['违约金调减', '借款本金']); "
                "v2 = emb(['违约金调减', '定金双倍返还']); "
                "calls_after = rag.EMBED_CALLS; "
                "rerank_hits = [h.doc_id for h in rag.get_law_retriever().search('民法典第585条 违约金', top_k=3)]; "
                "ctx = {'条文': {'HT65': '...', 'C568': '...', 'C1064': '...'}}; "
                "_, inf_full = prov.infer_citations('依据《最高人民法院关于适用〈中华人民共和国民法典〉合同编通则若干问题的解释》第六十五条以及《民法典》第一千零六十四条', ctx, {}); "
                "_, inf_cn = prov.infer_citations('依据《民法典》第五百六十八条', ctx, {}); "
                "blocked = False\n"
                "try:\n"
                "    prov._turn_event({'speech': '依据 HT999 处理', 'laws': []}, ctx, [], False, '', [])\n"
                "except prov.ProviderError:\n"
                "    blocked = True\n"
                "print(json.dumps({"
                "'upstream_site': os.environ.get('UPSTREAM_SITECUSTOMIZE_RAN'), "
                "'laws': len(law.LAWS), "
                "'corpus': len(rag.get_law_retriever().records), "
                "'cases': len(rag.get_case_retriever().index.bm25.docs), "
                "'zz6': law.applicable('ZZ6', date(2026, 10, 1)), "
                "'nat': prov.naturalize_text('依据 HT65 和 E01', {'E01': '合同'}), "
                "'inf_full': inf_full, "
                "'inf_cn': inf_cn, "
                "'blocked_ht999': blocked, "
                "'embed_calls': calls_after, "
                "'v_equal': v1[0] == v2[0], "
                "'rerank_top': rerank_hits[0] if rerank_hits else ''"
                "}, ensure_ascii=False))"
            )
            out = subprocess.check_output([sys.executable, "-X", "utf8", "-c", script], cwd=proj, env=env)
            res = json.loads(out.decode("utf-8"))
            self.assertEqual(res["upstream_site"], "yes")
            self.assertEqual(res["laws"], 1 + len(self.delta["laws"]))
            self.assertEqual(res["corpus"], 1 + len(self.delta["laws"]))
            self.assertEqual(res["cases"], 1 + len(self.delta["cases"]))
            self.assertEqual(res["zz6"]["status"], "current")
            self.assertIn("《合同编通则司法解释》第65条", res["nat"])
            self.assertIn("《合同》", res["nat"])
            self.assertIn("HT65", res["inf_full"])
            self.assertIn("C1064", res["inf_full"])
            self.assertIn("C568", res["inf_cn"])
            self.assertTrue(res["blocked_ht999"])
            self.assertEqual(res["embed_calls"], 2)
            self.assertTrue(res["v_equal"])
            self.assertEqual(res["rerank_top"], "C585")
            self.assertTrue(any(cache_dir.glob("openai_test-embed*.json")))

            # 2) 验证 apply_overlay() 先运行、后导入 court.provider 时也能正常修补 provider
            script2 = (
                f"import sys; sys.path.insert(0, {repr(str(PACK_ROOT))}); "
                "from rag_pack.overlay import apply_overlay; "
                f"apply_overlay({repr(str(proj))}); "
                "import court.provider as prov; "
                "print(prov.naturalize_text('依据 DZ14 签约', {}))"
            )
            out2 = subprocess.check_output([sys.executable, "-X", "utf8", "-c", script2], cwd=proj)
            self.assertIn("《电子签名法》第14条", out2.decode("utf-8"))

            self.assertEqual(before_hashes, _dir_hashes(proj), "原项目目录任何文件内容都不得被修改")

    def test_embedding_cache_roundtrip_and_partial_hit(self):
        calls: list[list[str]] = []

        def fake_embed(texts: list[str]) -> list[list[float]]:
            calls.append(list(texts))
            return [[float(len(t)), float(i + 1)] for i, t in enumerate(texts)]

        with tempfile.TemporaryDirectory() as tmp:
            cached = wrap_embedder_with_cache(fake_embed, namespace="unit-model", cache_dir=tmp)
            res1 = cached(["先息后本", "法定抵销"])
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0], ["先息后本", "法定抵销"])

            res2 = cached(["先息后本", "砍头息"])
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[1], ["砍头息"])
            self.assertEqual(res2[0], res1[0])

            reloaded = wrap_embedder_with_cache(fake_embed, namespace="unit-model", cache_dir=tmp)
            res3 = reloaded(["先息后本", "砍头息"])
            self.assertEqual(len(calls), 2)
            self.assertEqual(res3[0], res1[0])
            self.assertEqual(reloaded.cache.stats()["entries"], 3)
            removed = reloaded.cache.clear()
            self.assertEqual(removed, 3)
            self.assertEqual(EmbeddingCache(cache_dir=tmp, namespace="unit-model").stats()["entries"], 0)

    def test_exact_citation_extraction_and_benchmark(self):
        base_path = _find_base_zip_or_dir()
        base = load_base_corpus(base_path) if base_path else None
        merged = merge_corpora(base, self.delta)
        records = {r["code"]: r for r in merged["laws"]}

        self.assertIn("C568", extract_exact_citations("请核对民法典第五百六十八条法定抵销条件", records))
        self.assertIn("HT65", extract_exact_citations("依据《合同编通则司法解释》第65条主张酌减违约金", records))
        self.assertIn("Z31", extract_exact_citations("依据 Z31 申请笔迹鉴定并预交鉴定费用", records))

        retriever = StandaloneLawRetriever(merged["laws"], expand_synonyms=True)
        cit_queries = self.delta["benchmark"].get("citation_queries", [])
        self.assertGreaterEqual(len(cit_queries), 5)
        cit_res = evaluate_queries(retriever, cit_queries, top_k=5)
        self.assertEqual(cit_res["recall_at_k"], 1.0)
        self.assertEqual(cit_res["mrr"], 1.0)

    def test_narrow_scope_trigger_gating_on_real_dockets(self):
        base_path = _find_base_zip_or_dir()
        if base_path is None:
            self.skipTest("未检测到原项目 zip/目录")
        base = load_base_corpus(base_path)
        merged = merge_corpora(base, self.delta)
        dockets = {d["id"]: d["docket"] for d in load_project_dockets(base_path)}
        retriever = StandaloneLawRetriever(merged["laws"], expand_synonyms=True)

        def _query_for(case_id: str) -> tuple[str, str]:
            dk = dockets[case_id]
            q = f"{dk.get('title', '')} {dk.get('plaintiff', '')[:240]} {dk.get('defendant', '')[:240]}"
            return q, dk.get("kind", "general")

        bj23_query, bj23_kind = _query_for("BJ23")
        bj23_top = [h.doc_id for h in retriever.search(bj23_query, kind=bj23_kind, top_k=5)]
        self.assertNotIn("A18", bj23_top)

        dh24_query, dh24_kind = _query_for("DH24")
        dh24_top = [h.doc_id for h in retriever.search(dh24_query, kind=dh24_kind, top_k=5)]
        self.assertNotIn("A16", dh24_top)
        self.assertNotIn("A13", dh24_top)

        loan_query, loan_kind = _query_for("EX:陈某与林某民间借贷纠纷")
        loan_top = [h.doc_id for h in retriever.search(loan_query, kind=loan_kind, top_k=5)]
        self.assertNotIn("L31", loan_top)
        self.assertNotIn("C677", loan_top)
        self.assertNotIn("C678", loan_top)


if __name__ == "__main__":
    unittest.main()
