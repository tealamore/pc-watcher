from datetime import datetime, timedelta, timezone

import pytest

from pc_watcher.front import Window
from tools.fake_assistant import FakeAssistant

KEY = "watcher-key"


class FakeDesktop:
    """A PC whose window in front is whatever the test says."""

    def __init__(self):
        self.window = None
        self.idle = 0
        self.titles_read = 0

    def show(self, path, title=""):
        def read_title():
            self.titles_read += 1
            return title
        self.window = Window(path, read_title)

    def window_in_front(self):
        if isinstance(self.window, Exception):
            raise self.window
        return self.window

    def idle_seconds(self):
        return self.idle


class FakeTime:
    def __init__(self):
        self.now = datetime(2026, 12, 24, 0, 10, tzinfo=timezone.utc)
        self.ticks = 1000.0

    def pass_(self, seconds):
        self.now += timedelta(seconds=seconds)
        self.ticks += seconds


@pytest.fixture
def desktop():
    return FakeDesktop()


@pytest.fixture
def time():
    return FakeTime()


@pytest.fixture
def assistant():
    fake = FakeAssistant(KEY)
    yield fake
    fake.close()


def tab(url, title="A title", **changes):
    return {"tab_id": 1, "window_id": 1, "blocked": False, "url": url, "title": title, "active": False,
            "window_focused": False, "audible": False, "muted": False} | changes


def tab_list(*tabs):
    return {"sent_at": "2026-12-24T00:10:00Z", "tabs": list(tabs)}
