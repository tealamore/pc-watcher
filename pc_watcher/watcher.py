"""The loop: look, and report when something changed or 30 seconds have passed.

It stores nothing and decides nothing. A report that couldn't be delivered is dropped,
and the next look makes a new one, so the assistant only ever gets the latest.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timezone

from .assistant import Assistant, Refused, Unreachable, Unusable
from .front import Front, identify, playing, summary
from .settings import Settings
from .tabs import Tabs

log = logging.getLogger(__name__)

ASK_AGAIN_SECONDS = 300   # after the assistant refuses to give its settings
LOOK_AGAIN_SECONDS = 30   # after settings that can't be used
ASLEEP_SECONDS = 90       # no look for this long means that the PC slept


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


class Watcher:
    def __init__(self, desktop, assistant: Assistant, *, tabs: Tabs | None = None, settings: Settings | None = None,
                 now: Callable[[], datetime] = utc_now, monotonic: Callable[[], float] = time.monotonic):
        self._desktop = desktop
        self._assistant = assistant
        self._tabs = tabs or Tabs(monotonic)
        # None until the assistant has given them. Nothing is reported before that,
        # because the block list is in there.
        self._settings = settings
        if settings:
            self._tabs.use(settings)
        self._now = now
        self._monotonic = monotonic
        self._run_id = str(uuid.uuid4())
        self._seq = 0
        self._front: Front | None = None
        self._front_since: datetime | None = None
        self._playing: dict[str, bool] = {}
        self._playing_since: dict[str, datetime] = {}
        self._looked_at: float | None = None
        self._busy_at = monotonic()
        self._reported: object = None         # what the last report said, without its times
        self._reported_at: float | None = None
        self._settings_stale = settings is None
        self._ask_settings_at = float("-inf")
        self._trouble: dict[str, str | None] = {}

    def run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                self.step()
            except Exception as e:  # one bad look must not end the watching
                # Only the type: the text of an error can hold a title or a path.
                self._note("look", f"unexpected error: {type(e).__name__}")
            else:
                self._note("look", None)
            stop.wait(self._settings.poll_seconds if self._settings else 5)
        self.say_goodbye()

    def step(self) -> None:
        self._refresh_settings()
        if self._settings is None:
            return
        seen = self._look()
        due = self._reported_at is None or self._monotonic() - self._reported_at >= self._settings.report_seconds
        if due or seen != self._reported:
            self._report(seen)

    def say_goodbye(self) -> None:
        """The last report. One quick try, because Windows may be shutting down."""
        if self._settings is None:
            return
        try:
            self._look()
            self._assistant.send(self._build(stopping=True), timeout=2)
        except (Refused, Unreachable):
            pass
        except Exception as e:
            self._note("look", f"unexpected error: {type(e).__name__}")

    def quiet_for(self) -> float:
        """Seconds since a game or a video was in front, or since the start."""
        return self._monotonic() - self._busy_at

    def _look(self) -> object:
        now, tick = self._now(), self._monotonic()
        slept = self._looked_at is not None and tick - self._looked_at > ASLEEP_SECONDS
        self._looked_at = tick
        tabs = self._tabs.current()
        seen = identify(self._desktop.window_in_front(), self._settings, tabs)
        self._playing = playing(seen, tabs, self._settings)
        # From here on only the summary counts, so going from one program to another isn't even
        # a reason to report.
        front = summary(seen, self._settings)
        if front != self._front or slept or self._front_since > now:
            self._front, self._front_since = front, now
        if front.kind == "game" or front.site:
            self._busy_at = tick
        before = {} if slept else self._playing_since
        self._playing_since = {site: min(before.get(site, now), now) for site in self._playing}
        return front, tuple(sorted(self._playing.items()))

    def _build(self, stopping: bool = False) -> dict:
        self._seq += 1
        return {
            "run_id": self._run_id,
            "seq": self._seq,
            "sent_at": stamp(self._now()),
            "stopping": stopping,
            "front": {
                "kind": self._front.kind,
                "program": self._front.program,
                "name": self._front.name,
                "site": self._front.site,
                "since": stamp(self._front_since),
            },
            "playing": [{"site": site, "in_front": in_front, "since": stamp(self._playing_since[site])}
                        for site, in_front in self._playing.items()],
            "idle_seconds": self._desktop.idle_seconds(),
        }

    def _report(self, seen: object) -> None:
        try:
            version = self._assistant.send(self._build())
        except Unreachable as e:
            self._note("reports", f"no reply from the assistant ({e})")
            return  # still due, so the next look sends the latest
        except Refused as e:
            self._note("reports", _explain(e))
        else:
            self._note("reports", None)
            if version is not None and version != self._settings.version:
                self._settings_stale = True
        self._reported, self._reported_at = seen, self._monotonic()

    def _refresh_settings(self) -> None:
        if not self._settings_stale or self._monotonic() < self._ask_settings_at:
            return
        try:
            self._settings = self._assistant.settings()
        except Unreachable as e:
            self._note("settings", f"no reply from the assistant ({e})")
        except Refused as e:
            self._note("settings", _explain(e))
            self._ask_settings_at = self._monotonic() + ASK_AGAIN_SECONDS
        except Unusable as e:
            meanwhile = "the ones from before stay" if self._settings else "nothing is reported until that's fixed"
            self._note("settings", f"the assistant's settings can't be used, so {meanwhile}: {e}")
            self._ask_settings_at = self._monotonic() + LOOK_AGAIN_SECONDS
        else:
            self._tabs.use(self._settings)
            self._settings_stale = False
            self._note("settings", None)
            log.info("using version %d of the assistant's settings", self._settings.version)

    def _note(self, about: str, trouble: str | None) -> None:
        """Log trouble once when it starts and once when it's over, not every 5 seconds."""
        if trouble == self._trouble.get(about):
            return
        self._trouble[about] = trouble
        if trouble:
            log.warning("%s: %s", about, trouble)
        else:
            log.info("%s: working again", about)


def _explain(refusal: Refused) -> str:
    if refusal.status in (401, 403):
        return f"{refusal}, so check the key with: py -m pc_watcher setup"
    return str(refusal)
