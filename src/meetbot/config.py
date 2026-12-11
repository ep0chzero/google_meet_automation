"""Configuration models, URL validation, and schedule loading."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
import json
import os
from pathlib import Path
import re
import tomllib
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TIMEZONE = "Asia/Kolkata"
DEFAULT_PROFILE_DIR = Path.home() / ".local" / "share" / "meetbot" / "chrome-profile"

_MEET_CODE_RE = re.compile(
    r"^/(?:[a-z]{3}-[a-z]{4}-[a-z]{3}|lookup/[a-zA-Z0-9_-]+|_meet/[a-zA-Z0-9_-]+)$"
)
_DURATION_RE = re.compile(r"^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?$", re.IGNORECASE)


class ConfigError(ValueError):
    """Raised when CLI arguments or schedule configuration are invalid."""


def normalize_meet_url(raw_url: str) -> str:
    """Validate and normalize a Google Meet URL."""
    url = raw_url.strip()
    if not url:
        raise ConfigError("Meeting URL cannot be empty.")

    if "://" not in url:
        url = f"https://{url}"

    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise ConfigError(f"Unsupported URL scheme in '{raw_url}'.")

    host = parsed.netloc.lower()
    if host not in {"meet.google.com", "g.co"}:
        raise ConfigError(
            f"Expected a Google Meet URL (meet.google.com), got host '{host or raw_url}'."
        )

    path = parsed.path.rstrip("/")
    if host == "meet.google.com" and not _MEET_CODE_RE.match(path):
        raise ConfigError(
            f"Invalid Google Meet path '{path}'. "
            "Expected format like https://meet.google.com/abc-defg-hij."
        )

    query = f"?{parsed.query}" if parsed.query else ""
    return f"https://{host}{path}{query}"


def load_timezone(tz_name: str | None) -> ZoneInfo:
    """Resolve an IANA timezone string, falling back to DEFAULT_TIMEZONE."""
    name = (tz_name or os.getenv("MEETBOT_TZ") or DEFAULT_TIMEZONE).strip()
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError as exc:
        raise ConfigError(
            f"Unknown timezone '{name}'. Use an IANA name like 'Asia/Kolkata' or 'UTC'."
        ) from exc


def parse_duration(raw: str) -> timedelta:
    """Parse durations like '45m', '1h30m', '90s', or plain integer minutes."""
    text = raw.strip()
    if not text:
        raise ConfigError("Duration cannot be empty.")

    if text.isdigit():
        minutes = int(text)
        if minutes <= 0:
            raise ConfigError("Duration must be greater than zero.")
        return timedelta(minutes=minutes)

    match = _DURATION_RE.match(text)
    if not match or not any(match.groups()):
        raise ConfigError(
            f"Invalid duration '{raw}'. Use formats like '45m', '1h30m', '90s', or '60'."
        )

    hours = int(match.group(1) or 0)
    minutes = int(match.group(2) or 0)
    seconds = int(match.group(3) or 0)
    delta = timedelta(hours=hours, minutes=minutes, seconds=seconds)
    if delta <= timedelta(0):
        raise ConfigError("Duration must be greater than zero.")
    return delta


def parse_meeting_time(raw: str, tz: ZoneInfo, reference: datetime) -> datetime:
    """Parse HH:MM, HH:MM:SS, or ISO-8601 timestamp into a timezone-aware datetime."""
    text = raw.strip()
    if not text:
        raise ConfigError("Time value cannot be empty.")

    # Full ISO-8601 datetime (contains date separator)
    if "T" in text or " " in text or "-" in text:
        try:
            dt = datetime.fromisoformat(text)
        except ValueError as exc:
            raise ConfigError(
                f"Invalid ISO datetime '{raw}'. Expected e.g. '2026-12-11T10:30:00'."
            ) from exc
        if dt.tzinfo is None:
            return dt.replace(tzinfo=tz)
        return dt.astimezone(tz)

    # Time-of-day only: HH:MM or HH:MM:SS
    parts = text.split(":")
    if len(parts) not in {2, 3}:
        raise ConfigError(
            f"Invalid time '{raw}'. Use 'HH:MM', 'HH:MM:SS', or ISO-8601."
        )

    try:
        hour = int(parts[0])
        minute = int(parts[1])
        second = int(parts[2]) if len(parts) == 3 else 0
        tod = time(hour=hour, minute=minute, second=second)
    except ValueError as exc:
        raise ConfigError(f"Invalid time components in '{raw}'.") from exc

    ref_local = reference.astimezone(tz)
    return datetime.combine(ref_local.date(), tod, tzinfo=tz)


@dataclass(frozen=True)
class MeetingSpec:
    """Validated specification for a single Google Meet session."""

    url: str
    start_at: datetime
    end_at: datetime
    title: str = "Google Meet"
    captions: bool = False
    transcript_path: Path | None = None
    min_participants: int | None = None

    def __post_init__(self) -> None:
        if self.end_at <= self.start_at:
            raise ConfigError(
                f"Meeting '{self.title}' end time ({self.end_at.isoformat()}) "
                f"must be after start time ({self.start_at.isoformat()})."
            )
        if self.min_participants is not None and self.min_participants < 1:
            raise ConfigError("min_participants must be at least 1.")

    @property
    def duration(self) -> timedelta:
        return self.end_at - self.start_at


@dataclass(frozen=True)
class BotConfig:
    """Runtime settings for the Playwright browser and scheduler."""

    profile_dir: Path = field(default_factory=lambda: Path(
        os.getenv("MEETBOT_PROFILE_DIR", str(DEFAULT_PROFILE_DIR))
    ).expanduser())
    headless: bool = False
    channel: str | None = None
    timezone: ZoneInfo = field(default_factory=lambda: load_timezone(None))
    early_join_seconds: int = 15
    admission_timeout_seconds: int = 300
    poll_interval_seconds: float = 5.0
    use_fake_media_device: bool = False

    def __post_init__(self) -> None:
        if self.early_join_seconds < 0:
            raise ConfigError("early_join_seconds cannot be negative.")
        if self.admission_timeout_seconds < 5:
            raise ConfigError("admission_timeout_seconds must be at least 5 seconds.")
        if self.poll_interval_seconds <= 0:
            raise ConfigError("poll_interval_seconds must be positive.")


def build_meeting_spec(
    url: str,
    *,
    start: str | None,
    end: str | None,
    duration: str | None,
    tz: ZoneInfo,
    reference: datetime | None = None,
    title: str = "Google Meet",
    captions: bool = False,
    transcript_path: str | Path | None = None,
    min_participants: int | None = None,
) -> MeetingSpec:
    """Construct a validated MeetingSpec from flexible CLI/file inputs."""
    now = (reference or datetime.now(tz)).astimezone(tz)
    clean_url = normalize_meet_url(url)

    start_at = parse_meeting_time(start, tz, now) if start else now

    if end and duration:
        raise ConfigError("Specify either 'end' or 'duration', not both.")

    if end:
        end_at = parse_meeting_time(end, tz, start_at)
        # If end was time-of-day only and earlier than start_at, assume next day (overnight call).
        if end_at <= start_at and ("-" not in end and "T" not in end):
            end_at = end_at + timedelta(days=1)
    elif duration:
        end_at = start_at + parse_duration(duration)
    else:
        end_at = start_at + timedelta(minutes=60)

    resolved_transcript = Path(transcript_path).expanduser() if transcript_path else None
    return MeetingSpec(
        url=clean_url,
        start_at=start_at,
        end_at=end_at,
        title=title.strip() or "Google Meet",
        captions=captions,
        transcript_path=resolved_transcript,
        min_participants=min_participants,
    )


def load_schedule(
    schedule_path: Path,
    *,
    default_tz: str | None = None,
    reference: datetime | None = None,
) -> list[MeetingSpec]:
    """Load one or more MeetingSpec definitions from a JSON or TOML schedule file."""
    path = schedule_path.expanduser()
    if not path.is_file():
        raise ConfigError(f"Schedule file not found: {path}")

    suffix = path.suffix.lower()
    raw_text = path.read_text(encoding="utf-8")
    try:
        if suffix == ".json":
            payload: dict[str, Any] = json.loads(raw_text)
        elif suffix == ".toml":
            payload = tomllib.loads(raw_text)
        else:
            raise ConfigError(
                f"Unsupported schedule format '{suffix}'. Use '.json' or '.toml'."
            )
    except (json.JSONDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"Failed to parse schedule file '{path}': {exc}") from exc

    file_tz = load_timezone(payload.get("timezone") or default_tz)
    entries = payload.get("meetings")
    if not isinstance(entries, list) or not entries:
        raise ConfigError(f"Schedule file '{path}' must contain a non-empty 'meetings' list.")

    specs: list[MeetingSpec] = []
    for idx, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            raise ConfigError(f"Meeting entry #{idx} must be an object.")
        if "url" not in entry:
            raise ConfigError(f"Meeting entry #{idx} is missing required field 'url'.")

        entry_tz = load_timezone(entry.get("timezone")) if entry.get("timezone") else file_tz
        specs.append(
            build_meeting_spec(
                str(entry["url"]),
                start=str(entry["start"]) if entry.get("start") is not None else None,
                end=str(entry["end"]) if entry.get("end") is not None else None,
                duration=str(entry["duration"]) if entry.get("duration") is not None else None,
                tz=entry_tz,
                reference=reference,
                title=str(entry.get("title") or f"Meeting {idx}"),
                captions=bool(entry.get("captions", False)),
                transcript_path=entry.get("transcript_path"),
                min_participants=(
                    int(entry["min_participants"])
                    if entry.get("min_participants") is not None
                    else None
                ),
            )
        )

    return specs
