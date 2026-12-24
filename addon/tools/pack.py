"""Packs the add-on into one file that Firefox can load.

    python addon/tools/pack.py pc-watcher-tabs-unsigned.zip --build 12
"""
from __future__ import annotations

import argparse
import json
import re
import zipfile
from pathlib import Path

ADDON = Path(__file__).resolve().parent.parent
# Named one by one, so that nothing else can end up in what you install.
FILES = ("manifest.json", "filter.js", "background.js", "options.html", "options.css", "options.js")


def pack(target: Path, build: int | None = None) -> str:
    """Write the file and return its version. `build` takes the place of the version's last
    number, because Mozilla signs each version only once."""
    manifest = json.loads((ADDON / "manifest.json").read_text(encoding="utf-8"))
    if build is not None:
        manifest["version"] = re.sub(r"\d+$", str(build), manifest["version"])
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as package:
        for name in FILES:
            data = (json.dumps(manifest, indent=2) + "\n").encode() if name == "manifest.json" else (ADDON / name).read_bytes()
            # A fixed date, so that the same code always gives the same file.
            package.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), data, zipfile.ZIP_DEFLATED)
    return manifest["version"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Pack the add-on into one file.")
    parser.add_argument("target", type=Path)
    parser.add_argument("--build", type=int, help="the last number of the version")
    options = parser.parse_args()
    print(pack(options.target, options.build))
