"""
data_handler.py — Historical data handler for backtesting.

Provides a unified interface for loading, caching, and resampling
market data into MarketSnapshot sequences for backtesting.

Features:
  - Load from CSV files (Binance format, standard OHLCV)
  - In-memory LRU caching — same file is only parsed once per session
  - Resampling: convert 1h → 4h, 1d, etc. without re-reading disk
  - Synthetic data generation for testing
  - Data validation: detects gaps, duplicates, bad prices
  - Slice/window helpers for walk-forward splits

Architecture:
  - DataHandler: Main class; stateful, holds cache
  - DataValidationError: Raised on bad data
  - TimeFrame: Enum of supported resample targets

Usage:
    from modules.backtesting.data_handler import DataHandler, TimeFrame

    handler = DataHandler()
    snapshots = handler.load("data/BTCUSDT_1h.csv")

    # Resample to 4-hour candles
    snapshots_4h = handler.resample(snapshots, TimeFrame.H4)

    # Get walk-forward splits
    windows = handler.walk_forward_windows(snapshots, train=1500, val=500, step=500)
"""

from __future__ import annotations

import csv
import hashlib
import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Generator

from core.contracts.market_snapshot import MarketSnapshot


# ── Exceptions ────────────────────────────────────────────────────────────────

class DataValidationError(Exception):
    """Raised when loaded data fails validation checks."""


# ── TimeFrame ─────────────────────────────────────────────────────────────────

class TimeFrame(Enum):
    """Supported candle timeframes for resampling."""
    M1  = 1          # 1 minute
    M5  = 5          # 5 minutes
    M15 = 15         # 15 minutes
    M30 = 30         # 30 minutes
    H1  = 60         # 1 hour (base for BTC/USDT data)
    H4  = 240        # 4 hours
    D1  = 1440       # 1 day
    W1  = 10080      # 1 week

    @property
    def minutes(self) -> int:
        return self.value

    @property
    def label(self) -> str:
        if self.value < 60:
            return f"{self.value}m"
        if self.value < 1440:
            return f"{self.value // 60}h"
        if self.value < 10080:
            return f"{self.value // 1440}d"
        return f"{self.value // 10080}w"


# ── Walk-forward window ────────────────────────────────────────────────────────

@dataclass(frozen=True)
class DataWindow:
    """
    Single walk-forward train/validation window.

    Attributes:
        window_num: 1-based window index
        train: Training snapshots (in-sample)
        validation: Validation snapshots (out-of-sample)
        train_start: Timestamp of first training candle
        train_end: Timestamp of last training candle
        val_start: Timestamp of first validation candle
        val_end: Timestamp of last validation candle
    """
    window_num: int
    train: list[MarketSnapshot]
    validation: list[MarketSnapshot]
    train_start: datetime
    train_end: datetime
    val_start: datetime
    val_end: datetime

    @property
    def total_candles(self) -> int:
        return len(self.train) + len(self.validation)


# ── DataHandler ───────────────────────────────────────────────────────────────

