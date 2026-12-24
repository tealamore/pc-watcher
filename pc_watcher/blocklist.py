"""The block list, and which site an address belongs to. The add-on applies the same rules in
addon/filter.js, and both are tested on the same examples in tests/filter_cases.json."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from urllib.parse import unquote, urlsplit

# A name such as login.mybank.com, or an address made of numbers.
HOST = re.compile(r"[a-z0-9_-]{1,63}(\.[a-z0-9_-]{1,63})*|[0-9a-f:]*:[0-9a-f:.]*")


def fold(text: str) -> str:
    """The same for `José`, `JOSÉ` and an é made of two characters."""
    return unicodedata.normalize("NFKC", text).casefold()


def has_blocked_word(text: str, words: Iterable[str]) -> bool:
    """`words` have been through `fold` already."""
    text = fold(text)
    return any(word in text for word in words)


def site_name(entry: str) -> str | None:
    """What you'd type for a site, such as `https://www.MyBank.com/login`, as just `mybank.com`.
    None when it can't be one site, such as `mybank.com, chase.com`."""
    entry = entry.strip()
    if not entry.isprintable():
        return None  # urlsplit drops a line break, and would make one name of two
    try:
        parts = urlsplit(entry if "://" in entry else f"//{entry}")
        host, _ = parts.hostname or "", parts.port   # asking for the port checks it
    except ValueError:
        return None
    host = host.removeprefix("*.").strip(".")
    host = ".".join(map(_as_browsers_write_it, host.split("."))).removeprefix("www.")
    return host if HOST.fullmatch(host) else None


def _as_browsers_write_it(label: str) -> str:
    """`münchen` as `xn--mnchen-3ya`. Python's own idna codec would turn `straße` into `strasse`,
    and browsers don't."""
    label = unicodedata.normalize("NFKC", label).lower()
    if label.isascii() or not label.replace("-", "").isalnum():
        return label
    return "xn--" + label.encode("punycode").decode("ascii")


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
