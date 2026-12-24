"""Everything for real but the assistant: Windows, Firefox, the add-on and the watcher, over HTTP.

Skipped without Windows, Firefox and geckodriver, and until the add-on is in this branch.
"""
import sys
import time
import urllib.request

import pytest

from test_windows import PROJECT, RunningWatcher, eventually, open_window, window_program  # noqa: F401

FOLDER = PROJECT / "addon" / "test"
if sys.platform != "win32" or not (FOLDER / "firefox.py").exists():
    pytest.skip("needs Windows and the add-on", allow_module_level=True)
sys.path.insert(0, str(FOLDER))
from firefox import Firefox, Web, programs  # noqa: E402

if not programs():
    pytest.skip("needs Firefox and geckodriver", allow_module_level=True)

SECRETS = ("sam-lee", "sam lee", "hidden", "private.example", "participant", "mybank", "secret",
           "a.example", "firefox.exe")


class Pc:
    def __init__(self, folder):
        self.web = Web()
        self.running = RunningWatcher(folder)
        self.firefox = Firefox(folder / "profile")
        config = (self.running.folder / "config.toml").read_text()
        self.key = config.split('addon_key = "')[1].split('"')[0]
        self.firefox.give_key(self.key)
        eventually(lambda: self.firefox.addon_status() == "Connected.", 40)

    @property
    def report(self):
        return self.running.fake.reports[-1]

    def reports(self, seconds=20, playing=None, **front):
        """Wait for a report like this one."""
        def look():
            now = self.report
            heard = [(item["site"], item["in_front"]) for item in now["playing"]]
            return (playing is None or heard == playing) and all(now["front"][k] == v for k, v in front.items()) and now
        try:
            return eventually(look, seconds)
        except AssertionError:
            raise AssertionError(f"wanted {front} {playing}, last was {self.report}") from None

    def close(self):
        self.firefox.close()
        self.running.close()
        self.web.close()


@pytest.fixture(scope="module")
def pc(tmp_path_factory):
    pc = Pc(tmp_path_factory.mktemp("pc"))
    pc.running.fake.settings |= {"version": 2, "blocked_sites": ["mybank.com"], "blocked_words": ["participant"]}
    eventually(lambda: pc.running.fake.calls.count("GET /v1/watcher/settings") == 2)
    yield pc
    pc.close()


@pytest.fixture(autouse=True)
def nothing_private_got_out(pc):
    yield
    everything = str(pc.running.fake.reports).lower()
    everything += "".join(f.read_text(encoding="utf-8").lower() for f in pc.running.folder.iterdir())
    assert [secret for secret in SECRETS if secret in everything] == []


def test_watching_then_working_with_it_in_the_background(pc, open_window):
    pc.firefox.open_sound(pc.web.url("www.youtube.com", "sam-lee-sound?v=secret"))
    pc.reports(kind="browser", site="youtube.com", playing=[("youtube.com", True)])
    # Another window comes to the front, and Firefox plays on.
    open_window(r"steamapps\common\Fake Game\fakegame.exe", "Fake Game")
    pc.reports(kind="game", name="Fake Game", playing=[("youtube.com", False)])


def test_paused_is_not_playing(pc):
    pc.firefox.pause()
    pc.reports(playing=[])
    pc.firefox.close_tab()


def test_a_blocked_site_a_private_window_and_an_ordinary_page(pc):
    pc.firefox.open(pc.web.url("login.mybank.com", "secret-balance"))
    pc.firefox.inside("win.focus()")
    pc.reports(kind="blocked", program=None, site=None)
    pc.firefox.go(pc.web.url("a.example", "sam-lee-thesis"))
    pc.reports(kind="browser", site=None)
    pc.firefox.open_private(pc.web.url("private.example", "hidden-sound"))
    time.sleep(8)  # nothing should change, so there's nothing to wait for
    pc.reports(kind="browser", site=None, playing=[])
    pc.firefox.close_private()
    pc.firefox.close_tab()


def test_a_web_page_cannot_reach_the_watcher(pc):
    """A page that knows the port, the call and even the key still gets nothing."""
    pc.firefox.open(pc.web.url("a.example", "attack"))
    before = pc.running.fake.reports[-1]["seq"]
    result = pc.firefox.run("""
        const body = JSON.stringify({sent_at: "2026-12-24T00:10:00Z", tabs: [{tab_id: 1, window_id: 1, blocked: false,
          url: "https://www.youtube.com/", title: "", active: true, window_focused: true, audible: true, muted: false}]});
        const headers = {Authorization: `Bearer ${arguments[0]}`, "Content-Type": "application/json"};
        const attempt = (path, options) => fetch(`http://127.0.0.1:8421${path}`, options)
          .then(async (reply) => `${reply.type} ${reply.status} ${await reply.text()}`, () => "refused");
        return Promise.all([
          attempt("/blocklist", {headers}),
          attempt("/tabs", {method: "POST", headers, body}),
          attempt("/tabs", {method: "POST", mode: "no-cors", body}),
          attempt("/blocklist", {mode: "no-cors"}),
        ]);""", pc.key)
    assert result[:2] == ["refused", "refused"]
    assert all(answer in ("refused", "opaque 0 ") for answer in result[2:])
    time.sleep(6)
    assert all(not r["playing"] for r in pc.running.fake.reports if r["seq"] > before)
    pc.firefox.close_tab()


def test_nothing_else_answers_without_the_key():
    with pytest.raises(urllib.error.HTTPError) as error:
        urllib.request.urlopen("http://127.0.0.1:8421/blocklist", timeout=5)
    assert error.value.code == 401


def test_closing_firefox_ends_the_video(pc):
    pc.firefox.open_sound(pc.web.url("www.youtube.com", "last-sound"))
    pc.reports(playing=[("youtube.com", True)])
    pc.firefox.close()
    pc.reports(100, playing=[])
