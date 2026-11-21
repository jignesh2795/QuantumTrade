"""
logger.py — Rotating file logger for trading sessions.

All trading output (price ticks, fills, errors, daily summaries) is
simultaneously written to a timestamped log file in logs/.

This means you can:
  - Close the terminal without losing history
  - Review past sessions: tail -f logs/paper_2024-01-15_10-30.log
  - Search for specific fills: grep FILL logs/*.log
  - Audit the full event timeline after any incident

Log files:
  logs/paper_YYYY-MM-DD_HH-MM.log   — paper trading
  logs/live_YYYY-MM-DD_HH-MM.log    — live trading

Rotation: New file per session start. Files are never overwritten.
Retention: Kept indefinitely (small files — ~1MB/day of paper trading).

Usage:
  from logger import SessionLogger
  logger = SessionLogger(mode="paper")
  logger.info("Bot started")
  logger.trade("BUY 0.00013 BTCUSDT @ $50200")
  logger.error("Exchange timeout")
"""

import sys
import logging
from datetime import datetime, timezone
from pathlib import Path

LOGS_DIR = Path(__file__).parent / "logs"


class SessionLogger:
    """
    Dual-output logger: stdout AND rotating log file.

    Creates a new log file per session with timestamp in filename.
    All log levels write to file; INFO+ writes to stdout.

    Example:
        >>> log = SessionLogger(mode="paper")
        >>> log.info("Session started")
        >>> log.trade("BUY 0.00013 BTCUSDT @ $50000")
        >>> log.error("Rate limit hit")
        >>> log.close()
    """

    def __init__(self, mode: str = "paper") -> None:
        """
        Create logger.

        Args:
            mode: "paper" or "live" — used in filename
        """
        LOGS_DIR.mkdir(parents=True, exist_ok=True)

        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d_%H-%M")
        self._log_path = LOGS_DIR / f"{mode}_{ts}.log"

        # Configure Python logger
        self._logger = logging.getLogger(f"quantumtrade.{mode}.{ts}")
        self._logger.setLevel(logging.DEBUG)
        self._logger.propagate = False

        # File handler — all levels
        fh = logging.FileHandler(self._log_path, encoding="utf-8")
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(logging.Formatter(
            "%(asctime)s  %(levelname)-5s  %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S"
        ))
        self._logger.addHandler(fh)

        # Stdout handler — INFO+
        sh = logging.StreamHandler(sys.stdout)
        sh.setLevel(logging.INFO)
        sh.setFormatter(logging.Formatter("%(message)s"))
        self._logger.addHandler(sh)

        self._logger.info(f"{'='*55}")
        self._logger.info(f"  QuantumTrade {mode.upper()} Session Log")
        self._logger.info(f"  Started: {ts} UTC")
        self._logger.info(f"  File:    {self._log_path}")
        self._logger.info(f"{'='*55}")

    @property
    def log_path(self) -> Path:
        return self._log_path

    def info(self, msg: str) -> None:
        self._logger.info(msg)

    def debug(self, msg: str) -> None:
        self._logger.debug(msg)

    def warning(self, msg: str) -> None:
        self._logger.warning(msg)

    def error(self, msg: str) -> None:
        self._logger.error(msg)

    def trade(self, msg: str) -> None:
        """Log a trade event (INFO level, prefixed with TRADE)."""
        self._logger.info(f"TRADE  {msg}")

    def tick(self, symbol: str, price: float, wallet: float, tick_n: int) -> None:
        """Log a price tick (DEBUG level — file only, not stdout)."""
        self._logger.debug(
            f"TICK #{tick_n:>5}  {symbol}  ${price:,.2f}  wallet=${wallet:.4f}"
        )

    def close(self) -> None:
        """Flush and close all handlers."""
        self._logger.info(f"{'='*55}")
        self._logger.info("  Session ended")
        self._logger.info(f"{'='*55}")
        for h in self._logger.handlers[:]:
            h.flush()
            h.close()
            self._logger.removeHandler(h)
