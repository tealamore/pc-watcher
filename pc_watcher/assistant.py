"""Talks to the assistant, over the network only. See "Watcher to assistant" in the spec."""
from __future__ import annotations

import http.client
import json
import socket
import threading
from urllib.parse import urlsplit

from .settings import Settings, SettingsError, parse

MAX_REPLY = 256 * 1024


class Unreachable(Exception):
    """No reply, or the assistant is having trouble (5xx). Worth trying again."""


class Unusable(Exception):
    """The settings arrived, but they can't be right."""


class Refused(Exception):
    """The assistant said no (4xx). The same call must not be sent again."""

    def __init__(self, status: int):
        super().__init__(f"the assistant answered {status}")
        self.status = status


class Assistant:
    """http.client on purpose: it follows no redirects, which would carry the key and the report
    to an address nobody chose, and it ignores the proxy that Windows may be set to use."""

    def __init__(self, url: str, key: str):
        parts = urlsplit(url)
        self._connect = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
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

    def _call(self, method: str, path: str, body: dict | None = None, timeout: float = 5) -> object:
        headers = {"Authorization": f"Bearer {self._key}"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        connection = self._connect(*self._address, timeout=timeout)
        # The connection's own timeout starts again with every byte that arrives.
        cut = threading.Timer(timeout, _hang_up, [connection])
        cut.daemon = True
        cut.start()
        try:
            connection.request(method, self._folder + path, None if body is None else json.dumps(body), headers)
            reply = connection.getresponse()
            if 400 <= reply.status < 500:
                raise Refused(reply.status)
            if reply.status != 200:
                raise Unreachable(f"the assistant answered {reply.status}")
            return json.loads(reply.read(MAX_REPLY))
        except (OSError, ValueError, RecursionError, http.client.HTTPException) as e:
            raise Unreachable(type(e).__name__) from None
        finally:
            cut.cancel()
            connection.close()


def _hang_up(connection: http.client.HTTPConnection) -> None:
    try:
        # Not the connection's own shutdown, which would also tidy up https while it's in use.
        socket.socket.shutdown(connection.sock, socket.SHUT_RDWR)
    except (OSError, TypeError):
        pass  # not connected yet, or over already
