"""
compare_strategies.py — Compare multiple strategies on the same synthetic data.

Usage:
    python compare_strategies.py
    python compare_strategies.py --candles 1000 --seed 99
    python compare_strategies.py --csv path/to/data.csv

What this does:
    1. Generates synthetic OHLCV data (or loads CSV)
    2. Runs each strategy through a fresh pipeline
    3. Compares performance metrics side by side
    4. Recommends the best strategy for current conditions

Output:
    A ranked table showing Sharpe, drawdown, win rate, P&L for each strategy.
"""

import argparse
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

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
from modules.strategies.candlestick_strategy import CandlestickPatternStrategy
from modules.strategies.cci_strategy import CCIStrategy
from modules.strategies.chart_pattern_strategy import ChartPatternStrategy
from modules.strategies.donchian_breakout import DonchianBreakoutStrategy
from modules.strategies.ema_crossover import EMACrossoverStrategy
from modules.strategies.hma_crossover import HMACrossoverStrategy
from modules.strategies.macd_crossover import MACDCrossoverStrategy
from modules.strategies.no_trade import NoTradeStrategy
from modules.strategies.rsi_reversion import RSIReversionStrategy
from modules.strategies.sma_crossover import SMACrossoverStrategy
from modules.strategies.stochastic_strategy import StochasticStrategy
from modules.strategies.supertrend_strategy import SupertrendStrategy
from modules.strategies.vwap_reversion import VWAPReversionStrategy
from modules.strategies.zscore_reversion import ZScoreMeanReversionStrategy


def build_fresh_pipeline(initial_balance: Decimal, strategy):
    """Wire a fresh pipeline for a single strategy backtest."""
    event_bus = EventBus()
    clock = SimulatedClock(initial_time=datetime(2024, 1, 1, tzinfo=timezone.utc))

    wallet = Wallet(balance=initial_balance)
    wallet_manager = WalletManager(wallet, event_bus, clock)
    position_manager = PositionManager(event_bus, clock)

    risk_config = RiskConfig(
        max_position_size_pct=Decimal("0.55"),
        max_trades_per_day=10,
        min_notional=Decimal("5.50"),
    )
    risk_engine = RiskEngine(risk_config)
    order_manager = OrderManager(risk_engine, event_bus, clock)
    exec_engine = ExecutionEngine(event_bus, clock, ExecutionConfig(fill_policy="IMMEDIATE"))

    runner = BacktestRunner(
        strategy=strategy,
        order_manager=order_manager,
        execution_engine=exec_engine,
        wallet_manager=wallet_manager,
        position_manager=position_manager,
        event_bus=event_bus,
        clock=clock,
    )
    return runner



