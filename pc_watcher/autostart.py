"""Starts the watcher when you sign in, with one small file in your Startup folder.

It isn't a Windows service, because a service can't see your desktop.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent


def turn(on: bool) -> str:
    file = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup" / "pc-watcher.cmd"
    if not on:
        file.unlink(missing_ok=True)
        return "The watcher won't start by itself any more."
    file.write_text(script(Path(sys.executable).with_name("pythonw.exe"), PROJECT), encoding="utf-8", newline="")
    done = f"The watcher will start when you sign in. To undo that, run autostart off, or delete {file}"
    if not PROJECT.is_relative_to(Path.home()):
        done += (f"\nOther accounts on this PC may be able to change {PROJECT}, and so what starts. "
                 "If you share this PC, move the folder inside your own user folder and run this again.")
    return done


def script(python: Path | str, project: Path | str) -> str:
    # In a .cmd file, % starts a variable unless it's doubled. chcp lets it read accents in a path.
    python, project = (str(path).replace("%", "%%") for path in (python, project))
    return f'@echo off\r\n"%SystemRoot%\\System32\\chcp.com" 65001 >nul\r\nstart "" /d "{project}" "{python}" -m pc_watcher\r\n'
