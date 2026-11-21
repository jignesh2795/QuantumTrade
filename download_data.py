"""
download_data.py — Download historical OHLCV data from Binance public API.

Uses Binance's free public data endpoint (no API key required).
Downloads kline (candlestick) data and saves as CSV files.

Usage:
    python download_data.py                    # BTC + ETH, 1 year, 1h candles
    python download_data.py --symbol BTCUSDT   # single symbol
    python download_data.py --interval 4h      # different timeframe
    python download_data.py --days 365         # how far back

Output:
    data/BTCUSDT_1h.csv
    data/ETHUSDT_1h.csv
    etc.

CSV format (Binance kline format):
    timestamp, open, high, low, close, volume, ...

This data can then be used in backtests:
    python run_backtest.py --csv data/BTCUSDT_1h.csv

IMPORTANT: Run this once, then run backtests offline. Real data = real results.
           Synthetic data (default) is only for development and testing.
"""

import csv
import sys
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.request import urlopen, Request
from _version import __version__
from urllib.error import URLError, HTTPError
import json
import argparse

# Output directory
DATA_DIR = Path(__file__).parent / "data"

# Binance public REST API — no key required for kline data
BINANCE_BASE = "https://api.binance.com/api/v3/klines"
BINANCE_TESTNET = "https://testnet.binance.vision/api/v3/klines"

# Valid intervals Binance supports
VALID_INTERVALS = {
    "1m", "3m", "5m", "15m", "30m",
    "1h", "2h", "4h", "6h", "8h", "12h",
    "1d", "3d", "1w",
}

# Max candles per API request (Binance limit)
MAX_LIMIT = 1000


def download_klines(
    symbol: str,
    interval: str,
    start_time: datetime,
    end_time: datetime,
    use_testnet: bool = False,
) -> list[dict]:
    """
    Download kline data from Binance in paginated batches.

    Args:
        symbol:       Trading pair (e.g., "BTCUSDT")
        interval:     Candle interval (e.g., "1h", "4h", "1d")
        start_time:   Start of data range (UTC)
        end_time:     End of data range (UTC)
        use_testnet:  Use Binance testnet instead of mainnet

    Returns:
        List of dicts with OHLCV data
    """
    base_url = BINANCE_TESTNET if use_testnet else BINANCE_BASE

    start_ms = int(start_time.timestamp() * 1000)
    end_ms = int(end_time.timestamp() * 1000)

    all_candles = []
    current_start = start_ms

    print(f"  Downloading {symbol} {interval} candles...", flush=True)

    while current_start < end_ms:
        url = (
            f"{base_url}"
            f"?symbol={symbol}"
            f"&interval={interval}"
            f"&startTime={current_start}"
            f"&endTime={end_ms}"
            f"&limit={MAX_LIMIT}"
        )

        try:
            req = Request(url, headers={"User-Agent": f"QuantumTrade/{__version__}"})
            with urlopen(req, timeout=30) as response:
                data = json.loads(response.read().decode())
        except HTTPError as e:
            if e.code == 429:
                print(f"  Rate limited — waiting 60s...")
                time.sleep(60)
                continue
            raise RuntimeError(f"Binance API error {e.code}: {e.reason}") from e
        except URLError as e:
            raise RuntimeError(
                f"Network error connecting to Binance: {e.reason}\n"
                f"Check internet connection and that Binance is accessible."
            ) from e

        if not data:
            break

        for row in data:
            # Binance kline format:
            # [open_time, open, high, low, close, volume, close_time,
            #  quote_volume, trades, taker_buy_base, taker_buy_quote, ignore]
            all_candles.append({
                "timestamp": row[0],           # open_time (ms)
                "open":  row[1],
                "high":  row[2],
                "low":   row[3],
                "close": row[4],
                "volume": row[5],
            })

        last_close_time = data[-1][6]  # close_time of last candle
        current_start = last_close_time + 1

        n = len(all_candles)
        dt = datetime.fromtimestamp(data[-1][0] / 1000, tz=timezone.utc)
        print(f"\r  {n} candles downloaded, up to {dt.strftime('%Y-%m-%d %H:%M')}...", end="", flush=True)

        if len(data) < MAX_LIMIT:
            break

        # Be polite to Binance's API
        time.sleep(0.2)

    print()  # newline after progress
    return all_candles


