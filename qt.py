#!/usr/bin/env python3
"""
qt.py — QuantumTrade CLI entry point.

Run as:
    python qt.py                        # welcome screen
    python qt.py --help                 # all commands
    python qt.py strategy list          # available strategies
    python qt.py strategy optimize      # find best params
    python qt.py bot create             # interactive bot setup
    python qt.py mode status            # check mode
    python qt.py analytics performance  # P&L stats
    python qt.py status --watch         # live dashboard

Or add an alias to your shell:
    alias qt="python /path/to/qt.py"
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from frontend.cli.main_cli import cli

if __name__ == "__main__":
    cli()
