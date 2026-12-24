"""Which version this is. build.json is next to the pc_watcher folder: version 0 in the repository,
and the number of the test run on main in a build that the assistant hands out."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def mine() -> int:
    return read(ROOT)


def read(folder: Path) -> int:
    version = json.loads((folder / "build.json").read_text(encoding="utf-8"))["version"]
    if type(version) is not int or not 0 <= version < 10**9:
        raise ValueError("build.json has no usable version")
    return version
