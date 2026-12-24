"""Packs the add-on into one file that Firefox can load.

    python addon/tools/pack.py pc-watcher-tabs-unsigned.zip --build 12 --updates https://.../updates/addon.json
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


def pack(target: Path, build: int | None = None, updates: str = "") -> str:
    """Write the file and return its version. `build` takes the place of the version's last
    number, because Mozilla signs each version only once. `updates` is where Firefox asks your assistant for a newer one."""
    manifest = json.loads((ADDON / "manifest.json").read_text(encoding="utf-8"))
    if build is not None:
        manifest["version"] = re.sub(r"\d+$", str(build), manifest["version"])
    if updates:
        # Firefox takes nothing but https here, and an installed add-on can't learn another address.
        if not re.fullmatch(r"https://[a-z0-9-]+(\.[a-z0-9-]+)+(:[0-9]{1,5})?/updates/addon\.json", updates):
            raise ValueError("the update address must look like https://home.example.ts.net/updates/addon.json")
        manifest["browser_specific_settings"]["gecko"]["update_url"] = updates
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
    parser.add_argument("--updates", default="", help="the address where Firefox looks for a newer version")
    options = parser.parse_args()
    try:
        print(pack(options.target, options.build, options.updates))
    except ValueError as e:
        parser.error(str(e))
