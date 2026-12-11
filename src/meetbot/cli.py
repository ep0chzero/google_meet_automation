"""Command-line interface for meetbot."""

from __future__ import annotations

import argparse
from datetime import datetime
import logging
from pathlib import Path
import signal
import sys
import threading
from typing import Sequence

from meetbot import __version__
from meetbot.browser import open_persistent_context, run_interactive_login
from meetbot.config import (
    DEFAULT_PROFILE_DIR,
    DEFAULT_TIMEZONE,
    BotConfig,
    ConfigError,
    MeetingSpec,
    build_meeting_spec,
    load_schedule,
    load_timezone,
)
from meetbot.scheduler import PlannedMeeting, plan_meetings, run_schedule
from meetbot.session import MeetSession

logger = logging.getLogger("meetbot")


def _configure_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)-7s | %(message)s",
        datefmt="%H:%M:%S",
    )


def _add_browser_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--profile-dir",
        type=Path,
        default=DEFAULT_PROFILE_DIR,
        help=f"Persistent Chromium profile directory (default: {DEFAULT_PROFILE_DIR})",
    )
    parser.add_argument(
        "--channel",
        default=None,
        help="Optional Playwright browser channel (e.g. 'chrome' to use system Chrome).",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run Chromium headless (requires prior 'meetbot login').",
    )
    parser.add_argument(
        "--fake-media",
        action="store_true",
        help="Attach Chromium fake audio/video devices (enabled automatically in --headless).",
    )
    parser.add_argument(
        "--tz",
        default=None,
        help=f"IANA timezone (default: $MEETBOT_TZ or {DEFAULT_TIMEZONE}).",
    )
    parser.add_argument(
        "--early-join",
        type=int,
        default=15,
        metavar="SECONDS",
        help="Seconds before scheduled start to open and mute the meeting (default: 15).",
    )
    parser.add_argument(
        "--admission-timeout",
        type=int,
        default=300,
        metavar="SECONDS",
        help="Max seconds to wait in lobby after clicking 'Ask to join' (default: 300).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate configuration and print the execution plan without opening a browser.",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="meetbot",
        description=(
            "Join Google Meet sessions automatically with mic & camera muted, "
            "persistent browser auth, scheduling, and optional live caption capture."
        ),
    )
    parser.add_argument("--version", action="version", version=f"meetbot {__version__}")
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable debug logging.")

    subparsers = parser.add_subparsers(dest="command")

    # Subcommand: login
    login_p = subparsers.add_parser(
        "login",
        help="Sign into Google once in a persistent browser profile (supports 2FA/passkeys).",
    )
    login_p.add_argument(
        "--profile-dir",
        type=Path,
        default=DEFAULT_PROFILE_DIR,
        help=f"Persistent Chromium profile directory (default: {DEFAULT_PROFILE_DIR})",
    )
    login_p.add_argument(
        "--channel",
        default=None,
        help="Optional Playwright browser channel (e.g. 'chrome').",
    )

    # Subcommand: join
    join_p = subparsers.add_parser(
        "join",
        help="Join a single Google Meet URL now or at a scheduled time.",
    )
    join_p.add_argument("url", help="Google Meet URL (e.g. https://meet.google.com/abc-defg-hij).")
    join_p.add_argument(
        "--title",
        default="Google Meet",
        help="Display label for logs and transcripts.",
    )
    join_p.add_argument(
        "--start",
        default=None,
        help="Start time in HH:MM, HH:MM:SS, or ISO-8601 (omit to join immediately).",
    )
    join_p.add_argument(
        "--end",
        default=None,
        help="End time in HH:MM, HH:MM:SS, or ISO-8601.",
    )
    join_p.add_argument(
        "--duration",
        default=None,
        help="Meeting duration (e.g. 45m, 1h30m, 60). Default is 60m if --end is omitted.",
    )
    join_p.add_argument(
        "--captions",
        action="store_true",
        help="Enable live captions and capture utterances during the call.",
    )
    join_p.add_argument(
        "--transcript-out",
        type=Path,
        default=None,
        help="Write captured captions to a Markdown file (implies --captions).",
    )
    join_p.add_argument(
        "--min-participants",
        type=int,
        default=None,
        help="Leave early if participant count drops below N for two consecutive checks.",
    )
    _add_browser_args(join_p)

    # Subcommand: schedule
    sched_p = subparsers.add_parser(
        "schedule",
        help="Run a JSON or TOML schedule of multiple meetings sequentially.",
    )
    sched_p.add_argument("file", type=Path, help="Path to schedule .json or .toml file.")
    _add_browser_args(sched_p)

    return parser


