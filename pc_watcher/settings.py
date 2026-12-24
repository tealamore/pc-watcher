"""The settings the assistant keeps for the watcher (GET /v1/watcher/settings)."""
from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from .blocklist import fold, site_name


class SettingsError(Exception):
    pass


@dataclass(frozen=True)
class Settings:
    version: int = 0
    poll_seconds: int = 5
    report_seconds: int = 30
    game_programs: frozenset[str] = frozenset()
    ignored_programs: frozenset[str] = frozenset()
    video_sites: tuple[str, ...] = ("youtube.com",)
    blocked_sites: tuple[str, ...] = ()
    blocked_programs: frozenset[str] = frozenset()
    blocked_words: tuple[str, ...] = ()


def parse(raw: object) -> Settings:
    """Every field has to be there and make sense. A block list that is missing or broken must
    never pass for an empty one, so the caller keeps the settings it had instead."""
    if not isinstance(raw, dict):
        raise SettingsError("the settings aren't an object")
    return Settings(
        version=_number(raw, "version", 0, 2**53),
        poll_seconds=_number(raw, "poll_seconds", 1, 60),
        report_seconds=_number(raw, "report_seconds", 5, 300),
        game_programs=_programs(raw, "game_programs"),
        ignored_programs=_programs(raw, "ignored_programs"),
        video_sites=_sites(raw, "video_sites"),
        blocked_sites=_sites(raw, "blocked_sites"),
        blocked_programs=_programs(raw, "blocked_programs"),
        blocked_words=_words(raw, "blocked_words"),
    )


def program_name(name: str) -> str:
    """`Witcher3`, `witcher3.exe` and `C:\\Games\\witcher3.exe` all name the same program."""
    name = name.replace("/", "\\").rsplit("\\", 1)[-1].strip().casefold()
    return name if name.endswith(".exe") else f"{name}.exe"


def _number(raw: dict, name: str, low: int, high: int) -> int:
    value = raw.get(name)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise SettingsError(f"{name} must be a whole number from {low} to {high}")
    return value


def _texts(raw: dict, name: str) -> tuple[str, ...]:
    value = raw.get(name)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise SettingsError(f"{name} must be a list of texts")
    # A blank entry would match everything.
    return tuple(item.strip() for item in value if item.strip())


# An entry that can't work is never skipped, or you'd think that it's blocked. The message gives
# its place in the list and not its text, because messages end up in the log.

def _sites(raw: dict, name: str) -> tuple[str, ...]:
    return tuple(_checked(name, "one site, such as example.com", _texts(raw, name), site_name))


def _programs(raw: dict, name: str) -> frozenset[str]:
    def one(entry: str) -> str | None:
        path = entry.replace("/", "\\").casefold()
        if "\\" in path and not re.match(r"[a-z]:\\|\\\\|%", path) or ".exe\\" in path:
            return None  # neither a file name nor a whole path, such as `signal.exe/slack.exe`
        program = program_name(entry)
        # Windows allows , and ; in a file name, but here they mean two programs in one entry.
        return None if re.search(r'[<>:"|?*,;\x00-\x1f]|\.exe.*\.exe$|^\.exe$', program) else program
    return frozenset(_checked(name, "one program, by its file name", _texts(raw, name), one))


def _words(raw: dict, name: str) -> tuple[str, ...]:
    return tuple(_checked(name, "on one line", _texts(raw, name), lambda word: fold(word) if word.isprintable() else None))


def _checked(name: str, wanted: str, entries: tuple[str, ...], read: Callable[[str], str | None]) -> Iterator[str]:
    for place, entry in enumerate(entries, 1):
        value = read(entry)
        if value is None:
            raise SettingsError(f"entry {place} of {name} must be {wanted}")
        yield value
