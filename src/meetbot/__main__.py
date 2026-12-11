"""Entrypoint for `python -m meetbot`."""

import sys

from meetbot.cli import main

if __name__ == "__main__":
    sys.exit(main())
