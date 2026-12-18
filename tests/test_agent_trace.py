import os
import unittest
from unittest.mock import patch

from court.agent_tools import build_tool_steps, code_step
from court.hearing import simulate
from court.live import Move, Room, schedule
from court.provider import Provider
from court.schemas import Docket, Evidence
from court.server import EXAMPLES


def debate_step():
    return next(step for step in schedule(1) if step["action"] == "debate")


class AgentTraceTest(unittest.TestCase):
    def test_simulate_returns_svg_chart(self):
        report = simulate(EXAMPLES[0])
        self.assertIn("<svg", report["chart"])
        self.assertIn("争点证据力评估", report["chart"])
        self.assertIn("分", report["chart"])

    def test_offline_room_records_tool_trace_and_human_turn_has_none(self):
        room = Room(EXAMPLES[0], "p", schedule(1))
        room.advance(Move(revision=0))
        opened = room.events[-1]
        self.assertEqual(opened["origin"], "local")
        tools = [step.get("tool") for step in opened["trace"]]
        self.assertIn("case.find_submitted_evidence", tools)
        self.assertIn("case.analyze_case", tools)
        self.assertIn("rag.search_laws", tools)
        self.assertTrue(any(step["kind"] == "think" for step in opened["trace"]))
        room.advance(Move(revision=1, speech="原告本人陈述借款经过。"))
        self.assertEqual(room.events[-1]["origin"], "human")
        self.assertNotIn("trace", room.events[-1])

    def test_web_search_step_skipped_without_key(self):
        report = simulate(EXAMPLES[0])
        with patch.dict(os.environ, {"COURT_BRAVE_KEY": ""}):
            steps, data = build_tool_steps(EXAMPLES[0], debate_step(), [], report, None,
                                           web_search=True, web_cache={})
        web = next(step for step in steps if step.get("tool") == "web.search")
        self.assertEqual(web["status"], "skipped")
        self.assertIsNone(data)

    def test_web_search_step_uses_results_when_configured(self):
        report = simulate(EXAMPLES[0])
        fake = {"support": [{"title": "最高人民法院公报案例", "url": "https://court.gov.cn/case",
                             "snippet": "裁判要旨摘要"}], "against": []}
        with patch.dict(os.environ, {"COURT_BRAVE_KEY": "test"}), \
                patch("court.agent_tools.public_search", return_value=fake) as search:
            steps, data = build_tool_steps(EXAMPLES[0], debate_step(), [], report, None,
                                           web_search=True, web_cache={})
        web = next(step for step in steps if step.get("tool") == "web.search")
        self.assertEqual(web["status"], "ok")
        self.assertEqual(web["links"][0]["url"], "https://court.gov.cn/case")
        self.assertIs(data, fake)
        search.assert_called_once()

    def test_code_step_runs_python_on_csv_evidence(self):
        case = Docket(
            title="流水核对测试", kind="loan",
            plaintiff="我出借给对方并转账。", defendant="收到部分款项。",
            evidence=[Evidence(id="E01", name="流水.csv", side="p", source="流水.csv",
                               text="id,amount\na,10.50\na,10.50\nb,2.30\n",
                               topics=["delivery"], status="checked")],
        )
        step = code_step(case)
        self.assertIsNotNone(step)
        self.assertEqual(step["kind"], "code")
        self.assertEqual(step["tool"], "python.calculate")
        self.assertIn("合计 12.80 元", step["detail"])
        self.assertIn("Decimal", step["code"])

    def test_model_thinking_becomes_reasoning_step(self):
        import court.provider as provider_module

        def fake_chat(provider, system, body, test=False):
            provider_module._REASONING.text = "先核对借款合意与交付证据，再组织回应。"
            return {"topic": "agreement", "speech": "我方主张借款合意成立，依据 E01。",
                    "refs": ["E01"], "laws": [], "reply": None}

        room = Room(EXAMPLES[0], "court", schedule(1))
        with patch("court.provider.chat", side_effect=fake_chat):
            room.advance(Move(revision=0, provider=Provider(model="test")))
        event = room.events[-1]
        self.assertNotIn("thinking", event)
        first = event["trace"][0]
        self.assertEqual(first["kind"], "reasoning")
        self.assertIn("借款合意", first["detail"])


if __name__ == "__main__":
    unittest.main()
