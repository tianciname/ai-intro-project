"""模型响应解析的重试边界测试。"""
import json
import os
import unittest
from unittest.mock import patch

from court.provider import Provider, ProviderError, chat


class _Resp:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, limit):
        return json.dumps(self.payload, ensure_ascii=False).encode("utf-8")


class _Opener:
    def __init__(self, contents):
        self.contents = iter(contents)
        self.calls = 0

    def open(self, request, timeout=None):
        self.calls += 1
        return _Resp({"choices": [{"message": {"content": next(self.contents)}}]})


class ChatRetryTest(unittest.TestCase):
    def test_invalid_json_is_retried_once(self):
        opener = _Opener(["被截断的 {", '{"speech":"ok","topic":"agreement","refs":[],"laws":[],"reply":null}'])
        provider_value = Provider(base_url="http://127.0.0.1:9", model="local-test")
        with patch.dict(os.environ, {"COURT_ALLOW_LOCAL_PROVIDER_TEST": "1"}), patch("court.provider.build_opener", return_value=opener):
            result = chat(provider_value, "system", {"case": "x"})
        self.assertEqual(opener.calls, 2)
        self.assertEqual(result["speech"], "ok")

    def test_two_invalid_responses_raise_provider_error(self):
        opener = _Opener(["还是坏的 {", "也是坏的 {"])
        provider_value = Provider(base_url="http://127.0.0.1:9", model="local-test")
        with patch.dict(os.environ, {"COURT_ALLOW_LOCAL_PROVIDER_TEST": "1"}), patch("court.provider.build_opener", return_value=opener):
            with self.assertRaises(ProviderError):
                chat(provider_value, "system", {"case": "x"})
        self.assertEqual(opener.calls, 2)

    def test_non_object_json_is_treated_as_invalid(self):
        opener = _Opener(["[]", '{"ok": true}'])
        provider_value = Provider(base_url="http://127.0.0.1:9", model="local-test")
        with patch.dict(os.environ, {"COURT_ALLOW_LOCAL_PROVIDER_TEST": "1"}), patch("court.provider.build_opener", return_value=opener):
            result = chat(provider_value, "system", {"case": "x"})
        self.assertEqual(opener.calls, 2)
        self.assertTrue(result["ok"])

    def test_deepseek_review_budget_is_large_enough_for_verdict(self):
        class Capture:
            def open(self, request, timeout=None):
                self.payload = json.loads(request.data.decode("utf-8"))
                return _Resp({"choices": [{"message": {"content": '{"ok": true}'}}]})

        opener = Capture()
        provider_value = Provider(base_url="https://api.deepseek.com", model="deepseek-flash", key="test-key")
        with patch("court.provider.endpoint", return_value="https://api.deepseek.com/chat/completions"), \
                patch("court.provider.build_opener", return_value=opener):
            chat(provider_value, "system", {"case": "x"})
        self.assertEqual(opener.payload["max_tokens"], 16384)
        self.assertEqual(opener.payload["reasoning_effort"], "low")


if __name__ == "__main__":
    unittest.main()