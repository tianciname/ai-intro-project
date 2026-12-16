"""角色自由 Python 代码工具：执行隔离、上下文传递、模型多轮工具循环与轨迹。"""
import unittest
from unittest.mock import patch

from court.code_runner import run_python
from court.hearing import simulate
from court.live import Move, Room, schedule
from court.prompts import system_prompt
from court.provider import Provider, ProviderError, generate
from court.server import EXAMPLES


def debate_step():
    return next(step for step in schedule(1) if step["action"] == "debate")


class CodeRunnerTest(unittest.TestCase):
    def test_runs_arbitrary_python_with_file_and_stdin_context(self):
        code = (
            "import json, sys\n"
            "from pathlib import Path\n"
            "ctx = json.loads(Path('input.json').read_text(encoding='utf-8'))\n"
            "stdin_ctx = json.load(sys.stdin)\n"
            "print(float(ctx['金额']) + float(stdin_ctx['金额']), len(ctx['材料']))\n"
        )
        result = run_python(code, {"金额": "12.5", "材料": ["E01", "E02"]})
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["exit_code"], 0)
        self.assertIn("25.0", result["stdout"])
        self.assertIn("2", result["stdout"])
        self.assertGreaterEqual(result["duration_ms"], 0)

    def test_timeout_is_reported(self):
        result = run_python("import time\ntime.sleep(2)\n", {}, timeout=1)
        self.assertEqual(result["status"], "timeout")
        self.assertIn("超过 1 秒", result["error"])

    def test_syntax_error_returns_error_with_stderr(self):
        result = run_python("def broken(:\n    pass\n", {})
        self.assertEqual(result["status"], "error")
        self.assertNotEqual(result["exit_code"], 0)
        self.assertIn("SyntaxError", result["stderr"])

    def test_collects_output_files_and_svg(self):
        code = (
            "from pathlib import Path\n"
            "Path('result.txt').write_text('核对完成', encoding='utf-8')\n"
            "Path('chart.svg').write_text('<svg xmlns=\"http://www.w3.org/2000/svg\"><rect width=\"10\" height=\"10\"/></svg>', encoding='utf-8')\n"
            "print('done')\n"
        )
        result = run_python(code, {})
        self.assertEqual(result["status"], "ok", result)
        names = [item["name"] for item in result["files"]]
        self.assertIn("result.txt", names)
        self.assertIn("chart.svg", names)
        self.assertIn("<svg", result["svg"])
        self.assertIn("done", result["stdout"])

    def test_server_secrets_are_not_exposed_in_environment(self):
        code = "import os\nprint(os.environ.get('DEEPSEEK_API_KEY', 'missing'), os.environ.get('COURT_MCP_TOKEN', 'missing'))\n"
        with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "secret-value", "COURT_MCP_TOKEN": "token-value"}):
            result = run_python(code, {})
        self.assertEqual(result["status"], "ok", result)
        self.assertNotIn("secret-value", result["stdout"])
        self.assertNotIn("token-value", result["stdout"])
        self.assertEqual(result["stdout"].strip(), "missing missing")

    def test_prompt_declares_free_code_protocol(self):
        text = system_prompt("judge", "debate")
        self.assertIn("python", text)
        self.assertIn("input.json", text)
        self.assertIn("自由编写", text)


class AgentCodeLoopTest(unittest.TestCase):
    def test_generate_runs_requested_code_and_feeds_result_back(self):
        step = debate_step()
        calls = []

        def fake_chat(provider, system, body, test=False):
            calls.append(body)
            if len(calls) == 1:
                return {
                    "python": (
                        "import json\n"
                        "ctx = json.load(open('input.json', encoding='utf-8'))\n"
                        "print('材料数量', len(ctx['材料']))\n"
                    ),
                    "purpose": "核对案卷材料数量",
                }
            self.assertIn("代码执行记录", body)
            record = body["代码执行记录"][0]
            self.assertEqual(record["状态"], "ok")
            self.assertEqual(record["退出码"], 0)
            self.assertIn("材料数量", record["标准输出"])
            self.assertIn("SVG已生成", record)
            return {"topic": "agreement", "speech": "经代码核对，本案登记材料数量已确认。",
                    "refs": [], "laws": [], "reply": None}

        with patch("court.provider.chat", side_effect=fake_chat):
            event = generate(Provider(model="test"), step, EXAMPLES[0], [], simulate(EXAMPLES[0]))
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(event["code_steps"]), 1)
        tool = event["code_steps"][0]
        self.assertEqual(tool["tool"], "python.run")
        self.assertEqual(tool["status"], "ok")
        self.assertEqual(tool["args"]["round"], 1)
        self.assertIn("json.load", tool["code"])
        self.assertIn("材料数量", tool["output"])

    def test_code_failure_is_reported_to_model_and_trace(self):
        step = debate_step()
        calls = []

        def fake_chat(provider, system, body, test=False):
            calls.append(body)
            if len(calls) == 1:
                return {"python": "raise ValueError('故意失败')", "purpose": "测试错误"}
            record = body["代码执行记录"][0]
            self.assertEqual(record["状态"], "error")
            self.assertIn("故意失败", record["标准错误"])
            return {"topic": "agreement", "speech": "代码失败后仍按卷内材料作出说明。",
                    "refs": [], "laws": [], "reply": None}

        with patch("court.provider.chat", side_effect=fake_chat):
            event = generate(Provider(model="test"), step, EXAMPLES[0], [], simulate(EXAMPLES[0]))
        self.assertEqual(event["code_steps"][0]["status"], "error")
        self.assertIn("故意失败", event["code_steps"][0]["output"])

    def test_max_code_rounds_guard(self):
        step = debate_step()
        calls = []

        def fake_chat(provider, system, body, test=False):
            calls.append(body)
            return {"python": "print(1)", "purpose": "循环"}

        with patch("court.provider.chat", side_effect=fake_chat):
            with self.assertRaises(ProviderError) as ctx:
                generate(Provider(model="test"), step, EXAMPLES[0], [], simulate(EXAMPLES[0]))
        self.assertIn("超过上限", str(ctx.exception))
        self.assertEqual(len(calls), 4)

    def test_live_trace_includes_python_run_step(self):
        calls = []

        def fake_chat(provider, system, body, test=False):
            calls.append(body)
            if len(calls) == 1:
                return {"python": "print('计算结果', 2 + 3)", "purpose": "计算"}
            return {"topic": "agreement", "speech": "经计算核对，相关金额关系已确认。",
                    "refs": [], "laws": [], "reply": None}

        room = Room(EXAMPLES[0], "court", schedule(1))
        with patch("court.provider.chat", side_effect=fake_chat):
            room.advance(Move(revision=0, provider=Provider(model="test")))
        tools = [item.get("tool") for item in room.events[-1]["trace"]]
        self.assertIn("python.run", tools)
        step = next(item for item in room.events[-1]["trace"] if item.get("tool") == "python.run")
        self.assertIn("5", step["output"])


if __name__ == "__main__":
    unittest.main()