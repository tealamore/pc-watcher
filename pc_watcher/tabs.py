"""What Firefox has open, as the add-on tells it. See "Firefox add-on to watcher" in the spec.

Addresses and titles are used once, to find the site and check the block list, and then let go.
Only what `Tab` holds stays in memory, and it's forgotten after 90 seconds without news.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from .blocklist import host_of, is_blocked, matching_site
from .settings import Settings

FORGET_SECONDS = 90
FLAGS = ("blocked", "active", "window_focused", "audible", "muted")


class BadTabs(Exception):
    """The list isn't what the contract says. The text names the field, never its content."""


@dataclass(frozen=True)
class Tab:
    site: str | None     # None for a blocked tab, a file and Firefox's own pages
    blocked: bool
    in_front: bool       # the active tab of the window you're in, if you're in Firefox
    video: bool          # its site is on the list of video sites
    playing: bool        # with sound you can hear


class Tabs:
    """Shared between the add-on's calls and the loop."""

    def __init__(self, monotonic: Callable[[], float] = time.monotonic):
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._settings: Settings | None = None
        self._tabs: tuple[Tab, ...] = ()
        self._received_at = float("-inf")

    def use(self, settings: Settings) -> None:
        """Newer settings can block more, so what the older ones let through is forgotten."""
        with self._lock:
            self._settings, self._tabs = settings, ()

    def block_list(self) -> dict | None:
        """For the add-on. None until the assistant has given it."""
        with self._lock:
            if self._settings is None:
                return None
            return {"sites": list(self._settings.blocked_sites), "words": list(self._settings.blocked_words)}

    def receive(self, body: object) -> bool:
        """Take a new list. False while there's no block list to check it against."""
        with self._lock:
            settings = self._settings
        if settings is None:
            return False
        if not isinstance(body, dict) or not isinstance(body.get("tabs"), list):
            raise BadTabs("tabs")
        tabs = tuple(_read(raw, settings) for raw in body["tabs"])
        with self._lock:
            if self._settings is not settings:
                return False  # the block list changed meanwhile, so the next list will do
            self._tabs, self._received_at = tabs, self._monotonic()
        return True

    def current(self) -> tuple[Tab, ...]:
        with self._lock:
            if self._monotonic() - self._received_at > FORGET_SECONDS:
                self._tabs = ()
            return self._tabs


def _read(raw: object, settings: Settings) -> Tab:
    if not isinstance(raw, dict):
        raise BadTabs("tabs")
    for name in ("tab_id", "window_id"):
        if isinstance(raw.get(name), bool) or not isinstance(raw.get(name), int):
            raise BadTabs(name)
    for name in FLAGS:
        if not isinstance(raw.get(name), bool):
            raise BadTabs(name)
    for name in ("url", "title"):
        if name not in raw or not (raw[name] is None or isinstance(raw[name], str)):
            raise BadTabs(name)
    url, title = raw["url"], raw["title"]
    # The add-on has already checked, but it reads the block list only every 10 minutes.
    blocked = raw["blocked"] or is_blocked(url, title, settings.blocked_sites, settings.blocked_words)
    host = None if blocked else host_of(url)
    video = matching_site(host, settings.video_sites) if host else None
    return Tab(site=video or (host.removeprefix("www.") if host else None), blocked=blocked,
               in_front=raw["active"] and raw["window_focused"], video=video is not None,
               playing=raw["audible"] and not raw["muted"])
