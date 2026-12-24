"""Updates, against the stand-in assistant. test_windows.py does a whole one with the real watcher."""
import hashlib
import io
import json
import logging
import threading
import time as clock
import warnings
import zipfile

import pytest

from conftest import KEY
from pc_watcher import updates, version
from pc_watcher.assistant import MAX_BUILD, Assistant, Refused, Unreachable, Unusable
from pc_watcher.starter import Starter
from pc_watcher.updates import QUIET, Updates
from pc_watcher.watcher import Watcher
from tools.build import build
from tools.fake_assistant import FakeAssistant

FINE = "raise SystemExit(0)"
COMMIT = "1a2b3c4d5e" * 4


def package(number=42, main=FINE):
    """A small build."""
    about = json.dumps({"version": number, "commit": COMMIT, "needs_contract": 1})
    return zipped({"build.json": about, "pc_watcher/__init__.py": "", "pc_watcher/__main__.py": main})


def zipped(files):
    out = io.BytesIO()
    with warnings.catch_warnings(), zipfile.ZipFile(out, "w") as made:
        warnings.simplefilter("ignore")   # about two files with one name
        for name, data in files.items() if isinstance(files, dict) else files:
            made.writestr(name, data)
    return out.getvalue()


@pytest.fixture
def pc(tmp_path, assistant):
    folder = tmp_path / "versions" / "41" / "pc_watcher"
    folder.mkdir(parents=True)
    (folder / "__main__.py").touch()
    return Updates(Assistant(assistant.url, KEY), tmp_path, 41, lambda: 10**6)


def here(home):
    return {folder.name for folder in (home / "versions").iterdir()}


def test_a_newer_version_is_put_in_place(pc, assistant, tmp_path):
    assistant.build = (42, package())
    assert pc.look() is True
    assert here(tmp_path) == {"41", "42"} and Starter(tmp_path).versions() == [42, 41]
    assert version.read(tmp_path / "versions" / "42") == 42
    assert assistant.calls == ["GET /v1/updates/watcher?have=41", "GET /v1/updates/watcher/42/file"]


def test_nothing_newer(pc, assistant, tmp_path):
    assert pc.look() is False
    assistant.build = (41, package(41))
    assert pc.look() is False
    assert here(tmp_path) == {"41"}


def test_one_that_kept_breaking_is_not_fetched_again(pc, assistant, tmp_path):
    Starter(tmp_path).set_bad({42})
    assistant.build = (42, package())
    assert pc.look() is False
    assert len(assistant.calls) == 1
    assistant.build = (43, package(43))
    assert pc.look() is True


@pytest.mark.parametrize("offer", [
    {"version": "42"}, {"version": True}, {"version": 42.0}, {"version": 41}, {"version": 40}, {"version": -1}, {"version": 10**9},
    {"version": "../../x"}, {"sha256": None}, {"sha256": "A" * 64}, {"sha256": "0" * 63}, {"sha256": "0" * 64 + "\n"},
    {"size": 0}, {"size": "9"}, {"size": MAX_BUILD + 1}, {"size": True},
], ids=str)
def test_an_offer_that_cannot_be_right(pc, assistant, tmp_path, offer):
    assistant.build, assistant.offer = (42, package()), offer
    with pytest.raises(Unusable):
        pc.look()
    assert len(assistant.calls) == 1 and here(tmp_path) == {"41"}


@pytest.mark.parametrize("offer", [{"sha256": "0" * 64}, {"size": 10}, {"size": MAX_BUILD}], ids=str)
def test_a_file_that_is_not_what_was_offered(pc, assistant, tmp_path, offer):
    assistant.build, assistant.offer = (42, package()), offer
    with pytest.raises(Unusable, match="didn't arrive whole"):
        pc.look()
    assert here(tmp_path) == {"41"}


MAIN = ("pc_watcher/__main__.py", FINE)
ABOUT = ("build.json", '{"version": 42}')
LINK = zipfile.ZipInfo("pc_watcher/link.py")
LINK.external_attr = 0o120777 << 16


