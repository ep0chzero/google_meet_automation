"""Backwards-compatible entrypoint for `python main.py`."""

from __future__ import annotations

from pathlib import Path
import sys

# Allow running `python main.py` directly without installing the package first.
_SRC = Path(__file__).resolve().parent / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from meetbot.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
