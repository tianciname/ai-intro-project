"""互动席位、来源完整性与兼容模型协议的回归测试。全程仅访问本机。"""
import hashlib
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
import threading
import unittest
from unittest.mock import patch

from PIL import Image
from fastapi import HTTPException

from court.live import Move, Room, Start, schedule, advance, close, start, local_turn, test_provider as check_provider
from court.provider import Provider, ProviderError, context_for, endpoint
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
                self.assertEqual(0 if seat == "court" else 2, sum(e["origin"] == "human" for e in room.events))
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

    def test_judge_duties_persona_and_review_context(self):
        from court.provider import PERSONAS

        self.assertIn("中立的模拟审判长", PERSONAS["judge"])
        self.assertIn("不代替任何一方举证", PERSONAS["judge"])
        case = EXAMPLES[0]
        report = simulate(case)
        for action in ("open", "ask", "review"):
            step = next(s for s in schedule(1) if s["role"] == "judge" and s["action"] == action)
            summary = context_for(case, step, [], report)["证据复核摘要"]
            self.assertTrue(summary)
            self.assertTrue(all(set(x) == {"争点", "状态", "依据"} for x in summary))

    def test_local_judge_review_lists_unresolved_issues(self):
        room = Room(EXAMPLES[0], "court", schedule(1))
        next_auto(room)
        review = next(e for e in reversed(room.events)
                      if e["role"] == "judge" and e["phase"] == "归纳与评议")
        self.assertIn("尚待核实的争点", review["content"])
        self.assertIn("已还款", review["content"])
        opening = next(e for e in room.events if e["role"] == "judge")
        self.assertIn("不代替任何一方举证", opening["content"])

    def test_local_plaintiff_lawyer_picks_matching_checked_evidence(self):
        case = Docket(
            title="借款合意测试",
            plaintiff="原告主张被告借款，并以借条为证。",
            defendant="被告辩称双方不存在借款合意。",
            evidence=[
                Evidence(id="E01", side="p", name="待核草稿", text="草稿提到借款。",
                         topics=["agreement"], status="pending"),
                Evidence(id="E02", side="p", name="借条原件", text="借条载明被告向原告借款五万元。",
                         topics=["agreement"], status="checked"),
            ],
        )
        report = simulate(case)
        history = [
            {"seq": 1, "role": "judge", "phase": "开庭", "topic": None, "origin": "local",
             "content": "现在开庭。", "refs": [], "laws": [], "reply": None},
            {"seq": 2, "role": "d_lawyer", "phase": "第 1 轮辩论", "topic": "agreement", "origin": "human",
             "content": "原告应就借贷合意举证。", "refs": [], "laws": [], "reply": None},
        ]
        step = {"role": "p_lawyer", "phase": "第 1 轮辩论", "action": "debate", "instruction": "举证"}
        msg = local_turn(case, step, history, report)
        self.assertIn("E02", msg["content"])
        self.assertIn("借条原件", msg["content"])
        self.assertNotIn("E01", msg["content"])
        self.assertIn("该材料用于证明借款合意", msg["content"])

        # 质证被告的“已还款”抗辩时，优先引用我方反驳方向的材料而非支持方向材料
        repay = Docket(
            title="还款抗辩测试",
            plaintiff="原告要求被告归还借款。",
            defendant="被告主张已经还清。",
            evidence=[
                Evidence(id="E01", side="p", name="情况说明", text="说明往来背景。",
                         topics=["repaid"], direction="support", status="checked"),
                Evidence(id="E02", side="p", name="货款对账单", text="对账记录显示该笔款项为货款。",
                         topics=["repaid"], direction="against", status="pending"),
            ],
        )
        history[1] = {"seq": 2, "role": "d_lawyer", "phase": "第 1 轮辩论", "topic": "repaid", "origin": "human",
                      "content": "被告已经还款，不应再支付。", "refs": [], "laws": [], "reply": None}
        msg = local_turn(repay, step, history, simulate(repay))
        self.assertIn("E02", msg["content"])
        self.assertIn("货款对账单", msg["content"])
        self.assertNotIn("E01", msg["content"])

    def test_plaintiff_lawyer_persona_states_duties(self):
        from court.provider import PERSONAS

        persona = PERSONAS["p_lawyer"]
        for phrase in ("原告律师", "举证责任", "不虚构", "不代替原告", "代理意见"):
            self.assertIn(phrase, persona)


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
                self.assertEqual(log[4][2]["已发表"][-1]["content"], "原告律师第一次当庭回应")
                room.advance(Move(revision=room.index, speech="原告律师第二次当庭回应", topic="agreement"))
                next_auto(room, provider)
                self.assertEqual(log[-1][2]["已发表"][-1]["content"], "原告律师第二次当庭回应")
                self.assertIn("证据复核摘要", log[-1][2])
                self.assertEqual(room.final["model_moves"], 9)
                self.assertEqual(len(log), 10)
                self.assertNotIn("temporary-dummy-key", repr(room))
                self.assertEqual(room.events[1]["origin"], "model")
            finally:
                server.shutdown()
                t.join(3)

    def test_invalid_replies_do_not_advance_and_can_resume_offline(self):
        state = start(Start(docket=EXAMPLES[0], seat="court", rounds=1))
        response = dict(speech="请核对借款。", topic="agreement", refs=[], laws=[], reply=None)
        try:
            for change in ({"speech":"参见 E99"}, {"refs":["E99"]}, {"laws":["C999"]}, {"speech":"第八十八条"},
                           {"topic":"creation"}, {"reply":99}, {"speech":"<think>todo</think>"}, {"role":"clerk"}):
                with patch("court.provider.chat", return_value=response | change):
                    with self.assertRaises(HTTPException) as err:
                        advance(state["id"], Move(revision=0, provider=Provider(model="test")))
                    self.assertEqual(err.exception.status_code, 502)
            data = advance(state["id"], Move(revision=0))
            self.assertEqual(data["revision"], 1)
            self.assertEqual(data["events"][-1]["origin"], "local")
        finally:
            close(state["id"])

    def test_endpoint_validation(self):
        for address in ["http://example.com/v1", "https://user:secret@example.org/v1",
                        "https://10.0.1.3/", "http://localhost:123/v1?id=secret", "file:///a"]:
            with self.assertRaises(ProviderError):
                endpoint(address)
        self.assertEqual(endpoint("http://127.0.0.1:8501/v1/chat/completions"),
                         "http://127.0.0.1:8501/v1/chat/completions")


if __name__ == "__main__":
    unittest.main()
