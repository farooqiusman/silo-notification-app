import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from urllib.error import HTTPError

from src.bridge import main, poll, poster_url, send_apprise


class AppriseTest(unittest.TestCase):
    @patch.dict("os.environ", dict(SILO_URL="http://silo", SILO_API_KEY="key",
                                   NOTIFICATION_PROVIDER="apprise", APPRISE_TAG="family",
                                   APPRISE_URL="https://apprise/notify/abc"), clear=True)
    @patch("src.bridge.time.sleep", side_effect=StopIteration)
    @patch("src.bridge.poll")
    @patch("src.bridge.http.open")
    def test_apprise_only(self, opened, polling, sleep):
        opened.return_value.__enter__.return_value.status = 200
        with self.assertRaises(StopIteration):
            main()
        opened.assert_called_once()
        req = opened.call_args.args[0]
        self.assertEqual(req.full_url, "https://apprise/notify/abc")
        self.assertEqual(json.loads(req.data), dict(title="Test", body="Hello from Silo notification app",
                                                   format="text", tag="family"))
        self.assertEqual(polling.call_args.args[-1], "Apprise")
        self.assertFalse(polling.call_args.args[0]["cleanup"])

    @patch("src.bridge.http.open")
    def test_poster_fallback(self, opened):
        response = opened.return_value
        response.__enter__.return_value.status = 200
        opened.side_effect = [HTTPError("https://apprise", 413, "Too large", {}, None), response]
        send_apprise({"APPRISE_URL": "https://apprise/notify/abc", "APPRISE_TAG": "tv"},
                     "New media request", "Show", poster_url({"poster_path": "/show.jpg"}))
        original, fallback = [json.loads(call.args[0].data) for call in opened.call_args_list]
        self.assertEqual(original.pop("attachment"), "https://image.tmdb.org/t/p/w500/show.jpg")
        self.assertEqual(original, fallback)
        self.assertEqual(fallback["tag"], "tv")
        self.assertIsNone(poster_url({"poster_path": "https://example.org/file.jpg"}))

    @patch("src.bridge.requests_since")
    @patch("src.bridge.post_bark")
    @patch("src.bridge.http.open")
    def test_independent_retry(self, opened, bark, requests):
        config = dict(APPRISE_URL="https://apprise/notify/abc", BARK_DEVICE_KEY="phone")
        requests.side_effect = lambda config, last: [] if last == "2" else [
            dict(id="2", title="Arrival", media_type="movie", poster_path="/film.jpg")]
        with tempfile.TemporaryDirectory() as tmp:
            paths = {name: Path(tmp) / name for name in ("Bark", "Apprise")}
            for path in paths.values():
                path.write_text("1")
            response = opened.return_value.__enter__.return_value
            response.status = 500
            poll(config, paths["Bark"], {}, "Bark")
            with self.assertRaises(ValueError):
                poll(config, paths["Apprise"], {}, "Apprise")
            self.assertEqual(paths["Apprise"].read_text(), "1")
            response.status = 200
            for provider, path in paths.items():
                poll(config, path, {}, provider)
                self.assertEqual(path.read_text(), "2")
            bark.assert_called_once()
            self.assertEqual(json.loads(opened.call_args.args[0].data), {
                "attachment": "https://image.tmdb.org/t/p/w500/film.jpg",
                "title": "New media request", "body": "Someone requested Arrival [movie]", "format": "text"})