def save_csv(candles: list[dict], filepath: Path) -> None:
    """Save kline data to CSV file."""
    filepath.parent.mkdir(parents=True, exist_ok=True)

    with open(filepath, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=["timestamp", "open", "high", "low", "close", "volume"],
        )
        writer.writeheader()

        for candle in candles:
            # Convert ms timestamp to ISO string
            ts_ms = candle["timestamp"]
            if isinstance(ts_ms, int):
                dt = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
                ts_str = dt.isoformat()
            else:
                ts_str = str(ts_ms)

            writer.writerow({
                "timestamp": ts_str,
                "open":   candle["open"],
                "high":   candle["high"],
                "low":    candle["low"],
                "close":  candle["close"],
                "volume": candle["volume"],
            })

    print(f"  Saved {len(candles)} candles to {filepath}")


def download_symbol(
    symbol: str,
    interval: str,
    days: int,
    use_testnet: bool = False,
) -> Path:
    """
    Download data for one symbol and save to CSV.

    Returns:
        Path to the saved CSV file
    """
    end_time = datetime.now(tz=timezone.utc)
    start_time = end_time - timedelta(days=days)

    print(f"\nDownloading {symbol} {interval} ({days} days: "
          f"{start_time.strftime('%Y-%m-%d')} → {end_time.strftime('%Y-%m-%d')})")

    candles = download_klines(
        symbol=symbol,
        interval=interval,
        start_time=start_time,
        end_time=end_time,
        use_testnet=use_testnet,
    )

    if not candles:
        print(f"  WARNING: No data returned for {symbol}")
        return None

    filepath = DATA_DIR / f"{symbol}_{interval}.csv"
    save_csv(candles, filepath)

    return filepath


def main():
    parser = argparse.ArgumentParser(
        description="Download historical OHLCV data from Binance",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python download_data.py                         # BTC+ETH, 1y, 1h
  python download_data.py --symbol BTCUSDT        # BTC only
  python download_data.py --interval 4h --days 90 # shorter timeframe
  python download_data.py --symbols BTCUSDT ETHUSDT BNBUSDT

After downloading:
  python run_backtest.py --csv data/BTCUSDT_1h.csv
  python compare_strategies.py --csv data/BTCUSDT_1h.csv
""",
    )
    parser.add_argument(
        "--symbol", type=str, default=None,
        help="Single trading pair (default: downloads BTC + ETH)",
    )
    parser.add_argument(
        "--symbols", nargs="+", default=None,
        help="Multiple trading pairs",
    )
    parser.add_argument(
        "--interval", type=str, default="1h",
        choices=sorted(VALID_INTERVALS),
        help="Candle interval (default: 1h)",
    )
    parser.add_argument(
        "--days", type=int, default=365,
        help="How many days of history to download (default: 365)",
    )
    parser.add_argument(
        "--testnet", action="store_true",
        help="Use Binance testnet (limited data)",
    )
    args = parser.parse_args()

    # Determine symbols to download
    if args.symbols:
        symbols = args.symbols
    elif args.symbol:
        symbols = [args.symbol]
    else:
        symbols = ["BTCUSDT", "ETHUSDT"]

    print("=" * 60)
    print("  QuantumTrade Historical Data Downloader")
    print("=" * 60)
    print(f"  Symbols:  {', '.join(symbols)}")
    print(f"  Interval: {args.interval}")
    print(f"  History:  {args.days} days")
    print(f"  Output:   {DATA_DIR}/")
    print("=" * 60)

    downloaded = []
    failed = []

    for symbol in symbols:
        try:
            path = download_symbol(
                symbol=symbol,
                interval=args.interval,
                days=args.days,
                use_testnet=args.testnet,
            )
            if path:
                downloaded.append(str(path))
        except RuntimeError as e:
            print(f"  ERROR: {e}")
            failed.append(symbol)
        except KeyboardInterrupt:
            print("\n\nInterrupted by user.")
            break

    print("\n" + "=" * 60)
    if downloaded:
        print(f"  ✅ Downloaded: {len(downloaded)} file(s)")
        for p in downloaded:
            print(f"     {p}")
    if failed:
        print(f"  ❌ Failed: {', '.join(failed)}")

    print()
    print("  Next steps:")
    if downloaded:
        example = downloaded[0]
        print(f"    python run_backtest.py --csv {example}")
        print(f"    python compare_strategies.py --csv {example}")
    print("=" * 60 + "\n")


if __name__ == "__main__":
    main()
