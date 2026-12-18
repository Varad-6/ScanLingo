"""Entry point for `python -m scanlingo ...`."""

from __future__ import annotations

import sys

from scanlingo.cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
