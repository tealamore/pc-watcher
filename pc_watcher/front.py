"""Decides what the program in front is. No Windows calls here, so all of it is tested anywhere."""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from .settings import Settings, program_name

STEAM_GAME = re.compile(r"\\steamapps\\common\\([^\\]+)\\", re.IGNORECASE)
# Their titles are never read: Windows would show pages from private windows.
BROWSERS = frozenset({
    "firefox.exe", "chrome.exe", "msedge.exe", "brave.exe", "opera.exe", "vivaldi.exe",
    "zen.exe", "librewolf.exe", "waterfox.exe",
})
LOCK_SCREEN = "lockapp.exe"


@dataclass(frozen=True)
class Window:
    """The window in front, as Windows describes it."""
    path: str | None                  # None when Windows won't say
    read_title: Callable[[], str]     # only called when the block list needs it


@dataclass(frozen=True)
class Front:
    kind: str                         # game, browser, other, blocked or none
    program: str | None = None
    name: str | None = None
    site: str | None = None


NOTHING = Front("none")
BLOCKED = Front("blocked")
# Windows refused to say, as some anti-cheat tools make it do. Never guessed to be a game.
UNKNOWN = Front("other", "unknown", "Unknown program")


def identify(window: Window | None, settings: Settings) -> Front:
    if window is None:
        return NOTHING
    if not window.path:
        return UNKNOWN
    program = window.path.rsplit("\\", 1)[-1]
    key = program_name(program)
    if key == LOCK_SCREEN:
        return NOTHING
    if key in settings.blocked_programs:
        return BLOCKED
    name = re.sub(r"\.exe$", "", program, flags=re.IGNORECASE)
    if key not in settings.ignored_programs:
        steam = STEAM_GAME.search(window.path)
        if steam or key in settings.game_programs:
            # A game's title isn't read either. The watcher stays out of games as far as it can.
            return Front("game", program, steam.group(1) if steam else name)
    if key in BROWSERS:
        return Front("browser", program, name)
    if settings.blocked_words and has_blocked_word(window.read_title(), settings.blocked_words):
        return BLOCKED
    return Front("other", program, name)


def has_blocked_word(text: str, words: tuple[str, ...]) -> bool:
    text = text.casefold()
    return any(word in text for word in words)
