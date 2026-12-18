from pathlib import Path
import shutil
import subprocess
import unittest

from fastapi.testclient import TestClient
from court.server import app


class FeatureModules(unittest.TestCase):
    def test_public_routes_and_models_remain_registered(self):
        paths = app.openapi()["paths"]
        self.assertIn("post", paths["/api/cases/{case_id}/interpretations"])
        self.assertIn("post", paths["/api/cases/{case_id}/interpretations/{fact_id}/review"])
        self.assertIn("post", paths["/api/cases/{case_id}/materials/{material_id}/confirm"])

    def test_browser_can_load_entry_and_both_es_modules(self):
        with TestClient(app, base_url="http://127.0.0.1") as client:
            home = client.get("/")
            self.assertEqual(home.status_code, 200)
            self.assertIn('type="module"', home.text)
            for filename in ("workspace.js", "modules/evidence-review.js", "modules/evidence-source.js"):
                response = client.get("/static/" + filename)
                self.assertEqual(response.status_code, 200)
                self.assertIn("javascript", response.headers["content-type"])

    @unittest.skipUnless(shutil.which("node"), "Node.js required for frontend module behavior test")
    def test_frontend_module_behavior(self):
        script = Path(__file__).parent / "frontend/evidence_modules.test.mjs"
        completed = subprocess.run([shutil.which("node"), str(script)], capture_output=True, timeout=15)
        self.assertEqual(completed.returncode, 0, completed.stderr.decode("utf-8", "replace"))


if __name__ == "__main__": unittest.main()
