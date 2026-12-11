"""Playwright persistent browser context management and one-time login flow."""

from __future__ import annotations

from contextlib import contextmanager
import logging
import os
from pathlib import Path
from typing import Any, Iterator

from meetbot.config import BotConfig

logger = logging.getLogger(__name__)

_WEBDRIVER_STEALTH_SCRIPT = """
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
"""


def _import_sync_playwright() -> Any:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is not installed. Run:\n"
            "  pip install -e .\n"
            "  playwright install chromium"
        ) from exc
    return sync_playwright


def _ensure_profile_dir(profile_dir: Path) -> Path:
    resolved = profile_dir.expanduser().resolve()
    resolved.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(resolved, 0o700)
    except OSError:
        # Non-POSIX filesystems (e.g., Windows) may ignore chmod.
        pass
    return resolved


def _build_launch_args(headless: bool, use_fake_media_device: bool) -> list[str]:
    args = [
        "--disable-blink-features=AutomationControlled",
        "--use-fake-ui-for-media-stream",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-infobars",
    ]
    if headless or use_fake_media_device:
        args.append("--use-fake-device-for-media-stream")
    if not headless:
        args.append("--start-maximized")
    return args


@contextmanager
def open_persistent_context(config: BotConfig) -> Iterator[Any]:
    """Open a Playwright Chromium persistent context backed by a local Chrome profile.

    Reusing a persistent profile lets users sign in once (supporting 2FA and passkeys)
    instead of automating Google's password screen on every run.
    """
    sync_playwright = _import_sync_playwright()
    profile_path = _ensure_profile_dir(config.profile_dir)
    args = _build_launch_args(config.headless, config.use_fake_media_device)

    launch_kwargs: dict[str, Any] = {
        "user_data_dir": str(profile_path),
        "headless": config.headless,
        "args": args,
        "ignore_default_args": ["--enable-automation"],
        "permissions": ["microphone", "camera"],
    }
    if config.channel:
        launch_kwargs["channel"] = config.channel
    if not config.headless:
        launch_kwargs["no_viewport"] = True

    logger.debug("Launching persistent browser profile at %s", profile_path)
    with sync_playwright() as pw:
        context = pw.chromium.launch_persistent_context(**launch_kwargs)
        context.add_init_script(_WEBDRIVER_STEALTH_SCRIPT)
        try:
            yield context
        finally:
            context.close()


def run_interactive_login(profile_dir: Path, channel: str | None = None) -> None:
    """Launch a visible browser so the user can authenticate their Google account once."""
    login_cfg = BotConfig(
        profile_dir=profile_dir,
        headless=False,
        channel=channel,
    )
    print(f"Opening Google sign-in with persistent profile: {login_cfg.profile_dir}")
    print("Complete sign-in (including 2FA/passkeys) in the browser window.")

    with open_persistent_context(login_cfg) as context:
        page = context.pages[0] if context.pages else context.new_page()
        page.goto("https://meet.google.com/", wait_until="domcontentloaded")
        try:
            input(
                "Press Enter here once you are signed in to save the session "
                "and close the browser..."
            )
        except EOFError:
            pass

    print(f"Session saved in {login_cfg.profile_dir}. Future runs will reuse it automatically.")
