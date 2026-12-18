"""互动席位、来源完整性与兼容模型协议的回归测试。全程仅访问本机。"""
import hashlib
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
import threading
import unittest
from unittest.mock import patch

from PIL import Image
from fastapi import HTTPException

from court.live import (Move, Room, Start, schedule, advance, close, start, local_turn, split_points,
                        test_provider as check_provider)
from court.provider import plain_outcomes
from court.provider import Provider, ProviderError, context_for, endpoint, generate
from court.provider import summarize_stages, validate_verdict
from court.schemas import Docket, Evidence
from court.server import EXAMPLES, PUBLIC, ROOT, configuration
from court.hearing import simulate


def next_auto(room, provider=None):
    while room.view()["next"] and not room.view()["waiting"]:
        room.advance(Move(revision=room.index, provider=provider))


class Interactive(unittest.TestCase):
    def test_control_of_each_seat_and_trace(self):
        for seat in ("p_lawyer", "d_lawyer", "p", "d", "court"):
            with self.subTest(seat=seat):
                room = Room(EXAMPLES[0], seat, schedule(2))
                while room.view()["next"]:
                    if room.view()["waiting"]:
                        room.advance(Move(revision=room.index, speech="请核实借款合意和借条来源。", topic="agreement"))
                    else:
                        room.advance(Move(revision=room.index))
                r = room.final
                self.assertEqual(0 if seat == "court" else 2 if seat.endswith("lawyer") else 5,
                                 sum(e["origin"] == "human" for e in room.events))
                self.assertEqual(r["closing"], room.events[-2]["content"])
                self.assertEqual(r["events"], room.events)
                self.assertEqual(0, r["model_moves"])
                for i, event in enumerate(room.events, 1):
                    self.assertEqual(event["seq"], i)
                    self.assertEqual(event["role"] == seat, event["origin"] == "human")
                    if event["reply"]:
                        self.assertLess(event["reply"], i)
                for f in r["findings"]:
                    self.assertEqual(f["moves"], [e["seq"] for e in room.events if e["topic"] == f["key"]])

    def test_wrong_actor_stale_revision_and_duplicate(self):
        room = Room(EXAMPLES[0], "p", schedule(1))
        with self.assertRaises(HTTPException):
            room.advance(Move(revision=0, speech="跳过法官"))
        next_auto(room)
        self.assertTrue(room.view()["waiting"])
        for invalid in (Move(revision=0, speech="旧请求"), Move(revision=room.index),
                        Move(revision=room.index, speech="错误引用", refs=["E71"]),
                        Move(revision=room.index, speech="错误回应", reply=100),
                        Move(revision=room.index, speech="跨案由", topic="license")):
            with self.assertRaises(HTTPException):
                room.advance(invalid)
            self.assertEqual(len(room.events), 2)
        correct = Move(revision=room.index, speech="我要求返还借款。")
        room.advance(correct)
        self.assertEqual(room.case.plaintiff, correct.speech)
        with self.assertRaises(HTTPException):
            room.advance(correct)

    def test_supplement_answers_pending_request(self):
        self.assertEqual(split_points("1. 我收到80万元\n2. 但这不是借款。"),
                         ["我收到80万元", "但这不是借款。"])
        self.assertEqual(plain_outcomes("返还本金：undetermined。"),
                         "返还本金：暂无法判断。")
        self.assertEqual(plain_outcomes("结果为undetermined"), "结果为暂无法判断")
        case = EXAMPLES[0]
        step = next(item for item in schedule(1) if item["action"] == "supplement")
        history = [{"role": "d", "content": "我申请补充提交80万元的会计凭证，庭后提供。",
                    "procedural": False, "seq": 7}]
        turn = local_turn(case, step, history, simulate(case))
        self.assertIn("会计凭证", turn["content"])
        self.assertIn("准许", turn["content"])
        self.assertIn("三日", turn["content"])
        self.assertGreaterEqual(len(turn["points"]), 3)

    def test_stage_summary_and_element_review(self):
        event = lambda seq, role, phase, content: {
            "seq": seq, "role": role, "phase": phase, "content": content,
            "refs": ["E01"], "procedural": False, "origin": "model"}
        summaries = summarize_stages(None, [
            ("investigation", "法庭调查", [
                event(3, "p_lawyer", "法庭调查", "转账记录显示 80 万元到账，被告否认借款合意。")]),
            ("debate", "法庭辩论", [
                event(10, "d_lawyer", "第 1 轮辩论", "备注是原告单方填写，不能证明双方达成借款合意。")]),
        ])
        self.assertEqual(summaries["investigation"]["source"], "rules")
        self.assertIn("80 万元", summaries["investigation"]["summary"])
        verdict = validate_verdict([{
            "claim": "归还借款本金", "outcome": "not_supported",
            "reason": "原告未能证明借款合意。", "refs": ["E01"], "laws": [],
            "elements": [
                {"name": "借款合意", "status": "unsatisfied", "evidence": [], "note": "被告否认。"},
                {"name": "款项交付", "status": "satisfied", "evidence": ["E01"], "note": "转账记录。"},
            ],
        }], {"E01"}, set())
        self.assertEqual(verdict[0]["elements"][0]["status"], "unsatisfied")
        self.assertEqual(verdict[0]["elements"][1]["evidence"], ["E01"])

    def test_material_can_change_review_and_link_to_statement(self):
        case = EXAMPLES[0].model_copy(update={"evidence":[]})
        room = Room(case, "d_lawyer", schedule(1))
        next_auto(room)
        ev = Evidence(id="E01", side="d", name="还款回单", text="2025年7月12日，已归还 20,000 元。",
                      topics=["repaid"], status="checked")
        with self.assertRaises(HTTPException):
            room.advance(Move(revision=room.index, speech="越权", evidence=[ev.model_copy(update={"side":"p"})]))
        self.assertFalse(room.case.evidence)
        room.advance(Move(revision=room.index, speech="请核对这份回单。", evidence=[ev]))
        self.assertEqual(room.events[-1]["refs"], ["E01"])
        self.assertEqual(room.events[-1]["topic"], "repaid")
        self.assertEqual(room.events[-2]["role"], "clerk")
        next_auto(room)
        f = next(f for f in room.final["findings"] if f["key"]=="repaid")
        self.assertIn("E01", f["positive"])
        self.assertEqual(room.case.evidence, [ev])
        self.assertFalse(case.evidence)

    def test_close_terminates_room(self):
        state = start(Start(docket=EXAMPLES[0], seat="court", rounds=1))
        close(state["id"])
        with self.assertRaises(HTTPException) as error:
            advance(state["id"], Move(revision=0))
        self.assertEqual(error.exception.status_code, 404)