@pytest.mark.parametrize("files", [
    [MAIN, ABOUT, (name, "x")] for name in (
        "../starter.py", "pc_watcher/../../starter.py", "/starter.py", "C:/starter.py", "C:starter.py", "pc_watcher\\..\\..\\x.py",
        "starter.json", "pc_watcher.py", "pc_watcher/a.py:stream", "pc_watcher/a b.py", "pc_watcher/.py", "pc_watcher/x", "PC_WATCHER/x.py",
        "pc_watcher/caf\u00e9.py", "pc_watcher/x.py.", "pc_watcher/__MAIN__.py", "json.py")
] + [[MAIN, MAIN, ABOUT], [ABOUT, *((f"pc_watcher/a{i}.py", "") for i in range(updates.MOST_FILES))],
     [MAIN, ABOUT, ("pc_watcher/big.bin", b"0" * (updates.LARGEST_UNPACKED + 1))]], ids=lambda files: ascii(files[-1][0]))
def test_files_that_do_not_belong_in_a_build(pc, assistant, tmp_path, files):
    before = {file for file in tmp_path.rglob("*")}
    assistant.build = (42, zipped(files))
    with pytest.raises(Unusable):
        pc.look()
    assert {file for file in tmp_path.rglob("*")} == before


@pytest.mark.parametrize("build_", [
    b"", b"PK", b"not a zip file", package()[:-30], package().replace(b"SystemExit", b"SystemEXIT"),
    zipped([MAIN]), zipped([ABOUT]), zipped([MAIN, ("build.json", "[]")]), zipped([MAIN, ("build.json", '{"version": "42"}')]),
    zipped([MAIN, ("build.json", b"\xff")]), package(43), package(main="raise SystemExit(1)"), package(main="import nothing_here"),
    package(main="syntax error"),
], ids=range(14))
def test_a_damaged_wrong_or_broken_build_is_left_out(pc, assistant, tmp_path, build_):
    assistant.build = (42, build_)
    with pytest.raises(Unusable):
        pc.look()
    assert here(tmp_path) == {"41"}


def test_a_link_in_a_build_is_just_a_file(pc, assistant, tmp_path):
    assistant.build = (42, zipped([MAIN, ABOUT, (LINK, "/etc/passwd")]))
    pc.look()
    link = tmp_path / "versions/42/pc_watcher/link.py"
    assert not link.is_symlink() and link.read_text() == "/etc/passwd"


def test_it_checks_itself_from_its_own_folder_and_nothing_else(pc, assistant, tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "/somewhere/else")
    main = """import pathlib, sys
assert sys.argv[1:] == ["check"] and "/somewhere/else" not in sys.path
assert pathlib.Path(__file__).resolve().parents[2].name == "versions"
"""
    assistant.build = (42, package(main=main))
    assert pc.look() is True


def test_a_check_that_hangs(pc, assistant, tmp_path, monkeypatch):
    real = updates.subprocess.run
    monkeypatch.setattr(updates.subprocess, "run", lambda *a, timeout, **k: real(*a, timeout=1, **k))
    assistant.build = (42, package(main="import time; time.sleep(60)"))
    with pytest.raises(Unusable, match="doesn't start"):
        pc.look()
    assert here(tmp_path) == {"41"}


def test_leftovers_from_a_lost_connection_or_a_power_cut(pc, assistant, tmp_path):
    for name in (".new-42", "42"):
        (tmp_path / "versions" / name / "junk").mkdir(parents=True)
    assistant.build = (42, package())
    assert pc.look() is True
    assert here(tmp_path) == {"41", "42"} and not (tmp_path / "versions/42/junk").exists()


def run(pc, monkeypatch, seconds=3.0, first=0.01):
    monkeypatch.setattr(updates, "FIRST", first)
    stop = threading.Event()
    pc.start(stop)
    stopped = stop.wait(seconds)
    stop.set()
    return stopped


def test_it_restarts_at_a_quiet_moment(pc, assistant, monkeypatch):
    assistant.build = (42, package())
    assert run(pc, monkeypatch) and pc.restart


def test_never_during_a_game_or_a_video(pc, assistant, monkeypatch, tmp_path):
    assistant.build = (42, package())
    pc._quiet_for = lambda: QUIET - 1
    assert not run(pc, monkeypatch, 2) and not pc.restart
    assert "42" in here(tmp_path)   # it's there for the next start


