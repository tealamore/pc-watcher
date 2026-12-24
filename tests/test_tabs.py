import json

import pytest

from conftest import KEY, tab, tab_list
from pc_watcher.assistant import Assistant
from pc_watcher.settings import Settings, parse
from pc_watcher.tabs import BadTabs, Tab, Tabs
from pc_watcher.watcher import Watcher
from tools.fake_assistant import SETTINGS

FIREFOX = r"C:\Program Files\Mozilla Firefox\firefox.exe"
WORD = r"C:\Office\WINWORD.EXE"
GAME = r"C:\Steam\steamapps\common\Hades\Hades.exe"
YOUTUBE = "https://www.youtube.com/watch"


class Pc:
    """Firefox, the watcher and the assistant, with a clock you can turn."""

    def __init__(self, desktop, time, assistant):
        self.desktop, self.time, self.assistant = desktop, time, assistant
        self.tabs = Tabs(lambda: time.ticks)
        self.watcher = Watcher(desktop, Assistant(assistant.url, KEY), tabs=self.tabs,
                               now=lambda: time.now, monotonic=lambda: time.ticks)
        desktop.show(FIREFOX, "a title Windows would show")
        self.watcher.step()

    def see(self, *tabs, front=FIREFOX, after=5):
        self.time.pass_(after)
        self.tabs.receive(tab_list(*tabs))
        self.desktop.show(front, "a title Windows would show")
        self.watcher.step()
        report = self.assistant.reports[-1]
        return report["front"], report["playing"]


@pytest.fixture
def pc(desktop, time, assistant):
    return Pc(desktop, time, assistant)


def test_watching_youtube(pc):
    front, playing = pc.see(tab(YOUTUBE, active=True, window_focused=True, audible=True))
    assert (front["kind"], front["site"]) == ("browser", "youtube.com")
    assert playing == [{"site": "youtube.com", "in_front": True, "since": "2026-12-24T00:10:05Z"}]


def test_youtube_behind_another_tab_or_program_or_on_the_other_screen(pc):
    sound = tab(YOUTUBE, audible=True)
    other = tab("https://github.com/x", active=True, window_focused=True)
    front, playing = pc.see(sound, other)
    assert (front["kind"], front["site"]) == ("browser", None) and playing[0]["in_front"] is False
    # Active in its own window, on the other screen.
    _, playing = pc.see(sound | {"active": True, "window_id": 2}, other)
    assert playing[0]["in_front"] is False
    # Firefox still says focused, but Windows says otherwise.
    front, playing = pc.see(sound | {"active": True, "window_focused": True}, front=WORD)
    assert front["kind"] == "other" and playing[0]["in_front"] is False
    front, playing = pc.see(sound, front=GAME)
    assert front["kind"] == "game" and playing[0]["in_front"] is False
    assert playing[0]["since"] == "2026-12-24T00:10:05Z"


@pytest.mark.parametrize("change", [{"audible": False}, {"muted": True}, {"blocked": True, "url": None, "title": None}])
def test_paused_muted_and_blocked_do_not_play(pc, change):
    assert pc.see(tab(YOUTUBE, audible=True) | change)[1] == []


def test_only_video_sites_count_as_playing(pc):
    assert pc.see(tab("https://radio.example/live", audible=True))[1] == []


def test_two_youtube_tabs_are_one(pc):
    _, playing = pc.see(tab(YOUTUBE, audible=True),
                        tab("https://music.youtube.com/", audible=True, active=True, window_focused=True))
    assert [(p["site"], p["in_front"]) for p in playing] == [("youtube.com", True)]


def test_a_blocked_tab_in_front_is_only_blocked(pc):
    pc.assistant.settings |= {"version": 2, "blocked_sites": ["mybank.com"], "blocked_words": ["participant"]}
    pc.time.pass_(30)
    pc.watcher.step()          # hears about it
    pc.time.pass_(5)
    pc.watcher.step()          # has it
    for blocked in (tab("https://login.mybank.com/x"), tab("https://a.example/", title="Participant 9"),
                    tab(None, blocked=True)):
        front, _ = pc.see(blocked | {"active": True, "window_focused": True})
        assert front == {"kind": "blocked", "program": None, "name": None, "site": None, "since": front["since"]}


def test_a_stricter_block_list_also_covers_what_came_before(pc):
    front, _ = pc.see(tab(YOUTUBE, active=True, window_focused=True))
    assert front["site"] == "youtube.com"
    pc.assistant.settings |= {"version": 2, "blocked_sites": ["youtube.com"]}
    pc.time.pass_(30)
    pc.watcher.step()          # hears about it
    before = len(pc.assistant.reports)
    pc.time.pass_(5)
    pc.watcher.step()          # no new list from Firefox yet
    assert pc.assistant.reports[before:] and all(r["front"]["site"] is None for r in pc.assistant.reports[before:])


def test_private_windows_and_firefoxs_own_pages_have_no_site(pc):
    behind = tab("https://github.com/", active=True)
    assert pc.see(behind)[0]["site"] is None
    front, _ = pc.see(tab(None, title=None, active=True, window_focused=True))
    assert (front["kind"], front["site"]) == ("browser", None)


def test_blocking_firefox_as_a_program_hides_its_sound_too(pc):
    pc.assistant.settings |= {"version": 2, "blocked_programs": ["firefox"]}
    pc.time.pass_(30)
    pc.watcher.step()
    front, playing = pc.see(tab(YOUTUBE, audible=True, active=True, window_focused=True))
    assert front["kind"] == "blocked" and playing == []


