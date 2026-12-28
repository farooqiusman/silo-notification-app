import json
import logging
import os
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


http = build_opener(NoRedirect())


def fetch(request):
    with http.open(request, timeout=15) as response:
        return json.load(response)


def requests_since(config, last):
    url = config["SILO_URL"] + "/api/v2/admin/requests"
    headers = {"Authorization": "Bearer " + config["SILO_API_KEY"]}
    params = {"limit": 50}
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


def push(config, item):
    title = item["title"]
    if item.get("year"):
        title += f" ({item['year']})"
    user = item.get("requested_by_user_id")
    requester = f"User #{user}" if user else "Someone"
    payload = {
        "device_key": config["BARK_DEVICE_KEY"],
        "title": "New Silo request",
        "body": f"{requester} requested {title} [{item['media_type']}]",
        "group": "Silo",
    }
    result = fetch(Request(config["BARK_URL"] + "/push", json.dumps(payload).encode(),
                           {"Content-Type": "application/json"}))
    if result.get("code") != 200:
        raise ValueError("Bark rejected push")


def save(path, request_id):
    temp = path.with_suffix(".tmp")
    temp.write_text(request_id)
    temp.replace(path)


def poll(config, path):
    last = path.read_text() if path.exists() else None
    pending = requests_since(config, last)
    if last is None:
        save(path, pending[0]["id"] if pending else "")
        logging.info("Watching for new Silo requests")
        return
    for item in reversed(pending):
        push(config, item)
        save(path, item["id"])
        logging.info("Bark accepted request %s", item["id"])


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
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
    interval = int(os.getenv("POLL_SECONDS", "30"))
    if interval < 1:
        raise SystemExit("POLL_SECONDS must be positive")
    while True:
        try:
            poll(config, Path("/data/last-id"))
        except Exception as error:
            logging.error("Poll failed (%s %s), retrying in %ds",
                          type(error).__name__, getattr(error, "code", ""), interval)
        time.sleep(interval)


if __name__ == "__main__":
    main()
