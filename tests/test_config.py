"""Unit tests for configuration parsing, URL validation, and schedule loading."""

from __future__ import annotations

from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from zoneinfo import ZoneInfo

from meetbot.config import (
    ConfigError,
    build_meeting_spec,
    load_schedule,
    load_timezone,
    normalize_meet_url,
    parse_duration,
)


class TestConfig(unittest.TestCase):
    def test_normalize_meet_url_valid_variants(self) -> None:
        self.assertEqual(
            normalize_meet_url("meet.google.com/abc-defg-hij"),
            "https://meet.google.com/abc-defg-hij",
        )
        self.assertEqual(
            normalize_meet_url("https://meet.google.com/abc-defg-hij/"),
            "https://meet.google.com/abc-defg-hij",
        )
        self.assertEqual(
            normalize_meet_url("https://meet.google.com/lookup/team_standup?authuser=1"),
            "https://meet.google.com/lookup/team_standup?authuser=1",
        )

    def test_normalize_meet_url_rejects_invalid(self) -> None:
        for bad in ["", "https://zoom.us/j/123", "https://meet.google.com/not-valid"]:
            with self.assertRaises(ConfigError):
                normalize_meet_url(bad)

    def test_parse_duration(self) -> None:
        self.assertEqual(parse_duration("45m"), timedelta(minutes=45))
        self.assertEqual(parse_duration("1h30m"), timedelta(hours=1, minutes=30))
        self.assertEqual(parse_duration("90s"), timedelta(seconds=90))
        self.assertEqual(parse_duration("30"), timedelta(minutes=30))
        with self.assertRaises(ConfigError):
            parse_duration("0m")
        with self.assertRaises(ConfigError):
            parse_duration("soon")

    def test_overnight_end_time_rolls_to_next_day(self) -> None:
        tz = ZoneInfo("Asia/Kolkata")
        ref = datetime(2026, 12, 11, 22, 0, tzinfo=tz)
        spec = build_meeting_spec(
            "https://meet.google.com/abc-defg-hij",
            start="23:30",
            end="00:30",
            duration=None,
            tz=tz,
            reference=ref,
        )
        self.assertEqual(spec.duration, timedelta(hours=1))
        self.assertEqual(spec.end_at.day, 12)

    def test_conflicting_end_and_duration_raises(self) -> None:
        tz = load_timezone("UTC")
        with self.assertRaises(ConfigError):
            build_meeting_spec(
                "https://meet.google.com/abc-defg-hij",
                start="10:00",
                end="11:00",
                duration="30m",
                tz=tz,
                reference=datetime(2026, 12, 11, 9, 0, tzinfo=tz),
            )

    def test_load_schedule_json_and_toml(self) -> None:
        ref = datetime(2026, 12, 11, 8, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
        with tempfile.TemporaryDirectory() as tmp:
            json_path = Path(tmp) / "schedule.json"
            json_path.write_text(
                json.dumps(
                    {
                        "timezone": "Asia/Kolkata",
                        "meetings": [
                            {
                                "title": "Standup",
                                "url": "https://meet.google.com/abc-defg-hij",
                                "start": "10:00",
                                "duration": "30m",
                                "captions": True,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            specs = load_schedule(json_path, reference=ref)
            self.assertEqual(len(specs), 1)
            self.assertEqual(specs[0].title, "Standup")
            self.assertTrue(specs[0].captions)

            toml_path = Path(tmp) / "schedule.toml"
            toml_path.write_text(
                'timezone = "UTC"\n\n'
                "[[meetings]]\n"
                'title = "Sync"\n'
                'url = "https://meet.google.com/klm-nopq-rst"\n'
                'start = "14:00"\n'
                'end = "15:00"\n',
                encoding="utf-8",
            )
            toml_specs = load_schedule(toml_path, reference=ref)
            self.assertEqual(len(toml_specs), 1)
            self.assertEqual(toml_specs[0].start_at.tzinfo, ZoneInfo("UTC"))


if __name__ == "__main__":
    unittest.main()
