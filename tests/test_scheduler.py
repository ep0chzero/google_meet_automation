"""Unit tests for meeting scheduling, ordering, and error isolation."""

from __future__ import annotations

from datetime import datetime, timedelta
import threading
import unittest
from zoneinfo import ZoneInfo

from meetbot.config import MeetingSpec
from meetbot.scheduler import plan_meetings, run_schedule, sleep_until


class TestScheduler(unittest.TestCase):
    def setUp(self) -> None:
        self.tz = ZoneInfo("Asia/Kolkata")
        self.now = datetime(2026, 12, 11, 10, 0, tzinfo=self.tz)

    def test_plan_meetings_sorts_and_skips_past(self) -> None:
        past = MeetingSpec(
            title="Past",
            url="https://meet.google.com/aaa-bbbb-ccc",
            start_at=self.now - timedelta(hours=2),
            end_at=self.now - timedelta(hours=1),
        )
        later = MeetingSpec(
            title="Later",
            url="https://meet.google.com/ddd-eeee-fff",
            start_at=self.now + timedelta(hours=2),
            end_at=self.now + timedelta(hours=3),
        )
        sooner = MeetingSpec(
            title="Sooner",
            url="https://meet.google.com/ggg-hhhh-iii",
            start_at=self.now + timedelta(minutes=10),
            end_at=self.now + timedelta(minutes=40),
        )

        planned = plan_meetings([later, past, sooner], now=self.now, early_join_seconds=30)
        self.assertEqual([p.spec.title for p in planned], ["Past", "Sooner", "Later"])
        self.assertTrue(planned[0].skipped)
        self.assertFalse(planned[1].skipped)
        self.assertEqual(planned[1].join_at, sooner.start_at - timedelta(seconds=30))

    def test_sleep_until_honors_stop_event(self) -> None:
        stop = threading.Event()
        stop.set()
        reached = sleep_until(
            self.now + timedelta(hours=1),
            stop_event=stop,
            clock=lambda: self.now,
        )
        self.assertFalse(reached)

    def test_run_schedule_isolates_failures(self) -> None:
        m1 = MeetingSpec(
            title="Failing",
            url="https://meet.google.com/aaa-bbbb-ccc",
            start_at=self.now,
            end_at=self.now + timedelta(minutes=30),
        )
        m2 = MeetingSpec(
            title="Succeeding",
            url="https://meet.google.com/ddd-eeee-fff",
            start_at=self.now + timedelta(minutes=1),
            end_at=self.now + timedelta(minutes=45),
        )
        planned = plan_meetings([m1, m2], now=self.now, early_join_seconds=0)

        executed: list[str] = []

        def fake_runner(spec: MeetingSpec) -> None:
            executed.append(spec.title)
            if spec.title == "Failing":
                raise RuntimeError("transient network error")

        clock_time = self.now + timedelta(minutes=2)
        summary = run_schedule(
            planned,
            fake_runner,
            clock=lambda: clock_time,
            sleep_fn=lambda _: None,
        )

        self.assertEqual(executed, ["Failing", "Succeeding"])
        self.assertEqual(summary, {"completed": 1, "skipped": 0, "failed": 1})


if __name__ == "__main__":
    unittest.main()
