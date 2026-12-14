import json
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import os
import threading
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

from court import ocr
from court.hearing import simulate
from court.server import EXAMPLES


class ModelTransport(unittest.TestCase):
    def test_local_chat_transport(self):
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append((self.path, data))
                choices = {k: next(iter(v["选项"])) for k, v in json.loads(data["messages"][1]["content"]).items()}
                response = {"choices": [{"message": {"content": json.dumps(choices)}}]}
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(response).encode())

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                env = {"COURT_BASE_URL": f"http://127.0.0.1:{server.server_port}/v1",
                       "COURT_MODEL": "local-test", "COURT_API_KEY": "", "NO_PROXY": "127.0.0.1"}
                with patch.dict(os.environ, env):
                    r = simulate(EXAMPLES[0].model_copy(update={"use_model": True}))
                self.assertEqual(4, r["model_moves"])
                self.assertEqual(2, len(seen))
                for path, data in seen:
                    self.assertEqual(path, "/v1/chat/completions")
                    self.assertEqual("local-test", data["model"])
                    self.assertNotIn(EXAMPLES[0].p_context, str(data))
            finally:
                server.shutdown()
                worker.join(timeout=2)


class OcrTest(unittest.TestCase):
    @unittest.skipUnless(ocr.available(), "仅适用于带中文识别组件的 Windows")
    def test_ocr_image_and_pdf(self):
        img = Image.new("RGB", (1000, 160), "white")
        font = ImageFont.truetype(os.path.join(os.environ["SystemRoot"], "Fonts", "msyh.ttc"), 48)
        ImageDraw.Draw(img).text((30, 35), "借款回单，已收到 30000 元。", font=font, fill="black")
        for fmt in ("PNG", "PDF"):
            with self.subTest(fmt=fmt):
                blob = io.BytesIO()
                img.save(blob, format=fmt)
                text = ocr.read_material(blob.getvalue())["text"]
                self.assertIn("30000", text)
                self.assertIn("借款", text)

    def test_empty_file_rejected(self):
        with self.assertRaises(ValueError):
            ocr.read_material(b"")
