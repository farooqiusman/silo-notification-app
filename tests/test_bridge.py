import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from unittest.mock import patch

from src.bridge import cleanup_media, main, poll, push


class BridgeTest(unittest.TestCase):
    @patch.dict("os.environ", dict(SILO_URL="http://silo", SILO_API_KEY="key",
                                   BARK_URL="http://bark", BARK_DEVICE_KEY="phone"), clear=True)
    @patch("src.bridge.time.sleep")
    @patch("src.bridge.poll")
    @patch("src.bridge.fetch")
    def test_startup(self, fetch, poll_mock, sleep):
        for result in ({"code": 200}, {"code": 400}):
            fetch.reset_mock()
            poll_mock.reset_mock()
            sleep.side_effect = [None, StopIteration]
            fetch.return_value = result
            with self.assertLogs(level="INFO"), self.assertRaises(StopIteration):
                main()
            self.assertEqual(poll_mock.call_count, 2)
            sleep.assert_called_with(10)
            fetch.assert_called_once()
            self.assertEqual(json.loads(fetch.call_args.args[0].data), {
                "title": "Test", "body": "Hello from Silo notification app",
                "group": "Silo", "device_key": "phone"})

    @patch("src.bridge.fetch", return_value={"code": 200})
    def test_links_disabled(self, fetch):
        config = dict(BARK_URL="http://bark", BARK_DEVICE_KEY="phone", SILO_DEEP_LINK_ENABLED=False)
        push(config, {"title": "First", "library_content_id": "123"}, "Test")
        self.assertNotIn("url", json.loads(fetch.call_args.args[0].data))

    @patch("src.bridge.fetch", return_value={"code": 200})
    @patch("src.bridge.requests_since")
    def test_midnight(self, requests, fetch):
        config = dict(cleanup=True, BARK_URL="http://bark", BARK_DEVICE_KEY="phone",
                      encryption=("GCM", b"k" * 32))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "last-id"
            path.write_text("old")
            tracking = path.with_name("series.json")
            items = [dict(id=str(i), title="Show", media_type="series", status="pending")
                     for i in range(3)]
            items[0]["media_type"] = "movie"
            requests.return_value = items
            poll(config, path, {})
            first = json.loads(fetch.call_args.args[0].data)
            self.assertIn("ciphertext", first)
            fetch.reset_mock()
            items[0]["status"] = "downloading"
            items[1].update(status="approved", outcome="cancelled")
            cleanup_media(config, tracking, json.loads(tracking.read_text())["day"])
            fetch.assert_not_called()
            fetch.return_value = {"code": 400}
            with self.assertLogs(level="INFO") as logs, self.assertRaises(RuntimeError):
                cleanup_media(config, tracking, "9999-01-01")
            self.assertIn("approved [#0]", " ".join(logs.output))
            self.assertNotIn("Show", " ".join(logs.output))
            fetch.return_value = {"code": 200}
            cleanup_media(config, tracking, "9999-01-01")
            cleanup_media(config, tracking, "9999-01-01")
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(json.loads(fetch.call_args.args[0].data),
                             {"device_key": "phone", "delete": "1", "id": first["id"]})
            self.assertEqual(set(json.loads(tracking.read_text())["alerts"]), {"1", "2"})

    @patch("src.bridge.requests_since")
    @patch("src.bridge.post_bark", side_effect=[ValueError(), None])
    def test_cleanup_logs_and_partial_failure(self, bark, requests):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "series.json"
            with self.assertLogs(level="INFO") as logs:
                cleanup_media({}, path, "2026-12-28")
            self.assertIn("No tracked media", logs.output[0])
            path.write_text(json.dumps({"day": "2026-12-27", "alerts": {"1": "a", "2": "b", "3": "c"}}))
            requests.return_value = [dict(id=k, media_type="series", status="approved", title=t)
                                     for k, t in [("1", "First"), ("2", "Second")]]
            requests.return_value[0]["media_type"] = "movie"
            with self.assertLogs(level="INFO") as logs, self.assertRaises(RuntimeError):
                cleanup_media({}, path, "2026-12-28")
            requests.assert_called_once_with({}, "")
            output = " ".join(logs.output)
            self.assertIn("approved [#1 First, #2 Second]", output)
            self.assertIn("missing from Silo: 3", output)
            self.assertIn("1 accepted, 1 failed, 2 still tracked", output)
            self.assertEqual(json.loads(path.read_text())["alerts"], {"1": "a", "3": "c"})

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
                if self.path == "/api/v2/admin/users/1":
                    return self.reply({"username": "Alex"})
                if self.path == "/api/v2/admin/users/2":
                    return self.send_error(403)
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
                announced = {}
                items.append({"id": "old"})
                poll(config, path, announced)
                self.assertFalse(pushes)
                for title in ["First", "Second"]:
                    items.insert(0, dict(id=title, title=title, media_type="movie"))
                items[1].update(requested_by_user_id="1", poster_path="/poster.jpg")
                items[0].update(requested_by_user_id="2", library_content_id="123")
                code = 400
                with self.assertLogs(level="INFO") as logs:
                    with self.assertRaises(ValueError):
                        poll(config, path, announced)
                    self.assertEqual(path.read_text(), "old")
                    code = 200
                    poll(config, path, announced)
                    poll(config, path, announced)
                events = [line for line in logs.output if "New media request" in line]
                self.assertEqual(len(events), 2)
                self.assertIn("Alex requested First [movie]", events[0])
                self.assertIn("User #2 requested Second [movie]", events[1])
                self.assertFalse(announced)
                self.assertEqual(len(pushes), 3)
                self.assertEqual(pushes[1]["title"], "New media request")
                self.assertEqual(pushes[1]["body"], "Alex requested First [movie]")
                self.assertEqual(pushes[1]["image"], "https://image.tmdb.org/t/p/w500/poster.jpg")
                self.assertEqual(pushes[1]["url"], "silo://search?q=First")
                self.assertEqual(pushes[2]["url"], "silo://item/123")
                self.assertNotIn("image", pushes[2])
                self.assertIn("User #2", pushes[2]["body"])
                self.assertIn("Second", pushes[2]["body"])
                self.assertEqual(pushes[2]["device_key"], "phone")
                self.assertNotIn("ttl", pushes[2])
            finally:
                server.shutdown()