class DataHandler:
    """
    Historical data handler with caching and resampling.

    Loads CSV market data once per session (LRU cache keyed by file path
    + mtime), resamples to other timeframes, and provides helpers for
    walk-forward window generation.

    Example:
        >>> handler = DataHandler()
        >>> snaps = handler.load("data/BTCUSDT_1h.csv")
        >>> snaps_4h = handler.resample(snaps, TimeFrame.H4)
        >>> windows = handler.walk_forward_windows(snaps)
    """

    # Max entries in the in-memory cache (file_key → snapshots)
    CACHE_SIZE = 8

    def __init__(self, validate: bool = True) -> None:
        """
        Args:
            validate: Whether to run data validation after loading.
                      Set False only for tests with hand-crafted snapshots.
        """
        self._validate = validate
        self._cache: dict[str, list[MarketSnapshot]] = {}
        self._cache_order: list[str] = []  # LRU order

    # ── Public API ────────────────────────────────────────────────────────────

    def load(
        self,
        path: str | Path,
        symbol: str = "BTCUSDT",
        limit: int | None = None,
    ) -> list[MarketSnapshot]:
        """
        Load CSV OHLCV data into MarketSnapshot list.

        Supports Binance export format and standard OHLCV CSVs.
        Results are cached in memory — subsequent calls with the same
        path return instantly without re-reading disk.

        Args:
            path: Path to CSV file.
            symbol: Trading pair symbol (embedded in snapshots).
            limit: Max candles to load (None = all).

        Returns:
            List of MarketSnapshot, ordered oldest-first.

        Raises:
            FileNotFoundError: If file does not exist.
            DataValidationError: If data fails validation.
        """
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(f"Data file not found: {path}")

        cache_key = self._cache_key(path)
        if cache_key in self._cache:
            snapshots = self._cache[cache_key]
            # Move to front (most-recently-used)
            self._cache_order.remove(cache_key)
            self._cache_order.append(cache_key)
        else:
            snapshots = list(self._parse_csv(path, symbol))
            self._put_cache(cache_key, snapshots)

        if self._validate:
            self._validate_snapshots(snapshots, path)

        if limit:
            snapshots = snapshots[:limit]

        return snapshots

    def generate_synthetic(
        self,
        n: int = 500,
        symbol: str = "BTCUSDT",
        start_price: Decimal = Decimal("50000"),
        seed: int = 42,
        volatility: float = 0.015,
        drift: float = 0.0002,
    ) -> list[MarketSnapshot]:
        """
        Generate synthetic OHLCV data using geometric Brownian motion.

        Uses block-structured returns (trending + mean-reverting regimes)
        to create realistic price series for testing.

        Args:
            n: Number of hourly candles to generate.
            symbol: Trading pair symbol.
            start_price: Starting price.
            seed: Random seed for reproducibility.
            volatility: Per-candle return volatility (σ).
            drift: Per-candle return drift (μ).

        Returns:
            List of MarketSnapshot.
        """
        rng = random.Random(seed)
        price = float(start_price)
        snapshots: list[MarketSnapshot] = []
        ts = datetime(2024, 1, 1, tzinfo=timezone.utc)

        # Regime parameters: switch between trending and ranging
        regime_len = n // 10 or 1
        regime_vol = volatility
        regime_drift = drift

        for i in range(n):
            # Switch regime every regime_len candles
            if i % regime_len == 0:
                if rng.random() < 0.5:   # trending
                    regime_drift = rng.uniform(0.0002, 0.001) * rng.choice([1, -1])
                    regime_vol = rng.uniform(0.01, 0.02)
                else:                     # ranging / calm
                    regime_drift = rng.uniform(-0.0001, 0.0001)
                    regime_vol = rng.uniform(0.005, 0.015)

            ret = rng.gauss(regime_drift, regime_vol)
            close = price * math.exp(ret)
            open_ = price
            high  = max(open_, close) * (1 + abs(rng.gauss(0, regime_vol / 2)))
            low   = min(open_, close) * (1 - abs(rng.gauss(0, regime_vol / 2)))
            vol   = Decimal(str(round(rng.uniform(5, 500), 4)))

            snapshots.append(MarketSnapshot(
                symbol=symbol,
                timestamp=ts,
                last_trade_price=Decimal(str(round(close, 2))),
                bid_price=Decimal(str(round(close * 0.9999, 2))),
                ask_price=Decimal(str(round(close * 1.0001, 2))),
                open_price=Decimal(str(round(open_, 2))),
                high_price=Decimal(str(round(high, 2))),
                low_price=Decimal(str(round(low, 2))),
                volume_24h=vol,
            ))
            price = close
            ts += timedelta(hours=1)

        return snapshots

    def resample(
        self,
        snapshots: list[MarketSnapshot],
        target: TimeFrame,
        source: TimeFrame = TimeFrame.H1,
    ) -> list[MarketSnapshot]:
        """
        Resample snapshots from source timeframe to a larger target.

        Aggregates OHLCV: open=first, high=max, low=min, close=last,
        volume_24h=sum. Only upsampling (larger candles) is supported.

        Args:
            snapshots: Input snapshots in source timeframe order.
            target: Target timeframe (must be >= source).
            source: Source timeframe (default: 1h).

        Returns:
            Resampled snapshot list. Shorter than input by factor of
            target.minutes // source.minutes.

        Raises:
            ValueError: If target timeframe is smaller than source.
        """
        if target.minutes < source.minutes:
            raise ValueError(
                f"Cannot downsample from {source.label} to {target.label}. "
                f"Only upsampling (larger candles) is supported."
            )
        if target.minutes == source.minutes:
            return list(snapshots)

        factor = target.minutes // source.minutes
        result: list[MarketSnapshot] = []

        for i in range(0, len(snapshots) - factor + 1, factor):
            chunk = snapshots[i : i + factor]
            if not chunk:
                continue
            open_p  = chunk[0].open_price  or chunk[0].last_trade_price
            close_p = chunk[-1].last_trade_price
            high_p  = max(s.high_price or s.last_trade_price for s in chunk)
            low_p   = min(s.low_price  or s.last_trade_price for s in chunk)
            vol     = sum((s.volume_24h or Decimal("0")) for s in chunk)

            result.append(MarketSnapshot(
                symbol=chunk[0].symbol,
                timestamp=chunk[0].timestamp,
                last_trade_price=close_p,
                bid_price=Decimal(str(float(close_p) * 0.9999)),
                ask_price=Decimal(str(float(close_p) * 1.0001)),
                open_price=open_p,
                high_price=high_p,
                low_price=low_p,
                volume_24h=vol,
            ))

        return result

    def walk_forward_windows(
        self,
        snapshots: list[MarketSnapshot],
        train: int = 1500,
        val: int = 500,
        step: int = 500,
    ) -> list[DataWindow]:
        """
        Generate rolling walk-forward train/validation windows.

        Each window advances by `step` candles. Windows are non-overlapping
        in their validation periods (no data leakage).

        Args:
            snapshots: Full data set (oldest-first).
            train: Training window size in candles.
            val: Validation window size in candles.
            step: Advance size between windows.

        Returns:
            List of DataWindow objects.

        Example:
            >>> windows = handler.walk_forward_windows(snaps, 1500, 500, 500)
            >>> for w in windows:
            ...     model = train(w.train)
            ...     score = evaluate(model, w.validation)
        """
        windows: list[DataWindow] = []
        n = len(snapshots)
        start = 0
        w_num = 1

        while start + train + val <= n:
            tr = snapshots[start : start + train]
            va = snapshots[start + train : start + train + val]
            windows.append(DataWindow(
                window_num=w_num,
                train=tr,
                validation=va,
                train_start=tr[0].timestamp,
                train_end=tr[-1].timestamp,
                val_start=va[0].timestamp,
                val_end=va[-1].timestamp,
            ))
            start += step
            w_num += 1

        return windows

    def info(self, snapshots: list[MarketSnapshot]) -> dict:
        """
        Return summary statistics about a snapshot list.

        Returns:
            Dict with: n_candles, start, end, duration_days,
            min_price, max_price, avg_volume, has_gaps.
        """
        if not snapshots:
            return {"n_candles": 0}

        prices  = [s.last_trade_price for s in snapshots]
        volumes = [s.volume_24h or Decimal("0") for s in snapshots]
        start   = snapshots[0].timestamp
        end     = snapshots[-1].timestamp

        # Gap detection: check for any candle spacing > 2 hours
        gaps = 0
        for i in range(1, len(snapshots)):
            delta = snapshots[i].timestamp - snapshots[i - 1].timestamp
            if delta > timedelta(hours=2):
                gaps += 1

        return {
            "n_candles":    len(snapshots),
            "start":        start.strftime("%Y-%m-%d %H:%M"),
            "end":          end.strftime("%Y-%m-%d %H:%M"),
            "duration_days": (end - start).days,
            "min_price":    float(min(prices)),
            "max_price":    float(max(prices)),
            "price_range_pct": float((max(prices) - min(prices)) / min(prices) * 100),
            "avg_volume":   float(sum(volumes) / len(volumes)),
            "has_gaps":     gaps > 0,
            "gap_count":    gaps,
        }

    def clear_cache(self) -> None:
        """Clear the in-memory snapshot cache."""
        self._cache.clear()
        self._cache_order.clear()

    # ── Private helpers ───────────────────────────────────────────────────────

    def _cache_key(self, path: Path) -> str:
        """Stable cache key: path + file mtime."""
        try:
            mtime = str(path.stat().st_mtime)
        except Exception:
            mtime = "0"
        return hashlib.md5(f"{path.resolve()}:{mtime}".encode()).hexdigest()

    def _put_cache(self, key: str, snapshots: list[MarketSnapshot]) -> None:
        """Evict LRU entry if cache is full, then insert."""
        if len(self._cache_order) >= self.CACHE_SIZE:
            oldest = self._cache_order.pop(0)
            self._cache.pop(oldest, None)
        self._cache[key] = snapshots
        self._cache_order.append(key)

    def _parse_csv(
        self,
        path: Path,
        symbol: str,
    ) -> Generator[MarketSnapshot, None, None]:
        """
        Parse CSV file into MarketSnapshot objects.

        Handles Binance export format (open_time column in ms)
        and standard OHLCV CSVs (ISO timestamp strings).
        """
        with open(path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            if not reader.fieldnames:
                return

            headers = [h.strip().lower() for h in reader.fieldnames]

            # Detect timestamp column
            ts_col = _find_col(reader.fieldnames, ["open_time", "timestamp", "date", "time"])
            # Detect price columns
            open_col  = _find_col(reader.fieldnames, ["open", "Open"])
            high_col  = _find_col(reader.fieldnames, ["high", "High"])
            low_col   = _find_col(reader.fieldnames, ["low", "Low"])
            close_col = _find_col(reader.fieldnames, ["close", "Close"])
            vol_col   = _find_col(reader.fieldnames, ["volume", "Volume", "quote_asset_volume"])

            for row in reader:
                try:
                    ts = _parse_timestamp(row.get(ts_col, ""))
                    if ts is None:
                        continue

                    close = Decimal(str(row.get(close_col, "0") or "0"))
                    open_ = Decimal(str(row.get(open_col, str(close)) or str(close)))
                    high  = Decimal(str(row.get(high_col, str(close)) or str(close)))
                    low   = Decimal(str(row.get(low_col, str(close)) or str(close)))
                    vol   = Decimal(str(row.get(vol_col, "0") or "0"))

                    if close <= 0:
                        continue

                    yield MarketSnapshot(
                        symbol=symbol,
                        timestamp=ts,
                        last_trade_price=close,
                        bid_price=Decimal(str(float(close) * 0.9999)),
                        ask_price=Decimal(str(float(close) * 1.0001)),
                        open_price=open_,
                        high_price=high,
                        low_price=low,
                        volume_24h=vol,
                    )
                except (ValueError, KeyError, Exception):
                    continue  # Skip malformed rows

    def _validate_snapshots(
        self,
        snapshots: list[MarketSnapshot],
        source: Path | None = None,
    ) -> None:
        """
        Run sanity checks on loaded data.

        Checks:
          - Minimum length (≥ 10 candles)
          - No zero or negative prices
          - Timestamps are monotonically increasing
          - No exact-duplicate timestamps (> 1% threshold triggers error)

        Raises:
            DataValidationError: On any failed check.
        """
        src = str(source) if source else "data"

        if len(snapshots) < 10:
            raise DataValidationError(
                f"{src}: Too few candles ({len(snapshots)}). Need at least 10."
            )

        seen_ts: set = set()
        duplicates = 0
        prev_ts = None

        for i, s in enumerate(snapshots):
            # Zero price check
            if s.last_trade_price <= 0:
                raise DataValidationError(
                    f"{src}: Zero/negative price at candle {i}: {s.last_trade_price}"
                )

            # Timestamp ordering
            if prev_ts and s.timestamp < prev_ts:
                raise DataValidationError(
                    f"{src}: Timestamps not monotonic at candle {i}: "
                    f"{s.timestamp} < {prev_ts}"
                )

            # Duplicate detection
            if s.timestamp in seen_ts:
                duplicates += 1
            seen_ts.add(s.timestamp)
            prev_ts = s.timestamp

        dup_pct = duplicates / len(snapshots) * 100
        if dup_pct > 1.0:
            raise DataValidationError(
                f"{src}: {duplicates} duplicate timestamps ({dup_pct:.1f}%). "
                f"Data appears corrupt."
            )


# ── Helpers ───────────────────────────────────────────────────────────────────

def _find_col(fieldnames: list[str], candidates: list[str]) -> str:
    """Find first matching column name (case-insensitive)."""
    lower_map = {f.lower(): f for f in fieldnames}
    for c in candidates:
        if c.lower() in lower_map:
            return lower_map[c.lower()]
    return candidates[0]   # fallback — may be absent


def _parse_timestamp(raw: str) -> datetime | None:
    """
    Parse a timestamp string or integer ms epoch into datetime.

    Handles:
      - Unix epoch in milliseconds (Binance format): "1704067200000"
      - Unix epoch in seconds: "1704067200"
      - ISO 8601: "2024-01-01T00:00:00"
      - Date-only: "2024-01-01"
    """
    raw = str(raw).strip()
    if not raw:
        return None

    # Numeric (epoch)
    try:
        val = int(raw)
        if val > 1e12:   # milliseconds
            return datetime.fromtimestamp(val / 1000, tz=timezone.utc)
        else:            # seconds
            return datetime.fromtimestamp(val, tz=timezone.utc)
    except ValueError:
        pass

    # ISO string formats
    # Try fromisoformat first (handles +00:00 timezone offsets)
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        pass

    for fmt in (
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
    ):
        try:
            dt = datetime.strptime(raw, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except ValueError:
            continue

    return None
