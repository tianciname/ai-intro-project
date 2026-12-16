"""角色自由 Python 代码工具：执行隔离、上下文传递、模型多轮工具循环与轨迹。"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from court.code_runner import run_python
from court.hearing import simulate
from court.live import Move, Room, schedule
from court.prompts import system_prompt
from court.provider import Provider, ProviderError, TurnCancelled, generate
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
        self.assertIn("联网默认禁止", text)

    def test_network_blocked_by_default_and_attempts_logged(self):
        code = (
            "import urllib.request\n"
            "try:\n"
            "    urllib.request.urlopen('http://127.0.0.1:9', timeout=1)\n"
            "except Exception as exc:\n"
            "    print(type(exc).__name__)\n"
        )
        result = run_python(code, {})
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["network"], "blocked")
        self.assertGreaterEqual(result["network_attempts"], 1)
        self.assertIn("URLError", result["stdout"])

    def test_network_allowed_when_case_enables_it(self):
        result = run_python("import socket\nprint(socket.gethostbyname('localhost'))\n", {}, allow_network=True)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["network"], "allowed")
        self.assertEqual(result["network_attempts"], 0)

    def test_memory_limit_stops_large_allocation(self):
        result = run_python("x = bytearray(700 * 1024 * 1024)\nprint(len(x))\n", {}, timeout=10)
        self.assertNotEqual(result["status"], "ok", result)
        self.assertLess(result["duration_ms"], 8000)

    def test_output_length_is_capped(self):
        result = run_python("print('x' * 50000)\n", {})
        self.assertEqual(result["status"], "ok", result)
        self.assertLess(len(result["stdout"]), 12500)

    def test_cancel_event_stops_running_code(self):
        event = threading.Event()
        timer = threading.Timer(0.3, event.set)
        timer.start()
        started = time.monotonic()
        try:
            result = run_python("import time\ntime.sleep(10)\n", {}, timeout=10, cancel_event=event)
        finally:
            timer.cancel()
        elapsed = time.monotonic() - started
        self.assertEqual(result["status"], "cancelled")
        self.assertLess(elapsed, 4)

    def test_timeout_kills_child_process_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            pidfile = Path(tmp) / "child.pid"
            code = (
                "import subprocess, sys, time\n"
                "child = subprocess.Popen([sys.executable, '-c', "
                "\"import os, time; open(r'%s', 'w').write(str(os.getpid())); time.sleep(30)\"])\n"
                "time.sleep(30)\n"
            ) % pidfile.as_posix()
            started = time.monotonic()
            result = run_python(code, {}, timeout=1)
            elapsed = time.monotonic() - started
            self.assertEqual(result["status"], "timeout", result)
            self.assertLess(elapsed, 5)
            deadline = time.monotonic() + 2
            while not pidfile.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            if pidfile.exists():
                pid = pidfile.read_text(encoding="utf-8").strip()
                time.sleep(0.2)
                self.assertFalse(self._process_alive(pid), f"子进程 {pid} 未被清理")

    @staticmethod
    def _process_alive(pid):
        if os.name == "nt":
            output = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                                    capture_output=True, text=True, timeout=10).stdout
            return pid in output
        try:
            os.kill(int(pid), 0)
            return True
        except OSError:
            return False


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

    def test_generate_records_audit_and_network_policy(self):
        step = debate_step()
        calls = []
        with tempfile.TemporaryDirectory() as tmp:
            def fake_chat(provider, system, body, test=False):
                calls.append(body)
                if len(calls) == 1:
                    self.assertEqual(body["代码工具策略"]["联网"], "禁止")
                    return {"python": "print('审计测试', 6 * 7)", "purpose": "核对乘积"}
                return {"topic": "agreement", "speech": "经代码核对，乘积为四十二。",
                        "refs": [], "laws": [], "reply": None}

            with patch.dict(os.environ, {"COURT_DATA_DIR": tmp}), \
                    patch("court.provider.chat", side_effect=fake_chat):
                event = generate(Provider(model="test"), step, EXAMPLES[0], [], simulate(EXAMPLES[0]),
                                 audit_context={"case_id": "case-audit-test"})
            self.assertEqual(event["code_steps"][0]["policy"]["network"], "blocked")
            lines = (Path(tmp) / "code-audit.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)
            record = json.loads(lines[0])
            self.assertEqual(record["case_id"], "case-audit-test")
            self.assertEqual(record["purpose"], "核对乘积")
            self.assertEqual(record["network"], "blocked")
            self.assertEqual(len(record["code_sha256"]), 64)

    def test_generate_respects_case_network_switch(self):
        step = debate_step()
        calls = []

        def fake_chat(provider, system, body, test=False):
            calls.append(body)
            if len(calls) == 1:
                self.assertEqual(body["代码工具策略"]["联网"], "允许")
                return {"python": "print('network-switch')", "purpose": "确认开关"}
            return {"topic": "agreement", "speech": "已确认案件级代码联网开关生效。",
                    "refs": [], "laws": [], "reply": None}

        with tempfile.TemporaryDirectory() as tmp, \
                patch.dict(os.environ, {"COURT_DATA_DIR": tmp}), \
                patch("court.provider.chat", side_effect=fake_chat):
            event = generate(Provider(model="test"), step, EXAMPLES[0], [], simulate(EXAMPLES[0]),
                             allow_code_network=True)
        self.assertEqual(event["code_steps"][0]["policy"]["network"], "allowed")

    def test_generate_cancel_event_aborts_before_code_runs(self):
        step = debate_step()
        event_flag = threading.Event()

        def fake_chat(provider, system, body, test=False):
            event_flag.set()
            return {"python": "print('should not run')", "purpose": "取消测试"}

        with patch("court.provider.chat", side_effect=fake_chat):
            with self.assertRaises(TurnCancelled):
                generate(Provider(model="test"), step, EXAMPLES[0], [], simulate(EXAMPLES[0]),
                         cancel_event=event_flag)

    def test_generate_code_total_budget_guard(self):
        step = debate_step()
        with patch("court.provider.chat", side_effect=[{"python": "print(1)", "purpose": "预算"}]), \
                patch("court.provider.CODE_TOTAL_SECONDS", 0):
            with self.assertRaises(ProviderError) as ctx:
                generate(Provider(model="test"), step, EXAMPLES[0], [], simulate(EXAMPLES[0]))
        self.assertIn("总预算", str(ctx.exception))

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