"""Puts the watcher in your own user folder, and starts it from there when you sign in.

That takes one small file in your Startup folder, which starts starter.py. It isn't a Windows
service, because a service can't see your desktop.
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from . import config, version
from .starter import Starter

NOTHING_ELSE = shutil.ignore_patterns("__pycache__")


def turn(on: bool) -> str:
    file = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup" / "pc-watcher.cmd"
    if not on:
        file.unlink(missing_ok=True)
        return "The watcher won't start by itself any more."
    home = config.folder()
    install(home)
    file.write_text(script(Path(sys.executable).with_name("pythonw.exe"), home / "starter.py"), encoding="utf-8", newline="")
    return (f"The watcher will start when you sign in, from {home}. It doesn't need this folder any more.\n"
            f"To start it now, open {file}\nTo undo this, run autostart off, or delete that file")


def install(home: Path) -> None:
    """Copy this version and its starter. The watcher must not be running."""
    versions, mine = home / "versions", version.mine()
    if version.ROOT != (versions / str(mine)).resolve():
        new = versions / f".new-{mine}"
        shutil.rmtree(new, ignore_errors=True)
        shutil.copytree(version.ROOT / "pc_watcher", new / "pc_watcher", ignore=NOTHING_ELSE)
        shutil.copyfile(version.ROOT / "build.json", new / "build.json")
        if (versions / str(mine)).exists():
            shutil.rmtree(versions / str(mine))
        new.rename(versions / str(mine))
    shutil.copyfile(version.ROOT / "pc_watcher" / "starter.py", home / "starter.py")
    starter = Starter(home)
    if mine in starter.bad():
        starter.set_bad(starter.bad() - {mine})


def script(python: Path | str, starter: Path | str) -> str:
    # In a .cmd file, % starts a variable unless it's doubled. chcp lets it read accents in a path.
    python, starter = (str(path).replace("%", "%%") for path in (python, starter))
    return ('@echo off\r\n"%SystemRoot%\\System32\\chcp.com" 65001 >nul\r\n'
            f'start "" /d "%USERPROFILE%" "{python}" -I "{starter}"\r\n')