def _print_plan(planned: list[PlannedMeeting]) -> None:
    print("Planned Meetings:")
    for idx, item in enumerate(planned, start=1):
        spec = item.spec
        status = f"SKIP ({item.skip_reason})" if item.skipped else "READY"
        start_s = spec.start_at.strftime("%Y-%m-%d %H:%M:%S %Z")
        end_s = spec.end_at.strftime("%H:%M:%S %Z")
        join_s = item.join_at.strftime("%H:%M:%S %Z")
        extras = []
        if spec.captions:
            extras.append("captions")
        if spec.min_participants is not None:
            extras.append(f"min_participants={spec.min_participants}")
        extra_str = f" [{', '.join(extras)}]" if extras else ""
        print(
            f"  {idx}. [{status}] {spec.title} | {spec.url}\n"
            f"     window: {start_s} -> {end_s} (join at {join_s}){extra_str}"
        )


def _install_signal_handlers(stop_event: threading.Event) -> None:
    def _handle(signum: int, _frame: object) -> None:
        logger.info("Received signal %d; stopping gracefully...", signum)
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _handle)
        except (ValueError, OSError):
            pass


def _execute_plan(planned: list[PlannedMeeting], config: BotConfig, dry_run: bool) -> int:
    _print_plan(planned)
    if dry_run:
        return 0

    stop_event = threading.Event()
    _install_signal_handlers(stop_event)

    def _run_one(spec: MeetingSpec) -> None:
        with open_persistent_context(config) as context:
            page = context.pages[0] if context.pages else context.new_page()
            session = MeetSession(page, config)
            result = session.attend(spec, stop_event=stop_event)
            logger.info(
                "Finished '%s' | joined=%s | reason=%s | captions=%d",
                spec.title,
                result.joined,
                result.exit_reason,
                result.captions_captured,
            )

    summary = run_schedule(planned, _run_one, stop_event=stop_event)
    logger.info(
        "Schedule complete: %d completed, %d skipped, %d failed.",
        summary["completed"],
        summary["skipped"],
        summary["failed"],
    )
    return 1 if summary["failed"] > 0 else 0


def _interactive_fallback() -> list[str]:
    """Prompt interactively when invoked as bare `python main.py` (without password prompts)."""
    print("Interactive mode (uses saved Google session — run 'meetbot login' first if needed).")
    url = input("Meeting URL (e.g. https://meet.google.com/abc-defg-hij): ").strip()
    start = input("Start time HH:MM or HH:MM:SS (leave blank to join now): ").strip()
    end = input("End time HH:MM or HH:MM:SS (leave blank to use duration): ").strip()
    duration = ""
    if not end:
        duration = input("Duration (e.g. 45m, 1h; default 60m): ").strip() or "60m"

    argv = ["join", url]
    if start:
        argv += ["--start", start]
    if end:
        argv += ["--end", end]
    if duration:
        argv += ["--duration", duration]
    return argv


def main(argv: Sequence[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()

    if not raw_argv:
        if sys.stdin.isatty():
            try:
                raw_argv = _interactive_fallback()
            except (KeyboardInterrupt, EOFError):
                print("\nCancelled.")
                return 130
        else:
            parser.print_help()
            return 2

    args = parser.parse_args(raw_argv)
    _configure_logging(args.verbose)

    try:
        if args.command == "login":
            run_interactive_login(args.profile_dir, channel=args.channel)
            return 0

        tz = load_timezone(args.tz)
        config = BotConfig(
            profile_dir=args.profile_dir,
            headless=args.headless,
            channel=args.channel,
            timezone=tz,
            early_join_seconds=args.early_join,
            admission_timeout_seconds=args.admission_timeout,
            use_fake_media_device=args.fake_media,
        )
        now = datetime.now(tz)

        if args.command == "join":
            captions_enabled = bool(args.captions or args.transcript_out)
            spec = build_meeting_spec(
                args.url,
                start=args.start,
                end=args.end,
                duration=args.duration,
                tz=tz,
                reference=now,
                title=args.title,
                captions=captions_enabled,
                transcript_path=args.transcript_out,
                min_participants=args.min_participants,
            )
            planned = plan_meetings([spec], now=now, early_join_seconds=config.early_join_seconds)
            return _execute_plan(planned, config, dry_run=args.dry_run)

        if args.command == "schedule":
            specs = load_schedule(args.file, default_tz=args.tz, reference=now)
            planned = plan_meetings(specs, now=now, early_join_seconds=config.early_join_seconds)
            return _execute_plan(planned, config, dry_run=args.dry_run)

        parser.print_help()
        return 2
    except ConfigError as exc:
        logger.error("Configuration error: %s", exc)
        return 2
    except RuntimeError as exc:
        logger.error("%s", exc)
        return 1
    except KeyboardInterrupt:
        logger.info("Interrupted by user.")
        return 130
