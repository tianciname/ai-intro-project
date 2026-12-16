"""庭审推进进度与取消注册表的最小单元测试。"""
import threading
import unittest
from unittest.mock import patch

from court import persistent
from court.hearing import simulate
from court.live import schedule
from court.provider import Provider, generate
from court.server import EXAMPLES


class ProgressRegistryTest(unittest.TestCase):
    def tearDown(self):
        with persistent._ACTIVE_LOCK:
            persistent._ACTIVE_RUNS.pop("run-progress-test", None)

    def test_idle_snapshot_and_update(self):
        with persistent._ACTIVE_LOCK:
            persistent._ACTIVE_RUNS.pop("run-progress-test", None)
        self.assertEqual(persistent._progress_snapshot("run-progress-test")["state"], "idle")

        event = threading.Event()
        with persistent._ACTIVE_LOCK:
            persistent._ACTIVE_RUNS["run-progress-test"] = {
                "state": "running", "stage": "starting", "message": "准备",
                "started_at": 1.0, "updated_at": 1.0, "_cancel": event,
            }
        persistent._progress_update("run-progress-test", {
            "stage": "code_running", "message": "正在运行角色编写的 Python", "code_round": 2,
        })
        snapshot = persistent._progress_snapshot("run-progress-test")
        self.assertEqual(snapshot["stage"], "code_running")
        self.assertEqual(snapshot["code_round"], 2)
        self.assertNotIn("_cancel", snapshot)
        event.set()
        self.assertTrue(event.is_set())

    def test_cancel_event_stops_after_model_tool_request(self):
        step = dict(next(item for item in schedule(1) if item["action"] == "debate"))
        event = threading.Event()

        def fake_chat(provider, system, body, test=False):
            event.set()
            return {"python": "print('never')", "purpose": "取消"}

        with patch("court.provider.chat", side_effect=fake_chat):
            with self.assertRaises(Exception) as ctx:
                generate(Provider(model="test"), step, EXAMPLES[0], [], simulate(EXAMPLES[0]),
                         cancel_event=event)
        self.assertIn("取消", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()