def build_strategies(symbol: str = "BTCUSDT") -> list:
    """Return the full list of candidate strategies for comparison."""
    return [
        # ── Trend-Following: Moving Average Crossovers ─────────────────────
        SMACrossoverStrategy(symbol=symbol, fast_period=10, slow_period=30, strategy_id="SMA_10_30"),
        SMACrossoverStrategy(symbol=symbol, fast_period=5, slow_period=20, strategy_id="SMA_5_20"),
        SMACrossoverStrategy(symbol=symbol, fast_period=20, slow_period=50, strategy_id="SMA_20_50"),
        EMACrossoverStrategy(symbol=symbol, fast_period=9, slow_period=21, strategy_id="EMA_9_21"),
        EMACrossoverStrategy(symbol=symbol, fast_period=12, slow_period=26, strategy_id="EMA_12_26"),
        HMACrossoverStrategy(symbol=symbol, fast_period=9, slow_period=21, strategy_id="HMA_9_21"),
        HMACrossoverStrategy(symbol=symbol, fast_period=16, slow_period=36, strategy_id="HMA_16_36"),
        # ── Trend-Following: Momentum ──────────────────────────────────────
        MACDCrossoverStrategy(symbol=symbol, fast_period=12, slow_period=26, signal_period=9, strategy_id="MACD_12_26_9"),
        MACDCrossoverStrategy(symbol=symbol, fast_period=8, slow_period=21, signal_period=5, strategy_id="MACD_8_21_5"),
        SupertrendStrategy(symbol=symbol, period=10, multiplier=Decimal("3"), strategy_id="SUPERTREND_10_3"),
        SupertrendStrategy(symbol=symbol, period=7, multiplier=Decimal("2"), strategy_id="SUPERTREND_7_2"),
        CCIStrategy(symbol=symbol, period=20, threshold=Decimal("100"), mode="momentum", strategy_id="CCI_20_MOM"),
        DonchianBreakoutStrategy(symbol=symbol, entry_period=20, exit_period=10, strategy_id="DONCHIAN_20_10"),
        # ── Mean Reversion ─────────────────────────────────────────────────
        BollingerReversionStrategy(symbol=symbol, period=20, std_multiplier=Decimal("2.0"), strategy_id="BB_20_2"),
        BollingerReversionStrategy(symbol=symbol, period=20, std_multiplier=Decimal("1.5"), strategy_id="BB_20_1.5"),
        RSIReversionStrategy(symbol=symbol, rsi_period=14, oversold=Decimal("30"), overbought=Decimal("70"), strategy_id="RSI_14_30_70"),
        RSIReversionStrategy(symbol=symbol, rsi_period=7, oversold=Decimal("25"), overbought=Decimal("75"), strategy_id="RSI_7_25_75"),
        StochasticStrategy(symbol=symbol, k_period=14, d_period=3, oversold=Decimal("20"), overbought=Decimal("80"), strategy_id="STOCH_14_3"),
        CCIStrategy(symbol=symbol, period=20, threshold=Decimal("100"), mode="reversion", strategy_id="CCI_20_REV"),
        ZScoreMeanReversionStrategy(symbol=symbol, period=20, strategy_id="ZSCORE_20"),
        ZScoreMeanReversionStrategy(symbol=symbol, period=30, strategy_id="ZSCORE_30"),
        VWAPReversionStrategy(symbol=symbol, band_pct=Decimal("0.015"), strategy_id="VWAP_1.5pct"),
        # ── Pattern-Based ──────────────────────────────────────────────────
        CandlestickPatternStrategy(symbol=symbol, lookback=5, buy_threshold=4, strategy_id="CANDLE_5_4"),
        CandlestickPatternStrategy(symbol=symbol, lookback=3, buy_threshold=3, strategy_id="CANDLE_3_3"),
        ChartPatternStrategy(symbol=symbol, history_bars=50, min_strength=2, strategy_id="CHART_50_2"),
        ChartPatternStrategy(symbol=symbol, history_bars=30, min_strength=2, strategy_id="CHART_30_2"),
        # ── Baseline ───────────────────────────────────────────────────────
        NoTradeStrategy(symbol=symbol, strategy_id="HOLD_CASH"),
    ]

