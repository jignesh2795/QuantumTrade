"""
Market Data Loader — Converts CSV/Parquet OHLCV files into MarketSnapshot streams.

Supports:
  - CSV files with standard OHLCV columns
  - Binance kline CSV format (from data.binance.vision)
  - Synthetic data generation for testing (no download needed)

Column name mapping handles common variations:
  timestamp / open_time / date / time
  open / Open
  high / High
  low / Low
  close / Close
  volume / Volume

Usage:
    from modules.data.loader import load_csv, generate_synthetic_snapshots

    # Load from CSV
    snapshots = list(load_csv("data/BTCUSDT_1h.csv", symbol="BTCUSDT"))

    # Generate synthetic data for testing
    snapshots = generate_synthetic_snapshots(n=500, symbol="BTCUSDT")
"""

import csv
import math
import random
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Generator

from core.contracts.market_snapshot import MarketSnapshot


# ---------------------------------------------------------------------------
# CSV Loader
# ---------------------------------------------------------------------------

# Map of recognised column names → canonical name
_COLUMN_ALIASES: dict[str, str] = {
    # Timestamps
    "open_time": "timestamp",
    "date": "timestamp",
    "time": "timestamp",
    "timestamp": "timestamp",
    # OHLCV
    "open": "open",
    "Open": "open",
    "high": "high",
    "High": "high",
    "low": "low",
    "Low": "low",
    "close": "close",
    "Close": "close",
    "volume": "volume",
    "Volume": "volume",
    "quote_asset_volume": "volume",  # Binance kline format
}


