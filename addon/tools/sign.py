"""Has Mozilla sign the packed add-on, for your own use and not for its public site.

    AMO_JWT_ISSUER=... AMO_JWT_SECRET=... python addon/tools/sign.py unsigned.zip signed.xpi

It makes the same calls as Mozilla's own tool, web-ext, with nothing but Python's library, so no
other package ever runs next to your Mozilla keys. The calls are described at
https://mozilla.github.io/addons-server/topics/api/addons.html

Mozilla can take minutes, or longer when a person looks at it. Then this ends without a signed file
and without an error. Run it again later, and it picks up where it was instead of sending it twice.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import http.client
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
import zipfile
from pathlib import Path
from urllib.parse import urljoin, urlsplit

MOZILLA = "https://addons.mozilla.org/api/v5/addons/"
LARGEST = 20 * 1024 * 1024


class Later(Exception):
    """Nothing is wrong, but it can't be finished now."""


class Problem(Exception):
    """Somebody has to look at this."""


class _SameHost(urllib.request.HTTPRedirectHandler):
    """A download can move to another server. The keys must not go with it."""

    def redirect_request(self, request, fp, code, message, headers, url):
        new = super().redirect_request(request, fp, code, message, headers, url)
        if new and urlsplit(url)[:2] == urlsplit(request.full_url)[:2]:
            new.add_unredirected_header("Authorization", request.unredirected_hdrs["Authorization"])
        elif new and urlsplit(url).scheme != "https":
            raise Problem("Mozilla's answer points to an address without https")
        return new


class Mozilla:
    def __init__(self, issuer: str, secret: str, server: str = MOZILLA, pause: float = 10, patience: float = 600):
        self._issuer, self._secret = issuer, secret
        self._server, self._pause, self._patience = server, pause, patience
        self._opener = urllib.request.build_opener(_SameHost)

    def sign(self, unsigned: bytes) -> bytes:
        with zipfile.ZipFile(io.BytesIO(unsigned)) as package:
            manifest = json.loads(package.read("manifest.json"))
        firefox = manifest["browser_specific_settings"]["gecko"]
        if not firefox.get("update_url"):
            # An installed add-on can't learn the address later, so you'd have to install it again.
            raise Later("this build has no update address, so make a new build with the Firefox add-on workflow")
        addon = f"addon/{firefox['id']}/"
        this_version = f"{addon}versions/v{manifest['version']}/"
        if self._json("GET", this_version, missing_is_fine=True) is None:
            upload = self._upload(unsigned)
            self._json("PUT", addon, {"version": {"upload": upload}})
            print(f"Sent version {manifest['version']} to Mozilla.")
        file = self._wait("Mozilla hasn't signed it yet", lambda: self._signed(this_version))
        signed = self._download(file["url"])
        check_same(unsigned, signed)
        return signed

    def _upload(self, unsigned: bytes) -> str:
        border = uuid.uuid4().hex
        body = (f'--{border}\r\nContent-Disposition: form-data; name="channel"\r\n\r\nunlisted\r\n'
                f'--{border}\r\nContent-Disposition: form-data; name="upload"; filename="addon.zip"\r\n'
                "Content-Type: application/zip\r\n\r\n").encode() + unsigned + f"\r\n--{border}--\r\n".encode()
        upload = self._json("POST", "upload/", body, f"multipart/form-data; boundary={border}")["uuid"]

        def checked():
            state = self._json("GET", f"upload/{upload}/")
            return state if state["processed"] else None

        state = self._wait("Mozilla is still checking it", checked)
        if not state["valid"]:
            messages = (state.get("validation") or {}).get("messages") or []
            wrong = [str(message.get("message")) for message in messages if message.get("type") == "error"]
            raise Problem("Mozilla's checks found errors: " + ("; ".join(wrong) or "it gave no details"))
        return upload

    def _signed(self, this_version: str) -> dict | None:
        file = self._json("GET", this_version)["file"]
        if file["status"] == "disabled":
            raise Problem("Mozilla rejected or disabled this version. Its email says why")
        return file if file["status"] == "public" else None

    def _wait(self, unfinished: str, look) -> dict:
        end = time.monotonic() + self._patience
        while True:
            try:
                if (found := look()) is not None:
                    return found
            except Later:
                pass  # one bad moment doesn't matter while there's time left
            if time.monotonic() >= end:
                raise Later(unfinished)
            time.sleep(self._pause)

    def _download(self, url: str) -> bytes:
        if urlsplit(url)[:2] != urlsplit(self._server)[:2]:
            raise Problem("Mozilla's answer points to a file on another server")
        return self._call("GET", url)

    def _json(self, method, path, body=None, kind="application/json", missing_is_fine=False):
        data = json.dumps(body).encode() if isinstance(body, dict) else body
        reply = self._call(method, urljoin(self._server, path), data, kind, missing_is_fine)
        if reply is None:
            return None
        try:
            return json.loads(reply)
        except ValueError:
            raise Later("Mozilla's answer can't be read") from None

    def _call(self, method, url, data=None, kind=None, missing_is_fine=False) -> bytes | None:
        request = urllib.request.Request(url, data=data, method=method, headers={"User-Agent": "addon-signer"})
        if data is not None:
            request.add_header("Content-Type", kind)
        request.add_unredirected_header("Authorization", f"JWT {self._token()}")
        try:
            with self._opener.open(request, timeout=60) as reply:
                body = reply.read(LARGEST + 1)
                if reply.length and len(body) <= LARGEST:
                    raise http.client.IncompleteRead(body, reply.length)
        except urllib.error.HTTPError as e:
            with e:
                said = e.read(2000).decode("utf-8", "replace")
            if e.code == 404 and missing_is_fine:
                return None
            if e.code == 429 or e.code >= 500:
                raise Later(f"Mozilla answered {e.code}") from None
            hint = ". Check the two keys in GitHub's settings" if e.code == 401 else ""
            raise Problem(f"Mozilla answered {e.code}{hint}: {said}") from None
        except (OSError, http.client.HTTPException) as e:
            raise Later(f"no answer from Mozilla ({type(e).__name__})") from None
        if len(body) > LARGEST:
            raise Problem("Mozilla's answer is far too big")
        return body

    def _token(self) -> str:
        """Mozilla allows one to last 5 minutes at most."""
        now = int(time.time())
        parts = [{"alg": "HS256", "typ": "JWT"},
                 {"iss": self._issuer, "jti": uuid.uuid4().hex, "iat": now, "exp": now + 240}]
        text = ".".join(_base64(json.dumps(part).encode()) for part in parts)
        return f"{text}.{_base64(hmac.digest(self._secret.encode(), text.encode(), hashlib.sha256))}"