class PublicMaterials(unittest.TestCase):
    def test_all_images_traceable_and_unmodified(self):
        cfg = configuration()
        mapped = []
        for c in cfg["public"]:
            self.assertNotIn("target", c)
            case = Docket.model_validate(c["docket"])
            self.assertEqual(case.model_dump(), c["docket"])
            self.assertFalse(case.use_model)
            for eid, ids in c.get("attachments", {}).items():
                self.assertIn(eid, {e.id for e in case.evidence})
                mapped.extend(ids)
        self.assertGreaterEqual(len(cfg["public"]), 8)
        self.assertGreaterEqual(len(mapped), 9)
        self.assertCountEqual(mapped, cfg["manifest"].keys())
        for key, record in cfg["manifest"].items():
            self.assertEqual(record["path"], "/static/exhibits/"+key+".jpg")
            self.assertTrue(record["origin"].startswith("https://"))
            data = (ROOT/"web"/"exhibits"/(key+".jpg")).read_bytes()
            self.assertEqual(record["sha256"], hashlib.sha256(data).hexdigest())
            self.assertEqual(record["size"], len(data))
            with Image.open(BytesIO(data)) as img:
                self.assertEqual(record["resolution"], list(img.size))
                img.verify()

    def test_public_judgment_checksum(self):
        blob = (ROOT / "data/reference/BJ23.pdf").read_bytes()
        self.assertTrue(blob.startswith(b"%PDF"))
        self.assertEqual(hashlib.sha256(blob).hexdigest(), PUBLIC["BJ23"]["asset_hash"])

    def test_answer_and_strategy_separation(self):
        for c in PUBLIC.values():
            case = Docket.model_validate(c["docket"]).model_copy(update={"p_context":"未公开甲", "d_argument":"未公开乙"})
            report = simulate(case)
            for step in schedule(1):
                ctx = context_for(case, step, [], report)
                text = json.dumps(ctx, ensure_ascii=False)
                self.assertNotIn(c["target"]["result"], text)
                if not step["role"].startswith("d"):
                    self.assertNotIn("未公开乙", text)
                if not step["role"].startswith("p"):
                    self.assertNotIn("未公开甲", text)

