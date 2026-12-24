"""The small web server that the Firefox add-on talks to.

It listens on 127.0.0.1 only, but every web page you open can try to reach that address, and so
can every program on the PC. So a call has to have the add-on's key, name this address as its
host, and not come from a web page. Everything is checked before any of the body is read.
"""
from __future__ import annotations

import hmac
import json
import logging
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .tabs import BadTabs, Tabs

log = logging.getLogger(__name__)

PORT = 8421
MAX_BODY = 256 * 1024
SILENT = 2            # seconds without a byte. The add-on is on this PC and sends at once
SLOWEST = 10          # seconds for a whole call
MOST_AT_ONCE = 32     # a browser opens about 6 connections to one address, so a page can't fill this
TRY_AGAIN_SECONDS = 10


class _Refuse(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False
    # On Windows this would let another program take over the port, not just reuse it.
    allow_reuse_address = not hasattr(socket, "SO_EXCLUSIVEADDRUSE")

    def __init__(self, port: int, key: str, tabs: Tabs):
        self.key, self.tabs = key, tabs
        self._places = threading.Semaphore(MOST_AT_ONCE)
        super().__init__(("127.0.0.1", port), _Handler)

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def process_request(self, request, client_address) -> None:
        if not self._places.acquire(blocking=False):
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address) -> None:
        # The timeout in setup() starts again with every byte, so a caller could drag it out.
        cut = threading.Timer(SLOWEST, _hang_up, [request])
        cut.daemon = True
        cut.start()
        try:
            super().process_request_thread(request, client_address)
        finally:
            cut.cancel()
            self._places.release()

    def handle_error(self, request, client_address) -> None:
        """The usual one prints a traceback, which could show what was sent."""


def _hang_up(connection: socket.socket) -> None:
    try:
        connection.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass  # it's over already


class _Handler(BaseHTTPRequestHandler):
    server: _Server

    def setup(self) -> None:
        # Hanging up isn't enough by itself: on Windows it doesn't wake a call that is waiting.
        self.timeout = SILENT
        super().setup()

    def do_GET(self) -> None:
        self._answer("GET")

    def do_POST(self) -> None:
        self._answer("POST")

    def _answer(self, method: str) -> None:
        try:
            self._check_caller()
            if (method, self.path) == ("GET", "/blocklist"):
                block_list = self.server.tabs.block_list()
                if block_list is None:
                    raise _not_ready()
                self._send(200, block_list)
            elif (method, self.path) == ("POST", "/tabs"):
                if not self.server.tabs.receive(self._body()):
                    raise _not_ready()
                self._send(204)
            else:
                raise _Refuse(404, "not_found", "no such call")
        except BadTabs as e:
            self._send(400, _error("bad_field", str(e)))
        except _Refuse as e:
            self._send(e.status, _error(e.code, e.message))

    def _check_caller(self) -> None:
        port = self.server.server_port
        if self.headers.get_all("Host") not in ([f"127.0.0.1:{port}"], [f"localhost:{port}"]):
            raise _Refuse(403, "bad_host", "wrong address")   # a website posing as this address
        origin = self.headers.get("Origin")
        if origin is not None and not origin.startswith("moz-extension://"):
            raise _Refuse(403, "bad_origin", "web pages can't call this")
        sent = self.headers.get("Authorization", "").encode("utf-8", "replace")
        if not hmac.compare_digest(sent, f"Bearer {self.server.key}".encode()):
            raise _Refuse(401, "bad_key", "wrong key")

    def _body(self) -> object:
        if self.headers.get_content_type() != "application/json":
            raise _Refuse(400, "bad_field", "the body must be JSON")
        length = self.headers.get("Content-Length", "")
        if not (length.isascii() and length.isdigit()):
            raise _Refuse(411, "no_length", "say how long the body is")
        if len(length) > 9 or int(length) > MAX_BODY:
            raise _Refuse(413, "too_large", "the largest body is 256 KB")
        try:
            return json.loads(self.rfile.read(int(length)))
        except (ValueError, RecursionError):
            raise _Refuse(400, "bad_field", "the body must be JSON") from None

    def _send(self, status: int, body: dict | None = None) -> None:
        data = b"" if body is None else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        if body is not None:
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def version_string(self) -> str:
        return "pc-watcher"

    def log_message(self, *args) -> None:
        pass


def _not_ready() -> _Refuse:
    return _Refuse(503, "not_ready", "the block list isn't here yet")


def _error(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message}}


class Receiver:
    def __init__(self, key: str, tabs: Tabs, port: int = PORT):
        self._key, self._tabs, self._port = key, tabs, port
        self._stop = threading.Event()
        self._server: _Server | None = None

    @property
    def port(self) -> int | None:
        return self._server.server_port if self._server else None

    def start(self) -> None:
        threading.Thread(target=self._run, name="receiver", daemon=True).start()

    def close(self) -> None:
        self._stop.set()
        if self._server:
            self._server.shutdown()

    def _run(self) -> None:
        said = False
        while not self._stop.is_set():
            try:
                self._server = _Server(self._port, self._key, self._tabs)
            except OSError:
                if not said:
                    log.warning("port %d is taken, so there's no news from Firefox", self._port)
                    said = True
                self._stop.wait(TRY_AGAIN_SECONDS)
                continue
            log.info("listening for the Firefox add-on")
            # Always serve once it's open, because shutdown() waits for this to end.
            with self._server:
                self._server.serve_forever(poll_interval=0.5)
            return
