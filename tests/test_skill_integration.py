"""Exercise native court inputs, outgoing prompts, privacy and record checks."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from court import prompts
from court.hearing import simulate
from court.live import Room
from court.provider import Provider, context_for, generate
from court.schemas import Docket, Evidence
from court.skill_tools import check_record, prepare_turn


class SkillIntegration(unittest.TestCase):
    def setUp(self):
        self.case = Docket(title="设备交付示例", kind="general", plaintiff="请求履行交付约定。",
                           defendant="交付记录尚待核对。", p_context="PRIVATE_P", d_context="PRIVATE_D",
                           evidence=[Evidence(id="E01", name="示例合同", side="p", text="约定交付两台设备。", topics=["basis", "breach"])])
        self.report = simulate(self.case)
        self.history = [
            dict(seq=1, role="clerk", phase="开庭", content="开始记录", topic=None, refs=[], laws=[], reply=None, origin="clerk", model=False),
            dict(seq=2, role="judge", phase="法庭调查", content="请说明交付情况。", topic="breach", refs=["E01"], laws=[], reply=1, origin="local", model=False),
            dict(seq=3, role="p", phase="法庭调查", content="我方已经提交合同。", topic="breach", refs=["P"], laws=[], reply=2, origin="human", model=False),
            dict(seq=4, role="witness", phase="法庭调查", content="仅说明已登记的见闻。", topic="breach", refs=[], laws=[], reply=2, origin="local", model=False),
        ]

    def test_all_native_scheduled_helpers_accept_current_context(self):
        for step in prompts.schedule(1, ("witness", "expert")):
            with self.subTest(role=step["role"], action=step["action"]):
                result = prepare_turn(self.case, step, self.history, self.report)
                for value in result.values():
                    self.assertTrue(value["ok"], value)
                context = context_for(self.case, step, self.history, self.report)
                text = json.dumps(context)
                if step["role"] in {"p", "p_lawyer"}:
                    self.assertNotIn("PRIVATE_D", text)
                elif step["role"] in {"d", "d_lawyer"}:
                    self.assertNotIn("PRIVATE_P", text)
                else:
                    self.assertNotIn("PRIVATE_P", text)
                    self.assertNotIn("PRIVATE_D", text)

    def test_actual_generation_sends_loaded_party_skill(self):
        step = next(s for s in prompts.schedule(1) if s["role"] == "p" and s["action"] == "statement")
        reply = dict(speech="我提交的《示例合同》记载了双方约定的交付事项，目前具体交付情况仍需要结合其他材料核对。我请求对方说明已交付设备的数量和相应记录，对尚不清楚的部分暂不作确定陈述。", topic="breach", refs=["E01"], laws=[], reply=2)
        with patch("court.provider.chat", return_value=reply) as chat:
            event = generate(Provider(model="test"), step, self.case, self.history, self.report)
        system, context = chat.call_args.args[1:3]
        self.assertIn("当事人专业 Skill（原告）", system)
        self.assertIn("材料名称", system)
        self.assertTrue(context["技能辅助整理"]["party-statement"]["ok"])
        self.assertEqual(event["topic"], "breach")

    def test_phase_references_are_selected_and_runtime_files_affect_hash(self):
        self.assertIn("evidence-review", prompts.reference_paths("p_lawyer", "debate")[0])
        self.assertEqual(prompts.reference_paths("p_lawyer", "final"), ())
        self.assertNotIn("质证回应", prompts.role_skill_prompt("p", "statement"))
        self.assertIn("质证回应", prompts.role_skill_prompt("p", "challenge"))
        original = prompts.skill_versions()["court-judge"]["sha256"]
        read_bytes = Path.read_bytes
        def modified(path):
            data = read_bytes(path)
            return data + b"\nchanged" if path.name == "hearing-review.md" else data
        with patch.object(Path, "read_bytes", modified):
            self.assertNotEqual(original, prompts.skill_versions()["court-judge"]["sha256"])

    def test_record_check_preserves_events_and_handles_legacy_sources(self):
        before = copy.deepcopy(self.history)
        result = check_record(self.case, self.history)
        self.assertTrue(result["checked"], result)
        self.assertEqual(self.history, before)
        bad = copy.deepcopy(self.history)
        bad[2]["reply"] = 999
        self.assertFalse(check_record(self.case, bad)["checked"])
        room = Room(self.case, "court", prompts.schedule(1))
        self.assertTrue(room.view()["record_check"]["checked"])

    def test_no_helper_copies_long_evidence_or_history_text(self):
        case = self.case.model_copy(deep=True)
        case.evidence[0].text = "LONG_RAW_CONTENT" * 300
        step = next(s for s in prompts.schedule(1) if s["role"] == "p_lawyer")
        result = prepare_turn(case, step, self.history, self.report)
        text = json.dumps(result)
        self.assertNotIn("LONG_RAW_CONTENT", text)
        self.assertNotIn(self.history[1]["content"], text)


if __name__ == "__main__":
    unittest.main()