class ModelIntegration(unittest.TestCase):
    def test_real_http_adapter_and_reply_history(self):
        env_patch = patch.dict(os.environ, {"COURT_ALLOW_LOCAL_PROVIDER_TEST": "1"})
        env_patch.start()
        self.addCleanup(env_patch.stop)
        log = []
        class FakeChat(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                ctx = json.loads(body["messages"][1]["content"])
                log.append((self.path, self.headers.get("Authorization"), ctx))
                text = "OK"
                if "已发表" in ctx:
                    last = ctx["已发表"][-1]
                    text = json.dumps(dict(speech="针对刚才的陈述，请核对 E01 所载的借款用途和签名。",
                                           topic="agreement", refs=["E01"], laws=["C667"], reply=last["seq"]))
                data = json.dumps({"choices":[{"message":{"content":text}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), FakeChat) as server:
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                provider = Provider(base_url=f"http://127.0.0.1:{server.server_port}/v1", model="test-model",
                                    key="temporary-dummy-key")
                self.assertTrue(check_provider(provider)["ok"])
                self.assertEqual(log[0], ("/v1/chat/completions","Bearer temporary-dummy-key",{"message":"连接测试"}))
                room = Room(EXAMPLES[0], "p_lawyer", schedule(2))
                next_auto(room, provider)
                self.assertTrue(room.view()["waiting"])
                with self.assertRaises(HTTPException):
                    room.advance(Move(revision=room.index, provider=provider))
                room.advance(Move(revision=room.index, speech="原告律师第一次当庭回应", refs=["E01"]))
                next_auto(room, provider)
                self.assertTrue(any("已发表" in item[2] and item[2]["已发表"]
                                    and item[2]["已发表"][-1]["content"] == "原告律师第一次当庭回应"
                                    for item in log))
                room.advance(Move(revision=room.index, speech="原告律师第二次当庭回应", topic="agreement"))
                next_auto(room, provider)
                self.assertTrue(any("已发表" in item[2] and item[2]["已发表"]
                                    and item[2]["已发表"][-1]["content"] == "原告律师第二次当庭回应"
                                    for item in log))
                self.assertIn("证据复核摘要", log[-1][2])
                self.assertEqual(room.final["model_moves"], 16)
                # 18 次正常请求 + 摘要请求遇到非 JSON 响应后同参数重试 1 次。
                self.assertEqual(len(log), 19)
                self.assertEqual(room.view()["summaries"]["investigation"]["source"], "rules")
                self.assertTrue(room.view()["summaries"]["debate"]["summary"])
                self.assertNotIn("temporary-dummy-key", repr(room))
                self.assertEqual(room.events[1]["origin"], "model")
            finally:
                server.shutdown()
                t.join(3)

    def test_topic_is_restored_when_the_model_repeats_the_question(self):
        # 真实调用里模型偶尔会回抄争点问句或给编号加引号，按唯一匹配还原。
        report = simulate(EXAMPLES[0])
        finding = report["findings"][0]
        reply = {"speech": "先核对借款合意与交付。", "topic": "“" + finding["question"] + "”",
                 "refs": [], "laws": [], "reply": None}
        with patch("court.provider.chat", return_value=reply):
            event = generate(Provider(model="test"), schedule(1)[0], EXAMPLES[0], [], report)
        self.assertEqual(event["topic"], finding["key"])

    def test_invalid_replies_do_not_advance_and_can_resume_offline(self):
        state = start(Start(docket=EXAMPLES[0], seat="court", rounds=1))
        response = dict(speech="请核对借款。", topic="agreement", refs=[], laws=[], reply=None)
        try:
            for change in ({"speech":"参见 E99"}, {"refs":["E99"]}, {"laws":["C999"]},
                           {"topic":"creation"}, {"reply":99}, {"speech":"<think>todo</think>"}, {"speech":""}):
                with patch("court.provider.chat", return_value=response | change):
                    with self.assertRaises(HTTPException) as err:
                        advance(state["id"], Move(revision=0, provider=Provider(model="test")))
                    self.assertEqual(err.exception.status_code, 502)
            # 多出的键只是模型附带的解释字段，忽略即可，不因此中断庭审。
            with patch("court.provider.chat", return_value=response | {"note": "补充说明"}):
                extra = advance(state["id"], Move(revision=0, provider=Provider(model="test")))
            self.assertEqual(extra["events"][-1]["origin"], "model")
            data = advance(state["id"], Move(revision=extra["revision"]))
            self.assertEqual(data["revision"], 2)
            self.assertEqual(data["events"][-1]["origin"], "local")
        finally:
            close(state["id"])

    def test_invalid_citation_is_repaired_once_with_scope_feedback(self):
        step = schedule(1)[0]
        report = simulate(EXAMPLES[0])
        bad = {"speech": "参见 E99，请求不成立。", "topic": "agreement", "refs": [], "laws": [], "reply": None}
        good = {"speech": "请双方围绕借款合意举证。", "topic": "agreement", "refs": [], "laws": [], "reply": None}
        calls = []

        def fake(provider, system, body):
            calls.append(body)
            return bad if len(calls) == 1 else good

        with patch("court.provider.chat", side_effect=fake):
            event = generate(Provider(model="test"), step, EXAMPLES[0], [], report)
        self.assertEqual(len(calls), 2)
        self.assertIn("E99", calls[1]["上次输出校验未通过"])
        self.assertIn("E01", calls[1]["上次输出校验未通过"])
        self.assertEqual(event["content"], good["speech"])

        calls.clear()

        def always_bad(provider, system, body):
            calls.append(body)
            return bad

        with patch("court.provider.chat", side_effect=always_bad):
            with self.assertRaises(ProviderError):
                generate(Provider(model="test"), step, EXAMPLES[0], [], report)
        self.assertEqual(len(calls), 2)

    def test_endpoint_validation(self):
        for address in ["http://example.com/v1", "https://user:secret@example.org/v1",
                        "https://10.0.1.3/", "http://localhost:123/v1?id=secret", "file:///a"]:
            with self.assertRaises(ProviderError):
                endpoint(address)
        self.assertEqual(endpoint("http://127.0.0.1:8501/v1/chat/completions"),
                         "http://127.0.0.1:8501/v1/chat/completions")


if __name__ == "__main__":
    unittest.main()
