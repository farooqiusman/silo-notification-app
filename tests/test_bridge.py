import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from src.bridge import poll


class BridgeTest(unittest.TestCase):
    def test_delivery(self):
        items = []
        pushes = []
        code = 200

        class Mock(BaseHTTPRequestHandler):
            def reply(self, data):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(data).encode())

            def do_GET(self):
                assert self.headers["Authorization"] == "Bearer silo"
                assert self.path.startswith("/api/v2/admin/requests?")
                start = 1 if "cursor=next" in self.path else 0
                page = {"next_cursor": "next"} if not start and len(items) > 1 else {}
                self.reply({"items": items[start:] if start else items[:1], "page": page})

            def do_POST(self):
                assert self.path == "/push" and "Authorization" not in self.headers
                pushes.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.reply({"code": code})

        with HTTPServer(("127.0.0.1", 0), Mock) as server, tempfile.TemporaryDirectory() as tmp:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            url = f"http://127.0.0.1:{server.server_port}"
            config = dict(SILO_URL=url, SILO_API_KEY="silo", BARK_URL=url, BARK_DEVICE_KEY="phone")
            path = Path(tmp) / "last-id"
            try:
                items.append({"id": "old"})
                poll(config, path)
                self.assertFalse(pushes)
                for title in ["First", "Second"]:
                    items.insert(0, dict(id=title, title=title, media_type="movie"))
                code = 400
                with self.assertRaises(ValueError):
                    poll(config, path)
                self.assertEqual(path.read_text(), "old")
                code = 200
                poll(config, path)
                poll(config, path)
                self.assertEqual(len(pushes), 3)
                self.assertIn("First", pushes[1]["body"])
                self.assertIn("Second", pushes[2]["body"])
                self.assertEqual(pushes[2]["device_key"], "phone")
            finally:
                server.shutdown()
