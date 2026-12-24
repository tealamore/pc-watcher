"""Asks the assistant for a newer version once an hour, and has it started when you aren't playing.

The new version goes in a folder of its own next to this one. The starter always starts the newest
folder, so all that's left is to stop at a quiet moment. See "Added on Dec 23: updates" in the spec.
"""
from __future__ import annotations

import hashlib
import io
import logging
import re
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import Callable
from pathlib import Path

from . import config, version
from .assistant import Assistant, Refused, Unreachable, Unusable
from .starter import Starter

log = logging.getLogger(__name__)

FIRST, HOURLY, SOONER = 60, 3600, 300   # seconds to wait: after a start, usually, and after no reply
QUIET = 600                             # seconds without a game or a video in front
LARGEST_UNPACKED, MOST_FILES = 20 * 1024 * 1024, 500
NAME = re.compile(r"build\.json|pc_watcher/(\w+/)*\w+\.\w+", re.ASCII)


def installed() -> bool:
    """Only the copy that the starter runs updates itself, and not the one in your code folder."""
    return version.ROOT.parent == (config.folder() / "versions").resolve()


class Updates:
    def __init__(self, assistant: Assistant, home: Path, have: int, quiet_for: Callable[[], float]):
        self._assistant, self._home, self._have, self._quiet_for = assistant, home, have, quiet_for
        self._trouble: str | None = None
        self.restart = False

    def start(self, stop: threading.Event) -> None:
        threading.Thread(target=self.run, args=[stop], name="updates", daemon=True).start()

    def run(self, stop: threading.Event) -> None:
        wait = FIRST
        while not stop.wait(wait):
            found, wait = False, HOURLY
            try:
                found = self.look()
            except Unreachable as e:
                wait = SOONER
                self._note(f"no reply from the assistant ({e})")
            except (Refused, Unusable) as e:
                self._note(str(e))
            except Exception as e:  # a problem here must not end the watching
                self._note(f"unexpected error: {type(e).__name__}")
            else:
                self._note(None)
            if found:
                while self._quiet_for() < QUIET:
                    if stop.wait(5):
                        return   # the starter takes the new one next time
                self.restart = True
                stop.set()

    def look(self) -> bool:
        """Fetch a newer version, if there is one. True once it's in place."""
        offer = self._assistant.newer_watcher(self._have)
        if offer is None or offer.version in Starter(self._home).bad():
            return False
        build = self._assistant.watcher_build(offer)
        if len(build) != offer.size or hashlib.sha256(build).hexdigest() != offer.sha256:
            raise Unusable(f"version {offer.version} didn't arrive whole")
        put_in_place(build, offer.version, self._home / "versions")
        log.info("version %d is here, and starts when you aren't playing", offer.version)
        return True

    def _note(self, trouble: str | None) -> None:
        if trouble and trouble != self._trouble:
            log.warning("updates: %s", trouble)
        self._trouble = trouble


def put_in_place(build: bytes, number: int, versions: Path) -> None:
    new = versions / f".new-{number}"
    shutil.rmtree(new, ignore_errors=True)
    try:
        _unpack(build, new)
        try:
            right = version.read(new) == number
        except (OSError, ValueError, KeyError, TypeError):
            right = False
        if not right:
            raise Unusable(f"version {number} says that it's another one")
        if not _works(new):
            raise Unusable(f"version {number} doesn't start on this PC")
        _rename(new, versions / str(number))
    finally:
        shutil.rmtree(new, ignore_errors=True)


def _unpack(build: bytes, folder: Path) -> None:
    """Only files that belong in a build, so nothing can end up anywhere else."""
    try:
        with zipfile.ZipFile(io.BytesIO(build)) as package:
            files = [file for file in package.infolist() if not file.is_dir()]
            names = [file.filename for file in files]
            if not all(map(NAME.fullmatch, names)) or len({name.lower() for name in names}) != len(names):
                raise Unusable("the build has files that don't belong in it")
            if len(files) > MOST_FILES or sum(file.file_size for file in files) > LARGEST_UNPACKED:
                raise Unusable("the build is far too big")
            for file in files:
                target = folder / file.filename
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(package.read(file))
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, zipfile.zlib.error):
        raise Unusable("the build can't be unpacked") from None


def _works(folder: Path) -> bool:
    """Have the new version check itself: its files, this Python, Windows and your setup."""
    try:
        return subprocess.run([sys.executable, "-E", "-s", "-m", "pc_watcher", "check"], cwd=folder, timeout=60,
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _rename(old: Path, new: Path) -> None:
    shutil.rmtree(new, ignore_errors=True)
    for attempt in range(10):
        try:
            old.rename(new)
            return
        except OSError:   # a virus scanner can hold on to new files for a moment
            if attempt == 9:
                raise
            time.sleep(1)
