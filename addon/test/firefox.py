"""Drives a real Firefox through geckodriver, with nothing but Python's own library.

The add-on is installed the way about:debugging does it, because it isn't signed. Sites such as
www.youtube.com are answered by a web server in this file, so no test touches the internet.
"""
from __future__ import annotations

import io
import json
import math
import os
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import pack  # noqa: E402

ADDON_ID = "pc-watcher-tabs@tealamore"
ADDON_HOST = "0b1c2d3e-0000-4000-8000-000000008421"   # fixed, so its settings page has a known address
SITES = ("www.youtube.com", "login.mybank.com", "a.example", "private.example")
PREFERENCES = {
    "network.dns.localDomains": ",".join(SITES),
    "network.stricttransportsecurity.preloadlist": False,   # or www.youtube.com must be https
    "dom.security.https_first": False,
    "media.autoplay.default": 0,
    "media.autoplay.blocking_policy": 0,
    "media.block-autoplay-until-in-foreground": False,
    "extensions.webextensions.uuids": json.dumps({ADDON_ID: ADDON_HOST}),
    "focusmanager.testmode": False,   # geckodriver turns this on, and then every window counts as focused
    "browser.tabs.warnOnClose": False,
}


def eventually(check, seconds=30):
    end = time.monotonic() + seconds
    while not (result := check()):
        if time.monotonic() > end:
            raise AssertionError("it didn't happen in time")
        time.sleep(0.1)
    return result


class Web:
    """Every page has the title in its address, and `sound` in the address makes it play."""

    def __init__(self):
        tone = _tone()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                path = self.path.split("?")[0]
                if path == "/tone.wav":
                    return self._send("audio/wav", tone)
                title = path.strip("/").replace("-", " ")
                sound = "<audio id=a autoplay loop src=/tone.wav></audio>" if "sound" in path else ""
                self._send("text/html", f"<!DOCTYPE html><title>{title}</title>{title}{sound}".encode())

            def _send(self, kind, data):
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_port
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def url(self, site: str, path: str) -> str:
        return f"http://{site}:{self.port}/{path}"

    def close(self):
        self._server.shutdown()
        self._server.server_close()


