"""Google Meet in-page automation: pre-join controls, lobby admission, captions, and exit."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import logging
from pathlib import Path
import platform
import re
import threading
import time
from typing import Any, Callable

from meetbot import selectors
from meetbot.config import BotConfig, MeetingSpec

logger = logging.getLogger(__name__)

_CAPTION_SCRAPE_JS = """
() => {
  const results = [];
  const roots = document.querySelectorAll(
    '[role="region"][aria-label*="Caption" i], [jsname="dsyhDe"], .a4cQT, .iOzk7'
  );
  for (const root of roots) {
    const blocks = root.querySelectorAll('.nMcdL, .TBMuR, [data-sender-name]');
    if (blocks.length > 0) {
      for (const block of blocks) {
        const speakerEl = block.querySelector('.NWpY1d, .zs7s8d, .KcIKyf');
        const textEl = block.querySelector('.ygicle, .VbkSUe, .iTTPOb');
        const fallbackSpeaker = block.getAttribute('data-sender-name') || 'Speaker';
        const speaker = (speakerEl ? speakerEl.textContent : fallbackSpeaker).trim();
        const text = (textEl ? textEl.textContent : block.textContent || '').trim();
        if (text && text !== speaker) {
          results.push([speaker || 'Speaker', text]);
        }
      }
    } else {
      const raw = (root.innerText || '').trim();
      if (raw) {
        results.push(['Caption', raw]);
      }
    }
  }
  return results;
}
"""


class AuthenticationRequiredError(RuntimeError):
    """Raised when Google redirects the browser to a sign-in wall."""


class AdmissionTimeoutError(TimeoutError):
    """Raised when the bot is not admitted from the lobby within the configured window."""


@dataclass
class CaptionEntry:
    """Single captured caption utterance."""

    timestamp: datetime
    speaker: str
    text: str


class CaptionBuffer:
    """Deduplicates incremental DOM caption updates and exports Markdown transcripts."""

    def __init__(self) -> None:
        self.entries: list[CaptionEntry] = []

    def ingest(
        self,
        speaker: str,
        text: str,
        *,
        timestamp: datetime | None = None,
    ) -> bool:
        """Record a caption line, coalescing streaming updates from the same speaker."""
        clean_speaker = " ".join(speaker.split()) or "Speaker"
        clean_text = " ".join(text.split())
        if not clean_text:
            return False

        ts = timestamp or datetime.now(timezone.utc)

        if self.entries:
            last = self.entries[-1]
            if last.speaker == clean_speaker:
                if clean_text == last.text or last.text.endswith(clean_text):
                    return False
                if clean_text.startswith(last.text):
                    last.text = clean_text
                    return True

        # Avoid duplicating recent identical utterances still visible in the caption pane.
        for recent in self.entries[-5:]:
            if recent.speaker == clean_speaker and recent.text == clean_text:
                return False

        self.entries.append(CaptionEntry(timestamp=ts, speaker=clean_speaker, text=clean_text))
        return True

    def to_markdown(self, title: str, url: str) -> str:
        """Format captured captions as a Markdown transcript."""
        lines = [
            f"# {title} — Live Caption Transcript",
            "",
            f"- **Meeting URL:** {url}",
            f"- **Captured Entries:** {len(self.entries)}",
            "",
            "---",
            "",
        ]
        if not self.entries:
            lines.append("_No captions were captured during this session._")
        else:
            for entry in self.entries:
                stamp = entry.timestamp.strftime("%H:%M:%S")
                lines.append(f"- **[{stamp}] {entry.speaker}:** {entry.text}")
        lines.append("")
        return "\n".join(lines)

    def write_markdown(self, output_path: Path, title: str, url: str) -> Path:
        """Write the formatted transcript to disk."""
        resolved = output_path.expanduser()
        resolved.parent.mkdir(parents=True, exist_ok=True)
        resolved.write_text(self.to_markdown(title, url), encoding="utf-8")
        return resolved


@dataclass(frozen=True)
class SessionResult:
    """Outcome summary for an attended meeting."""

    joined: bool
    exit_reason: str
    captions_captured: int = 0
    transcript_written: Path | None = None


class MeetSession:
    """Encapsulates DOM interactions for a single Google Meet page."""

    def __init__(
        self,
        page: Any,
        config: BotConfig,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.page = page
        self.config = config
        self._clock = clock or (lambda: datetime.now(config.timezone))
        self.captions = CaptionBuffer()

    def _is_visible(self, selector: str, timeout_ms: int = 500) -> bool:
        try:
            locator = self.page.locator(selector).first
            return bool(locator.is_visible(timeout=timeout_ms))
        except Exception:
            return False

    def _click_first(
        self,
        candidate_selectors: tuple[str, ...],
        timeout_ms: int = 1200,
    ) -> str | None:
        for selector in candidate_selectors:
            try:
                locator = self.page.locator(selector).first
                if locator.is_visible(timeout=timeout_ms):
                    locator.click(timeout=timeout_ms)
                    return selector
            except Exception:
                continue
        return None

    def _check_auth_wall(self) -> None:
        current_url = getattr(self.page, "url", "") or ""
        if "accounts.google.com" in current_url:
            raise AuthenticationRequiredError(
                "Google redirected to a sign-in page. "
                "Run 'meetbot login' once to refresh your persistent profile."
            )

    def dismiss_overlays(self) -> int:
        """Dismiss optional pre-join modals (e.g., 'Got it' or media permission hints)."""
        dismissed = 0
        for selector in selectors.DISMISS_OVERLAY_SELECTORS:
            try:
                locator = self.page.locator(selector).first
                if locator.is_visible(timeout=400):
                    locator.click(timeout=800)
                    dismissed += 1
                    logger.debug("Dismissed pre-join overlay via %s", selector)
            except Exception:
                continue
        return dismissed

    def ensure_muted_and_cam_off(self) -> tuple[bool, bool]:
        """Turn off microphone and camera before joining, with keyboard fallback."""
        modifier = "Meta" if platform.system() == "Darwin" else "Control"

        mic_muted = any(self._is_visible(sel, 400) for sel in selectors.MIC_MUTED_INDICATORS)
        if not mic_muted:
            clicked = self._click_first(selectors.MIC_OFF_SELECTORS, timeout_ms=1500)
            if clicked:
                logger.info("Microphone muted via selector.")
                mic_muted = True
            else:
                try:
                    self.page.keyboard.press(f"{modifier}+d")
                    mic_muted = any(
                        self._is_visible(sel, 500) for sel in selectors.MIC_MUTED_INDICATORS
                    )
                    if mic_muted:
                        logger.info("Microphone muted via keyboard shortcut (%s+d).", modifier)
                except Exception:
                    logger.warning("Could not verify microphone mute state.")

        cam_off = any(self._is_visible(sel, 400) for sel in selectors.CAM_OFF_INDICATORS)
        if not cam_off:
            clicked = self._click_first(selectors.CAM_OFF_SELECTORS, timeout_ms=1500)
            if clicked:
                logger.info("Camera turned off via selector.")
                cam_off = True
            else:
                try:
                    self.page.keyboard.press(f"{modifier}+e")
                    cam_off = any(
                        self._is_visible(sel, 500) for sel in selectors.CAM_OFF_INDICATORS
                    )
                    if cam_off:
                        logger.info("Camera turned off via keyboard shortcut (%s+e).", modifier)
                except Exception:
                    logger.warning("Could not verify camera off state.")

        return mic_muted, cam_off

    def is_in_call(self) -> bool:
        """Return True when the in-call 'Leave call' control is visible."""
        return any(self._is_visible(sel, 400) for sel in selectors.LEAVE_BUTTON_SELECTORS)

    def is_call_ended(self) -> bool:
        """Detect host-ended or disconnected meeting screens."""
        for marker in selectors.CALL_ENDED_TEXTS:
            if self._is_visible(f'text="{marker}"', timeout_ms=250):
                return True
        return False

    def join_meeting(self, stop_event: threading.Event | None = None) -> bool:
        """Click 'Join now' / 'Ask to join' and wait until admitted to the call."""
        self._check_auth_wall()
        deadline = time.monotonic() + self.config.admission_timeout_seconds

        clicked = self._click_first(selectors.JOIN_BUTTON_SELECTORS, timeout_ms=3000)
        if not clicked:
            # Retry once after dismissing potential late overlays
            self.dismiss_overlays()
            clicked = self._click_first(selectors.JOIN_BUTTON_SELECTORS, timeout_ms=3000)

        if not clicked:
            if self.is_in_call():
                return True
            raise RuntimeError(
                "Could not locate 'Join now' or 'Ask to join' button. "
                "Verify the Meet link and that your persistent session is signed in."
            )

        logger.info("Clicked join control (%s); waiting for admission...", clicked)
        while time.monotonic() < deadline:
            if stop_event and stop_event.is_set():
                return False
            if self.is_in_call():
                logger.info("Admitted into the meeting.")
                return True
            if self.is_call_ended():
                return False
            time.sleep(1.0)

        raise AdmissionTimeoutError(
            f"Not admitted to the meeting within {self.config.admission_timeout_seconds}s."
        )

    def enable_captions(self) -> bool:
        """Enable Google Meet live captions if not already active."""
        if any(self._is_visible(sel, 400) for sel in selectors.CAPTIONS_ACTIVE_INDICATORS):
            return True
        clicked = self._click_first(selectors.CAPTIONS_ON_SELECTORS, timeout_ms=1500)
        if clicked:
            logger.info("Live captions enabled.")
            return True
        logger.warning("Could not locate live captions toggle button.")
        return False

    def scrape_captions_once(self) -> int:
        """Scrape currently visible caption elements from the DOM into CaptionBuffer."""
        try:
            pairs = self.page.evaluate(_CAPTION_SCRAPE_JS)
        except Exception:
            return 0

        added = 0
        now = self._clock()
        if isinstance(pairs, list):
            for item in pairs:
                if isinstance(item, (list, tuple)) and len(item) == 2:
                    if self.captions.ingest(str(item[0]), str(item[1]), timestamp=now):
                        added += 1
        return added

    def read_participant_count(self) -> int | None:
        """Read the numeric participant badge from the meeting toolbar if available."""
        for selector in selectors.PARTICIPANT_COUNT_SELECTORS:
            try:
                locator = self.page.locator(selector).first
                if locator.is_visible(timeout=300):
                    raw = (locator.inner_text(timeout=300) or "").strip()
                    match = re.search(r"\d+", raw)
                    if match:
                        return int(match.group(0))
            except Exception:
                continue
        return None

    def leave_meeting(self) -> bool:
        """Gracefully click 'Leave call' before tearing down the browser context."""
        clicked = self._click_first(selectors.LEAVE_BUTTON_SELECTORS, timeout_ms=1500)
        if clicked:
            logger.info("Left meeting cleanly via Leave call button.")
            return True
        return False

    def attend(
        self,
        spec: MeetingSpec,
        stop_event: threading.Event | None = None,
    ) -> SessionResult:
        """Navigate to the meeting, mute media, join, monitor until end, and leave."""
        logger.info("Opening meeting '%s': %s", spec.title, spec.url)
        self.page.goto(spec.url, wait_until="domcontentloaded", timeout=30_000)
        self._check_auth_wall()

        self.dismiss_overlays()
        self.ensure_muted_and_cam_off()

        joined = self.join_meeting(stop_event=stop_event)
        if not joined:
            return SessionResult(joined=False, exit_reason="aborted_before_admission")

        if spec.captions:
            self.enable_captions()

        exit_reason = "scheduled_end"
        low_participant_strikes = 0

        try:
            while True:
                if stop_event and stop_event.is_set():
                    exit_reason = "interrupted"
                    break

                now = self._clock().astimezone(spec.end_at.tzinfo)
                if now >= spec.end_at:
                    exit_reason = "scheduled_end"
                    break

                if self.is_call_ended():
                    logger.info("Meeting ended remotely.")
                    exit_reason = "call_ended"
                    break

                if spec.captions:
                    self.scrape_captions_once()

                if spec.min_participants is not None:
                    count = self.read_participant_count()
                    if count is not None and count < spec.min_participants:
                        low_participant_strikes += 1
                        logger.info(
                            "Participant count (%d) below threshold (%d) [check %d/2].",
                            count,
                            spec.min_participants,
                            low_participant_strikes,
                        )
                        if low_participant_strikes >= 2:
                            exit_reason = f"participants_below_{spec.min_participants}"
                            break
                    else:
                        low_participant_strikes = 0

                sleep_for = min(
                    self.config.poll_interval_seconds,
                    max(0.25, (spec.end_at - now).total_seconds()),
                )
                if stop_event:
                    stop_event.wait(sleep_for)
                else:
                    time.sleep(sleep_for)
        finally:
            if spec.captions:
                self.scrape_captions_once()
            self.leave_meeting()

        transcript_written: Path | None = None
        if spec.captions and spec.transcript_path:
            transcript_written = self.captions.write_markdown(
                spec.transcript_path, spec.title, spec.url
            )
            logger.info("Transcript written to %s", transcript_written)

        return SessionResult(
            joined=True,
            exit_reason=exit_reason,
            captions_captured=len(self.captions.entries),
            transcript_written=transcript_written,
        )
