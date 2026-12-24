"""The settings kept on this PC: where the assistant is, and the key for it.

They live in your own Windows profile, which other accounts on the PC can't read, and never in
this repository. Everything else (times, games, the block list) comes from the assistant, see
settings.py. The key is kept out of repr() so it never ends up in a log or a traceback.
"""
from __future__ import annotations

import json
import os
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT_ADDRESS = "http://127.0.0.1:8420"


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    assistant_url: str
    assistant_key: str = field(repr=False)
    addon_key: str | None = field(default=None, repr=False)   # without one, Firefox is left out


def folder() -> Path:
    return Path(os.environ["LOCALAPPDATA"]) / "pc-watcher"


def load(path: Path) -> Config:
    try:
        # utf-8-sig, because Notepad can add a byte order mark that tomllib rejects.
        raw = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise ConfigError(f"{path.name} is missing. Run: py -m pc_watcher setup") from None
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        # The parser's own message can quote the line, and the line can be the key.
        raise ConfigError(f"{path.name} can't be read. Run: py -m pc_watcher setup") from None
    return make(raw)


def make(raw: dict) -> Config:
    return Config(assistant_url=_address(raw.get("assistant_url")), assistant_key=_key(raw, "assistant_key"),
                  addon_key=_key(raw, "addon_key") if "addon_key" in raw else None)


def save(config: Config, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Texts are written the same way in JSON and TOML, as long as they're plain ASCII.
    values = {field.name: getattr(config, field.name) for field in fields(config)}
    lines = [f"{name} = {json.dumps(value)}\n" for name, value in values.items() if value is not None]
    path.write_text("".join(lines), encoding="utf-8")


def _key(raw: dict, name: str) -> str:
    value = raw.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{name} is empty")
    value = value.strip()
    if not value.isascii() or not value.isprintable() or " " in value:
        raise ConfigError(f"{name} has characters that can't be in a key")
    return value


def _address(value: object) -> str:
    if not isinstance(value, str):
        raise ConfigError("assistant_url is missing")
    parts = urlsplit(value.strip())
    host = parts.hostname
    if not value.strip().isascii() or parts.scheme not in ("http", "https") or not host or parts.query or parts.fragment or parts.username:
        raise ConfigError("assistant_url must look like http://127.0.0.1:8420")
    if parts.scheme == "http" and host not in ("localhost", "127.0.0.1", "::1"):
        # The key would cross the network unencrypted. Tailscale encrypts, but only while it's on.
        raise ConfigError("assistant_url must start with https:// unless the assistant is on this PC")
    try:
        parts.port
    except ValueError:
        raise ConfigError("assistant_url has a port that can't be right") from None
    return value.strip().rstrip("/")
