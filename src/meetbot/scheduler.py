"""Timezone-aware meeting scheduler with interruptible waits."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
import threading
import time
from typing import Callable, Iterable

from meetbot.config import MeetingSpec

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PlannedMeeting:
    """Scheduled execution slot for a MeetingSpec."""

    spec: MeetingSpec
    join_at: datetime
    skipped: bool = False
    skip_reason: str | None = None


def plan_meetings(
    meetings: Iterable[MeetingSpec],
    *,
    now: datetime,
    early_join_seconds: int = 15,
) -> list[PlannedMeeting]:
    """Order meetings chronologically and compute actual join timestamps."""
    ordered = sorted(meetings, key=lambda m: (m.start_at, m.end_at))
    planned: list[PlannedMeeting] = []
    buffer = timedelta(seconds=early_join_seconds)

    for spec in ordered:
        now_local = now.astimezone(spec.start_at.tzinfo)
        if spec.end_at <= now_local:
            planned.append(
                PlannedMeeting(
                    spec=spec,
                    join_at=spec.start_at,
                    skipped=True,
                    skip_reason="already ended",
                )
            )
            continue

        join_at = max(now_local, spec.start_at - buffer)
        planned.append(PlannedMeeting(spec=spec, join_at=join_at))

    return planned


def sleep_until(
    target: datetime,
    *,
    stop_event: threading.Event | None = None,
    clock: Callable[[], datetime] | None = None,
    sleep_fn: Callable[[float], None] | None = None,
    chunk_seconds: float = 1.0,
) -> bool:
    """Wait until `target`, returning False if cancelled via `stop_event`."""
    now_fn = clock or (lambda: datetime.now(target.tzinfo))
    sleeper = sleep_fn or time.sleep

    while True:
        if stop_event and stop_event.is_set():
            return False

        remaining = (target - now_fn().astimezone(target.tzinfo)).total_seconds()
        if remaining <= 0:
            return True

        step = min(chunk_seconds, remaining)
        if stop_event:
            if stop_event.wait(step):
                return False
        else:
            sleeper(step)


def run_schedule(
    planned: list[PlannedMeeting],
    runner: Callable[[MeetingSpec], object],
    *,
    stop_event: threading.Event | None = None,
    clock: Callable[[], datetime] | None = None,
    sleep_fn: Callable[[float], None] | None = None,
) -> dict[str, int]:
    """Execute planned meetings sequentially with per-meeting error isolation."""
    summary = {"completed": 0, "skipped": 0, "failed": 0}

    for item in planned:
        if stop_event and stop_event.is_set():
            break

        if item.skipped:
            logger.warning(
                "Skipping '%s' (%s): %s.",
                item.spec.title,
                item.spec.url,
                item.skip_reason or "skipped",
            )
            summary["skipped"] += 1
            continue

        now_fn = clock or (lambda: datetime.now(item.join_at.tzinfo))
        wait_secs = (item.join_at - now_fn().astimezone(item.join_at.tzinfo)).total_seconds()
        if wait_secs > 1:
            logger.info(
                "Waiting %.0fs until %s to join '%s'...",
                wait_secs,
                item.join_at.strftime("%Y-%m-%d %H:%M:%S %Z"),
                item.spec.title,
            )

        if not sleep_until(
            item.join_at,
            stop_event=stop_event,
            clock=now_fn,
            sleep_fn=sleep_fn,
        ):
            logger.info("Schedule interrupted before joining '%s'.", item.spec.title)
            break

        # Re-check in case a previous meeting ran past this meeting's end time.
        if now_fn().astimezone(item.spec.end_at.tzinfo) >= item.spec.end_at:
            logger.warning("Skipping '%s': end time already passed.", item.spec.title)
            summary["skipped"] += 1
            continue

        try:
            runner(item.spec)
            summary["completed"] += 1
        except Exception as exc:
            logger.error("Meeting '%s' failed: %s", item.spec.title, exc)
            summary["failed"] += 1

    return summary
