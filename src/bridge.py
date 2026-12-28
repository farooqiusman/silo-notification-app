from datetime import date
import base64
import secrets
import json
import logging
import os
import re
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


http = build_opener(NoRedirect())


def fetch(request):
    with http.open(request, timeout=15) as response:
        return json.load(response)


def requests_since(config, last, **filters):
    url = config["SILO_URL"] + "/api/v2/admin/requests"
    headers = {"Authorization": "Bearer " + config["SILO_API_KEY"]}
    params = {"limit": 50, **filters}
    pending = []
    cursors = set()
    while True:
        result = fetch(Request(url + "?" + urlencode(params), headers=headers))
        for item in result["items"]:
            if item["id"] == last:
                return pending
            pending.append(item)
            if last is None:  # First startup only needs the newest ID.
                return pending
        cursor = result.get("page", {}).get("next_cursor")
        if not cursor:
            return pending
        if cursor in cursors:
            raise ValueError("Repeated Silo cursor")
        cursors.add(cursor)
        params["cursor"] = cursor


def requester_name(config, user):
    if not user:
        return "Someone"
    url = config["SILO_URL"] + "/api/v2/admin/users/" + quote(str(user), safe="")
    try:
        account = fetch(Request(url, headers={"Authorization": "Bearer " + config["SILO_API_KEY"]}))
        name = account.get("username")
        if isinstance(name, str) and name.strip():
            return name.strip()
    except Exception as error:
        if isinstance(error, HTTPError):
            error.close()
        logging.warning("Silo username lookup failed (%s), using account ID", type(error).__name__)
    return f"User #{user}"


def request_body(config, item):
    title = item["title"]
    if item.get("year"):
        title += f" ({item['year']})"
    requester = requester_name(config, item.get("requested_by_user_id"))
    return f"{requester} requested {title} [{item['media_type']}]"


def encryption_settings(env):
    enabled = env.get("BARK_ENCRYPTION", "false").strip().lower()
    if enabled == "false":
        return None
    if enabled != "true":
        raise SystemExit("BARK_ENCRYPTION must be true or false")
    algorithm = env.get("BARK_ALGORITHM", "AES256").strip().upper()
    size = {"AES128": 16, "AES192": 24, "AES256": 32}.get(algorithm)
    if not size:
        raise SystemExit("BARK_ALGORITHM must be AES128, AES192 or AES256")
    mode = env.get("BARK_MODE", "GCM").strip().upper()
    if mode not in ("GCM", "CBC", "ECB"):
        raise SystemExit("BARK_MODE must be GCM, CBC or ECB")
    key = env.get("BARK_ENCRYPTION_KEY", "")
    if len(key) != size or not key.isascii() or not key.isprintable() or key != key.strip():
        raise SystemExit(f"BARK_ENCRYPTION_KEY must be {size} printable ASCII characters without outer spaces")
    if key in (env.get("BARK_DEVICE_KEY"), env.get("SILO_API_KEY")):
        raise SystemExit("Use a separate BARK_ENCRYPTION_KEY")
    return mode, key.encode("ascii")


def encrypt_payload(payload, settings):
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    mode, key = settings
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    envelope = {}
    # Bark reads the IV as literal UTF-8 and accepts a per-message override.
    if mode == "GCM":
        envelope["iv"] = secrets.token_urlsafe(9)
        encrypted = AESGCM(key).encrypt(envelope["iv"].encode(), data, None)
    else:
        if mode == "CBC":
            envelope["iv"] = secrets.token_urlsafe(12)
            block_mode = modes.CBC(envelope["iv"].encode())
        else:
            block_mode = modes.ECB()
        padder = padding.PKCS7(128).padder()
        padded = padder.update(data) + padder.finalize()
        cipher = Cipher(algorithms.AES(key), block_mode).encryptor()
        encrypted = cipher.update(padded) + cipher.finalize()
    envelope["ciphertext"] = base64.b64encode(encrypted).decode()
    return envelope


def push(config, item, body, notification_id=None):
    payload = {
        "title": "New media request",
        "body": body,
        "group": "Silo",
    }
    if config.get("SILO_DEEP_LINK_ENABLED", True):
        content_id = str(item.get("library_content_id") or "").strip()
        if content_id:
            payload["url"] = "silo://item/" + quote(content_id, safe="")
        elif item.get("title"):
            payload["url"] = "silo://search?q=" + quote(item["title"], safe="")
    # Bark downloads the poster on the phone. Never include Silo credentials.
    poster = item.get("poster_path")
    if isinstance(poster, str) and re.fullmatch(r"/?[A-Za-z0-9_-]+[.](?:jpg|jpeg|png|webp)", poster, re.I):
        payload["image"] = "https://image.tmdb.org/t/p/w500/" + poster.lstrip("/")
    send_bark(config, payload, notification_id)


def send_bark(config, payload, notification_id=None):
    if notification_id:
        payload["id"] = notification_id
    if config.get("encryption"):
        payload = encrypt_payload(payload, config["encryption"])
        if notification_id:
            # Both the decrypted archive and APNs need the same opaque ID.
            payload["id"] = notification_id
    post_bark(config, payload)


