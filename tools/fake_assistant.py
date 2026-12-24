"""A stand-in for the assistant's side of the contract, for tests and for trying the watcher out.

    python tools/fake_assistant.py --key something-long

It checks every report as strictly as the contract is written, and prints what it gets.
To try other settings, pass a file with --settings. The file holds the JSON in SETTINGS below.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import re
import sys
import threading
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MAX_BODY = 256 * 1024
SETTINGS = {
    "version": 1,
    "poll_seconds": 5,
    "report_seconds": 30,
    "game_programs": [],
    "ignored_programs": [],
    "video_sites": ["youtube.com"],
    "blocked_sites": [],
    "blocked_programs": [],
    "blocked_words": [],
}


class BadField(Exception):
    pass


def check(report: object) -> None:
    """Raise BadField unless the report is what the contract says."""
    _need(isinstance(report, dict), "the body")
    _need(_is_uuid(report.get("run_id")), "run_id")
    _need(_is_count(report.get("seq")), "seq")
    _need(_is_time(report.get("sent_at")), "sent_at")
    _need(isinstance(report.get("stopping"), bool), "stopping")
    _need(_is_count(report.get("idle_seconds")), "idle_seconds")
    front = report.get("front")
    _need(isinstance(front, dict), "front")
    kind = front.get("kind")
    _need(kind in ("game", "browser", "other", "blocked", "none"), "front.kind")
    _need(_is_time(front.get("since")), "front.since")
    for name in ("program", "name"):
        _need(name in front, f"front.{name}")
        # Only a game has a name. The watcher keeps every other program to itself.
        _need(_is_text(front[name]) if kind == "game" else front[name] is None, f"front.{name}")
    _need("site" in front, "front.site")
    _need(front["site"] is None or (kind == "browser" and _is_site(front["site"])), "front.site")
    _need(isinstance(report.get("playing"), list), "playing")
    for item in report["playing"]:
        _need(isinstance(item, dict) and _is_site(item.get("site")), "playing.site")
        _need(isinstance(item.get("in_front"), bool), "playing.in_front")
        _need(_is_time(item.get("since")), "playing.since")
    # The contract lets other fields through. From this watcher, one would be a leak.
    _need(set(report) == {"run_id", "seq", "sent_at", "stopping", "front", "playing", "idle_seconds"}, "the body")
    _need(set(front) == {"kind", "program", "name", "site", "since"}, "front")
    _need(all(set(item) == {"site", "in_front", "since"} for item in report["playing"]), "playing")


def _need(fine: bool, field: str) -> None:
    if not fine:
        raise BadField(field)


def _is_uuid(value: object) -> bool:
    try:
        return isinstance(value, str) and str(uuid.UUID(value)) == value
    except ValueError:
        return False


def _is_count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_text(value: object) -> bool:
    return isinstance(value, str) and value != ""


def _is_site(value: object) -> bool:
    return _is_text(value) and not re.search(r"[/?#@\s]", value)


def _is_time(value: object) -> bool:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", value):
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


class _Server(ThreadingHTTPServer):
    # On Windows, the default would let a second server take over a port that's in use.
    allow_reuse_address = sys.platform != "win32"


class FakeAssistant:
    """Runs in a thread. `reports` holds what it accepted, and `answer_with` makes it fail."""

    def __init__(self, key: str, settings: dict | None = None, port: int = 0, on_report=None):
        self.key = key
        self.settings = dict(SETTINGS if settings is None else settings)
        self.reports: list[dict] = []
        self.ignored: list[dict] = []
        self.calls: list[str] = []
        self.answer_with: dict[str, int] = {}   # path to status, such as {"/v1/state": 503}
        self.on_report = on_report
        self.build: tuple[int, bytes] | None = None   # a newer watcher to hand out: its version and its zip file
        self.offer: dict = {}                         # changes to what it says about that
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                fake._answer(self, "GET")

            def do_POST(self):
                fake._answer(self, "POST")

            def log_message(self, *args):
                pass

        self._server = _Server(("127.0.0.1", port), Handler)
        self.port = self._server.server_port
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def _answer(self, request: BaseHTTPRequestHandler, method: str) -> None:
        self.calls.append(f"{method} {request.path}")
        length = int(request.headers.get("Content-Length") or 0)
        body = request.rfile.read(min(length, MAX_BODY))
        status, reply = self._reply(f"{method} {request.path}", request.headers.get("Authorization", ""), length, body)
        data = reply if isinstance(reply, bytes) else json.dumps(reply).encode()
        request.send_response(status)
        request.send_header("Content-Type", "application/zip" if isinstance(reply, bytes) else "application/json")
        request.send_header("Content-Length", str(len(data)))
        request.end_headers()
        request.wfile.write(data)

    def _reply(self, call: str, authorization: str, length: int, body: bytes) -> tuple[int, dict | bytes]:
        if call == "GET /v1/health":
            return 200, {"ok": True}
        forced = self.answer_with.get(call.split(" ")[1])
        if forced:
            return forced, _error("forced", "told to fail")
        if not hmac.compare_digest(authorization.encode(), f"Bearer {self.key}".encode()):
            return 401, _error("bad_key", "wrong key")
        if call == "GET /v1/watcher/settings":
            return 200, self.settings
        if asked := re.fullmatch(r"GET /v1/updates/watcher\?have=(0|[1-9]\d*)", call):
            if not self.build or self.build[0] <= int(asked[1]):
                return 200, {"version": None}
            number, build = self.build
            return 200, {"version": number, "sha256": hashlib.sha256(build).hexdigest(), "size": len(build)} | self.offer
        if self.build and call == f"GET /v1/updates/watcher/{self.build[0]}/file":
            return 200, self.build[1]
        if call != "POST /v1/state":
            return 404, _error("not_found", "no such call")
        if length > MAX_BODY:
            return 413, _error("too_large", "the largest body is 256 KB")
        try:
            report = json.loads(body)
            check(report)
        except BadField as e:
            return 400, _error("bad_field", str(e))
        except ValueError:
            return 400, _error("bad_field", "not JSON")
        newest = max((r["seq"] for r in self.reports if r["run_id"] == report["run_id"]), default=-1)
        if report["seq"] > newest:
            self.reports.append(report)
            if self.on_report:
                self.on_report(report)
        else:
            self.ignored.append(report)
        return 200, {"ok": True, "settings_version": self.settings.get("version", 0)}


def _error(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message}}


def main() -> None:
    parser = argparse.ArgumentParser(description="A stand-in for the assistant, to try the watcher with.")
    parser.add_argument("--key", required=True, help="the key you gave the watcher in its setup")
    parser.add_argument("--port", type=int, default=8420)
    parser.add_argument("--settings", type=Path, help="a JSON file with settings to hand to the watcher")
    options = parser.parse_args()
    settings = SETTINGS | json.loads(options.settings.read_text(encoding="utf-8-sig")) if options.settings else None
    fake = FakeAssistant(options.key, settings, options.port,
                         on_report=lambda report: print(json.dumps(report, indent=2), flush=True))
    print(f"Listening on {fake.url}. Press Ctrl+C to stop.", flush=True)
    try:
        while True:
            threading.Event().wait(1)
    except KeyboardInterrupt:
        fake.close()


if __name__ == "__main__":
    main()