def _tone() -> bytes:
    file = io.BytesIO()
    with wave.open(file, "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(2)
        sound.setframerate(44100)
        sound.writeframes(b"".join(struct.pack("<h", int(9000 * math.sin(i * 2 * math.pi * 440 / 44100)))
                                   for i in range(44100 * 2)))
    return file.getvalue()


def programs() -> tuple[str, str] | None:
    """geckodriver and Firefox, or None when this machine doesn't have them."""
    folder = os.environ.get("GECKOWEBDRIVER")
    driver = shutil.which("geckodriver", path=folder) if folder else None
    driver = driver or shutil.which("geckodriver")
    usual = Path(os.environ.get("PROGRAMFILES", "")) / "Mozilla Firefox" / "firefox.exe"
    firefox = str(usual) if usual.exists() else shutil.which("firefox")
    return (driver, os.path.realpath(firefox)) if driver and firefox else None


class Firefox:
    def __init__(self, profile: Path):
        driver, firefox = programs()
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        profile.mkdir(parents=True, exist_ok=True)
        self._driver = subprocess.Popen([driver, "--port", str(port), "--allow-system-access"],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self._address = f"http://127.0.0.1:{port}"
        self._session = None
        try:
            eventually(self._is_ready)
            options = {"binary": firefox, "args": ["-profile", str(profile)], "prefs": PREFERENCES}
            answer = self._call("POST", "/session", {"capabilities": {"alwaysMatch": {"moz:firefoxOptions": options}}})
            self._session = f"/session/{answer['sessionId']}"
            self.version = answer["capabilities"]["browserVersion"]
            self.process = answer["capabilities"]["moz:processID"]
            package = profile.parent / "pc-watcher-tabs-unsigned.zip"   # the file you'd download
            pack.pack(package)
            self._do("POST", "/moz/addon/install", {"path": str(package), "temporary": True})
        except BaseException:
            self.close()
            raise

    def _is_ready(self) -> bool:
        try:
            return self._call("GET", "/status")["ready"]
        except OSError:
            return False

    def _call(self, method, path, body=None):
        request = urllib.request.Request(self._address + path, method=method,
                                         data=None if body is None else json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=120) as reply:
                return json.loads(reply.read())["value"]
        except urllib.error.HTTPError as e:
            raise AssertionError(f"{path}: {e.read().decode()[:600]}") from None

    def _do(self, method, path, body=None):
        return self._call(method, self._session + path, body)

    def run(self, script, *arguments):
        """In the page of the current tab."""
        return self._do("POST", "/execute/sync", {"script": script, "args": list(arguments)})

    def inside(self, script, *arguments):
        """In Firefox itself, with `win` as the browser window used last. Returns what it returns."""
        self._do("POST", "/moz/context", {"context": "chrome"})
        try:
            find = "const win = Services.wm.getMostRecentWindow('navigator:browser');"
            result = self._do("POST", "/execute/async", {"script": f"""
                const done = arguments[arguments.length - 1];
                const args = arguments;
                (async () => {{ {find} {script} }})().then((value) => done({{value}}), (error) => done({{error: String(error)}}));
            """, "args": list(arguments)})
            assert "error" not in result, result["error"]
            return result.get("value")
        finally:
            self._do("POST", "/moz/context", {"context": "content"})

    def open(self, url, *, kind="tab") -> str:
        """In a new tab or window. Returns its handle for `switch`."""
        handle = self._do("POST", "/window/new", {"type": kind})["handle"]
        self.switch(handle)
        self.go(url)
        return handle

    def open_sound(self, url, **options):
        """Open a page that plays. Without a sound device, as on GitHub's Windows machines,
        Firefox refuses to play at all, so there it's told that the tab is making sound."""
        self.open(url, **options)
        self.sound_is_real = eventually(lambda: self.run("""
            const audio = document.getElementById('a');
            return audio.error ? 'no' : audio.currentTime > 0.5 ? 'yes' : null;""")) == "yes"
        if not self.sound_is_real:
            time.sleep(2)  # until Firefox is done with the player that failed
            self._pretend(True)

    def _pretend(self, playing):
        """What Firefox's own window does when a tab's sound starts or stops."""
        assert self.inside("""
            const tab = win.gBrowser.selectedTab;
            tab.toggleAttribute('soundplaying', args[0]);
            win.gBrowser._tabAttrModified(tab, ['soundplaying']);
            return tab.soundPlaying;""", playing) is playing

    def pause(self):
        self.run("document.getElementById('a').pause()")
        if not self.sound_is_real:
            self._pretend(False)

    def go(self, url):
        self._do("POST", "/url", {"url": url})

    def switch(self, handle):
        self._do("POST", "/window", {"handle": handle})

    def close_tab(self):
        self.switch(self._do("DELETE", "/window")[0])

    def open_private(self, url):
        """The way the menu does it."""
        self.inside("""
            const open = win.OpenBrowserWindow({private: true});
            await new Promise((done) => open.addEventListener('load', done, {once: true}));
            while (!open.gBrowserInit?.delayedStartupFinished) await new Promise((done) => open.setTimeout(done, 50));
            open.gBrowser.selectedTab = open.gBrowser.addTab(args[0],
              {triggeringPrincipal: Services.scriptSecurityManager.getSystemPrincipal()});
            open.focus();
        """, url)

    def close_private(self):
        self.inside("""for (const w of Services.wm.getEnumerator('navigator:browser'))
                         if (w.PrivateBrowsingUtils.isWindowPrivate(w)) w.close();""")

    def give_key(self, key):
        """On the add-on's settings page, the way you'd do it."""
        self.go(f"moz-extension://{ADDON_HOST}/options.html")
        self.run("""document.getElementById('key').value = arguments[0];
                    document.querySelector('button').click();""", key)

    def addon_status(self) -> str:
        return self.run("return document.getElementById('status').textContent")

    def close(self):
        if self._session:
            try:
                self._do("DELETE", "")
            except (AssertionError, OSError):
                pass
        self._driver.kill()
        self._driver.wait()
