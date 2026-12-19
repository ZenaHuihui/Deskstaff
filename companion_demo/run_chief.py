"""Compatibility launcher for Deskstaff.

Prefer the unified entry point:

    python -m companion --config config/chief.n1x.json --no-browser

This wrapper forwards to ``companion.cli.main`` so existing commands such as
``python run_chief.py --mock --no-browser`` keep working.
"""
from __future__ import annotations

from companion.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
