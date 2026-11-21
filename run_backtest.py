"""
run_backtest.py — End-to-end backtest runner for QuantumTrade.

Supports all 6 strategies: sma, rsi, macd, bollinger, grid, dca.

Usage:
    python run_backtest.py --strategy sma --fast 12 --slow 60
    python run_backtest.py --strategy rsi --period 21 --oversold 25 --overbought 70
    python run_backtest.py --strategy macd --fast 12 --slow 26 --signal 9
    python run_backtest.py --strategy bollinger --period 20 --std 2.0
    python run_backtest.py --strategy grid --grid-pct 1.0
    python run_backtest.py --strategy dca --buy-interval 24 --profit-pct 2.0
"""

import argparse
import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from modules.backtesting.data_handler import DataHandler
from modules.backtesting.engine import BacktestEngine
from modules.backtesting.results_analyzer import ResultsAnalyzer
from modules.backtesting.reality_checks import RealityChecker


def build_strategy(args):
    """Build strategy from args. Returns (strategy, label)."""
    symbol = "BTCUSDT"
    pos = Decimal("0.25")
    pos_large = Decimal("0.50")

    if args.strategy == "sma":
        from modules.strategies.sma_crossover import SMACrossoverStrategy
        s = SMACrossoverStrategy(
            symbol=symbol, fast_period=args.fast, slow_period=args.slow,
            position_size_pct=pos, strategy_id=f"SMA_{args.fast}_{args.slow}",
        )
        return s, f"SMA Crossover  fast={args.fast}  slow={args.slow}"

    if args.strategy == "rsi":
        from modules.strategies.rsi_reversion import RSIReversionStrategy
        s = RSIReversionStrategy(
            symbol=symbol, rsi_period=args.period,
            oversold=Decimal(str(args.oversold)), overbought=Decimal(str(args.overbought)),
            position_size_pct=pos, strategy_id=f"RSI_{args.period}_{args.oversold}_{args.overbought}",
        )
        return s, f"RSI  period={args.period}  os={args.oversold}  ob={args.overbought}"

    if args.strategy == "macd":
        from modules.strategies.macd_crossover import MACDCrossoverStrategy
        s = MACDCrossoverStrategy(
            symbol=symbol, fast_period=args.fast, slow_period=args.slow,
            signal_period=args.signal, position_size_pct=pos,
            strategy_id=f"MACD_{args.fast}_{args.slow}_{args.signal}",
        )
        return s, f"MACD  fast={args.fast}  slow={args.slow}  signal={args.signal}"

    if args.strategy == "bollinger":
        from modules.strategies.bollinger_reversion import BollingerReversionStrategy
        s = BollingerReversionStrategy(
            symbol=symbol, period=args.period,
            std_multiplier=Decimal(str(args.std)), position_size_pct=pos,
            strategy_id=f"BB_{args.period}_{args.std}",
        )
        return s, f"Bollinger  period={args.period}  std={args.std}"

    if args.strategy == "grid":
        from modules.strategies.grid_strategy import MicroGridStrategy
        s = MicroGridStrategy(
            symbol=symbol, grid_pct=Decimal(str(args.grid_pct)),
            position_size_pct=pos_large, strategy_id=f"GRID_{args.grid_pct}",
        )
        return s, f"Grid  spacing={args.grid_pct}%"

    if args.strategy == "dca":
        from modules.strategies.dca_strategy import DCAStrategy
        s = DCAStrategy(
            symbol=symbol, buy_interval=args.buy_interval,
            profit_pct=Decimal(str(args.profit_pct)),
            position_size_pct=pos_large,
            strategy_id=f"DCA_{args.buy_interval}_{args.profit_pct}",
        )
        return s, f"DCA  interval={args.buy_interval}  profit={args.profit_pct}%"

    raise ValueError(f"Unknown strategy: {args.strategy}")


def next_step_cmd(args) -> str:
    """Build the walk-forward follow-up command."""
    base = f"python run_walkforward.py --strategy {args.strategy}"
    if args.strategy == "sma":
        return base + f" --fast {args.fast} --slow {args.slow}"
    if args.strategy == "rsi":
        return (base + f" --period {args.period}"
                f" --oversold {args.oversold} --overbought {args.overbought}")
    if args.strategy == "macd":
        return base + f" --fast {args.fast} --slow {args.slow} --signal {args.signal}"
    if args.strategy == "bollinger":
        return base + f" --period {args.period} --std {args.std}"
    if args.strategy == "grid":
        return base + f" --grid-pct {args.grid_pct}"
    if args.strategy == "dca":
        return base + f" --buy-interval {args.buy_interval} --profit-pct {args.profit_pct}"
    return base


