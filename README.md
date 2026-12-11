# Google Meet Automation (`meetbot`)

Playwright-based Python CLI that joins Google Meet sessions on schedule with microphone and camera muted, persistent browser authentication (no plaintext passwords), waiting-room handling, graceful disconnect, and optional live caption capture to Markdown.

## Architecture

```mermaid
flowchart LR
    CLI[CLI / Schedule JSON or TOML] --> Scheduler[Timezone-Aware Scheduler]
    Scheduler --> Browser[Playwright Persistent Chrome Profile]
    Browser --> PreJoin[Pre-Join: Dismiss Overlays + Mute Mic & Cam]
    PreJoin --> Join[Join / Ask to Join + Lobby Poll]
    Join --> Monitor[In-Call Monitor: End Time, Host Exit, Min Participants]
    Monitor --> Captions[Optional DOM Caption Scraper]
    Captions --> Transcript[Markdown Transcript]
    Monitor --> Leave[Graceful Leave Call]
```

## What Changed in v2.0

The original v1 script used Selenium with scripted `accounts.google.com` email/password login, fixed `time.sleep` delays, hardcoded IST inputs, and exact XPath selectors that broke on Google Meet UI updates and modern 2FA/anti-bot checks. v2.0 replaces that with production browser-automation patterns:

- **Persistent browser profile auth (`meetbot login`):** Sign into Google **once** manually (full 2FA, passkey, and Workspace SSO support) and reuse the saved Chromium profile (`~/.local/share/meetbot/chrome-profile`, `0700` permissions) across runs — zero password prompts or stored credentials.
- **Playwright auto-waiting & resilient selectors:** Targets ARIA labels, roles, and visible button text with ordered fallbacks plus keyboard shortcut fallback (`Ctrl+D` / `Ctrl+E`, `Cmd+D` / `Cmd+E` on macOS).
- **Multi-meeting scheduler (`meetbot schedule`):** Loads JSON or TOML timetables using stdlib `zoneinfo` (any IANA timezone, overnight wraparound support, early-join buffer, `--dry-run` preview, and interruptible `Ctrl+C` waits).
- **In-call monitoring & optional caption export:** Detects waiting-room admission, host-ended calls, and optional `--min-participants` drops; clicks **Leave call** cleanly before teardown; optionally enables live captions and deduplicates streaming DOM updates into a Markdown transcript.
- **Packaged, tested & containerized:** PEP 621 `pyproject.toml`, stdlib-only unit test suite (`tests/`), GitHub Actions CI (`ruff` + `pytest`), and `Dockerfile`.

## Quickstart

### 1. Install

```bash
git clone https://github.com/ep0chzero/google_meet_automation.git
cd google_meet_automation
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
playwright install chromium
```

### 2. Sign in once (persistent session)

```bash
meetbot login
# Optional: use your system Chrome binary instead of bundled Chromium
meetbot login --channel chrome
```

Sign into your Google account in the opened window, then press **Enter** in the terminal. Your session is saved locally and reused by future runs.

### 3. Join a single meeting

```bash
# Join immediately for 45 minutes (mic & camera muted)
meetbot join https://meet.google.com/abc-defg-hij --duration 45m

# Schedule a meeting in IST, run headless, and save live captions to Markdown
meetbot join https://meet.google.com/abc-defg-hij \
  --start 10:30 --end 11:15 \
  --tz Asia/Kolkata \
  --headless \
  --captions --transcript-out ./transcripts/standup.md \
  --min-participants 2
```

### 4. Run a multi-meeting schedule

Copy and edit `schedule.example.json`:

```bash
cp schedule.example.json schedule.json
meetbot schedule schedule.json --dry-run
meetbot schedule schedule.json --headless
```

### 5. Docker (headless runner)

Mount an authenticated persistent profile directory into `/data/chrome-profile`:

```bash
docker build -t meetbot .
docker run --rm -it \
  -v "$HOME/.local/share/meetbot/chrome-profile:/data/chrome-profile" \
  -v "$(pwd)/schedule.json:/app/schedule.json:ro" \
  meetbot schedule /app/schedule.json --headless
```

## Challenges & Trade-offs

- **Why persistent profiles instead of automated Google login?** Google actively blocks WebDriver-driven password logins with CAPTCHAs, device prompts, and passkey challenges. Persisting a real browser profile via Playwright's `launch_persistent_context` avoids repeated login challenges and never touches plaintext passwords.
- **Why DOM caption scraping instead of OS audio loopback?** Capturing live captions from the DOM avoids PulseAudio/PipeWire virtual sink routing and third-party STT API costs. The trade-off is dependence on Meet's caption DOM structure, mitigated by isolating all selectors in `src/meetbot/selectors.py` and wrapping caption extraction in non-fatal guards.
- **Why `--use-fake-ui-for-media-stream`?** Without it, Chromium blocks on an OS/browser microphone permission prompt that stalls headless runs. Passing the fake-UI flag (and `--use-fake-device-for-media-stream` in headless mode) lets Meet load the pre-join screen cleanly before `meetbot` mutes both devices.

## Development

```bash
pip install -e ".[dev]"
ruff check src tests main.py
pytest -v
```

## License

[MIT](LICENSE)