def _base64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def check_same(unsigned: bytes, signed: bytes) -> None:
    """Signing adds a META-INF folder. Everything else has to be exactly what was sent."""
    def read(package: bytes) -> dict[str, bytes]:
        try:
            with zipfile.ZipFile(io.BytesIO(package)) as files:
                return {name: files.read(name) for name in files.namelist() if not name.endswith("/")}
        except zipfile.BadZipFile:
            raise Problem("what came back from Mozilla isn't an add-on") from None

    after = read(signed)
    added = {name for name in after if name.startswith("META-INF/")}
    if not added:
        raise Problem("what came back from Mozilla isn't signed")
    if {name: data for name, data in after.items() if name not in added} != read(unsigned):
        raise Problem("what came back from Mozilla isn't what was sent")


def main() -> int:
    parser = argparse.ArgumentParser(description="Have Mozilla sign the packed add-on.")
    parser.add_argument("unsigned", type=Path)
    parser.add_argument("signed", type=Path)
    parser.add_argument("--server", default=MOZILLA, help=argparse.SUPPRESS)      # for the tests
    parser.add_argument("--patience", type=float, default=600, help="seconds to wait for each step")
    options = parser.parse_args()
    issuer, secret = (os.environ.get(name, "").strip() for name in ("AMO_JWT_ISSUER", "AMO_JWT_SECRET"))
    if not (issuer and secret):
        print("::notice::Not signed: the two Mozilla keys aren't in the repository's secrets yet.")
        return 0
    mozilla = Mozilla(issuer, secret, options.server,
                      min(10, options.patience / 10), options.patience)
    try:
        options.signed.write_bytes(mozilla.sign(options.unsigned.read_bytes()))
    except Later as e:
        # ::notice:: shows on the run's page. The run stays green.
        print(f"::notice::Not signed yet: {e}. This looks again once a day, or when you run it.")
        return 0
    except Problem as e:
        # The daily look only says so, or you'd get the same email every day.
        daily = os.environ.get("GITHUB_EVENT_NAME") == "schedule"
        print(f"::{'warning' if daily else 'error'}::{' '.join(str(e).split())}")
        return 0 if daily else 1
    print("Signed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