def post_bark(config, payload):
    payload["device_key"] = config["BARK_DEVICE_KEY"]
    result = fetch(Request(config["BARK_URL"] + "/push", json.dumps(payload).encode(),
                           {"Content-Type": "application/json"}))
    if result.get("code") != 200:
        raise ValueError("Bark rejected push")


def save(path, request_id):
    temp = path.with_suffix(".tmp")
    temp.write_text(request_id)
    temp.replace(path)


def cleanup_series(config, path, today):
    if not path.exists():
        return
    state = json.loads(path.read_text())
    if state["day"] >= today:
        return
    tracked = state["alerts"]
    if tracked:
        for item in requests_since(config, "", media_type="series"):
            key = item["id"]
            if key not in tracked or item.get("media_type") != "series":
                continue
            approved = item.get("approved_at") or item.get("status") in (
                "approved", "queued", "downloading", "completed"
            )
            if not approved or item.get("outcome") in ("declined", "cancelled"):
                continue
            # Bark processes silent deletes outside the encryption extension.
            post_bark(config, {"id": tracked[key], "delete": "1"})
            del tracked[key]
            save(path, json.dumps(state))
            logging.info("Bark accepted removal for series request #%s", key)
    state["day"] = today
    save(path, json.dumps(state))


def poll(config, path, announced):
    last = path.read_text() if path.exists() else None
    pending = requests_since(config, last)
    if last is None:
        save(path, pending[0]["id"] if pending else "")
        logging.info("Watching for new Silo requests")
        return
    # Keep only outstanding requests so retries don't repeat the announcement.
    for key in announced.keys() - {item["id"] for item in pending}:
        del announced[key]
    for item in reversed(pending):
        key = item["id"]
        if key not in announced:
            body = request_body(config, item)
            if config.get("encryption"):
                logging.info("New media request #%s", key)
            else:
                logging.info("New media request #%s | %s", key, " ".join(body.splitlines()))
            announced[key] = body
    for item in reversed(pending):
        if config.get("cleanup") and item.get("media_type") == "series":
            tracking = path.with_name("series.json")
            state = json.loads(tracking.read_text()) if tracking.exists() else {
                "day": date.today().isoformat(), "alerts": {}
            }
            notification_id = state["alerts"].setdefault(item["id"], secrets.token_hex(16))
            push(config, item, announced[item["id"]], notification_id)
            save(tracking, json.dumps(state))
        else:
            push(config, item, announced[item["id"]])
        save(path, item["id"])
        del announced[item["id"]]
        logging.info("Bark accepted request %s", item["id"])


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.info("Silo media server notification app")
    config = {}
    for key in ("SILO_URL", "SILO_API_KEY", "BARK_URL", "BARK_DEVICE_KEY"):
        value = os.getenv(key, "").strip()
        if not value:
            raise SystemExit(f"Set {key} in .env")
        if key.endswith("_URL"):
            value = value.rstrip("/")
            url = urlsplit(value)
            if url.scheme not in ("http", "https") or not url.hostname or url.query or url.fragment:
                raise SystemExit(f"Invalid {key} in .env")
        config[key] = value
    deep_links = os.getenv("SILO_DEEP_LINK_ENABLED", "true").strip().lower()
    if deep_links not in ("true", "false"):
        raise SystemExit("SILO_DEEP_LINK_ENABLED must be true or false")
    config["SILO_DEEP_LINK_ENABLED"] = deep_links == "true"
    cleanup = os.getenv("SILO_CLEANUP_APPROVED_SERIES", "true").strip().lower()
    if cleanup not in ("true", "false"):
        raise SystemExit("SILO_CLEANUP_APPROVED_SERIES must be true or false")
    config["cleanup"] = cleanup == "true"
    config["encryption"] = encryption_settings(os.environ)
    if config["encryption"]:
        mode, key = config["encryption"]
        # Exercise the configured cipher before polling, without sending a push.
        try:
            encrypt_payload({}, config["encryption"])
        except ImportError as error:
            raise SystemExit(
                f"Cannot load encryption dependency {error.name!r}. "
                "Rebuild with docker compose up -d --build --force-recreate bridge"
            ) from None
        logging.info("Bark encryption enabled (AES%d-%s)", len(key) * 8, mode)
        if mode != "GCM":
            logging.warning("Legacy mode lacks authentication. Prefer GCM.")
    interval = int(os.getenv("POLL_SECONDS", "10"))
    if interval < 1:
        raise SystemExit("POLL_SECONDS must be positive")
    try:
        send_bark(config, {"title": "Test", "body": "Hello from Silo notification app", "group": "Silo"})
    except Exception as error:
        logging.warning("Startup test failed (%s), continuing with Silo polling", type(error).__name__)
    else:
        logging.info("Bark accepted startup test")
    logging.info("Checking Silo for new requests every %d seconds", interval)
    announced = {}
    checked_day = None
    while True:
        today = date.today().isoformat()
        if config["cleanup"] and today != checked_day:
            try:
                cleanup_series(config, Path("/data/series.json"), today)
                checked_day = today
            except Exception as error:
                logging.warning("Series cleanup failed (%s), will retry", type(error).__name__)
        try:
            poll(config, Path("/data/last-id"), announced)
        except Exception as error:
            logging.error("Poll failed (%s %s), retrying in %ds",
                          type(error).__name__, getattr(error, "code", ""), interval)
        time.sleep(interval)


if __name__ == "__main__":
    main()
