import json
from pathlib import Path

import pytest

from pc_watcher.blocklist import fold, host_of, is_blocked, matching_site, site_name
from pc_watcher.settings import SettingsError, parse
from tools.fake_assistant import SETTINGS

HERE = Path(__file__).parent
CASES = json.loads((HERE / "filter_cases.json").read_text(encoding="utf-8"))
WORDS = [fold(word) for word in CASES["words"]]


@pytest.mark.parametrize("url, title", CASES["blocked"])
def test_blocked(url, title):
    assert is_blocked(url, title, CASES["sites"], WORDS)


@pytest.mark.parametrize("url, title", CASES["allowed"])
def test_not_blocked(url, title):
    assert not is_blocked(url, title, CASES["sites"], WORDS)


def test_the_add_on_is_tested_on_the_same_examples():
    other = HERE.parent / "addon" / "test" / "filter_cases.json"
    if not other.exists():
        pytest.skip("the add-on isn't in this branch")
    assert json.loads(other.read_text(encoding="utf-8")) == CASES


@pytest.mark.parametrize("entry", [
    "mybank.com", "MyBank.com", "www.mybank.com", "https://www.mybank.com/login?x=1#y", "mybank.com/login",
    "*.mybank.com", ".mybank.com", " mybank.com ", "mybank.com:443", "http://me:pw@mybank.com",
])
def test_however_you_type_a_site(entry):
    assert site_name(entry) == "mybank.com"


@pytest.mark.parametrize("entry, name", [
    ("m\u00fcnchen.de", "xn--mnchen-3ya.de"), ("M\u00dcNCHEN.de", "xn--mnchen-3ya.de"),
    ("stra\u00dfe.de", "xn--strae-oqa.de"), ("https://www.stra\u00dfe.de/x", "xn--strae-oqa.de"),
    ("10.0.0.5", "10.0.0.5"), ("[2001:db8::1]", "2001:db8::1"), ("my_site.example", "my_site.example"), ("MyBank", "mybank"),
    ("[2001:0DB8:0::01]", "2001:db8::1"), ("\u03a3\u0391\u03a3.gr", "xn--mxa9ab.gr"), ("a.\u03a3\u0391\u03a3", "a.xn--mxa9ab"), ("https://mybank.com/a.b/c.html", "mybank.com"),
    ("mybank.com/login?next=chase.com", "mybank.com"), ("4chan.org", "4chan.org"), ("123.example", "123.example"),
])
def test_names_the_way_firefox_writes_them(entry, name):
    assert site_name(entry) == name


@pytest.mark.parametrize("entry", [
    "https://", "/", "http://[", "\u00fc" * 80, "a" * 64 + ".com", "mybank.com, chase.com", "mybank.com chase.com", "mybank.com;",
    "mybank,com", "mybank.com|chase.com", "mybank..com", "my*bank.com", "*", "mybank.com\nchase.com", "mybank.com:chase.com", "\u2603.com",
    "STRA\u1e9eE.de", "http", "https", "https:/mybank.com", "http//mybank.com", "https//mybank.com", "http:mybank.com", "https:mybank.com", "mybank.com/chase.com",
    "10.0.0.05", "010.0.0.5", "10.0.0.256", "10.5", "10.0.0.0x5", "::1", "[::ffff:10.0.0.5]", "[::ffff:a00:5]:80x",
], ids=ascii)
def test_an_entry_that_is_no_site_is_never_quietly_skipped(entry):
    for field in ("blocked_sites", "video_sites"):
        with pytest.raises(SettingsError, match=f"entry 2 of {field} must be one site"):
            parse(SETTINGS | {field: ["mybank.com", entry]})


@pytest.mark.parametrize("url", [
    None, "", "about:config", "file:///C:/students/lee.pdf", "moz-extension://x/y", "data:text/html,hello",
    "javascript:alert(1)", "http://", "http://[::1", "view-source:https://example.org",
])
def test_only_web_pages_have_a_site(url):
    assert host_of(url) is None


def test_the_first_site_that_matches():
    assert matching_site("music.youtube.com", ["vimeo.com", "youtube.com"]) == "youtube.com"
    assert matching_site("youtube.com.example", ["youtube.com"]) is None