def load_csv(
    filepath: str | Path,
    symbol: str,
    timeframe: str = "1h",
    limit: int | None = None,
) -> Generator[MarketSnapshot, None, None]:
    """
    Load OHLCV data from a CSV file and yield MarketSnapshots.

    Supports both standard OHLCV and Binance kline export formats.
    Timestamps can be ISO strings, Unix seconds, or Unix milliseconds.

    Args:
        filepath:  Path to CSV file
        symbol:    Trading pair (e.g., "BTCUSDT")
        timeframe: Candle timeframe label (e.g., "1h", "1d") — for metadata only
        limit:     Max number of rows to load (None = all)

    Yields:
        MarketSnapshot for each CSV row (oldest first)

    Example:
        >>> for snap in load_csv("btc_1h.csv", symbol="BTCUSDT"):
        ...     print(snap.close_price)
    """
    filepath = Path(filepath)
    if not filepath.exists():
        raise FileNotFoundError(f"Data file not found: {filepath}")

    count = 0
    with open(filepath, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        headers = reader.fieldnames or []

        # Build column mapping from what's present
        col_map = {}
        for h in headers:
            canonical = _COLUMN_ALIASES.get(h)
            if canonical:
                col_map[canonical] = h

        required = {"timestamp", "open", "high", "low", "close"}
        missing = required - set(col_map.keys())
        if missing:
            raise ValueError(
                f"CSV file {filepath.name} is missing required columns: {missing}. "
                f"Found columns: {list(headers)}"
            )

        for row in reader:
            if limit and count >= limit:
                break

            ts = _parse_timestamp(row[col_map["timestamp"]])
            open_p = Decimal(row[col_map["open"]])
            high_p = Decimal(row[col_map["high"]])
            low_p = Decimal(row[col_map["low"]])
            close_p = Decimal(row[col_map["close"]])
            volume = (
                Decimal(row[col_map["volume"]])
                if "volume" in col_map
                else None
            )

            yield MarketSnapshot(
                symbol=symbol,
                timestamp=ts,
                last_trade_price=close_p,
                open_price=open_p,
                high_price=high_p,
                low_price=low_p,
                close_price=close_p,
                volume_24h=volume,
            )
            count += 1


def _parse_timestamp(value: str) -> datetime:
    """
    Parse timestamp from various formats.

    Handles:
      - Unix milliseconds (13 digits): Binance kline format
      - Unix seconds (10 digits)
      - ISO datetime strings
    """
    stripped = value.strip()

    # Unix milliseconds
    if stripped.isdigit() and len(stripped) == 13:
        return datetime.fromtimestamp(int(stripped) / 1000, tz=timezone.utc)

    # Unix seconds
    if stripped.isdigit() and len(stripped) == 10:
        return datetime.fromtimestamp(int(stripped), tz=timezone.utc)

    # ISO string — ensure UTC
    dt = datetime.fromisoformat(stripped)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


# ---------------------------------------------------------------------------
# Synthetic Data Generator (no download required)
# ---------------------------------------------------------------------------

def generate_synthetic_snapshots(
    n: int = 500,
    symbol: str = "BTCUSDT",
    start_price: Decimal = Decimal("50000"),
    start_time: datetime | None = None,
    interval_hours: int = 1,
    trend_pct: float = 0.0002,          # slight upward drift per candle
    volatility_pct: float = 0.012,      # ~1.2% std dev per candle
    seed: int = 42,
) -> list[MarketSnapshot]:
    """
    Generate synthetic OHLCV MarketSnapshots for backtesting without real data.

    Uses a Geometric Brownian Motion approximation with optional trend drift.
    Deterministic: same seed always produces the same price series.

    Args:
        n:              Number of candles to generate
        symbol:         Trading pair label
        start_price:    Opening price of the first candle
        start_time:     UTC datetime for first candle (default: 2024-01-01 00:00 UTC)
        interval_hours: Hours between candles (1 = hourly, 24 = daily)
        trend_pct:      Per-candle return drift (0.0002 = +0.02% per hour upward bias)
        volatility_pct: Per-candle return standard deviation
        seed:           Random seed for reproducibility

    Returns:
        List of MarketSnapshots (oldest first)

    Example:
        >>> snaps = generate_synthetic_snapshots(n=200, seed=99)
        >>> print(f"{len(snaps)} candles from {snaps[0].timestamp} to {snaps[-1].timestamp}")
    """
    rng = random.Random(seed)

    if start_time is None:
        start_time = datetime(2024, 1, 1, tzinfo=timezone.utc)

    snapshots: list[MarketSnapshot] = []
    price = float(start_price)
    ts = start_time

    for _ in range(n):
        # GBM return for this candle
        rand_return = rng.gauss(trend_pct, volatility_pct)
        close = price * math.exp(rand_return)

        # Synthesise OHLC from close
        intra_vol = abs(rng.gauss(0, volatility_pct * 0.6))
        high = close * (1 + intra_vol)
        low = close * (1 - intra_vol)
        open_p = price  # open = previous close

        # Volume: rough scale, randomised
        volume = rng.uniform(800, 2400) * (close / 50000)

        snap = MarketSnapshot(
            symbol=symbol,
            timestamp=ts,
            last_trade_price=Decimal(str(round(close, 2))),
            open_price=Decimal(str(round(open_p, 2))),
            high_price=Decimal(str(round(high, 2))),
            low_price=Decimal(str(round(low, 2))),
            close_price=Decimal(str(round(close, 2))),
            volume_24h=Decimal(str(round(volume, 4))),
        )
        snapshots.append(snap)

        price = close
        ts = ts + timedelta(hours=interval_hours)

    return snapshots


def snapshots_to_csv(
    snapshots: list[MarketSnapshot],
    filepath: str | Path,
) -> None:
    """
    Write MarketSnapshots to CSV file (for caching synthetic or fetched data).

    Args:
        snapshots: List of MarketSnapshots to save
        filepath:  Output path
    """
    filepath = Path(filepath)
    filepath.parent.mkdir(parents=True, exist_ok=True)

    with open(filepath, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=["timestamp", "open", "high", "low", "close", "volume"],
        )
        writer.writeheader()
        for snap in snapshots:
            writer.writerow({
                "timestamp": snap.timestamp.isoformat(),
                "open": str(snap.open_price or snap.last_trade_price),
                "high": str(snap.high_price or snap.last_trade_price),
                "low": str(snap.low_price or snap.last_trade_price),
                "close": str(snap.close_price or snap.last_trade_price),
                "volume": str(snap.volume_24h or "0"),
            })
