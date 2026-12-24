"""Starts the newest version of the watcher, and goes back to the one before if it keeps stopping.

`autostart on` copies this file to %LOCALAPPDATA%\\pc-watcher, and Windows starts that copy when you
sign in. It never moves and no update changes it, so it's small and needs nothing else:

    pc-watcher\\starter.py
    pc-watcher\\starter.json                  versions that kept stopping, such as {"bad": [43]}
    pc-watcher\\versions\\42\\pc_watcher\\...    each version in a folder of its own

    py starter.py            keeps the watcher running
    py starter.py stop       passes a command on to the newest version
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

# The watcher ends with one of these numbers, which tells the starter what to do next. Python itself
# uses 1 and 2 when a program breaks, so they aren't among them. 75 is what other programs often use
# for "try again". Every version has to keep to these, because this file stays the same.
STOPPED = 0         # it was told to
CANNOT_RUN = 3      # trying again won't help: it isn't set up, or it's running already
START_AGAIN = 75    # a newer version is in place
# Anything else means that it broke.

# Once a version has broken 3 times within 600 seconds (10 minutes), it's taken to be a bad version,
# and the one before is started instead. Fewer times could be bad luck, so it's just started again.
TOO_OFTEN, WITHIN = 3, 600
PAUSE = 10   # seconds between two tries
LARGEST_LOG = 100_000


class Starter:
    def __init__(self, home: Path, *, run=subprocess.call, clock=time.monotonic, sleep=time.sleep):
        self._home, self._run, self._clock, self._sleep = home, run, clock, sleep

    def bad(self) -> set[int]:
        try:
            listed = json.loads((self._home / "starter.json").read_text(encoding="utf-8"))["bad"]
            return {version for version in listed if type(version) is int}
        except (OSError, ValueError, KeyError, TypeError):
            return set()

    def set_bad(self, versions: set[int]) -> None:
        new = self._home / "starter.json.new"
        new.write_text(json.dumps({"bad": sorted(versions)}), encoding="utf-8")
        new.replace(self._home / "starter.json")

    def versions(self) -> list[int]:
        """The ones that can be started, newest first."""
        bad = self.bad()
        folders = (self._home / "versions").glob("*/pc_watcher/__main__.py")
        numbers = (int(file.parts[-3]) for file in folders if re.fullmatch("0|[1-9][0-9]{0,8}", file.parts[-3]))
        return sorted((number for number in numbers if number not in bad), reverse=True)

    def command(self, version: int, *arguments: str) -> int:
        # -E and -s leave out whatever else is set up for Python on this PC.
        return self._run([sys.executable, "-E", "-s", "-m", "pc_watcher", *arguments],
                         cwd=self._home / "versions" / str(version))

    def keep_running(self) -> int:
        (self._home / "stop").unlink(missing_ok=True)
        stops: list[float] = []
        while True:
            versions = self.versions()
            if not versions:
                self._log("there's no version to start. Run autostart on again")
                return CANNOT_RUN
            self._tidy(versions[:2])
            version = versions[0]
            code = self.command(version)
            if code in (STOPPED, CANNOT_RUN):
                return code
            if self.versions()[:1] != [version]:
                stops = []   # a newer one arrived, so this one doesn't matter any more
                continue
            self._log(f"version {version} stopped by itself, with code {code}")
            stops = [moment for moment in stops if self._clock() - moment < WITHIN] + [self._clock()]
            wait = PAUSE
            if len(stops) >= TOO_OFTEN:
                stops = []
                wait = WITHIN
                if len(versions) > 1:
                    try:
                        self.set_bad(self.bad() | {version})
                    except OSError as e:
                        self._log(f"can't go back to version {versions[1]} ({type(e).__name__})")
                    else:
                        self._log(f"going back to version {versions[1]}")
                        continue
            if self._told_to_stop(wait):
                return STOPPED

    def _told_to_stop(self, seconds: int) -> bool:
        """Between two tries there's no watcher to hear `stop`, so that leaves a file."""
        for _ in range(seconds):
            if (self._home / "stop").exists():
                return True
            self._sleep(1)
        return False

    def _tidy(self, keep: list[int]) -> None:
        for folder in (self._home / "versions").iterdir():
            if folder.name not in map(str, keep):
                shutil.rmtree(folder, ignore_errors=True)

    def _log(self, text: str) -> None:
        file = self._home / "starter.log"
        try:
            if file.exists() and file.stat().st_size > LARGEST_LOG:
                file.unlink()
            with file.open("a", encoding="utf-8") as log:
                log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")
        except OSError:
            pass  # a full disk is no reason to stop


def main() -> int:
    starter = Starter(Path(__file__).resolve().parent)
    if not sys.argv[1:]:
        return starter.keep_running()
    versions = starter.versions()
    return starter.command(versions[0], *sys.argv[1:]) if versions else CANNOT_RUN


if __name__ == "__main__":
    sys.exit(main())