def test_a_list_checked_against_an_older_block_list_is_dropped(pc):
    """The add-on's list arrives just before the newer settings do."""
    pc.assistant.settings |= {"version": 2, "blocked_sites": ["youtube.com"]}
    pc.time.pass_(30)
    pc.watcher.step()
    front, _ = pc.see(tab(YOUTUBE, active=True, window_focused=True))
    assert front["site"] is None


def test_firefox_closing_is_noticed_after_90_seconds(pc):
    pc.see(tab(YOUTUBE, audible=True))
    pc.time.pass_(89)
    pc.watcher.step()
    assert pc.assistant.reports[-1]["playing"]
    pc.time.pass_(5)
    pc.watcher.step()
    assert pc.assistant.reports[-1]["playing"] == []


def test_a_new_song_after_a_break_has_a_new_start(pc):
    pc.see(tab(YOUTUBE, audible=True))
    pc.see(tab(YOUTUBE, audible=False))
    assert pc.see(tab(YOUTUBE, audible=True))[1][0]["since"] == "2026-12-24T00:10:15Z"


def test_sleep_does_not_count_as_watching(pc):
    pc.see(tab(YOUTUBE, audible=True))
    _, playing = pc.see(tab(YOUTUBE, audible=True), after=3600)
    assert playing[0]["since"] == "2026-12-24T01:10:05Z"


def test_no_title_or_address_reaches_the_assistant_or_the_log(pc, caplog):
    caplog.set_level(0)
    secret = tab("https://mail.example.org/inbox/sam-lee", title="Sam Lee's thesis", active=True, window_focused=True)
    front, _ = pc.see(secret, tab(YOUTUBE + "/sam-lee", title="Sam Lee live", audible=True))
    assert (front["kind"], front["site"]) == ("browser", None)
    everything = (json.dumps(pc.assistant.reports) + caplog.text + repr(pc.tabs.current())).lower()
    assert "sam" not in everything and "inbox" not in everything and "windows would show" not in everything


def test_no_other_site_or_program_is_ever_named(pc, caplog):
    """Everything the assistant heard, text by text, after a day of moving around."""
    caplog.set_level(0)
    sites = ["github.com", "oncology.somehospital.example", "mail.example.org", "vimeo.com", "youtube.com.example", "10.0.0.5"]
    programs = [WORD, r"C:\Users\sam\Signal.exe", r"C:\x\chrome.exe", r"C:\Steam\steam.exe", None]
    song = tab(YOUTUBE, audible=True)
    pc.assistant.reports.clear()
    for site in sites:
        page = tab(f"https://{site}/a/b", title=f"Page on {site}", active=True, window_focused=True, audible=True)
        pc.see(page, song)
        for program in programs:
            pc.see(page, song, front=program)
    pc.see(song | {"active": True, "window_focused": True})
    pc.see(song, front=GAME)
    pc.time.pass_(30)
    pc.watcher.step()
    pc.watcher.say_goodbye()

    def texts(value, key=None):
        if isinstance(value, dict):
            return {text for k, v in value.items() if k not in ("run_id", "sent_at", "since") for text in texts(v, k)}
        if isinstance(value, list):
            return {text for item in value for text in texts(item, key)}
        return {value} if isinstance(value, str) else set()

    assert texts(pc.assistant.reports) == {"browser", "other", "game", "Hades.exe", "Hades", "youtube.com"}
    everything = (json.dumps(pc.assistant.reports) + caplog.text).lower()
    for name in sites + ["signal", "winword", "chrome", "firefox", "steam", "sam"]:
        assert name not in everything


def test_going_from_one_program_or_site_to_another_is_not_even_reported(pc):
    pc.see(front=WORD)
    before = len(pc.assistant.reports)
    front, _ = pc.see(front=r"C:\x\Signal.exe")
    pc.see(front=r"C:\x\Slack.exe")
    assert len(pc.assistant.reports) == before and front["since"] == "2026-12-24T00:10:05Z"


def test_nothing_is_kept_without_a_block_list():
    tabs = Tabs()
    assert tabs.receive(tab_list(tab(YOUTUBE))) is False
    assert tabs.current() == () and tabs.block_list() is None


def test_hundreds_of_tabs_are_quick(pc):
    import time
    pc.tabs.use(parse(SETTINGS | {"blocked_sites": [f"site{n}.example" for n in range(200)],
                                  "blocked_words": [f"word{n}" for n in range(200)]}))
    many = tab_list(*[tab(f"https://host{n}.example/page/{n}", title=f"Page number {n} " * 5) for n in range(600)])
    start = time.perf_counter()
    assert pc.tabs.receive(many)
    assert time.perf_counter() - start < 1
    assert len(pc.tabs.current()) == 600


@pytest.mark.parametrize("body", [
    None, [], {}, {"tabs": None}, {"tabs": {}}, {"tabs": [None]}, {"tabs": [[]]},
    tab_list(tab(YOUTUBE) | {"audible": "no"}), tab_list(tab(YOUTUBE) | {"blocked": 0}),
    tab_list(tab(YOUTUBE) | {"url": 3}), tab_list(tab(YOUTUBE) | {"tab_id": True}),
    *[tab_list({k: v for k, v in tab(YOUTUBE).items() if k != missing}) for missing in tab(YOUTUBE)],
])
def test_a_list_that_breaks_the_contract_changes_nothing(body):
    tabs = Tabs()
    tabs.use(Settings())
    tabs.receive(tab_list(tab(YOUTUBE)))
    with pytest.raises(BadTabs):
        tabs.receive(body)
    assert tabs.current() == (Tab("youtube.com", False, False, True, False),)