@pytest.mark.parametrize("status, wait", [(404, updates.HOURLY), (401, updates.HOURLY), (503, updates.SOONER)])
def test_trouble_is_logged_once_and_ends_nothing(pc, assistant, caplog, status, wait):
    assistant.answer_with = {"/v1/updates/watcher?have=41": status}
    waits = []

    class Stop:
        def wait(self, seconds):
            waits.append(seconds)
            return len(waits) > 4

    with caplog.at_level(logging.INFO):
        pc.run(Stop())
    assert waits[1:] == [wait] * 4 and len(caplog.records) == 1
    assert str(status) in caplog.text and KEY not in caplog.text and str(pc._home) not in caplog.text


def test_an_unexpected_error_ends_nothing(pc, caplog, monkeypatch):
    def full(*args):
        raise OSError(28, "No space left", "C:\\Users\\sam lee")
    monkeypatch.setattr(pc, "look", full)
    assert not run(pc, monkeypatch, 0.5)
    assert "unexpected error: OSError" in caplog.text and "sam lee" not in caplog.text


def test_the_build_that_goes_out(tmp_path):
    for name in ("one.zip", "two.zip"):
        build(tmp_path / name, 42, COMMIT)
    one = (tmp_path / "one.zip").read_bytes()
    assert hashlib.sha256(one).digest() == hashlib.sha256((tmp_path / "two.zip").read_bytes()).digest()
    updates._unpack(one, tmp_path / "out")   # everything in it belongs there
    assert json.loads((tmp_path / "out" / "build.json").read_text()) == {"version": 42, "commit": COMMIT, "needs_contract": 1}
    names = {file.name for file in (tmp_path / "out" / "pc_watcher").iterdir()}
    assert names == {file.name for file in (version.ROOT / "pc_watcher").glob("*.py")}
    for wrong in ((0, COMMIT), (42, "main"), (42, COMMIT + "\n")):
        with pytest.raises(ValueError):
            build(tmp_path / "x.zip", *wrong)


def test_quiet_means_no_game_and_no_video_in_front(desktop, time):
    from conftest import tab, tab_list
    from pc_watcher.settings import Settings
    from pc_watcher.tabs import Tabs
    tabs = Tabs(lambda: time.ticks)
    watcher = Watcher(desktop, FakeAssistant, tabs=tabs, settings=Settings(), now=lambda: time.now, monotonic=lambda: time.ticks)
    time.pass_(100)
    assert watcher.quiet_for() == 100
    desktop.show(r"C:\Steam\steamapps\common\Hades\Hades.exe")
    watcher._look()
    assert watcher.quiet_for() == 0
    desktop.show(r"C:\x\firefox.exe")
    time.pass_(50)
    tabs.receive(tab_list(tab("https://www.youtube.com/x", active=True, window_focused=True, audible=True)))
    watcher._look()
    assert watcher.quiet_for() == 0
    desktop.show(r"C:\x\code.exe")   # with the video in the background
    time.pass_(50)
    watcher._look()
    assert watcher.quiet_for() == 50


def test_the_copy_in_your_code_folder_never_updates_itself(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert not updates.installed()
    monkeypatch.setattr(version, "ROOT", (tmp_path / "pc-watcher" / "versions" / "42").resolve())
    assert updates.installed()


def test_a_long_download_is_fine_and_an_endless_one_is_not(assistant):
    whole = Assistant(assistant.url, KEY)
    assistant.build = (42, bytes(5 * 1024 * 1024))
    offer = whole.newer_watcher(41)
    assert len(whole.watcher_build(offer)) == offer.size
    assistant.build = (42, bytes(6 * 1024 * 1024))
    assert len(whole.watcher_build(offer)) == offer.size + 1   # never more than one byte too many
    with pytest.raises(Refused):
        Assistant(assistant.url, "wrong").newer_watcher(41)
    assistant.close()
    started = clock.monotonic()
    with pytest.raises(Unreachable):
        whole.newer_watcher(41)
    assert clock.monotonic() - started < 12
