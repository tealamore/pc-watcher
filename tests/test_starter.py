"""The starter, with a stand-in for the watcher. test_windows.py starts the real one."""
import json
import re
import subprocess
import sys

import pytest

from pc_watcher import autostart, version
from pc_watcher.starter import CANNOT_RUN, LARGEST_LOG, START_AGAIN, STOPPED, WITHIN, Starter

BROKE = 1


class Pc:
    """`ends` says how each start of the watcher ends, and `on_start` can change things meanwhile."""

    def __init__(self, home):
        self.home, self.ticks, self.started, self.ends, self.runs_for = home, 0.0, [], [], 1
        self.on_start = lambda version: None
        self.starter = Starter(home, run=self._run, clock=lambda: self.ticks, sleep=self._sleep)

    def add(self, *versions):
        for number in versions:
            folder = self.home / "versions" / str(number) / "pc_watcher"
            folder.mkdir(parents=True)
            (folder / "__main__.py").touch()

    def _run(self, command, cwd):
        number = int(cwd.name)
        self.started.append(number)
        self.ticks += self.runs_for
        self.on_start(number)
        return self.ends.pop(0)

    def _sleep(self, seconds):
        self.ticks += seconds

    def log(self):
        return (self.home / "starter.log").read_text()

    def folders(self):
        return {folder.name for folder in (self.home / "versions").iterdir()}


@pytest.fixture
def pc(tmp_path):
    return Pc(tmp_path)


def test_it_starts_the_newest_and_ends_with_it(pc):
    pc.add(9, 10, 2)
    pc.ends = [STOPPED]
    assert pc.starter.keep_running() == STOPPED
    assert pc.started == [10]
    assert pc.folders() == {"9", "10"}   # one to go back to


def test_an_update_is_started_at_once(pc):
    pc.add(41)
    pc.ends = [START_AGAIN, STOPPED]
    pc.on_start = lambda number: number == 41 and pc.add(42)
    pc.starter.keep_running()
    assert pc.started == [41, 42] and pc.ticks == 2


def test_a_broken_update_is_left_for_the_one_before(pc):
    pc.add(41, 42)
    pc.ends = [BROKE, BROKE, 3221225477, STOPPED]
    pc.starter.keep_running()
    assert pc.started == [42, 42, 42, 41]
    assert pc.starter.bad() == {42} and "going back to version 41" in pc.log()
    # After the next sign-in too, until there's a newer one.
    pc.ends = [START_AGAIN, STOPPED]
    pc.on_start = lambda number: number == 41 and pc.add(43)
    pc.starter.keep_running()
    assert pc.started[4:] == [41, 43]


def test_breaking_now_and_then_is_not_the_updates_fault(pc):
    pc.add(41, 42)
    pc.runs_for = WITHIN / 2
    pc.ends = [BROKE] * 20 + [STOPPED]
    pc.starter.keep_running()
    assert set(pc.started) == {42} and pc.starter.bad() == set()


def test_the_only_version_is_tried_again_without_wearing_out_the_pc(pc):
    pc.add(41)
    pc.ends = [BROKE] * 300 + [STOPPED]
    pc.starter.keep_running()
    assert pc.ticks > 100 * WITHIN * 0.99
    assert pc.starter.versions() == [41]


def test_asking_for_a_restart_with_nothing_new_is_no_endless_loop(pc):
    pc.add(41, 42)
    pc.ends = [START_AGAIN] * 3 + [STOPPED]
    pc.starter.keep_running()
    assert pc.started == [42, 42, 42, 41]


def test_a_fix_that_arrives_between_two_tries_starts_afresh(pc):
    pc.add(41, 42)
    pc.on_start = lambda number: len(pc.started) == 2 and pc.add(43)
    pc.ends = [BROKE, BROKE, BROKE, BROKE, STOPPED]
    pc.starter.keep_running()
    assert pc.started == [42, 42, 43, 43, 43] and pc.starter.bad() == set()