def run_backtest(args) -> None:
    strategy, label = build_strategy(args)

    print("\n" + "=" * 62)
    print("  QuantumTrade Backtest")
    print("=" * 62)
    print(f"  Strategy:  {label}")
    print(f"  Balance:   ${args.balance} USDT")

    handler = DataHandler()

    csv_path = Path(args.csv) if args.csv else None
    if csv_path and csv_path.exists():
        print(f"  Data:      {csv_path}")
        print("=" * 62)
        print(f"\nLoading {csv_path}...")
        snapshots = handler.load(str(csv_path), limit=args.candles)
    else:
        n = args.candles or 500
        print(f"  Data:      Synthetic ({n} candles, seed={args.seed})")
        print("=" * 62)
        print(f"\nGenerating {n} synthetic hourly candles...")
        snapshots = handler.generate_synthetic(n=n, seed=args.seed)

    print(f"Loaded {len(snapshots):,} candles: "
          f"{snapshots[0].timestamp.strftime('%Y-%m-%d')} -> "
          f"{snapshots[-1].timestamp.strftime('%Y-%m-%d')}")

    # Run
    engine = BacktestEngine(initial_balance=Decimal(str(args.balance)))
    print("\nRunning backtest...")
    result = engine.run(snapshots, strategy)

    # Print rich summary
    analyzer = ResultsAnalyzer(initial_balance=args.balance)
    print()
    print(analyzer.summarise(result))

    # Equity range
    if result.equity_curve:
        stats = analyzer.equity_stats(result)
        calmar = stats.get("calmar")
        if calmar:
            print(f"\n  Calmar Ratio:     {calmar:.3f}")
        recovery = stats.get("recovery_factor")
        if recovery:
            print(f"  Recovery Factor:  {recovery:.3f}")

    # Reality checks
    print()
    checker = RealityChecker()
    reality = checker.run(result)
    if not reality.all_passed:
        print(reality.summary())
    else:
        print(f"  ✔ All reality checks passed ({len(reality.checks)} checks)")

    # Trade log (brief)
    fills_actual = [f for f in result.fills
                    if str(f.get("side", "")).upper() in ("BUY", "SELL")]
    if fills_actual:
        print(f"\n  Trade Log (first {min(10, len(fills_actual))} of {len(fills_actual)} fills):")
        print(f"  {'Side':<6}  {'Qty':<10}  {'Price':>12}")
        print(f"  {'─'*6}  {'─'*10}  {'─'*12}")
        for f in fills_actual[:10]:
            side  = f.get("side", "?")
            qty   = f.get("filled_quantity", "?")
            price = f.get("price", "?")
            try:
                price_str = f"${float(price):>10,.2f}"
            except Exception:
                price_str = str(price)
            print(f"  {str(side):<6}  {str(qty):<10}  {price_str}")
        if len(fills_actual) > 10:
            print(f"  ... and {len(fills_actual) - 10} more")

    print("\n" + "=" * 62)
    if result.trades == 0:
        print("  ⚠  No trades executed")
        print("  Try: python run_optimizer.py to find better params")
    elif result.return_pct < Decimal("-50"):
        print("  ⚠  Lost >50% — review parameters")
    elif result.return_pct > 0:
        print(f"  ✔  Positive return")
        print(f"\n  Next: validate with walk-forward →")
        print(f"        {next_step_cmd(args)}")
    else:
        print("  Backtest complete (negative return)")
        print(f"\n  Try optimisation → python run_optimizer.py --strategy {args.strategy}")
    print("=" * 62 + "\n")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(
        description="QuantumTrade Backtest Runner",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python run_backtest.py --strategy sma --fast 12 --slow 60
  python run_backtest.py --strategy rsi --period 21 --oversold 25 --overbought 70
  python run_backtest.py --strategy grid --grid-pct 1.0
  python run_backtest.py --strategy dca --buy-interval 24 --profit-pct 2.0
        """,
    )
    parser.add_argument("--strategy",      type=str,   default="sma",
                        choices=["sma", "rsi", "macd", "bollinger", "grid", "dca"])
    parser.add_argument("--fast",          type=int,   default=12)
    parser.add_argument("--slow",          type=int,   default=60)
    parser.add_argument("--signal",        type=int,   default=9,   help="MACD signal period")
    parser.add_argument("--std",           type=float, default=2.0, help="Bollinger std multiplier")
    parser.add_argument("--period",        type=int,   default=14)
    parser.add_argument("--oversold",      type=float, default=30.0)
    parser.add_argument("--overbought",    type=float, default=70.0)
    parser.add_argument("--grid-pct",      type=float, default=1.0, help="Grid spacing %%")
    parser.add_argument("--buy-interval",  type=int,   default=24,  help="DCA buy interval (candles)")
    parser.add_argument("--profit-pct",    type=float, default=2.0, help="DCA profit target %%")
    parser.add_argument("--candles",       type=int,   default=None,help="Max candles to load")
    parser.add_argument("--balance",       type=float, default=14.0)
    parser.add_argument("--csv",           type=str,   default="data/BTCUSDT_1h.csv")
    parser.add_argument("--seed",          type=int,   default=42)
    args = parser.parse_args()
    run_backtest(args)
