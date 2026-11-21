"""
run_optimizer.py — Multi-strategy parameter optimizer for QuantumTrade.

Sweeps SMA and RSI parameter grids, ranks every combination by Sharpe ratio,
and recommends the single best strategy/params to use for paper trading.

Usage:
    python run_optimizer.py                          # both strategies, realistic CSV
    python run_optimizer.py --strategy sma           # SMA only
    python run_optimizer.py --strategy rsi           # RSI only
    python run_optimizer.py --csv data/BTCUSDT_1h.csv --top 10
    python run_optimizer.py --min-trades 5           # stricter filter
"""

import argparse
import sys
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))

from core.analytics.performance_metrics import calculate_metrics
from core.backtest.backtest_runner import BacktestRunner
from core.events.event_bus import EventBus
from core.execution.execution_engine import ExecutionConfig, ExecutionEngine
from core.order.order_manager import OrderManager
from core.position.position_manager import PositionManager
from core.risk.risk_engine import RiskConfig, RiskEngine
from core.time.clock import SimulatedClock
from core.wallet.wallet import Wallet
from core.wallet.wallet_manager import WalletManager
from modules.data.loader import generate_synthetic_snapshots, load_csv
from modules.strategies.bollinger_reversion import BollingerReversionStrategy
from modules.strategies.macd_crossover import MACDCrossoverStrategy
from modules.strategies.dca_strategy import DCAStrategy
from modules.strategies.grid_strategy import MicroGridStrategy
from modules.strategies.rsi_reversion import RSIReversionStrategy
from modules.strategies.sma_crossover import SMACrossoverStrategy


# ─── Parameter grids ─────────────────────────────────────────────────────────

SMA_GRID = [
    (fast, slow)
    for fast in [5, 8, 10, 12, 15, 20]
    for slow in [20, 30, 40, 50, 60, 80]
    if fast < slow
]

RSI_GRID = [
    (period, oversold, overbought)
    for period in [7, 10, 14, 21]
    for oversold in [25, 30, 35]
    for overbought in [65, 70, 75]
]

MACD_GRID = [
    (fast, slow, signal)
    for fast  in [8, 12]
    for slow  in [21, 26]
    for signal in [7, 9]
    if fast < slow
]

BOLLINGER_GRID = [
    (period, std)
    for period in [10, 15, 20, 30]
    for std    in ["1.5", "2.0", "2.5"]
]

GRID_PARAMS = [
    Decimal("1.0"), Decimal("1.5"), Decimal("2.0"), Decimal("3.0"),
]

DCA_PARAMS = [
    (8,  Decimal("1.5")),
    (12, Decimal("2.0")),
    (24, Decimal("2.0")),
    (24, Decimal("3.0")),
    (48, Decimal("2.0")),
    (48, Decimal("3.0")),
]


# ─── BacktestRunner factory ───────────────────────────────────────────────────

def build_runner(strategy, initial_balance: Decimal) -> BacktestRunner:
    """Build a fresh BacktestRunner for a single strategy."""
    event_bus = EventBus()
    clock     = SimulatedClock(initial_time=datetime(2024, 1, 1, tzinfo=timezone.utc))
    wallet    = Wallet(balance=initial_balance)

    wm = WalletManager(wallet, event_bus, clock)
    pm = PositionManager(event_bus, clock)
    rm = RiskEngine(RiskConfig(
        max_position_size_pct=Decimal("0.50"),
        max_trades_per_day=50,
        min_notional=Decimal("5.50"),
    ))
    om = OrderManager(rm, event_bus, clock)
    ee = ExecutionEngine(event_bus, clock, ExecutionConfig(fill_policy="IMMEDIATE"))

    return BacktestRunner(
        strategy=strategy,
        order_manager=om,
        execution_engine=ee,
        wallet_manager=wm,
        position_manager=pm,
        event_bus=event_bus,
        clock=clock,
    )


# ─── Single-run helper ────────────────────────────────────────────────────────

def run_one(strategy, snapshots, initial_balance) -> dict | None:
    """Run one backtest. Returns row dict or None if runner errors."""
    try:
        runner = build_runner(strategy, initial_balance)
        bt     = runner.run(snapshots)
        m      = calculate_metrics(bt)
        sharpe = m.sharpe_ratio   if m.sharpe_ratio   is not None else Decimal("-99")
        pf     = m.profit_factor  if m.profit_factor  is not None else Decimal("0")
        wr     = m.win_rate_pct   if m.win_rate_pct   is not None else Decimal("0")
        return {
            "strategy_id": strategy.strategy_id,
            "return":      bt.return_pct,
            "trades":      bt.trades,
            "sharpe":      sharpe,
            "max_dd":      m.max_drawdown_pct,
            "win_rate":    wr,
            "pf":          pf,
        }
    except Exception:
        return None


# ─── Main optimizer ───────────────────────────────────────────────────────────

