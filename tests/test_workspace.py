"""Acceptance coverage for the private workspace and inference-independent tools."""
import os
import time
import unittest
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from court.calculation import calculate
from court.research import compare_version, search_docket
from court.schemas import Docket
from court.provider import ProviderError
from court.storage import database
from court.server import app

HEADERS = {"X-Court": "1"}
DOCKET = {"title": "借款流水测试", "kind": "loan", "plaintiff": "我主张对方归还借款一千元。",
          "defendant": "确实收了转账，但用途尚待核实。"}


class EvidenceTools(unittest.TestCase):
    def test_confirmed_evidence_can_be_retrieved_by_original_excerpt(self):
        case = Docket.model_validate(DOCKET | {"evidence": [
            {"id": "E01", "name": "聊天", "side": "p", "text": "我需要一千元借款。", "topics": ["agreement"]},
            {"id": "E02", "name": "凭证", "side": "p", "text": "银行显示一笔转账。", "topics": ["delivery"]},
        ]})
        hit = search_docket(case, "借款", "agreement")[0]
        self.assertEqual((hit["id"], hit["offset"], hit["excerpt"]), ("E01", 0, "我需要一千元借款。"))

    def test_reproducible_transfer_total(self):
        result = calculate("transfers", "id,amount\na,10.5\na,10.50\nb,2.30\n,75\nc,60\nc,61\n")
        self.assertEqual(result["output"]["total"], "12.80")
        self.assertEqual(result["output"]["duplicates"], [3])
        self.assertEqual(result["output"]["pending"], [5, 6, 7])
        self.assertIn("Decimal", result["code"])

    def test_law_version_date_boundaries(self):
        self.assertIn("不在", compare_version("2023-02-01", "2021-01-01", "2023-02-01"))
        self.assertIn("仍需核查", compare_version("2021-01-01", "2021-01-01"))
        self.assertIn("待核对", compare_version("2021-01-01", ""))


