"""同源证据去重、分争点四维评分、VOI 追问排序、反事实推演与博弈早停收敛测试。"""
import unittest
from unittest.mock import patch

from court.hearing import counterfactual, simulate
from court.live import Move, Room, Start, advance, close, schedule, start
from court.provider import Provider
from court.schemas import Docket, Evidence
from court.server import CounterfactualReq, EXAMPLES, run_counterfactual


class GovernanceAndCounterfactualTest(unittest.TestCase):
    def test_source_group_dedup_prevents_double_counting(self):
        # 同一微信会话拆成 2 份材料（同 source_group），独立正向来源仍应计为 1，不刷分
        same_group = Docket(
            title="同源证据去重测试",
            kind="loan",
            plaintiff="我借给被告 20,000 元，有微信记录。",
            defendant="否认借款。",
            evidence=[
                Evidence(id="E01", side="p", name="微信截图", text="同意借款 20,000 元", topics=["agreement"], status="checked", source_group="wx-01"),
                Evidence(id="E02", side="p", name="同一微信文字整理", text="同上借款 20,000 元记录", topics=["agreement"], status="checked", source_group="wx-01"),
            ],
        )
        independent = Docket(
            title="独立多源印证测试",
            kind="loan",
            plaintiff="我借给被告 20,000 元，有借条和微信记录。",
            defendant="否认借款。",
            evidence=[
                Evidence(id="E01", side="p", name="借条原件", text="借款 20,000 元", topics=["agreement"], status="checked", source_group="iou-01"),
                Evidence(id="E02", side="p", name="微信聊天", text="同意借款 20,000 元", topics=["agreement"], status="checked", source_group="wx-01"),
            ],
        )
        r_same = simulate(same_group)
        r_ind = simulate(independent)
        f_same = next(f for f in r_same["findings"] if f["key"] == "agreement")
        f_ind = next(f for f in r_ind["findings"] if f["key"] == "agreement")

        self.assertEqual(f_same["evidence_score"]["independent_pro"], 1)
        self.assertIn("合并去重", f_same["evidence_score"]["dedup_note"])
        self.assertEqual(f_ind["evidence_score"]["independent_pro"], 2)
        self.assertGreater(f_ind["evidence_score"]["score"], f_same["evidence_score"]["score"])

        # 核心要件短板原则：即便合意有强证据，缺失实际交付时交付得分仍为 0 且主意见指出缺口
        f_deliv = next(f for f in r_ind["findings"] if f["key"] == "delivery")
        self.assertEqual(f_deliv["evidence_score"]["score"], 0)
        self.assertEqual(f_deliv["evidence_score"]["level"], "缺失")
        self.assertIn("实际交付", r_ind["headline"])

    def test_prioritized_questions_voi_ranking(self):
        report = simulate(EXAMPLES[0])
        qs = report["prioritized_questions"]
        self.assertTrue(qs)
        priorities = [q["priority"] for q in qs]
        self.assertEqual(priorities, sorted(priorities, reverse=True))

    def test_counterfactual_remove_status_and_flip(self):
        base_case = Docket(
            title="反事实推演测试",
            kind="loan",
            plaintiff="我借给被告 10,000 元并已转账，约定 2025年1月1日归还。",
            defendant="我尚未核实原件。",
            evidence=[
                Evidence(id="E01", side="p", name="借条", text="借款 10,000 元，2025年1月1日归还。", topics=["agreement", "term"], status="pending"),
                Evidence(id="E02", side="p", name="银行转账回单", text="2024年6月1日转账 10,000 元。", topics=["delivery"], status="checked"),
            ],
        )
        # 1. 将 E01 由 pending 改为 checked，合意与期限评分上升且状态变为 covered
        res_checked = run_counterfactual(CounterfactualReq(docket=base_case, target_id="E01", action="set_status", new_status="checked"))
        ag_delta = next(d for d in res_checked["deltas"] if d["key"] == "agreement")
        self.assertEqual(ag_delta["state_before"], "pending")
        self.assertEqual(ag_delta["state_after"], "covered")
        self.assertGreater(ag_delta["score_delta"], 0)
        self.assertTrue(res_checked["headline_changed"])

        # 2. 移除 E02，实际交付由 covered 跌为 missing
        res_rm = counterfactual(base_case, "E02", "remove")
        deliv_delta = next(d for d in res_rm["deltas"] if d["key"] == "delivery")
        self.assertEqual(deliv_delta["state_before"], "covered")
        self.assertEqual(deliv_delta["state_after"], "missing")
        self.assertLess(deliv_delta["score_delta"], 0)

        # 3. 反转 E02 证明方向，交付跌为 missing
        res_flip = counterfactual(base_case, "E02", "flip_direction")
        flip_delta = next(d for d in res_flip["deltas"] if d["key"] == "delivery")
        self.assertEqual(flip_delta["state_after"], "missing")

    def test_debate_early_stop_on_repetitive_arguments(self):
        # 3 轮辩论，模型在每轮都输出完全重复的论点与相同法条/证据，开启 early_stop 应在收敛后提前跳过剩余辩论
        canned = {
            "speech": "我方重申之前的观点，请核对 E01 所载的借款合意与签名。",
            "topic": "agreement",
            "refs": ["E01"],
            "laws": ["C667"],
            "reply": None,
        }
        state = start(Start(docket=EXAMPLES[0], seat="court", rounds=3, rag=True, early_stop=True))
        try:
            with patch("court.provider.chat", return_value=canned):
                prov = Provider(model="test")
                cur = state
                while cur["next"]:
                    cur = advance(state["id"], Move(revision=cur["revision"], provider=prov))
            self.assertTrue(cur["converged"])
            self.assertTrue(cur["result"]["converged"])
            self.assertTrue(any("提前结束辩论" in e["content"] for e in cur["events"] if e["role"] == "clerk"))
            # 提前收敛后模型发言次数应少于完整跑满 3 轮辩论的次数
            early_moves = cur["result"]["model_moves"]
            self.assertLess(early_moves, cur["total"])
        finally:
            close(state["id"])

        # 关闭 early_stop 时应跑满全部 3 轮辩论
        state_full = start(Start(docket=EXAMPLES[0], seat="court", rounds=3, rag=True, early_stop=False))
        try:
            with patch("court.provider.chat", return_value=canned):
                prov = Provider(model="test")
                cur = state_full
                while cur["next"]:
                    cur = advance(state_full["id"], Move(revision=cur["revision"], provider=prov))
            self.assertFalse(cur["converged"])
            self.assertEqual(cur["result"]["model_moves"], cur["total"])
            self.assertGreater(cur["result"]["model_moves"], early_moves)
        finally:
            close(state_full["id"])


    def test_single_human_seat_and_evidence_ownership(self):
        from fastapi import HTTPException
        from pydantic import ValidationError
        with self.assertRaises(ValidationError):
            Start(docket=EXAMPLES[0], seat="d_lawyer", seats=["p_lawyer", "d_lawyer"], rounds=1, rag=True, early_stop=False)
        state = start(Start(docket=EXAMPLES[0], seat="d_lawyer", seats=["d_lawyer"], rounds=1, rag=True, early_stop=False))
        try:
            self.assertEqual(state["seats"], ["d_lawyer"])
            self.assertEqual(state["human_role"], "d_lawyer")
            cur = state
            seen_human_seats = []
            while cur["next"]:
                if cur["waiting"]:
                    actor = cur["active_seat"]
                    seen_human_seats.append(actor)
                    self.assertEqual(actor, "d_lawyer")
                    # 校验单角色对话下跨席位提交证据会被拦截
                    bad_ev = Evidence(id="E99", side="p", name="错席材料", text="测试", topics=["agreement"])
                    with self.assertRaises(HTTPException):
                        advance(state["id"], Move(revision=cur["revision"], speech="被告律师发言", evidence=[bad_ev]))
                    ok_ev = Evidence(id="E99", side="d", name="被告补充说明", text="补充说明已核对往来", topics=["agreement"])
                    cur = advance(state["id"], Move(revision=cur["revision"], speech="被告律师质证发言。", evidence=[ok_ev]))
                else:
                    cur = advance(state["id"], Move(revision=cur["revision"]))
            self.assertEqual(seen_human_seats, ["d_lawyer"])
            self.assertEqual(cur["result"]["seats"], ["d_lawyer"])
            self.assertTrue(any(e.id == "E99" for e in cur["docket"].evidence))
        finally:
            close(state["id"])

    def test_acknowledgment_human_confirm_and_reject(self):
        base_case = Docket(
            title="疑似自认复核测试",
            kind="loan",
            plaintiff="我借给被告 10,000 元，要求归还。",
            defendant="我确实向原告借了 10,000 元，但目前手头紧张。",
            evidence=[],
        )
        # 默认 pending：提示疑似自认，但核心要件仍为 missing
        r_pending = simulate(base_case)
        f_pending = next(f for f in r_pending["findings"] if f["key"] == "agreement")
        self.assertEqual(f_pending["ack_status"], "pending")
        self.assertEqual(f_pending["state"], "missing")
        self.assertIn("P92", f_pending["laws"])

        # 人工确认构成自认：无正向材料也转为 covered 且得分提升
        r_confirmed = simulate(base_case.model_copy(update={"ack_overrides": {"agreement": "confirmed"}}))
        f_confirmed = next(f for f in r_confirmed["findings"] if f["key"] == "agreement")
        self.assertEqual(f_confirmed["ack_status"], "confirmed")
        self.assertEqual(f_confirmed["state"], "covered")
        self.assertGreaterEqual(f_confirmed["evidence_score"]["score"], 75)

        # 人工驳回疑似自认：不挂 P92，保留原文供撤销，状态仍为 missing
        r_rejected = simulate(base_case.model_copy(update={"ack_overrides": {"agreement": "rejected"}}))
        f_rejected = next(f for f in r_rejected["findings"] if f["key"] == "agreement")
        self.assertEqual(f_rejected["ack_status"], "rejected")
        self.assertEqual(f_rejected["state"], "missing")
        self.assertNotIn("P92", f_rejected["laws"])
        self.assertTrue(f_rejected["acknowledgment"])

    def test_branch_role_switch_payload_and_checkpoint_normalization(self):
        from pydantic import ValidationError
        from court.persistent import BranchRun, copy_checkpoints
        picked = BranchRun(event_seq=2, mode="continue", role="p")
        self.assertEqual((picked.role, picked.all_ai), ("p", False))
        observer = BranchRun(event_seq=2, mode="continue", all_ai=True)
        self.assertEqual((observer.role, observer.all_ai), (None, True))
        with self.assertRaises(ValidationError):
            BranchRun(event_seq=2, mode="continue", role="clerk")
        with self.assertRaises(ValidationError):
            BranchRun(event_seq=0, mode="continue", role="p")

        original = [
            {"revision": 0, "snapshot": {
                "revision": 0, "human_role": None, "seats": [], "seat": "court",
                "events": [{"seq": 1}], "result": {"seat": "court", "seats": []},
            }},
            {"revision": 1, "snapshot": {
                "revision": 1, "human_role": None, "seats": [], "seat": "court",
                "events": [{"seq": 1}, {"seq": 2}], "result": None,
            }},
        ]

        class FakeDb:
            def __init__(self, rows):
                self.rows = rows
                self.inserts = []

            def execute(self, sql, params):
                if sql.lstrip().startswith("INSERT"):
                    self.inserts.append(params)
                    return self
                return self

            def fetchall(self):
                return self.rows

        for human_role, expected_seat, expected_seats in (("p", "p", ["p"]), (None, "court", [])):
            db = FakeDb(original)
            copy_checkpoints(db, "src", "dst", 5, human_role=human_role)
            self.assertEqual([row[1] for row in db.inserts], [0, 1])
            self.assertTrue(all(row[0] == "dst" for row in db.inserts))
            first = db.inserts[0][2].obj
            self.assertEqual(first["human_role"], human_role)
            self.assertEqual(first["seat"], expected_seat)
            self.assertEqual(first["seats"], expected_seats)
            self.assertEqual(first["result"], {"seat": expected_seat, "seats": expected_seats})
            self.assertEqual(original[0]["snapshot"]["human_role"], None)
            self.assertEqual(original[0]["snapshot"]["seats"], [])
        kept = FakeDb([{"revision": 0, "snapshot": {
            "revision": 0, "human_role": "d_lawyer", "seats": ["d_lawyer"], "seat": "d_lawyer",
            "events": [], "result": None,
        }}])
        copy_checkpoints(kept, "src", "dst", 1)
        self.assertEqual(kept.inserts[0][2].obj["human_role"], "d_lawyer")

    def test_snapshot_restore_normalizes_legacy_multi_seat_and_keeps_governance(self):
        from court.live import Room, schedule
        from court.persistent import restore, snapshot
        room = Room(EXAMPLES[0], "p_lawyer", schedule(1), human_seats=["p_lawyer", "d_lawyer"],
                    early_stop=True, swap_order=True, web_search=True, case_id="case-xyz")
        room.converged = True
        room.stale_debate_turns = 2
        data = snapshot(room, {})
        self.assertEqual(data["seats"], ["p_lawyer"])
        self.assertEqual(data["human_role"], "p_lawyer")
        restored = restore("run-xyz", data)
        self.assertEqual(restored.human_seats, ["p_lawyer"])
        self.assertEqual(restored.seat, "p_lawyer")
        self.assertTrue(restored.early_stop)
        self.assertTrue(restored.swap_order)
        self.assertTrue(restored.web_search)
        self.assertTrue(restored.converged)
        self.assertEqual(restored.stale_debate_turns, 2)
        self.assertEqual(restored.case_id, "case-xyz")
        # 旧快照里存了多人席位，读取时也只保留第一个，避免一段对话多角色接管
        legacy = dict(data)
        legacy.pop("human_role", None)
        legacy["seats"] = ["p_lawyer", "d_lawyer"]
        self.assertEqual(restore("legacy-run", legacy).human_seats, ["p_lawyer"])
        observer = Room(EXAMPLES[0], "court", schedule(1), human_seats=[])
        self.assertEqual(observer.human_seats, [])
        self.assertEqual(observer.seat, "court")

    def test_ablation_evaluation_metrics(self):
        from corpus import evaluate_ablation
        res = evaluate_ablation(rounds=3)
        self.assertGreaterEqual(res["total_cases"], 8)
        self.assertEqual(res["order_swap_headline_consistency"], 1.0)
        self.assertEqual(res["order_swap_state_consistency"], 1.0)
        self.assertGreaterEqual(res["avg_rag_law_hits"], 1.0)
        self.assertEqual(res["early_stop_consistency"], 1.0)

if __name__ == "__main__":
    unittest.main()
