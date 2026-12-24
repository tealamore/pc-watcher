"""python -m pc_watcher [setup | show | stop | autostart on | autostart off]"""
from __future__ import annotations

import argparse
import getpass
import json
import logging
import logging.handlers
import secrets
import sys
import threading

from . import autostart, config
from .assistant import Assistant
from .receiver import Receiver
from .settings import Settings
from .tabs import Tabs
from .watcher import Watcher

log = logging.getLogger("pc_watcher")


class Printer:
    """Stands in for the assistant in `show`: prints each report and sends nothing."""

    def send(self, report: dict, timeout: float = 5) -> None:
        print(json.dumps(report, indent=2), flush=True)


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m pc_watcher", description="Watches this PC for the assistant.")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("run", help="watch and report to the assistant (the default)")
    commands.add_parser("setup", help="save the assistant's address and the keys")
    commands.add_parser("show", help="print what would be reported, and send nothing")
    commands.add_parser("stop", help="stop the watcher that is running")
    commands.add_parser("autostart", help="start by itself when you sign in").add_argument("when", choices=["on", "off"])
    command = parser.parse_args(arguments).command or "run"

    if sys.platform != "win32":
        print("The watcher only runs on Windows.", file=sys.stderr)
        return 1
    if command == "setup":
        return _setup()
    if command == "autostart":
        print(autostart.turn(parser.parse_args(arguments).when == "on"))
        return 0
    from . import windows

    if command == "stop":
        stopped = windows.stop_running()
        print("The watcher isn't running now." if stopped else "The watcher didn't stop. End it in Task Manager.")
        return 0 if stopped else 1
    if command == "show":
        return _show(windows)
    _log_to_file()
    if windows.is_running():
        log.error("the watcher is already running")
        return 1
    try:
        settings = config.load(config.folder() / "config.toml")
    except config.ConfigError as e:
        log.error("%s", e)
        return 1
    log.info("started")
    return _watch(windows, Assistant(settings.assistant_url, settings.assistant_key), settings.addon_key)


def _setup() -> int:
    path = config.folder() / "config.toml"
    try:
        old = config.load(path)
    except config.ConfigError:
        old = None
    default = old.assistant_url if old else config.DEFAULT_ADDRESS
    address = input(f"The assistant's address (press Enter for {default}): ").strip()
    # Not a command line option, because those stay in the terminal's history.
    key = getpass.getpass("The watcher's key for the assistant (nothing shows while you paste it"
                          f"{', Enter keeps the one you have' if old else ''}): ").strip()
    addon_key = old.addon_key if old and old.addon_key else secrets.token_urlsafe(32)
    try:
        settings = config.make({"assistant_url": address or default, "addon_key": addon_key,
                                "assistant_key": key or (old.assistant_key if old else "")})
    except config.ConfigError as e:
        print(f"Nothing was saved: {e}.", file=sys.stderr)
        return 1
    config.save(settings, path)
    print(f"Saved in {path}. If the watcher is running, stop it and start it again.")
    print(f"\nThe key for the Firefox add-on, to paste into its settings:\n{addon_key}")
    return 0


def _show(windows) -> int:
    _log_to_console()
    print("Nothing is sent. Press Ctrl+C to stop.", flush=True)
    try:
        addon_key = config.load(config.folder() / "config.toml").addon_key
    except config.ConfigError:
        addon_key = None
    if addon_key is None:
        print("Firefox tabs are left out until you run: py -m pc_watcher setup", flush=True)
    return _watch(windows, Printer(), addon_key, Settings())


def _watch(windows, assistant, addon_key: str | None, settings: Settings | None = None) -> int:
    stop = threading.Event()
    tabs = Tabs()
    lifetime = windows.Lifetime(stop)
    lifetime.start()
    receiver = Receiver(addon_key, tabs) if addon_key else None
    if receiver:
        receiver.start()
    try:
        Watcher(windows.Desktop(), assistant, tabs=tabs, settings=settings).run(stop)
    finally:
        lifetime.finished()
        if receiver:
            receiver.close()
    log.info("stopped")
    return 0


def _log_to_console() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")


def _log_to_file() -> None:
    """At startup there is no window to print to. Nothing logged says what you were doing."""
    folder = config.folder()
    folder.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        logging.handlers.RotatingFileHandler(folder / "watcher.log", maxBytes=500_000, backupCount=1, encoding="utf-8")]
    if sys.stderr is not None:  # pythonw has none
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)


if __name__ == "__main__":
    sys.exit(main())
