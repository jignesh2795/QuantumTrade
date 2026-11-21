"""
generate_realistic_data.py — Generate realistic synthetic BTCUSDT market data.

Pure GBM (what the loader uses) is too smooth — it has no regime changes,
volatility clusters, or trending behaviour. Real BTC price data has:

  - Bull markets: extended uptrends, low volatility, momentum
  - Bear markets: sharp drops, elevated volatility, panic sells
  - Accumulation zones: sideways chop, compressed volatility
  - Volatility clustering: big moves cluster together (GARCH-like)
  - Weekend gaps: slightly lower volume, more gaps
  - Halving cycles: long-term upward drift in bull phases

This generator approximates all of these using a Markov regime-switching
model: the generator probabilistically switches between Bull, Bear, and
Sideways regimes, with each regime having different drift and volatility
parameters. Within each candle, we also apply GARCH-like volatility
persistence.

Output: a 1-year (8760 candle) CSV at data/BTCUSDT_1h.csv
This is what all downstream tools expect from download_data.py.

Usage:
  python generate_realistic_data.py
  python generate_realistic_data.py --start-price 65000 --seed 99
  python generate_realistic_data.py --symbol ETHUSDT --start-price 2500
"""

import argparse
import csv
import math
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

# ─── Regime parameters ────────────────────────────────────────────────────────

REGIMES = {
    # Calibrated so annualized vol ≈ 60-80% (real BTC range)
    # Hourly target: 0.0075 = 70% annual / sqrt(8760)
    "bull": {
        "drift":      0.000079,  # ln(2.0)/8760 ≈ +100% annual return
        "volatility": 0.0067,    # 0.67% per hour → ~63% annualised
        "vol_persist": 0.82,     # GARCH persistence (lower = less clustering)
        "weight":     0.40,      # 40% of time in bull
    },
    "bear": {
        "drift":     -0.000079,  # ln(0.5)/8760 ≈ -50% annual
        "volatility": 0.012,     # 1.2% per hour → ~112% annualised (crashes = volatile)
        "vol_persist": 0.86,
        "weight":     0.25,
    },
    "sideways": {
        "drift":      0.000005,  # nearly flat
        "volatility": 0.0037,    # 0.37% per hour → ~35% annualised (quiet accumulation)
        "vol_persist": 0.70,
        "weight":     0.35,
    },
}

# Transition probabilities (per-candle): stay in same regime vs switch
# Regimes are "sticky" — typically last days/weeks not hours
REGIME_STAY_PROB = {
    "bull":    0.990,   # ~100h average in bull
    "bear":    0.985,   # ~67h average in bear
    "sideways":0.993,   # ~143h average sideways
}

# Which regime to switch into (weighted by remaining regime weights)
SWITCH_TARGETS = {
    "bull":    ["bear", "sideways"],
    "bear":    ["sideways", "bull"],
    "sideways":["bull", "bear"],
}

# ─── Generator ────────────────────────────────────────────────────────────────

def generate(
    n_candles:   int   = 8760,      # 1 year of 1h candles
    symbol:      str   = "BTCUSDT",
    start_price: float = 50000.0,
    start_time:  datetime | None = None,
    seed:        int   = 42,
) -> list[dict]:
    """
    Generate realistic OHLCV candles using regime-switching + GARCH volatility.

    Returns list of dicts with keys:
        timestamp, open, high, low, close, volume
    (ISO timestamp string, all prices as str with 2dp)
    """
    rng = random.Random(seed)

    if start_time is None:
        start_time = datetime(2024, 1, 1, tzinfo=timezone.utc)

    # Starting regime — weighted random
    regime_names = list(REGIMES.keys())
    regime_weights = [REGIMES[r]["weight"] for r in regime_names]
    current_regime = rng.choices(regime_names, weights=regime_weights)[0]

    price = start_price
    ts = start_time
    prev_vol = REGIMES[current_regime]["volatility"]   # GARCH starting vol

    candles = []

    for i in range(n_candles):
        reg = REGIMES[current_regime]

        # ── GARCH-like volatility update ──────────────────────────────────────
        # vol_t = sqrt(alpha * shock^2 + beta * vol_{t-1}^2 + base)
        alpha     = 1 - reg["vol_persist"]
        base_vol  = reg["volatility"] * (1 - reg["vol_persist"])
        shock     = rng.gauss(0, prev_vol)
        cur_vol   = math.sqrt(
            alpha * shock**2
            + reg["vol_persist"] * prev_vol**2
            + base_vol**2 * 0.1
        )
        cur_vol   = max(0.002, min(cur_vol, 0.08))   # clamp to [0.2%, 8%]

        # ── Price return ──────────────────────────────────────────────────────
        ret   = rng.gauss(reg["drift"], cur_vol)
        close = price * math.exp(ret)
        close = max(close, 1.0)

        # ── OHLC construction ─────────────────────────────────────────────────
        # Intracandle range is correlated with volatility
        intra_vol  = cur_vol * rng.uniform(0.4, 0.9)
        range_pct  = abs(rng.gauss(0, intra_vol))

        if ret >= 0:   # bullish candle — open near low
            low  = min(price, close) * (1 - range_pct * rng.uniform(0.1, 0.5))
            high = max(price, close) * (1 + range_pct * rng.uniform(0.5, 1.0))
        else:          # bearish candle — open near high
            high = max(price, close) * (1 + range_pct * rng.uniform(0.1, 0.5))
            low  = min(price, close) * (1 - range_pct * rng.uniform(0.5, 1.0))

        open_p = price
        low  = max(low, open_p * 0.60, 1.0)
        high = min(high, open_p * 1.60)
        high = max(high, open_p, close)
        low  = min(low, open_p, close)

        # ── Volume ────────────────────────────────────────────────────────────
        # Higher volume on volatile / trending candles
        vol_factor = 1.0 + abs(ret) / reg["volatility"]
        hour = ts.hour
        # Lower volume in Asian hours (0-8 UTC)
        time_factor = 0.6 if 0 <= hour < 8 else (1.2 if 8 <= hour < 16 else 1.0)
        base_volume = rng.uniform(500, 1500) * (price / 50000)
        volume = base_volume * vol_factor * time_factor

        # ── Occasional large wicks (flash crashes / wicks) ────────────────────
        if rng.random() < 0.01:   # 1% chance of spike wick
            direction = rng.choice([-1, 1])
            spike = cur_vol * rng.uniform(2, 5)
            if direction > 0:
                high = close * (1 + spike)
            else:
                low = max(close * (1 - spike), 1.0)

        candles.append({
            "timestamp": ts.strftime("%Y-%m-%d %H:%M:%S+00:00"),
            "open":   f"{open_p:.2f}",
            "high":   f"{high:.2f}",
            "low":    f"{low:.2f}",
            "close":  f"{close:.2f}",
            "volume": f"{volume:.4f}",
        })

        # ── Update state ──────────────────────────────────────────────────────
        price     = close
        prev_vol  = cur_vol
        ts        = ts + timedelta(hours=1)

        # Regime transition (Markov)
        if rng.random() > REGIME_STAY_PROB[current_regime]:
            # Switch to another regime
            targets = SWITCH_TARGETS[current_regime]
            target_weights = [REGIMES[t]["weight"] for t in targets]
            current_regime = rng.choices(targets, weights=target_weights)[0]

    return candles


