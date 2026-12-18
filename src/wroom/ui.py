"""Terminal output shared by the commands: progress on stderr, content on stdout."""

from __future__ import annotations

import sys


def info(msg: str) -> None:
    """Progress messages: dim, on stderr (stdout carries the discussion itself)."""
    print(f"\033[2m{msg}\033[0m", file=sys.stderr, flush=True)


def show(heading: str, text: str) -> None:
    print(f"\n\033[1m{heading}\033[0m\n{text}", flush=True)
