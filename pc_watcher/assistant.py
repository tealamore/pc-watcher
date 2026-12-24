"""Talks to the assistant, over the network only. See "Watcher to assistant" in the spec."""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from .settings import Settings, SettingsError, parse

MAX_REPLY = 256 * 1024


class Unreachable(Exception):
    """No reply, or the assistant is having trouble (5xx). Worth trying again."""


class Refused(Exception):
    """The assistant said no (4xx). The same call must not be sent again."""

    def __init__(self, status: int):
        super().__init__(f"the assistant answered {status}")
        self.status = status


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the key and the report to an address nobody chose."""

    def redirect_request(self, *args):
        return None


class Assistant:
    def __init__(self, url: str, key: str):
        self._url = url
        self._key = key
        # Without the empty ProxyHandler, Windows' own proxy settings would apply.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)

    def settings(self) -> Settings:
        try:
            return parse(self._call("GET", "/v1/watcher/settings"))
        except SettingsError as e:
            raise Unreachable(f"the assistant's settings can't be used: {e}") from None

    def send(self, report: dict, timeout: float = 5) -> int | None:
        """Send one report. Returns the version of the assistant's settings."""
        reply = self._call("POST", "/v1/state", report, timeout)
        version = reply.get("settings_version") if isinstance(reply, dict) else None
        return version if isinstance(version, int) and not isinstance(version, bool) else None

    def _call(self, method: str, path: str, body: dict | None = None, timeout: float = 5) -> object:
        request = urllib.request.Request(self._url + path, method=method,
                                         data=None if body is None else json.dumps(body).encode())
        # "Unredirected" headers are also left out of anything a proxy would see.
        request.add_unredirected_header("Authorization", f"Bearer {self._key}")
        if body is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with self._opener.open(request, timeout=timeout) as reply:
                return json.loads(reply.read(MAX_REPLY))
        except urllib.error.HTTPError as e:
            e.close()
            if 400 <= e.code < 500:
                raise Refused(e.code) from None
            raise Unreachable(f"the assistant answered {e.code}") from None
        except (OSError, ValueError, urllib.error.URLError) as e:
            raise Unreachable(type(e).__name__) from None
        except Exception as e:  # http.client's own errors, such as a reply cut off halfway
            raise Unreachable(type(e).__name__) from None