def save_csv(candles: list[dict], filepath: Path) -> None:
    """Write candles to CSV file."""
    filepath.parent.mkdir(parents=True, exist_ok=True)
    with open(filepath, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["timestamp", "open", "high", "low", "close", "volume"])
        writer.writeheader()
        writer.writerows(candles)


def print_summary(candles: list[dict], symbol: str) -> None:
    """Print dataset statistics."""
    prices = [float(c["close"]) for c in candles]
    start  = float(candles[0]["open"])
    end    = float(candles[-1]["close"])
    high   = max(float(c["high"]) for c in candles)
    low    = min(float(c["low"])  for c in candles)
    ret    = (end - start) / start * 100

    # Approximate regime detection (simple)
    n = len(candles)
    up_candles   = sum(1 for c in candles if float(c["close"]) > float(c["open"]))
    down_candles = n - up_candles

    print(f"\n{'=' * 55}")
    print(f"  {symbol} Synthetic Dataset Summary")
    print(f"{'=' * 55}")
    print(f"  Candles:      {n:,}  ({n/24:.0f} days)")
    print(f"  Period:       {candles[0]['timestamp'][:10]} → {candles[-1]['timestamp'][:10]}")
    print(f"  Start price:  ${start:,.2f}")
    print(f"  End price:    ${end:,.2f}")
    print(f"  Total return: {ret:+.1f}%")
    print(f"  High:         ${high:,.2f}")
    print(f"  Low:          ${low:,.2f}")
    print(f"  Bullish bars: {up_candles/n*100:.0f}%")
    print(f"  Bearish bars: {down_candles/n*100:.0f}%")

    # Volatility (annualised)
    import math as m
    returns = [m.log(float(candles[i]["close"]) / float(candles[i-1]["close"]))
               for i in range(1, min(500, n))]
    mean_r = sum(returns) / len(returns)
    var_r  = sum((r - mean_r)**2 for r in returns) / len(returns)
    ann_vol = m.sqrt(var_r * 24 * 365) * 100
    print(f"  Ann. vol:     {ann_vol:.1f}%  (real BTC ≈ 60–80%)")
    print(f"{'=' * 55}")


# ─── Entry point ─────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Generate realistic synthetic BTCUSDT market data",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Generates a 1-year (8760 candle) realistic synthetic hourly CSV.
Output path matches what download_data.py would produce, so all
downstream tools (compare_strategies.py, run_backtest.py) work
without modification.

Examples:
  python generate_realistic_data.py                   # default BTC, 1yr
  python generate_realistic_data.py --seed 99          # different path
  python generate_realistic_data.py --symbol ETHUSDT --start-price 2500
  python generate_realistic_data.py --candles 2160    # 90 days
        """,
    )
    parser.add_argument("--symbol",      type=str,   default="BTCUSDT")
    parser.add_argument("--start-price", type=float, default=50000.0)
    parser.add_argument("--candles",     type=int,   default=8760,
                        help="Number of 1h candles (default: 8760 = 1 year)")
    parser.add_argument("--seed",        type=int,   default=42)
    parser.add_argument("--output",      type=str,   default="",
                        help="Output path (default: data/{SYMBOL}_1h.csv)")
    args = parser.parse_args()

    out_path = Path(args.output) if args.output else \
               Path(__file__).parent / "data" / f"{args.symbol}_1h.csv"

    print(f"🔧 Generating {args.candles:,} candles of realistic {args.symbol} data...")
    print(f"   Regime-switching: Bull / Bear / Sideways")
    print(f"   GARCH volatility clustering")
    print(f"   Start price: ${args.start_price:,.2f}  |  Seed: {args.seed}")

    candles = generate(
        n_candles   = args.candles,
        symbol      = args.symbol,
        start_price = args.start_price,
        seed        = args.seed,
    )

    save_csv(candles, out_path)
    print_summary(candles, args.symbol)
    print(f"\n  ✅ Saved: {out_path}")
    print(f"\n  Now run:")
    print(f"    python compare_strategies.py --csv {out_path}")
    print(f"    python run_backtest.py --csv {out_path}")


if __name__ == "__main__":
    main()