def run_optimizer(
    strategy_filter: str = "both",   # "sma" | "rsi" | "both"
    candles:         int | None = None,
    initial_balance: Decimal = Decimal("14"),
    csv_path:        str | None = None,
    seed:            int = 42,
    top_n:           int = 10,
    min_trades:      int = 3,
) -> None:
    print("\n" + "=" * 70)
    print("  QuantumTrade Multi-Strategy Parameter Optimizer")
    print("=" * 70)

    # ── Load data ─────────────────────────────────────────────────────────
    default_csv = Path(__file__).parent / "data" / "BTCUSDT_1h.csv"
    if csv_path:
        src = csv_path
    elif default_csv.exists():
        src = str(default_csv)
        print(f"  (using default: {default_csv})")
    else:
        src = None

    if src:
        print(f"\nLoading {src}...")
        snapshots = list(load_csv(src, symbol="BTCUSDT", limit=candles))
    else:
        n = candles or 2000
        print(f"\nGenerating {n} synthetic candles (seed={seed})...")
        snapshots = generate_synthetic_snapshots(
            n=n, symbol="BTCUSDT", start_price=Decimal("50000"), seed=seed,
        )

    print(f"Loaded {len(snapshots)} candles: "
          f"{snapshots[0].timestamp.strftime('%Y-%m-%d')} → "
          f"{snapshots[-1].timestamp.strftime('%Y-%m-%d')}")

    # ── Build run list ─────────────────────────────────────────────────────
    combos = []

    if strategy_filter in ("sma", "both"):
        valid_sma = [
            (f, s) for f, s in SMA_GRID
            if s * 3 <= len(snapshots)
        ]
        for fast, slow in valid_sma:
            combos.append(SMACrossoverStrategy(
                symbol="BTCUSDT",
                fast_period=fast,
                slow_period=slow,
                position_size_pct=Decimal("0.25"),
                strategy_id=f"SMA_{fast}_{slow}",
            ))

    if strategy_filter in ("rsi", "both"):
        for period, oversold, overbought in RSI_GRID:
            if period * 4 <= len(snapshots):
                combos.append(RSIReversionStrategy(
                    symbol="BTCUSDT",
                    rsi_period=period,
                    oversold=Decimal(str(oversold)),
                    overbought=Decimal(str(overbought)),
                    position_size_pct=Decimal("0.25"),
                    strategy_id=f"RSI_{period}_{oversold}_{overbought}",
                ))

    if strategy_filter in ("macd", "both"):
        for fast, slow, signal in MACD_GRID:
            if (slow + signal) * 3 <= len(snapshots):
                combos.append(MACDCrossoverStrategy(
                    symbol="BTCUSDT",
                    fast_period=fast,
                    slow_period=slow,
                    signal_period=signal,
                    position_size_pct=Decimal("0.25"),
                    strategy_id=f"MACD_{fast}_{slow}_{signal}",
                ))

    if strategy_filter in ("bollinger", "both"):
        for period, std in BOLLINGER_GRID:
            if period * 3 <= len(snapshots):
                combos.append(BollingerReversionStrategy(
                    symbol="BTCUSDT",
                    period=period,
                    std_multiplier=Decimal(std),
                    position_size_pct=Decimal("0.25"),
                    strategy_id=f"BB_{period}_{std}",
                ))

    if strategy_filter in ("grid", "both"):
        for grid_pct in GRID_PARAMS:
            combos.append(MicroGridStrategy(
                symbol="BTCUSDT",
                grid_pct=grid_pct,
                position_size_pct=Decimal("0.50"),
                strategy_id=f"GRID_{grid_pct}",
            ))

    if strategy_filter in ("dca", "both"):
        for interval, profit in DCA_PARAMS:
            combos.append(DCAStrategy(
                symbol="BTCUSDT",
                buy_interval=interval,
                profit_pct=profit,
                position_size_pct=Decimal("0.50"),
                strategy_id=f"DCA_{interval}_{profit}",
            ))

    strategy_label = {
        "sma": "SMA", "rsi": "RSI", "macd": "MACD",
        "bollinger": "Bollinger", "grid": "Grid", "dca": "DCA",
        "both": "SMA + RSI + MACD + Bollinger + Grid + DCA",
    }.get(strategy_filter, strategy_filter)
    print(f"\nSweeping {len(combos)} combinations ({strategy_label})...")

    # ── Run all ────────────────────────────────────────────────────────────
    t0   = time.time()
    rows = []
    skipped = 0

    for i, strategy in enumerate(combos, 1):
        row = run_one(strategy, snapshots, initial_balance)
        if row is None or row["trades"] < min_trades:
            skipped += 1
            continue
        rows.append(row)
        if i % 20 == 0:
            print(f"  ... {i}/{len(combos)} done")

    elapsed = time.time() - t0

    # ── Sort ───────────────────────────────────────────────────────────────
    rows.sort(key=lambda r: (r["sharpe"], r["pf"]), reverse=True)

    print(f"\nCompleted {len(combos)} runs in {elapsed:.1f}s  "
          f"({skipped} skipped — fewer than {min_trades} trades)")

    if not rows:
        print(f"\n⚠️  No combination produced ≥{min_trades} trades.")
        print("   Try --candles with a larger number or --min-trades 1")
        return

    # ── Print table ────────────────────────────────────────────────────────
    shown = min(top_n, len(rows))
    print(f"\n{'─'*78}")
    print(f"  TOP {shown} RESULTS  (ranked by Sharpe ratio)")
    print(f"{'─'*78}")
    print(f"  {'Rank':<4}  {'Strategy':<26}  {'Return%':>8}  "
          f"{'Trades':>6}  {'Sharpe':>7}  {'MaxDD%':>7}  {'WinRate':>7}  {'PF':>5}")
    print(f"  {'─'*4}  {'─'*26}  {'─'*8}  "
          f"{'─'*6}  {'─'*7}  {'─'*7}  {'─'*7}  {'─'*5}")

    for i, r in enumerate(rows[:shown], 1):
        marker = "  ◄ BEST" if i == 1 else ""
        print(
            f"  {i:<4}  {r['strategy_id']:<26}  "
            f"{float(r['return']):>+7.2f}%  "
            f"{r['trades']:>6}  "
            f"{float(r['sharpe']):>7.3f}  "
            f"{float(r['max_dd']):>6.2f}%  "
            f"{float(r['win_rate']):>6.1f}%  "
            f"{float(r['pf']):>5.2f}"
            f"{marker}"
        )
    print(f"{'─'*78}")

    # ── Recommendation ─────────────────────────────────────────────────────
    best = rows[0]
    sid  = best["strategy_id"]
    sharpe_f = float(best["sharpe"])

    print(f"\n  📋 RECOMMENDATION")
    print(f"  {'─'*40}")

    if sharpe_f <= 0:
        print(f"  ⚠️  Best Sharpe is {sharpe_f:.3f} — no strategy is profitable on this data.")
        print(f"     Consider: more data, different asset, or different strategy family.")
    else:
        print(f"  ✅ Best: {sid}")
        print(f"     Sharpe:       {sharpe_f:.3f}")
        print(f"     Return:       {float(best['return']):+.2f}%")
        print(f"     Max Drawdown: {float(best['max_dd']):.2f}%")
        print(f"     Trades:       {best['trades']}")
        print()

        # Build the command to paper trade or backtest with best params
        if sid.startswith("SMA_"):
            parts = sid.split("_")
            fast, slow = parts[1], parts[2]
            print(f"  To backtest:     python run_backtest.py --strategy sma --fast {fast} --slow {slow} --csv {src or 'data/BTCUSDT_1h.csv'}")
            print(f"  To paper trade:  python paper_trade.py --strategy sma --fast {fast} --slow {slow}")
            print(f"  To validate:     python run_walkforward.py --strategy sma --fast {fast} --slow {slow} --csv {src or 'data/BTCUSDT_1h.csv'}")
        elif sid.startswith("RSI_"):
            parts = sid.split("_")
            period, oversold, overbought = parts[1], parts[2], parts[3]
            print(f"  To backtest:     python run_backtest.py --strategy rsi --period {period} --oversold {oversold} --overbought {overbought} --csv {src or 'data/BTCUSDT_1h.csv'}")
            print(f"  To paper trade:  python paper_trade.py --strategy rsi --period {period} --oversold {oversold} --overbought {overbought}")
            print(f"  To validate:     python run_walkforward.py --strategy rsi --period {period} --oversold {oversold} --overbought {overbought} --csv {src or 'data/BTCUSDT_1h.csv'}")

    print("\n" + "=" * 70 + "\n")


# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="QuantumTrade Multi-Strategy Parameter Optimizer",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python run_optimizer.py                            # both strategies, auto CSV
  python run_optimizer.py --strategy sma             # SMA only
  python run_optimizer.py --strategy rsi             # RSI only
  python run_optimizer.py --top 15 --min-trades 5   # stricter filter
        """,
    )
    parser.add_argument("--strategy",   type=str,   default="both",
                        choices=["sma", "rsi", "macd", "bollinger", "grid", "dca", "both"])
    parser.add_argument("--candles",    type=int,   default=None,
                        help="Max candles to use (default: all from CSV)")
    parser.add_argument("--balance",    type=float, default=14.0)
    parser.add_argument("--csv",        type=str,   default=None)
    parser.add_argument("--seed",       type=int,   default=42)
    parser.add_argument("--top",        type=int,   default=10)
    parser.add_argument("--min-trades", type=int,   default=3)
    args = parser.parse_args()

    run_optimizer(
        strategy_filter = args.strategy,
        candles         = args.candles,
        initial_balance = Decimal(str(args.balance)),
        csv_path        = args.csv,
        seed            = args.seed,
        top_n           = args.top,
        min_trades      = args.min_trades,
    )
