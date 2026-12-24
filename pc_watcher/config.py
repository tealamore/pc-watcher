"""The settings kept on this PC: where the assistant is, and the key for it.

Everything else (times, games, the block list) comes from the assistant, see settings.py.
The key is kept out of repr() so it never ends up in a log or a traceback.
"""
from __future__ import annotations

import ipaddress
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "config.toml"
TAILSCALE = ipaddress.ip_network("100.64.0.0/10")


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    assistant_url: str
    assistant_key: str = field(repr=False)


def load(path: Path = DEFAULT_PATH) -> Config:
    try:
        # utf-8-sig, because Notepad can add a byte order mark that tomllib rejects.
        raw = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise ConfigError(f"{path.name} is missing. Copy config.example.toml to {path.name} and fill it in.") from None
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        # The parser's own message can quote the line, and the line can be the key.
        raise ConfigError(f"{path.name} can't be read. Compare it with config.example.toml.") from None
    return Config(assistant_url=_address(raw.get("assistant_url")), assistant_key=_key(raw, "assistant_key"))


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
    if parts.scheme not in ("http", "https") or not host or parts.query or parts.fragment or parts.username:
        raise ConfigError("assistant_url must look like http://127.0.0.1:8420")
    if parts.scheme == "http" and not _private(host):
        # The key would cross the network unencrypted.
        raise ConfigError("assistant_url must start with https:// unless it's this PC or a Tailscale address")
    return value.strip().rstrip("/")


def _private(host: str) -> bool:
    """This PC, or Tailscale, which encrypts everything itself."""
    if host == "localhost" or host.endswith(".ts.net"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or (address.version == 4 and address in TAILSCALE)
