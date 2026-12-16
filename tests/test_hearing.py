import json
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from court.hearing import ROLES, simulate
from court.law import LAWS
from court.model import config
from court.reading import extract_dates
from court.schemas import Docket, Evidence
from court.server import EXAMPLES, PUBLIC, replay
from corpus import split_document, mask, plain


def find(report, key):
    return next(f for f in report["findings"] if f["key"] == key)


def ev(key, text, **opts):
    return Evidence(id=opts.pop("id", "E01"), side=opts.pop("side", "p"),
                    name=opts.pop("name", "摘录"), topics=[key], text=text, **opts)


def loan(*materials, defendant="我不同意。", **extra):
    return Docket(title="测试借款", plaintiff="原告主张借款到期。", defendant=defendant,
                  evidence=list(materials), **extra)


class HearingTest(unittest.TestCase):
    def test_structure_and_sources(self):
        for c in EXAMPLES:
            report = simulate(c)
            events = report["events"]
            self.assertEqual({e["role"] for e in events}, set(ROLES))
            refs = {"P", "D", *(e.id for e in c.evidence)}
            for i, e in enumerate(events, 1):
                self.assertEqual(i, e["seq"])
                self.assertTrue(set(e["refs"]) <= refs)
                self.assertTrue(set(e["laws"]) <= LAWS.keys())
                self.assertTrue(e["reply"] is None or 0 < e["reply"] < i)
            for f in report["findings"]:
                start, attack, reply, note = [events[k - 1] for k in f["moves"]]
                self.assertNotEqual(start["role"], attack["role"])
                self.assertEqual(start["role"], reply["role"])
                self.assertEqual(attack["reply"], start["seq"])
                self.assertEqual(reply["reply"], attack["seq"])
                self.assertEqual(note["role"], "judge")
                self.assertEqual(note["reply"], reply["seq"])
                self.assertIn(f["reason"], note["content"])

    def test_admission_limits_challenge(self):
        r = simulate(EXAMPLES[0])
        for k in ("agreement", "delivery"):
            finding = find(r, k)
            self.assertIn("P92", finding["laws"])
            self.assertIn("诉讼自认", finding["reason"])
            self.assertNotIn("排除赠与", finding["check"])
        self.assertNotIn("P92", find(simulate(loan(defendant="我未收到这笔款项")), "delivery")["laws"])

    def test_only_statements(self):
        r = simulate(loan())
        for k in ("agreement", "delivery", "term"):
            self.assertEqual(find(r, k)["state"], "missing")
        self.assertEqual(find(r, "repaid")["state"], "idle")

    def test_transfer_is_not_agreement(self):
        report = simulate(EXAMPLES[1])
        self.assertEqual(find(report, "agreement")["state"], "missing")
        self.assertEqual(find(report, "delivery")["state"], "covered")
        self.assertNotIn("L16", find(report, "agreement")["laws"])

    def test_specific_prior_debt_rule(self):
        c = loan(ev("delivery", "银行转账 1000 元", name="银行回单"), defendant="是偿还旧债。")
        self.assertIn("L16", find(simulate(c), "agreement")["laws"])

    def test_iou_is_not_delivery(self):
        r = simulate(loan(ev("agreement", "借条一万元", name="借条", status="checked")))
        self.assertIn("L15", find(r, "delivery")["laws"])
        self.assertEqual(find(r, "delivery")["state"], "missing")

    def test_conflicting_statement_prompts_review(self):
        c = loan(ev("delivery", "转账成功", status="checked"), defendant="我未收到这笔钱")
        self.assertEqual(find(simulate(c), "delivery")["state"], "conflict")

    def test_report_emphasizes_primary_gap(self):
        self.assertEqual("实际交付、期限届满缺少支持材料", replay("QH01")["report"]["headline"])
        self.assertIn("借期利息", replay("QH02")["report"]["headline"])
        self.assertIn("借款合意", replay("SD01")["report"]["headline"])

    def test_pending_and_challenged(self):
        a = ev("delivery", "转账")
        self.assertEqual(find(simulate(loan(a)), "delivery")["state"], "pending")
        a.status = "disputed"
        self.assertEqual(find(simulate(loan(a)), "delivery")["state"], "conflict")

    def test_denial_of_delivery_is_not_positive(self):
        c = loan(ev("delivery", "未收到这笔钱", status="checked"))
        self.assertEqual(find(simulate(c), "delivery")["state"], "conflict")

    def test_future_term(self):
        c = loan(ev("term", "2099年5月3日前归还", status="checked"))
        self.assertEqual(find(simulate(c), "term")["state"], "conflict")

    def test_amounts_and_omission(self):
        c = EXAMPLES[0].model_copy(deep=True)
        original = simulate(c)
        self.assertEqual(find(original, "repaid")["state"], "conflict")
        self.assertEqual(find(original, "delivery")["state"], "covered")
        receipt = c.evidence.pop(1)
        self.assertEqual(find(simulate(c), "delivery")["state"], "missing")
        receipt.text = "到账4万元"
        c.evidence.append(receipt)
        self.assertEqual(find(simulate(c), "delivery")["state"], "conflict")
        receipt.text = "到账5万元"
        self.assertEqual(find(simulate(c), "delivery")["state"], "covered")

    def test_dates_are_traceable(self):
        c = loan(ev("repaid", "2021-02-30无效，2021年2月28日转账，2020/10/12到账"))
        t = extract_dates(c)
        self.assertEqual([x["date"] for x in t], ["2020-10-12", "2021-02-28"])
        self.assertTrue(all(x["ref"] == "E01" for x in t))

    def test_argument_can_trigger_but_not_prove(self):
        c = loan(d_argument="已经还款，请核对借条和还款流水。")
        report = simulate(c)
        self.assertEqual(find(report, "repaid")["state"], "missing")
        self.assertIn("对方提出", find(report, "repaid")["check"])
        self.assertEqual(find(report, "repaid")["positive"], [])

    def test_general_has_no_loan_law(self):
        r = simulate(EXAMPLES[2])
        self.assertNotIn("本金", r["opinion"])
        for f in r["findings"]:
            self.assertFalse(any(k.startswith(("L", "C")) for k in f["laws"]))

    def test_reject_wrong_cases_or_duplicates(self):
        a = ev("term", "材料")
        for materials in ([a, a], [ev("basis", "材料")]):
            with self.assertRaises(ValidationError):
                loan(*materials)
        with self.assertRaises(ValidationError):
            loan(defendant="   ")

    def test_offline_never_calls_model(self):
        with patch("court.model.complete") as send:
            simulate(EXAMPLES[0])
            send.assert_not_called()

    def test_model_controls_only_allowed_moves(self):
        case = EXAMPLES[0].model_copy(update={"use_model": True})
        with patch("court.model.complete", return_value={"repaid":"digital","agreement":"伪造条文", "extra":"other"}):
            r = simulate(case)
        self.assertEqual(r["model_moves"], 1)
        self.assertNotIn("伪造条文", json.dumps(r, ensure_ascii=False))
        self.assertEqual(r["opinion"], simulate(EXAMPLES[0])["opinion"])
        self.assertIn("账号", find(r, "repaid")["check"])

    def test_model_failure_does_not_expose_exception(self):
        with patch("court.model.complete", side_effect=RuntimeError("secret-key")):
            r = simulate(EXAMPLES[0].model_copy(update={"use_model": True}))
        self.assertTrue(r["warnings"])
        self.assertNotIn("secret-key", str(r))
        self.assertEqual(r["model_moves"], 0)

    def test_no_remote_plaintext_endpoint(self):
        with patch.dict("os.environ", {"COURT_BASE_URL":"http://example.org/v1","COURT_MODEL":"fake"}):
            self.assertFalse(config()["available"])

    def test_replay_isolation(self):
        for key, rec in PUBLIC.items():
            with patch("court.server.simulate", wraps=simulate) as run:
                data = replay(key)
            self.assertTrue(data["matched"])
            input_case = run.call_args[0][0]
            self.assertFalse(input_case.use_model)
            self.assertNotIn(rec["target"]["result"], input_case.model_dump_json())
            self.assertNotIn(rec["target"]["result"], str(data["report"]))

    def test_held_out_data_cannot_change_report(self):
        key = next(iter(PUBLIC))
        old = replay(key)["report"]
        with patch.dict(PUBLIC[key]["target"], {"result": "改写参考结果", "state": "covered"}):
            self.assertEqual(old, replay(key)["report"])

    def test_judgment_split(self):
        doc = "<p>原告甲诉称借款。</p><p>被告乙辩称已还。</p><p>本院认为双方未举证，判决如下。被告辩称无效。</p>"
        r = split_document(plain(doc))
        self.assertEqual(len(r["role_candidates"]["d"]), 1)
        self.assertNotIn("本院认为", str(r["role_candidates"]))
        self.assertIn("判决如下", r["withheld_for_evaluation"])
        self.assertNotIn("13800000000", mask("联系电话13800000000"))

    def test_news_with_early_result_is_quarantined(self):
        doc = "案例报道。法院判决已生效。原告甲诉称借款。被告乙辩称归还。"
        data = split_document(doc)
        self.assertTrue(data["review_required"])
        self.assertIn("人工重建", data["status"])
        self.assertFalse(any(data["role_candidates"].values()))
        self.assertIn(doc, data["withheld_for_evaluation"])

    def test_unassigned_material_is_visible(self):
        a = ev("agreement", "借款")
        a.topics = []
        r = simulate(loan(a))
        self.assertTrue(r["warnings"])
        self.assertEqual(find(r, "agreement")["state"], "missing")

    def test_judge_states_duty_and_prioritizes_gaps(self):
        report = simulate(EXAMPLES[0])
        opening = report["events"][1]
        self.assertEqual(opening["role"], "judge")
        self.assertIn("不代替任何一方举证", opening["content"])
        self.assertIn("建议先核对“已还款”", opening["content"])
        for f in report["findings"]:
            note = next(e for e in report["events"] if e["seq"] == f["moves"][-1])
            self.assertEqual(note["role"], "judge")
            self.assertIn(f["reason"], note["content"])
            self.assertIn("下一步核验：" + f["next"], note["content"])


if __name__ == "__main__":
    unittest.main()
