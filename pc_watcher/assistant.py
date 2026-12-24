"""Talks to the assistant, over the network only. See "Watcher to assistant" in the spec."""
from __future__ import annotations

import http.client
import json
import re
import socket
import ssl
import threading
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from .settings import Settings, SettingsError, parse

MAX_REPLY = 256 * 1024
MAX_BUILD = 20 * 1024 * 1024
BUILD_SECONDS = 120


class Unreachable(Exception):
    """No reply, or the assistant is having trouble (5xx). Worth trying again."""


class Unusable(Exception):
    """What arrived can't be right."""


class Refused(Exception):
    """The assistant said no (4xx). The same call must not be sent again."""

    def __init__(self, status: int):
        super().__init__(f"the assistant answered {status}")
        self.status = status


@dataclass(frozen=True)
class Offer:
    version: int
    sha256: str
    size: int


class Assistant:
    """http.client on purpose: it follows no redirects, which would carry the key and the report
    to an address nobody chose, and it ignores the proxy that Windows may be set to use."""

    def __init__(self, url: str, key: str):
        parts = urlsplit(url)
        self._https = parts.scheme == "https"
        self._address = (parts.hostname, parts.port)
        self._folder = parts.path
        self._key = key

    def settings(self) -> Settings:
        try:
            return parse(self._call("GET", "/v1/watcher/settings"))
        except SettingsError as e:
            raise Unusable(str(e)) from None

    def send(self, report: dict, timeout: float = 5) -> int | None:
        """Send one report. Returns the version of the assistant's settings."""
        reply = self._call("POST", "/v1/state", report, timeout)
        version = reply.get("settings_version") if isinstance(reply, dict) else None
        return version if isinstance(version, int) and not isinstance(version, bool) else None

    def newer_watcher(self, have: int) -> Offer | None:
        reply = self._call("GET", f"/v1/updates/watcher?have={have}")
        if isinstance(reply, dict) and "version" in reply and reply["version"] is None:
            return None
        try:
            offer = Offer(reply["version"], reply["sha256"], reply["size"])
            if (type(offer.version) is int and have < offer.version < 10**9 and re.fullmatch("[0-9a-f]{64}", offer.sha256)
                    and type(offer.size) is int and 0 < offer.size <= MAX_BUILD):
                return offer
        except (KeyError, TypeError):
            pass
        raise Unusable("the assistant's answer about a newer version can't be right")

    def watcher_build(self, offer: Offer) -> bytes:
        return self._fetch("GET", f"/v1/updates/watcher/{offer.version}/file", timeout=BUILD_SECONDS, most=offer.size + 1)

    def _call(self, method: str, path: str, body: dict | None = None, timeout: float = 5) -> object:
        try:
            return json.loads(self._fetch(method, path, body, timeout))
        except (ValueError, RecursionError) as e:
            raise Unreachable(type(e).__name__) from None

    def _fetch(self, method: str, path: str, body: dict | None = None, timeout: float = 5, most: int = MAX_REPLY) -> bytes:
        headers = {"Authorization": f"Bearer {self._key}"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        end = time.monotonic() + timeout
        silent = min(timeout, 10)
        if self._https:
            tls = ssl.create_default_context()
            connection = http.client.HTTPSConnection(*self._address, timeout=silent, context=tls)
        else:
            tls = None
            connection = http.client.HTTPConnection(*self._address, timeout=silent)
        cut = line = None
        try:
            http.client.HTTPConnection.connect(connection)   # https is added below, once it can be cut off
            # The connection's own timeout starts again with every byte that arrives, so one more
            # limit is needed for all of it. It holds the line by a handle of its own, because
            # http.client lets go of the socket halfway when the reply says `Connection: close`.
            line = connection.sock.dup()
            cut = threading.Timer(max(0, end - time.monotonic()), _hang_up, [line])
            cut.daemon = True
            cut.start()
            if tls:
                connection.sock = tls.wrap_socket(connection.sock, server_hostname=self._address[0])
            connection.request(method, self._folder + path, None if body is None else json.dumps(body), headers)
            reply = connection.getresponse()
            if 400 <= reply.status < 500:
                raise Refused(reply.status)
            if reply.status != 200:
                raise Unreachable(f"the assistant answered {reply.status}")
            return reply.read(most)
        except (OSError, ValueError, http.client.HTTPException) as e:
            raise Unreachable(type(e).__name__) from None
        finally:
            if cut:
                cut.cancel()
            connection.close()
            if line:
                line.close()


def _hang_up(line: socket.socket) -> None:
    try:
        line.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass  # over already
