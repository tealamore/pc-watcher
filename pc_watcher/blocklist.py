"""The block list, and which site an address belongs to. The add-on applies the same rules in
addon/filter.js, and both are tested on the same examples in tests/filter_cases.json."""
from __future__ import annotations

import unicodedata
from collections.abc import Iterable
from urllib.parse import unquote, urlsplit


def fold(text: str) -> str:
    """The same for `José`, `JOSÉ` and an é made of two characters."""
    return unicodedata.normalize("NFKC", text).casefold()


def has_blocked_word(text: str, words: Iterable[str]) -> bool:
    """`words` have been through `fold` already."""
    text = fold(text)
    return any(word in text for word in words)


def site_name(entry: str) -> str:
    """What you'd type for a site, such as `https://www.MyBank.com/login`, as just `mybank.com`."""
    entry = entry.strip()
    try:
        host = urlsplit(entry if "://" in entry else f"//{entry}").hostname or ""
    except ValueError:
        return ""
    host = host.removeprefix("*.").strip(".")
    if not host.isascii():
        try:
            host = host.encode("idna").decode("ascii")  # the way browsers write it
        except UnicodeError:
            return ""
    return host.removeprefix("www.")


def host_of(url: str | None) -> str | None:
    """The host of a web page. None for anything else, such as a file or Firefox's own pages."""
    try:
        parts = urlsplit(url or "")
        if parts.scheme not in ("http", "https"):
            return None
        return (parts.hostname or "").rstrip(".") or None
    except ValueError:
        return None


def matching_site(host: str, sites: Iterable[str]) -> str | None:
    """The entry that covers this host. `mybank.com` also covers `login.mybank.com`, and an entry
    without a dot, such as `mybank`, covers every host with that part in it, such as `mybank.co.uk`."""
    parts = host.split(".")
    for site in sites:
        if host == site or host.endswith(f".{site}") or ("." not in site and site in parts):
            return site
    return None


def is_blocked(url: str | None, title: str | None, sites: Iterable[str], words: Iterable[str]) -> bool:
    host = host_of(url)
    return (host is not None and matching_site(host, sites) is not None
            or has_blocked_word(f"{title or ''}\n{unquote(url or '')}", words))