def test_what_needs_you_is_not_tried_again(pc):
    pc.add(41, 42)
    pc.ends = [CANNOT_RUN]
    assert pc.starter.keep_running() == CANNOT_RUN
    assert pc.started == [42] and pc.starter.bad() == set()


def test_stop_works_between_two_tries(pc):
    pc.add(41)
    (pc.home / "stop").touch()   # from an earlier time
    pc.ends = [BROKE, BROKE]
    pc.on_start = lambda number: len(pc.started) == 2 and (pc.home / "stop").touch()
    assert pc.starter.keep_running() == STOPPED
    assert len(pc.started) == 2


@pytest.mark.parametrize("text", ["", "{", "[]", '{"bad": 3}', '{"bad": ["42", null, true, 4.2]}', "\x00"])
def test_a_damaged_list_of_bad_versions_is_an_empty_one(pc, text):
    pc.add(1, 42)
    (pc.home / "starter.json").write_text(text)
    assert pc.starter.versions() == [42, 1]


def test_other_folders_are_no_versions_and_half_done_ones_go(pc):
    pc.add(41, ".new-42", "042", "-1", "4 2", "1234567890")
    (pc.home / "versions" / "43").mkdir()   # without the watcher in it
    pc.ends = [STOPPED]
    pc.starter.keep_running()
    assert pc.started == [41] and pc.folders() == {"41"}


def test_nothing_to_start(pc):
    assert pc.starter.keep_running() == CANNOT_RUN
    assert "no version to start" in pc.log()


def test_a_list_that_cannot_be_saved_does_not_end_it(pc, monkeypatch):
    pc.add(41, 42)

    def full(versions):
        raise OSError("disk full")

    monkeypatch.setattr(pc.starter, "set_bad", full)
    pc.ends = [BROKE] * 3 + [STOPPED]
    assert pc.starter.keep_running() == STOPPED
    assert "can't go back" in pc.log()


def test_its_log_stays_small(pc):
    pc.add(41)
    pc.ends = [BROKE] * 3000 + [STOPPED]
    pc.starter.keep_running()
    assert (pc.home / "starter.log").stat().st_size < LARGEST_LOG + 200


def test_installing_copies_all_it_needs(tmp_path, monkeypatch):
    home = tmp_path / "home"
    autostart.install(home)
    autostart.install(home)   # again, over the first
    copy = home / "versions" / "0"
    names = {str(file.relative_to(copy)) for file in copy.rglob("*") if file.is_file()}
    assert names == {"build.json"} | {str(f.relative_to(version.ROOT)) for f in (version.ROOT / "pc_watcher").glob("*.py")}
    # The copied starter runs by itself, and passes a command on.
    said = subprocess.run([sys.executable, "-I", home / "starter.py", "--help"], capture_output=True, text=True, cwd=tmp_path)
    assert said.returncode == 0 and "Watches this PC" in said.stdout


def test_installing_gives_a_bad_version_another_chance_and_no_other(tmp_path):
    autostart.install(tmp_path)
    Starter(tmp_path).set_bad({0, 42})
    autostart.install(tmp_path)
    assert Starter(tmp_path).bad() == {42}


def test_installing_from_the_installed_copy_changes_nothing(tmp_path, monkeypatch):
    autostart.install(tmp_path)
    monkeypatch.setattr(version, "ROOT", (tmp_path / "versions" / "0").resolve())
    autostart.install(tmp_path)
    assert (tmp_path / "versions" / "0" / "pc_watcher" / "starter.py").exists()


def test_the_repository_is_version_0():
    assert json.loads((version.ROOT / "build.json").read_text()) == {"version": 0, "commit": None, "needs_contract": 1}
    assert version.mine() == 0


def test_the_starter_needs_nothing_of_the_watcher():
    text = (version.ROOT / "pc_watcher" / "starter.py").read_text()
    assert not re.search(r"^\s*(from \.|import pc_watcher|from pc_watcher)", text, re.M)
    assert (STOPPED, CANNOT_RUN, START_AGAIN) == (0, 3, 75)   # starters that are out there count on these
