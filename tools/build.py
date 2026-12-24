"""Packs the watcher into the file that the assistant hands out for an update.

    python tools/build.py watcher.zip --version 42 --commit 1a2b3c...

The version is the number of the Watcher test run on main. Inside are the pc_watcher folder and
build.json, and nothing else. An updater doesn't have to run this: it can also make the file from
the code of that commit, by filling in build.json the same way.
"""
from __future__ import annotations

import argparse
import json
import re
import zipfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent


def build(target: Path, version: int, commit: str) -> None:
    if version < 1 or not re.fullmatch("[0-9a-f]{40}", commit):
        raise ValueError("the version starts at 1, and the commit has 40 characters")
    about = json.loads((PROJECT / "build.json").read_text(encoding="utf-8")) | {"version": version, "commit": commit}
    files = {"build.json": (json.dumps(about) + "\n").encode()}
    for file in sorted((PROJECT / "pc_watcher").rglob("*.py")):
        files[file.relative_to(PROJECT).as_posix()] = file.read_bytes().replace(b"\r\n", b"\n")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as package:
        for name, data in files.items():
            # A fixed date, so that the same code always gives the same file.
            package.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), data, zipfile.ZIP_DEFLATED)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Pack the watcher for an update.")
    parser.add_argument("target", type=Path)
    parser.add_argument("--version", type=int, required=True)
    parser.add_argument("--commit", required=True)
    options = parser.parse_args()
    build(options.target, options.version, options.commit)