def run_comparison(
    candles: int = 500,
    initial_balance: Decimal = Decimal("14"),
    seed: int = 42,
    csv_path: str | None = None,
) -> None:
    print("\n" + "=" * 70)
    print("  QuantumTrade Strategy Comparison")
    print("=" * 70)
    print(f"  Balance: ${initial_balance} USDT  |  Candles: {candles}  |  ", end="")
    print(f"Data: {'CSV' if csv_path else f'Synthetic seed={seed}'}")
    print("=" * 70)

    # Load data once — all strategies see identical conditions
    if csv_path:
        print(f"\nLoading {csv_path}...")
        snapshots = list(load_csv(csv_path, symbol="BTCUSDT", limit=candles))
    else:
        print(f"\nGenerating {candles} synthetic hourly candles (seed={seed})...")
        snapshots = generate_synthetic_snapshots(
            n=candles,
            symbol="BTCUSDT",
            start_price=Decimal("50000"),
            trend_pct=0.00015,
            volatility_pct=0.011,
            seed=seed,
        )

    date_range = (
        f"{snapshots[0].timestamp.strftime('%Y-%m-%d')} → "
        f"{snapshots[-1].timestamp.strftime('%Y-%m-%d')}"
    )
    print(f"Loaded {len(snapshots)} candles: {date_range}")

    # Define all candidate strategies
    strategies = build_strategies("BTCUSDT")

    print(f"\nRunning {len(strategies)} strategies...\n")

    results = []
    for strategy in strategies:
        runner = build_fresh_pipeline(initial_balance, strategy)
        result = runner.run(snapshots)
        metrics = calculate_metrics(result)

        sharpe = metrics.sharpe_ratio
        win_rate = metrics.win_rate_pct
        pf = metrics.profit_factor

        results.append({
            "name": strategy.strategy_id,
            "return_pct": result.return_pct,
            "pnl": result.total_pnl,
            "trades": result.trades,
            "max_dd": metrics.max_drawdown_pct,
            "sharpe": sharpe,
            "win_rate": win_rate,
            "profit_factor": pf,
            "end_balance": result.end_balance,
        })

    # Sort by Sharpe ratio (risk-adjusted return) descending
    results.sort(key=lambda r: (r["sharpe"] or Decimal("-999")), reverse=True)

    # ── Print comparison table ────────────────────────────────────────────────
    col_w = [18, 9, 9, 8, 9, 8, 9, 8]
    headers = ["Strategy", "Return%", "P&L($)", "Trades", "MaxDD%", "Sharpe", "WinRate", "ProfitF"]

    sep = "  " + "─" * (sum(col_w) + len(col_w) * 2)
    header_row = "  " + "  ".join(h.ljust(w) for h, w in zip(headers, col_w))

    print(sep)
    print(header_row)
    print(sep)

    best_name = results[0]["name"]

    for r in results:
        sharpe_s = f"{r['sharpe']:.3f}" if r["sharpe"] is not None else "N/A"
        wr_s = f"{r['win_rate']:.1f}%" if r["win_rate"] is not None else "N/A"
        pf_s = f"{r['profit_factor']:.2f}" if r["profit_factor"] is not None else "N/A"
        marker = "◄ BEST" if r["name"] == best_name and r["trades"] > 0 else ""

        row = "  " + "  ".join([
            r["name"].ljust(col_w[0]),
            f"{r['return_pct']:+.2f}%".ljust(col_w[1]),
            f"{r['pnl']:+.4f}".ljust(col_w[2]),
            str(r["trades"]).ljust(col_w[3]),
            f"{r['max_dd']:.2f}%".ljust(col_w[4]),
            sharpe_s.ljust(col_w[5]),
            wr_s.ljust(col_w[6]),
            pf_s.ljust(col_w[7]),
        ])
        print(row + ("  " + marker if marker else ""))

    print(sep)

    # ── Recommendation ────────────────────────────────────────────────────────
    best = results[0]
    print(f"\n  📊 RECOMMENDATION (by Sharpe ratio on this synthetic dataset)")
    print(f"  ─────────────────────────────────────────────────────────────")

    if best["trades"] == 0:
        print(f"  ⚠️  No strategy traded successfully — check data length or parameters.")
    elif best["return_pct"] <= Decimal("0"):
        print(f"  ⚠️  Best strategy ({best['name']}) returned {best['return_pct']:+.2f}%.")
        print(f"     All strategies are losing on this data. Consider holding cash")
        print(f"     or switching to real historical data to validate.")
    else:
        print(f"  ✅ Best: {best['name']}")
        print(f"     Return: {best['return_pct']:+.2f}%  |  Sharpe: {best['sharpe']:.3f}  |  "
              f"MaxDD: {best['max_dd']:.2f}%  |  Trades: {best['trades']}")
        print()
        print(f"  ⚠️  WARNING: Synthetic data does not equal real market performance.")
        print(f"     Run with --csv real_data.csv for a meaningful backtest.")
        print(f"     Always paper trade before committing real capital.")

    print()
    print(f"  💡 To run the best strategy as a full backtest:")
    if best["name"].startswith("SMA"):
        parts = best["name"].split("_")
        print(f"     python run_backtest.py --fast {parts[1]} --slow {parts[2]}")
    print()
    print("=" * 70 + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="QuantumTrade Strategy Comparison")
    parser.add_argument("--candles", type=int, default=None, help="Number of candles (default: all if --csv, 500 if synthetic)")
    parser.add_argument("--balance", type=float, default=14.0, help="Starting balance USDT")
    parser.add_argument("--seed", type=int, default=42, help="Random seed for synthetic data")
    parser.add_argument("--csv", type=str, default=None, help="Path to CSV file")
    args = parser.parse_args()

    default_candles = None if args.csv else 500
    candles = args.candles if args.candles is not None else default_candles
    run_comparison(
        candles=candles,
        initial_balance=Decimal(str(args.balance)),
        seed=args.seed,
        csv_path=args.csv,
    )
