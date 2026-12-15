"""RAG 混合检索、动态证据切片、防泄题隔离与白名单校验测试。"""
import json
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from corpus import evaluate_rag
from court.hearing import simulate
from court.law import LAWS
from court.live import Move, Room, schedule
from court.provider import Provider, context_for, generate
from court.rag import CaseRetriever, Document, EvidenceRetriever, HybridIndex, get_law_retriever, retrieve_for_turn
from court.schemas import Docket, Evidence
from court.server import EXAMPLES, PUBLIC, RagQuery, configuration, rag_search


class RagRetrievalTest(unittest.TestCase):
    def test_law_corpus_merged_and_searchable(self):
        self.assertGreaterEqual(len(LAWS), 40)
        cfg = configuration()
        self.assertIn("rag", cfg)
        self.assertEqual(cfg["rag"]["law_count"], len(LAWS))

        # 民间借贷利率上限应命中 L25
        hits = get_law_retriever().search("民间借贷约定利率超过一年期 LPR 四倍上限", kind="loan", top_k=5)
        codes = [h.doc_id for h in hits]
        self.assertIn("L25", codes)

        # 一般民事违约金过高应命中 C585，且不混入民间借贷专属法条
        gen_hits = get_law_retriever().search("违约金过分高于实际损失请求适当减少", kind="general", top_k=5)
        gen_codes = [h.doc_id for h in gen_hits]
        self.assertIn("C585", gen_codes)
        self.assertFalse(any(c.startswith("L") for c in gen_codes))

    def test_hybrid_rrf_with_custom_embedder(self):
        # 用确定性伪向量验证 BM25 + Dense + RRF 路径
        def fake_embed(texts):
            out = []
            for t in texts:
                out.append([
                    1.0 if "违约" in t or "赔偿" in t else 0.1,
                    1.0 if "著作权" in t or "独创" in t else 0.1,
                ])
            return out

        idx = HybridIndex(embed_fn=fake_embed)
        idx.add_documents([
            Document("D1", "合同违约后应承担赔偿损失责任"),
            Document("D2", "美术作品需具备独创性才受著作权保护"),
        ])
        self.assertEqual(idx.mode, "hybrid")
        hits = idx.search("违约赔偿", top_k=2)
        self.assertEqual(hits[0].doc_id, "D1")

    def test_long_evidence_chunking_and_incremental_update(self):
        long_text = ("本合同为普通背景说明条款，不涉及争议金额。" * 35) + (
            "特别约定：若乙方迟延交付超过十五日，须按日万分之五支付违约金，且甲方有权单方解除合同。"
        ) + ("其他附则与送达地址说明内容。" * 25)
        self.assertGreater(len(long_text), 800)

        ev1 = Evidence(id="E01", side="p", name="房屋租赁长合同", text=long_text, topics=["basis", "breach"])
        ev_ret = EvidenceRetriever()
        ev_ret.add_evidence([ev1])
        self.assertIn("E01", ev_ret.long_evidence_ids)

        hits = ev_ret.search("迟延交付 违约金 单方解除合同", top_k=3, only_long=True)
        self.assertTrue(hits)
        self.assertTrue(any("万分之五" in h.meta["excerpt"] for h in hits))

        # 增量补证后可立即被检索到
        long_ev2 = ("补充聊天记录前文寒暄内容。" * 70) + "乙方确认于2025年8月1日退还押金8000元。"
        ev2 = Evidence(id="E02", side="d", name="补充沟通记录", text=long_ev2, topics=["excuse"])
        ev_ret.add_evidence([ev2])
        hits2 = ev_ret.search("退还押金 8000元", top_k=3, only_long=True)
        self.assertTrue(any(h.meta["evidence_id"] == "E02" for h in hits2))

    def test_case_precedent_anti_leakage_filter(self):
        # 验证 exclude_case_id 强制排除本案，防止原判/类案泄题
        ret = CaseRetriever()
        ret.index.add_documents([
            Document("LEAK_TEST", "AI生成图片 提示词 独创性 著作权", {"id": "LEAK_TEST", "case_id": "BJ23", "domain": ["copyright"], "title": "涉案原判", "rule": "应被排除"}),
        ])
        with_filter = ret.search("AI生成图片 提示词 独创性", kind="copyright", exclude_case_id="BJ23", top_k=5)
        self.assertFalse(any(h.doc_id == "LEAK_TEST" for h in with_filter))

    def test_provider_accepts_rag_law_and_blocks_hallucination(self):
        case = Docket(
            title="买卖合同违约金争议",
            kind="general",
            plaintiff="被告未按期交付设备，请求解除合同并支付约定的违约金。",
            defendant="约定的违约金过分高于实际损失，请求适当减少。",
            evidence=[
                Evidence(id="E01", side="p", name="设备买卖合同", text="约定违约金为合同总价的百分之三十。", topics=["basis", "loss"]),
            ],
        )
        report = simulate(case)
        step = next(item for item in schedule(1) if item["action"] == "debate")  # p_lawyer debate
        bundle = retrieve_for_turn(case, step, [], report)
        ctx = context_for(case, step, [], report, rag_bundle=bundle)
        self.assertIn("C585", ctx["条文"])

        # 允许引用 RAG 召回的 C585
        ok_reply = {"speech": "根据 E01 与 C585，违约金是否过高需结合实际损失审查。", "topic": "loss", "refs": ["E01"], "laws": ["C585"], "reply": None}
        with patch("court.provider.chat", return_value=ok_reply):
            ev = generate(Provider(model="test"), step, case, [], report, rag_bundle=bundle)
            self.assertIn("C585", ev["laws"])

        # 仍然拦截未在白名单中的编造法条与中文“第XX条”
        bad_reply = {"speech": "依据 C999 应支持诉请。", "topic": "loss", "refs": ["E01"], "laws": ["C999"], "reply": None}
        with patch("court.provider.chat", return_value=bad_reply):
            with self.assertRaises(Exception):
                generate(Provider(model="test"), step, case, [], report, rag_bundle=bundle)

    def test_room_records_retrieval_trace(self):
        # 模型回合要留下可追溯的检索编号，方便「查看分析依据」展开。
        room = Room(EXAMPLES[0], "court", schedule(1))
        reply = {"content": "先核对交付与还款的时间顺序。", "topic": "agreement",
                 "refs": [], "laws": [], "reply": None}
        with patch("court.live.generate", return_value=dict(reply)):
            room.advance(Move(revision=0, provider=Provider(model="test")))
        event = room.events[-1]
        self.assertEqual(event["origin"], "model")
        self.assertIn("rag", event)
        self.assertTrue(event["rag"]["laws"])
        self.assertIn(event["rag"]["mode"], {"bm25", "hybrid"})

    def test_room_offline_turn_has_no_retrieval_trace(self):
        # 离线回合不调用模型，也不需要检索包。
        room = Room(EXAMPLES[0], "court", schedule(1))
        room.advance(Move(revision=0))
        self.assertNotIn("rag", room.events[-1])

    def test_rag_api_and_benchmark(self):
        res = rag_search(RagQuery(query="民间借贷利息上限 LPR 四倍", kind="loan", top_k=5))
        self.assertTrue(any(item["code"] == "L25" for item in res["laws"]))

        bench = evaluate_rag(top_k=5)
        self.assertGreaterEqual(bench["recall_at_k"], 0.85)


if __name__ == "__main__":
    unittest.main()
