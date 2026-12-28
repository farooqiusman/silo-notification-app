import base64
import json
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from src.bridge import encryption_settings, push


class EncryptionTest(unittest.TestCase):
    def test_validation(self):
        self.assertIsNone(encryption_settings({}))
        for override in ({}, {"BARK_ENCRYPTION": "typo"}, {"BARK_MODE": "bad"},
                         {"BARK_ALGORITHM": "bad"}, {"BARK_ENCRYPTION_KEY": "short"}):
            with self.assertRaises(SystemExit):
                encryption_settings({"BARK_ENCRYPTION": "true", **override})

    @patch("src.bridge.fetch", return_value={"code": 200})
    def test_push(self, fetch):
        for size in (16, 24, 32):
            for mode in ("GCM", "CBC", "ECB"):
                with self.subTest(size=size, mode=mode):
                    settings = encryption_settings(dict(
                        BARK_ENCRYPTION="true", BARK_ENCRYPTION_KEY="k" * size,
                        BARK_ALGORITHM=f"AES{size * 8}", BARK_MODE=mode))
                    config = dict(encryption=settings, BARK_MESSAGE_TTL_DAYS=10, BARK_DEVICE_KEY="phone", BARK_URL="https://example.org")
                    def send():
                        push(config, {"poster_path": "/test.jpg", "title": "Amélie & Co."}, "Alex requested Amélie")
                        return json.loads(fetch.call_args.args[0].data)
                    data = send()
                    self.assertEqual(data.pop("device_key"), "phone")
                    ciphertext = base64.b64decode(data.pop("ciphertext"))
                    if mode != "ECB":
                        self.assertNotEqual(data["iv"], send()["iv"])
                        iv = data.pop("iv").encode()
                        self.assertEqual(len(iv), 12 if mode == "GCM" else 16)
                    self.assertFalse(data)
                    if mode == "GCM":
                        block = modes.GCM(iv, ciphertext[-16:])
                        ciphertext = ciphertext[:-16]
                    else:
                        block = modes.CBC(iv) if mode == "CBC" else modes.ECB()
                    decryptor = Cipher(algorithms.AES(b"k" * size), block).decryptor()
                    raw = decryptor.update(ciphertext) + decryptor.finalize()
                    if mode != "GCM":
                        unpad = padding.PKCS7(128).unpadder()
                        raw = unpad.update(raw) + unpad.finalize()
                    self.assertEqual(json.loads(raw), {
                        "title": "New media request", "body": "Alex requested Amélie",
                        "url": "silo://search?q=Am%C3%A9lie%20%26%20Co.",
                        "ttl": 864000, "image": "https://image.tmdb.org/t/p/w500/test.jpg", "group": "Silo"})
