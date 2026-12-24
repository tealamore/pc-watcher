"""The add-on in a real Firefox with real tabs, against a stand-in for the watcher.

    python -m unittest discover -s addon/test -v

It needs Firefox, geckodriver and a screen, and is skipped without them.
"""
import json
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from firefox import Firefox, Web, eventually, programs  # noqa: E402

KEY = "the-add-ons-key"
FIELDS = {"tab_id": int, "window_id": int, "blocked": bool, "url": (str, type(None)), "title": (str, type(None)),
          "active": bool, "window_focused": bool, "audible": bool, "muted": bool}


class StandIn:
    """The watcher's side of the contract. It keeps every byte that arrives."""

    def __init__(self):
        self.arrived = b""
        self.lists = []
        self.times = []
        self.problems = []
        self.origins = set()
        stand_in = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self._answer("GET /blocklist", {"sites": ["mybank.com"], "words": ["participant"]})

            def do_POST(self):
                self._answer("POST /tabs", None)

            def _answer(self, expected, reply):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                stand_in.arrived += str(self.headers).encode() + body
                stand_in.origins.add(self.headers.get("Origin"))
                if self.headers.get("Authorization") != f"Bearer {KEY}":
                    return self._send(401)
                if f"{self.command} {self.path}" != expected or len(body) > 256 * 1024:
                    stand_in.problems.append(f"{self.command} {self.path}, {len(body)} bytes")
                if body:
                    stand_in.take(json.loads(body), self.headers)
                self._send(200 if reply else 204, reply)

            def _send(self, status, reply=None):
                data = json.dumps(reply).encode() if reply else b""
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self._handler = Handler
        self.start()

    def start(self):
        self._server = ThreadingHTTPServer(("127.0.0.1", 8421), self._handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def stop(self):
        self._server.shutdown()
        self._server.server_close()

    def take(self, body, headers):
        if headers.get_content_type() != "application/json" or set(body) != {"sent_at", "tabs"}:
            self.problems.append("the list itself")
        for tab in body["tabs"]:
            if set(tab) != set(FIELDS) or not all(isinstance(tab[name], kind) for name, kind in FIELDS.items()):
                self.problems.append(tab)
            if tab["blocked"] and (tab["url"] or tab["title"]) or "?" in (tab["url"] or "") or "#" in (tab["url"] or ""):
                self.problems.append(tab)
        self.times.append(time.monotonic())
        self.lists.append(body["tabs"])

    def next_list(self):
        count = len(self.lists)
        eventually(lambda: len(self.lists) > count, 40)
        return self.lists[-1]

    def sees(self, seconds=20, **wanted):
        """Wait for a list with a tab like this, and return that tab."""
        def look():
            return self.lists and next((tab for tab in self.lists[-1]
                                        if all(tab[name] == value for name, value in wanted.items())), None)
        try:
            return eventually(look, seconds)
        except AssertionError:
            raise AssertionError(f"no tab with {wanted} in {self.lists[-1:]}") from None


@unittest.skipUnless(programs(), "needs Firefox and geckodriver")
class RealFirefox(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(cls.folder.cleanup)
        cls.web = Web()
        cls.addClassCleanup(cls.web.close)
        cls.watcher = StandIn()
        cls.addClassCleanup(lambda: cls.watcher.stop())
        cls.firefox = Firefox(Path(cls.folder.name) / "profile")
        cls.addClassCleanup(lambda: cls.firefox.close())
        print("Firefox", cls.firefox.version)
        cls.firefox.give_key("not-the-key")
        eventually(lambda: "doesn't know this key" in cls.firefox.addon_status())
        assert not cls.watcher.lists
        cls.firefox.give_key(KEY)
        eventually(lambda: cls.firefox.addon_status() == "Connected.")

    def setUp(self):
        self.addCleanup(lambda: self.assertEqual(self.watcher.problems, []))

    def close_after(self):
        self.addCleanup(self.firefox.close_tab)

    def test_sound_then_muted_then_paused(self):
        self.firefox.open_sound(self.web.url("www.youtube.com", "a-sound?v=secret-query#secret-part"))
        self.close_after()
        address = self.web.url("www.youtube.com", "a-sound")
        tab = self.watcher.sees(url=address, audible=True, muted=False, active=True)
        print("sound:", "real" if self.firefox.sound_is_real else "Firefox was told, because there's no sound device")
        self.assertEqual(tab["title"], "a sound")
        self.firefox.inside("win.gBrowser.selectedTab.toggleMuteAudio()")
        self.watcher.sees(url=address, muted=True)
        self.firefox.inside("win.gBrowser.selectedTab.toggleMuteAudio()")
        self.watcher.sees(url=address, audible=True, muted=False)
        self.firefox.pause()
        self.watcher.sees(url=address, audible=False)
        self.assertNotIn(b"secret-", self.watcher.arrived)

    def test_sound_in_a_background_tab_and_in_a_second_window(self):
        self.firefox.open_sound(self.web.url("www.youtube.com", "back-sound"))
        self.close_after()
        self.firefox.open(self.web.url("a.example", "work"), kind="window")
        self.close_after()
        song = self.watcher.sees(url=self.web.url("www.youtube.com", "back-sound"), audible=True, window_focused=False)
        work = self.watcher.sees(url=self.web.url("a.example", "work"), active=True, window_focused=True)
        self.assertNotEqual(song["window_id"], work["window_id"])

    def test_blocked_sites_and_words_say_nothing(self):
        for site, path in (("login.mybank.com", "balance-1234"), ("a.example", "Participant-77-notes"),
                           ("a.example", "search?q=participant+88")):
            before = len([tab for tab in self.watcher.next_list() if tab["blocked"]])
            self.firefox.open(self.web.url(site, path))
            self.close_after()
            eventually(lambda: len([tab for tab in self.watcher.lists[-1] if tab["blocked"]]) == before + 1)
        for secret in (b"mybank", b"balance", b"articipant", b"search"):
            self.assertNotIn(secret, self.watcher.arrived)

    def test_private_windows_are_never_mentioned(self):
        self.firefox.open(self.web.url("a.example", "in-public"))
        self.close_after()
        self.watcher.sees(url=self.web.url("a.example", "in-public"), window_focused=True)
        self.addCleanup(self.firefox.close_private)
        self.firefox.open_private(self.web.url("private.example", "hidden-sound"))
        # The other windows must not still look focused, or the watcher would name the wrong site.
        eventually(lambda: not any(tab["window_focused"] for tab in self.watcher.lists[-1]))
        time.sleep(5)
        self.watcher.next_list()
        self.assertNotIn(b"private.example", self.watcher.arrived)
        self.assertNotIn(b"hidden", self.watcher.arrived)

    def test_firefoxs_own_pages_and_files_have_no_address(self):
        file = Path(self.folder.name) / "sam-lee.html"
        file.write_text("<title>Sam Lee</title>")
        for url in ("about:support", file.as_uri()):
            self.firefox.open(url)
            self.close_after()
            self.watcher.sees(url=None, title=None, blocked=False, active=True)
        self.watcher.next_list()
        self.assertNotIn(b"am-lee", self.watcher.arrived)
        self.assertNotIn(b"am Lee", self.watcher.arrived)

    def test_hundreds_of_tabs_and_fast_switching(self):
        self.addCleanup(lambda: self.firefox.inside(
            "win.gBrowser.removeTabs(win.gBrowser.tabs.filter((tab) => tab.many), {animate: false})"))
        result = self.firefox.inside("""
            const triggeringPrincipal = Services.scriptSecurityManager.getSystemPrincipal();
            for (let i = 0; i < 400; i++) {
              const tab = win.gBrowser.addTab(`${args[0]}-${i}`, {triggeringPrincipal, inBackground: true, createLazyBrowser: i > 40});
              tab.many = true;
            }""", self.web.url("a.example", "many"))
        self.assertNotIn("e", result)
        eventually(lambda: len(self.watcher.lists[-1]) >= 400, 60)
        start, before = time.monotonic(), len(self.watcher.lists)
        self.firefox.inside("""
            const tabs = win.gBrowser.tabs.filter((tab) => tab.many).slice(0, 40);
            for (let i = 0; i < 300; i++) {
              win.gBrowser.selectedTab = tabs[i % 40];
              await new Promise((done) => win.setTimeout(done, 15));
            }""")
        last = eventually(lambda: self.watcher.sees(url=self.web.url("a.example", "many-19"), active=True))
        self.assertTrue(last)
        took = time.monotonic() - start
        self.assertLessEqual(len(self.watcher.lists) - before, took + 2)
        gaps = [b - a for a, b in zip(self.watcher.times[before:], self.watcher.times[before + 1:])]
        self.assertGreater(min(gaps, default=1), 0.7)   # one a second when sent, give or take the trip

    def test_the_watcher_goes_away_and_comes_back(self):
        self.watcher.stop()
        self.firefox.open(self.web.url("a.example", "while-away"))
        self.close_after()
        time.sleep(3)
        self.watcher.start()
        self.watcher.sees(40, url=self.web.url("a.example", "while-away"))

    def test_only_the_add_on_called(self):
        self.watcher.next_list()
        self.assertTrue(all(origin is None or origin.startswith("moz-extension://") for origin in self.watcher.origins),
                        self.watcher.origins)

    def test_a_while_with_sound_and_changes(self):
        """The add-on's own process, as Firefox counts it."""
        def usage():
            found = self.firefox.inside("""
                const info = await ChromeUtils.requestProcInfo();
                const own = info.children.find((child) => child.type === 'extension');
                return [own.memory, own.cpuTime];""")["v"]
            return found[0], found[1] / 1e9
        self.firefox.open_sound(self.web.url("www.youtube.com", "long-sound"))
        self.close_after()
        self.watcher.sees(url=self.web.url("www.youtube.com", "long-sound"), audible=True)
        time.sleep(5)
        memory, processor = usage()
        end = time.monotonic() + 60
        while time.monotonic() < end:
            self.firefox.run("document.title = `song ${Date.now()}`")
            time.sleep(0.2)
        memory_later, processor_later = usage()
        print(f"add-on process: {memory / 1e6:.0f} to {memory_later / 1e6:.0f} MB, "
              f"{processor_later - processor:.2f} s of processor time in 60 s with 5 changes a second")
        self.assertLess(memory_later - memory, 40e6)
        self.assertLess(processor_later - processor, 6)

    def test_z_restarting_firefox_keeps_the_key(self):
        """Last, because it ends the Firefox that the other tests share."""
        self.firefox.close()
        count = len(self.watcher.lists)
        time.sleep(3)
        self.assertLessEqual(len(self.watcher.lists), count + 1)
        type(self).firefox = Firefox(Path(self.folder.name) / "profile")
        self.firefox.go(self.web.url("a.example", "after-restart"))
        self.watcher.sees(url=self.web.url("a.example", "after-restart"))


if __name__ == "__main__":
    unittest.main()
