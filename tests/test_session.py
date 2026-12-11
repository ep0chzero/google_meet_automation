"""Unit tests for Google Meet DOM interactions and caption transcript export."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import unittest
from zoneinfo import ZoneInfo

from meetbot import selectors
from meetbot.config import BotConfig, MeetingSpec
from meetbot.session import AuthenticationRequiredError, CaptionBuffer, MeetSession


class _FakeLocator:
    def __init__(self, page: "_FakePage", selector: str) -> None:
        self._page = page
        self._selector = selector

    @property
    def first(self) -> "_FakeLocator":
        return self

    def is_visible(self, timeout: int = 500) -> bool:
        return self._selector in self._page.visible

    def click(self, timeout: int = 1000) -> None:
        self._page.clicks.append(self._selector)
        if self._selector in self._page.on_click:
            self._page.on_click[self._selector]()

    def inner_text(self, timeout: int = 500) -> str:
        return self._page.texts.get(self._selector, "")


class _FakeKeyboard:
    def __init__(self, page: "_FakePage") -> None:
        self._page = page

    def press(self, chord: str) -> None:
        self._page.keys.append(chord)


class _FakePage:
    def __init__(self, url: str = "https://meet.google.com/abc-defg-hij") -> None:
        self.url = url
        self.visible: set[str] = set()
        self.texts: dict[str, str] = {}
        self.clicks: list[str] = []
        self.keys: list[str] = []
        self.on_click: dict[str, object] = {}
        self.caption_frames: list[list[list[str]]] = []
        self.keyboard = _FakeKeyboard(self)

    def goto(self, url: str, wait_until: str = "domcontentloaded", timeout: int = 30000) -> None:
        self.url = url

    def locator(self, selector: str) -> _FakeLocator:
        return _FakeLocator(self, selector)

    def evaluate(self, _script: str) -> list[list[str]]:
        if self.caption_frames:
            return self.caption_frames.pop(0)
        return []


class TestCaptionBuffer(unittest.TestCase):
    def test_coalesces_incremental_speaker_updates_and_exports_markdown(self) -> None:
        buf = CaptionBuffer()
        ts = datetime(2026, 12, 11, 10, 5, 0, tzinfo=ZoneInfo("Asia/Kolkata"))

        self.assertTrue(buf.ingest("Alice", "Let's deploy", timestamp=ts))
        self.assertTrue(buf.ingest("Alice", "Let's deploy the API today", timestamp=ts))
        self.assertFalse(buf.ingest("Alice", "Let's deploy the API today", timestamp=ts))
        self.assertTrue(buf.ingest("Bob", "Sounds good", timestamp=ts))

        self.assertEqual(len(buf.entries), 2)
        self.assertEqual(buf.entries[0].text, "Let's deploy the API today")

        with tempfile.TemporaryDirectory() as tmp:
            out = buf.write_markdown(
                Path(tmp) / "standup.md",
                "Daily Standup",
                "https://meet.google.com/abc-defg-hij",
            )
            content = out.read_text(encoding="utf-8")
            self.assertIn("# Daily Standup", content)
            self.assertIn("**[10:05:00] Alice:** Let's deploy the API today", content)
            self.assertIn("**[10:05:00] Bob:** Sounds good", content)


class TestMeetSession(unittest.TestCase):
    def test_detects_auth_redirect(self) -> None:
        page = _FakePage(url="https://accounts.google.com/v3/signin")
        cfg = BotConfig(poll_interval_seconds=0.1)
        session = MeetSession(page, cfg)
        with self.assertRaises(AuthenticationRequiredError):
            session.join_meeting()

    def test_mutes_joins_captures_captions_and_leaves_on_low_participants(self) -> None:
        tz = ZoneInfo("Asia/Kolkata")
        now = datetime(2026, 12, 11, 10, 0, tzinfo=tz)
        page = _FakePage()

        mic_sel = selectors.MIC_OFF_SELECTORS[0]
        cam_sel = selectors.CAM_OFF_SELECTORS[0]
        join_sel = selectors.JOIN_BUTTON_SELECTORS[0]
        leave_sel = selectors.LEAVE_BUTTON_SELECTORS[0]
        cap_sel = selectors.CAPTIONS_ON_SELECTORS[0]
        count_sel = selectors.PARTICIPANT_COUNT_SELECTORS[0]

        page.visible.update({mic_sel, cam_sel, join_sel})
        page.texts[count_sel] = "1"
        page.caption_frames = [[["Alice", "Ship it"]], [["Alice", "Ship it"]]]

        def _enter_call() -> None:
            page.visible.discard(join_sel)
            page.visible.update({leave_sel, cap_sel, count_sel})

        page.on_click[join_sel] = _enter_call

        cfg = BotConfig(timezone=tz, poll_interval_seconds=0.05)
        with tempfile.TemporaryDirectory() as tmp:
            transcript = Path(tmp) / "out.md"
            spec = MeetingSpec(
                title="Sprint Review",
                url="https://meet.google.com/abc-defg-hij",
                start_at=now,
                end_at=now + timedelta(minutes=30),
                captions=True,
                transcript_path=transcript,
                min_participants=2,
            )
            session = MeetSession(page, cfg, clock=lambda: now)
            result = session.attend(spec)

            self.assertTrue(result.joined)
            self.assertEqual(result.exit_reason, "participants_below_2")
            self.assertEqual(result.captions_captured, 1)
            self.assertIsNotNone(result.transcript_written)
            self.assertTrue(transcript.is_file())
            self.assertIn(mic_sel, page.clicks)
            self.assertIn(cam_sel, page.clicks)
            self.assertIn(leave_sel, page.clicks)


if __name__ == "__main__":
    unittest.main()
