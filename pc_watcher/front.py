"""Decides what the program in front is. No Windows calls here, so all of it is tested anywhere."""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from .blocklist import has_blocked_word
from .settings import Settings, program_name
from .tabs import Tab

STEAM_GAME = re.compile(r"\\steamapps\\common\\([^\\]+)\\", re.IGNORECASE)
# Steam sells more than games. What's what is only in a file of its own that has no documentation
# and has changed twice since 2022, so the best known tools are listed here by their folder in Steam.
STEAM_TOOLS = frozenset(name.casefold() for name in (
    "wallpaper_engine", "Aseprite", "Blender", "Borderless Gaming", "Crosshair X", "DisplayFusion", "Fences",
    "fpsVR", "Godot Engine", "Krita", "Lossless Scaling", "OBS Studio", "RPG Maker MV", "RPG Maker MZ",
    "RPG Maker VX Ace", "ShareX", "Soundpad", "SourceFilmmaker", "Start11", "SteamVR", "3DMark",
    "Virtual Desktop", "VoiceAttack", "VTube Studio", "XSOverlay",
))
FIREFOX = "firefox.exe"
# Their titles are never read: Windows would show pages from private windows.
BROWSERS = frozenset({
    FIREFOX, "chrome.exe", "msedge.exe", "brave.exe", "opera.exe", "vivaldi.exe",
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
UNKNOWN = Front("other")


def identify(window: Window | None, settings: Settings, tabs: Iterable[Tab] = ()) -> Front:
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
        if steam and steam.group(1).casefold() in STEAM_TOOLS:
            steam = None
        if steam or key in settings.game_programs:
            # A game's title isn't read either. The watcher stays out of games as far as it can.
            return Front("game", program, steam.group(1) if steam else name)
    if key == FIREFOX:
        # With no tab in front, it's a private window, a page of Firefox's own, or there's no
        # news from the add-on. Those look the same here on purpose.
        in_front = [tab for tab in tabs if tab.in_front]
        if any(tab.blocked for tab in in_front):
            return BLOCKED
        return Front("browser", program, name, in_front[0].site if in_front else None)
    if key in BROWSERS:
        return Front("browser", program, name)
    if settings.blocked_words and has_blocked_word(window.read_title(), settings.blocked_words):
        return BLOCKED
    return Front("other", program, name)



def summary(front: Front, settings: Settings) -> Front:
    """All that the assistant may hear. Only games and video sites have a name there. For any
    other program or site it learns the kind, because what you do on this PC stays on it."""
    if front.kind == "game":
        return front
    return Front(front.kind, site=front.site if front.site in settings.video_sites else None)


def is_firefox(front: Front) -> bool:
    return front.kind == "browser" and front.program is not None and front.program.casefold() == FIREFOX


def playing(front: Front, tabs: Iterable[Tab], settings: Settings) -> dict[str, bool]:
    """The video sites you can hear, and whether each is the page in front of you."""
    found: dict[str, bool] = {}
    if FIREFOX in settings.blocked_programs:
        return found
    for tab in tabs:
        if tab.video and tab.playing:
            found[tab.site] = found.get(tab.site, False) or (tab.in_front and is_firefox(front))
    return found