@unittest.skipUnless(os.getenv("COURT_TEST_DATABASES") == "1", "requires isolated development databases")
class WorkspaceAcceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        class ModelEndpoint(BaseHTTPRequestHandler):
            def log_message(self, *_):
                return

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                data = json.loads(payload["messages"][-1]["content"])
                if "待核争点" in data:
                    response = {"action": "continue", "focus": data["待核争点"][0]["编号"]}
                else:
                    response = {"speech": "请核对双方已经提交的记录。", "topic": next(iter(data["争点"])),
                                "refs": [], "laws": [], "reply": None, "basis": "本回合先核对已提交的记录。"}
                    if '"verdict"' in payload["messages"][0]["content"]:
                        response["verdict"] = [{"claim": "归还借款本金", "outcome": "undetermined",
                                                "reason": "现有材料无法确认借款约定。", "refs": [], "laws": []}]
                body = json.dumps({"choices": [{"message": {"content": json.dumps(response)}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

        listener = ThreadingHTTPServer(("127.0.0.1", 0), ModelEndpoint)
        worker = Thread(target=listener.serve_forever, daemon=True)
        worker.start()
        cls.addClassCleanup(listener.server_close)
        cls.addClassCleanup(listener.shutdown)
        cls.model_url = f"http://127.0.0.1:{listener.server_port}"

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            "COURT_BASE_URL": self.model_url, "COURT_MODEL": "model-integration-stub",
        }))
        self.client = self.enterContext(TestClient(app, base_url="http://localhost"))
        self.user = self.register(self.client)
        result = self.post("/api/cases", {"seat": "p", "docket": DOCKET}, 201)
        self.base = "/api/cases/" + result["id"]
        self.addCleanup(lambda: self.client.delete(self.base, headers=HEADERS))

    def post(self, path, data, code=200):
        response = self.client.post(path, headers=HEADERS, json=data)
        self.assertEqual(response.status_code, code, response.text)
        return response.json()

    def register(self, client):
        info = {"email": f"test-{uuid4().hex}@example.invalid", "password": "A test passphrase 27!"}
        response = client.post("/api/account/register", headers=HEADERS, json=info)
        self.assertEqual(response.status_code, 201, response.text)
        return info

    def advance(self, run, speech=""):
        return self.post(f"{self.base}/runs/{run['id']}/advance", {
            "revision": run["revision"], "speech": speech if run["waiting"] else "",
        })

    def finish(self, run):
        while not run["result"]:
            run = self.advance(run, DOCKET["plaintiff"])
        return run

    def test_private_resume_branch_compare_tools_and_mcp(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/demo").status_code, 200)
        with TestClient(app, base_url="http://localhost") as second:
            self.assertEqual(second.get(self.base).status_code, 401)
            other = self.register(second)
            self.assertNotEqual(other["email"], self.user["email"])
            self.assertEqual(second.get(self.base).status_code, 404)
        original = self.post(self.base + "/runs", {"rounds": 1}, 201)
        original = self.advance(original)
        run_path = f"{self.base}/runs/{original['id']}"
        self.post(run_path + "/advance", {"revision": 0}, 409)
        self.post("/api/account/logout", {})
        self.post("/api/account/login", self.user)
        resumed = self.client.get(run_path).json()
        self.assertEqual(resumed["revision"], 1)
        original = self.finish(resumed)
        checkpoint = self.client.get(run_path + "/checkpoints/1")
        self.assertEqual(checkpoint.json(), {"evidence": []})

        uploaded = self.client.post(self.base + "/materials?name=ledger.csv", headers=HEADERS,
                                    content=b"id,amount\na,50\na,50\nb,70\n")
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        material = uploaded.json()["id"]
        self.post(f"{self.base}/materials/{material}/confirm", {
            "id": "E01", "name": "转账明细", "side": "p", "text": "确认有两笔转账。",
            "topics": ["delivery"], "status": "checked",
            "submission_state": "submitted", "text_review": "confirmed",
        })
        child = self.post(run_path + "/fork", {
            "revision": 1, "mode": "add_evidence", "value": "E01",
        }, 201)
        self.assertEqual(child["parent_id"], original["id"])
        self.assertEqual(child["docket"]["evidence"][0]["id"], "E01")
        self.assertFalse(self.client.get(run_path).json()["docket"]["evidence"])
        child = self.finish(child)
        compare = self.client.get(f"{self.base}/runs/{child['id']}/compare")
        self.assertEqual(compare.status_code, 200, compare.text)
        self.assertEqual(compare.json()["change"]["value"], "E01")
        self.assertTrue(any(item["changed"] for item in compare.json()["findings"]))

        job = self.post(self.base + "/jobs", {"kind": "transfers", "material_id": material}, 202)
        expiry = time.monotonic() + 10
        while time.monotonic() < expiry:
            status = self.client.get(f"{self.base}/jobs/{job['id']}").json()
            if status["status"] not in {"queued", "running"}:
                break
            time.sleep(0.15)
        self.assertEqual(status["status"], "done", status)
        self.assertEqual(status["result"]["output"]["total"], "120.00")
        self.assertEqual(status["result"]["output"]["duplicates"], [3])

        from unittest.mock import patch
        from court.mcp_bridge import find_submitted_evidence
        token = self.post(self.base + "/mcp-token", {})["token"]
        with patch.dict(os.environ, {"COURT_MCP_TOKEN": token}):
            self.assertEqual(find_submitted_evidence("转账", "delivery")["evidence"][0]["id"], "E01")

    def test_account_overview_summarizes_library(self):
        uploaded = self.client.post(self.base + "/materials?name=check.csv", headers=HEADERS,
                                    content=b"item,amount\na,10\n")
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        response = self.client.get("/api/account/overview")
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["account"]["email"], self.user["email"])
        self.assertEqual(data["counts"]["cases"], 1)
        self.assertGreaterEqual(data["counts"]["materials"], 1)
        self.assertEqual(data["documents"][0]["filename"], "check.csv")
        library = self.client.get("/api/account/documents")
        self.assertEqual(library.status_code, 200, library.text)
        docs = library.json()["documents"]
        self.assertEqual(docs[0]["filename"], "check.csv")
        self.assertIsNone(docs[0]["evidence_code"])
        self.assertEqual(docs[0]["case_id"], self.base.rsplit("/", 1)[-1])

    def test_human_turn_can_cite_registered_material_by_ref(self):
        uploaded = self.client.post(self.base + "/materials?name=receipt.txt", headers=HEADERS,
                                    content=b"receipt for 1000 yuan")
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        material = uploaded.json()["id"]
        self.post(f"{self.base}/materials/{material}/confirm", {
            "id": "E01", "name": "转账凭证", "side": "p", "text": "凭证显示已转账一千元。",
            "topics": ["delivery"], "status": "checked",
            "submission_state": "submitted", "text_review": "confirmed",
        })
        library = self.client.get("/api/account/documents").json()["documents"]
        self.assertEqual(library[0]["evidence_code"], "E01")
        self.assertEqual(library[0]["submission_state"], "submitted")
        self.assertEqual(library[0]["text_review"], "confirmed")
        run = self.post(self.base + "/runs", {"rounds": 1}, 201)
        path = f"{self.base}/runs/{run['id']}"
        while not run["waiting"] and not run["result"]:
            run = self.post(path + "/advance", {"revision": run["revision"]})
        self.assertTrue(run["waiting"], run)
        self.post(path + "/advance", {
            "revision": run["revision"], "speech": "依据《虚构材料》发言。", "refs": ["E99"],
        }, 422)
        self.assertEqual(self.client.get(path).json()["revision"], run["revision"])
        updated = self.post(path + "/advance", {
            "revision": run["revision"], "speech": "依据《转账凭证》主张已交付借款。", "refs": ["E01"],
        })
        human_events = [event for event in updated["events"] if event.get("origin") == "human"]
        self.assertTrue(human_events)
        self.assertIn("E01", human_events[-1]["refs"])

    def test_practice_library_and_followup(self):
        cases = self.client.get("/api/cases/practice").json()
        self.assertEqual({item["key"] for item in cases}, {
            "full-spectrum-simulation", "loan-transfer", "contract-delivery", "artwork-authority", "loan-note",
            "stress-35m-offset",
        })
        created = self.post("/api/cases/practice/loan-transfer", {}, 201)
        self.assertEqual(self.post("/api/cases/practice/loan-transfer", {}, 201), created)
        path = "/api/cases/" + created["id"]
        self.addCleanup(lambda: self.client.delete(path, headers=HEADERS))
        self.base = path
        self.post(path + "/practice-supplement", {}, 409)
        original = self.finish(self.post(path + "/runs", {"rounds": 1}, 201))
        hidden = self.client.get(path).json()["practice"]["supplement"]
        self.assertEqual(hidden, {"id": "E03"})
        self.assertEqual(self.post(path + "/practice-supplement", {})["id"], hidden["id"])
        self.post(path + "/practice-supplement", {})
        saved = self.client.get(path).json()["docket"]["evidence"]
        self.assertEqual([item["id"] for item in saved].count("E03"), 1)
        branch = self.post(path + "/runs/" + original["id"] + "/fork", {
            "revision": 2, "mode": "add_evidence", "value": "E03",
        }, 201)
        self.assertEqual(branch["docket"]["evidence"][-1]["id"], "E03")

    def test_one_click_advances_user_seat_and_saves_a_complete_run(self):
        run = self.post(self.base + "/runs", {"rounds": 1}, 201)
        path = f"{self.base}/runs/{run['id']}"
        run = self.post(path + "/advance", {"revision": run["revision"], "auto_play": True})
        self.assertTrue(run["waiting"])
        self.post(path + "/advance", {"revision": run["revision"], "auto_play": True, "speech": "手工陈述"}, 422)
        while not run["result"]:
            run = self.post(path + "/advance", {"revision": run["revision"], "auto_play": True})
        restored = self.client.get(path).json()
        simulated = [event for event in restored["events"] if event.get("automated_seat")]
        self.assertTrue(simulated)
        self.assertTrue(all(event["role"] == "p" and event["origin"] == "model" for event in simulated))
        self.assertEqual(restored["docket"]["plaintiff"], simulated[-1]["content"])
        self.assertEqual(restored["docket"]["plaintiff_state"], "submitted")
        self.assertEqual(restored["result"]["opinion"], "请核对双方已经提交的记录。")
        self.assertEqual(restored["result"]["verdict"][0]["outcome"], "undetermined")
        self.assertEqual(restored["result"]["verdict"][0]["claim"], "归还借款本金")

    def test_saved_model_hearing_can_publish_missing_verdict_without_rewriting_the_transcript(self):
        completed = self.finish(self.post(self.base + "/runs", {"rounds": 1}, 201))
        path = f"{self.base}/runs/{completed['id']}"
        with database() as db:
            db.execute("""
                UPDATE court_checkpoints SET snapshot=snapshot #- '{result,verdict}'
                WHERE run_id=%s AND revision=%s
            """, (completed["id"], completed["revision"]))
        saved = self.post(path + "/verdict", {})
        self.assertEqual(saved["events"], completed["events"])
        self.assertEqual(saved["result"]["verdict"], completed["result"]["verdict"])
        self.assertEqual(saved["result"]["verdict_statement"], saved["result"]["opinion"])

    def test_unavailable_model_blocks_a_new_hearing_and_errors_keep_the_revision(self):
        self.post(self.base + "/runs", {"use_model": False}, 422)
        with patch.dict(os.environ, {"COURT_BASE_URL": "https://example.invalid", "COURT_API_KEY": ""}):
            self.post(self.base + "/runs", {}, 503)
        run = self.post(self.base + "/runs", {"rounds": 1}, 201)
        path = f"{self.base}/runs/{run['id']}"
        with patch("court.live.generate", side_effect=ProviderError("模拟的模型服务错误")):
            self.post(path + "/advance", {"revision": 0, "auto_play": True}, 502)
        self.assertEqual(self.client.get(path).json()["revision"], 0)
        restored = self.post(path + "/advance", {"revision": 0, "auto_play": True})
        self.assertEqual(restored["events"][-1]["origin"], "model")
        self.assertEqual(restored["events"][-1]["analysis_summary"], "本回合先核对已提交的记录。")
