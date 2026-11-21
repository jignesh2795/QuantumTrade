"""
run_walkforward.py — Walk-forward validation to detect overfitting.

Walk-forward analysis is the critical step between "backtest looks good"
and "start paper trading". It repeatedly:
  1. Optimizes parameters on a TRAINING window
  2. Tests those exact parameters on the NEXT (unseen) VALIDATION window
  3. Rolls forward and repeats

If the strategy only works on the data it was trained on (overfitting),
validation windows will show poor or random performance. Only strategies
that perform consistently across multiple out-of-sample windows deserve
a paper trading trial.

Usage:
    # Validate specific SMA parameters
    python run_walkforward.py --strategy sma --fast 12 --slow 60

    # Validate specific RSI parameters
    python run_walkforward.py --strategy rsi --period 14 --oversold 30 --overbought 70

    # With real data
    python run_walkforward.py --strategy sma --fast 12 --slow 60 --csv data/BTCUSDT_1h.csv

    # Full optimization + walk-forward (slower but finds best params automatically)
    python run_walkforward.py --auto-optimize --csv data/BTCUSDT_1h.csv

Reading the output:
    - Training P&L:    how the strategy did on the window it was fitted to
    - Validation P&L:  how it did on completely unseen data (what matters)
    - Degradation:     how much worse validation was vs training (lower = better)
    - Consistency:     fraction of validation windows that were profitable
    - PASS/FAIL:       overall recommendation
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
from modules.strategies.dca_strategy import DCAStrategy
from modules.strategies.grid_strategy import MicroGridStrategy
from modules.strategies.rsi_reversion import RSIReversionStrategy
from modules.strategies.sma_crossover import SMACrossoverStrategy


# ─── Config ───────────────────────────────────────────────────────────────────

# Window sizes (in candles). With 1h data:
#   1500 training = ~62 days,  500 validation = ~21 days
TRAINING_SIZE   = 1500
VALIDATION_SIZE = 500
STEP_SIZE       = 500      # how far to roll forward each iteration
MIN_WINDOWS     = 3        # need at least this many windows for meaningful result
MIN_CANDLES     = TRAINING_SIZE + VALIDATION_SIZE

# Thresholds for PASS verdict
PASS_MIN_CONSISTENCY  = Decimal("0.50")   # ≥50% of validation windows profitable
PASS_MAX_DEGRADATION  = Decimal("80")     # validation can be ≤80% worse than training


# ─── Pipeline factory ─────────────────────────────────────────────────────────

def build_runner(strategy, initial_balance: Decimal) -> BacktestRunner:
    event_bus = EventBus()
    clock     = SimulatedClock(initial_time=datetime(2024, 1, 1, tzinfo=timezone.utc))
    wm = WalletManager(Wallet(balance=initial_balance), event_bus, clock)
    pm = PositionManager(event_bus, clock)
    om = OrderManager(RiskEngine(RiskConfig(
        max_position_size_pct=Decimal("0.50"),
        max_trades_per_day=50,
        min_notional=Decimal("5.50"),
    )), event_bus, clock)
    ee = ExecutionEngine(event_bus, clock, ExecutionConfig(fill_policy="IMMEDIATE"))
    return BacktestRunner(strategy=strategy, order_manager=om, execution_engine=ee,
                          wallet_manager=wm, position_manager=pm, event_bus=event_bus, clock=clock)


# ─── Strategy builder ─────────────────────────────────────────────────────────

def make_strategy(kind: str, params: dict) -> object:
    if kind == "sma":
        return SMACrossoverStrategy(
            symbol="BTCUSDT",
            fast_period=params["fast"],
            slow_period=params["slow"],
            position_size_pct=Decimal("0.25"),
            strategy_id=f"SMA_{params['fast']}_{params['slow']}",
        )
    if kind == "rsi":
        return RSIReversionStrategy(
            symbol="BTCUSDT",
            rsi_period=params["period"],
            oversold=Decimal(str(params["oversold"])),
            overbought=Decimal(str(params["overbought"])),
            position_size_pct=Decimal("0.25"),
            strategy_id=f"RSI_{params['period']}_{params['oversold']}_{params['overbought']}",
        )
    if kind == "grid":
        return MicroGridStrategy(
            symbol="BTCUSDT",
            grid_pct=Decimal(str(params.get("grid_pct", "1.0"))),
            position_size_pct=Decimal("0.50"),
            strategy_id=f"GRID_{params.get('grid_pct', 1.0)}",
        )
    if kind == "dca":
        return DCAStrategy(
            symbol="BTCUSDT",
            buy_interval=int(params.get("buy_interval", 24)),
            profit_pct=Decimal(str(params.get("profit_pct", "2.0"))),
            position_size_pct=Decimal("0.50"),
            strategy_id=f"DCA_{params.get('buy_interval', 24)}_{params.get('profit_pct', 2.0)}",
        )
    raise ValueError(f"Unknown strategy kind: {kind}")


def run_single(snapshots, kind, params, balance) -> tuple:
    """Run one backtest window. Returns (return_pct, trades, sharpe)."""
    strategy = make_strategy(kind, params)
    runner   = build_runner(strategy, balance)
    result   = runner.run(snapshots)
    metrics  = calculate_metrics(result)
    sharpe   = metrics.sharpe_ratio if metrics.sharpe_ratio is not None else Decimal("0")
    return result.return_pct, result.trades, sharpe


# ─── Optimizer (mini, for --auto-optimize) ────────────────────────────────────

SMA_GRID  = [(f, s) for f in [8,10,12,15,20] for s in [30,40,50,60,80] if f < s]
RSI_GRID  = [(p, os, ob) for p in [7,10,14] for os in [25,30,35] for ob in [65,70,75]]
GRID_GRID = [Decimal("1.0"), Decimal("1.5"), Decimal("2.0")]
DCA_GRID  = [(12, Decimal("2.0")), (24, Decimal("2.0")), (48, Decimal("2.0"))]


def find_best_params(snapshots, kind: str, balance: Decimal, min_trades=2) -> dict:
    """Find best parameters on a training window using grid search."""
    best_row = None
    best_sharpe = Decimal("-99")

    grid = SMA_GRID if kind == "sma" else RSI_GRID
    for combo in grid:
        if kind == "sma":
            params = {"fast": combo[0], "slow": combo[1]}
        else:
            params = {"period": combo[0], "oversold": combo[1], "overbought": combo[2]}

        try:
            ret, trades, sharpe = run_single(snapshots, kind, params, balance)
            if trades >= min_trades and sharpe > best_sharpe:
                best_sharpe = sharpe
                best_row = params
        except Exception:
            continue

    return best_row or ({"fast": 10, "slow": 30} if kind == "sma"
                        else {"period": 14, "oversold": 30, "overbought": 70})


# ─── Walk-forward ─────────────────────────────────────────────────────────────

def run_walkforward(args) -> None:
    kind = args.strategy

    # ── Load data ─────────────────────────────────────────────────
    if args.csv and Path(args.csv).exists():
        print(f"\nLoading {args.csv}...")
        snapshots = list(load_csv(args.csv, symbol="BTCUSDT"))
    else:
        n = 5000
        print(f"\nGenerating {n} synthetic candles (seed={args.seed})...")
        snapshots = generate_synthetic_snapshots(
            n=n, symbol="BTCUSDT", start_price=Decimal("50000"), seed=args.seed,
        )

    n_snaps = len(snapshots)
    balance = Decimal(str(args.balance))

    print(f"Loaded {n_snaps} candles: "
          f"{snapshots[0].timestamp.strftime('%Y-%m-%d')} -> "
          f"{snapshots[-1].timestamp.strftime('%Y-%m-%d')}")

    if n_snaps < MIN_CANDLES:
        print(f"\nERROR: Need at least {MIN_CANDLES} candles for walk-forward analysis.")
        print(f"  Current: {n_snaps}. Generate more data:")
        print(f"  python generate_realistic_data.py")
        return

    # ── Fixed vs auto params ──────────────────────────────────────
    auto_optimize = args.auto_optimize
    if not auto_optimize:
        if kind == "sma":
            fixed_params = {"fast": args.fast, "slow": args.slow}
        elif kind == "rsi":
            fixed_params = {"period": args.period, "oversold": args.oversold, "overbought": args.overbought}
        elif kind == "grid":
            fixed_params = {"grid_pct": getattr(args, "grid_pct", 1.0)}
        elif kind == "dca":
            fixed_params = {"buy_interval": getattr(args, "buy_interval", 24),
                            "profit_pct": getattr(args, "profit_pct", 2.0)}
        else:
            fixed_params = {}

    label = kind.upper()
    if not auto_optimize:
        if kind == "sma":
            label = f"SMA {fixed_params['fast']}/{fixed_params['slow']}"
        elif kind == "rsi":
            label = f"RSI {fixed_params['period']} ({fixed_params['oversold']}/{fixed_params['overbought']})"
        elif kind == "grid":
            label = f"Grid {fixed_params['grid_pct']}%"
        elif kind == "dca":
            label = f"DCA interval={fixed_params['buy_interval']} profit={fixed_params['profit_pct']}%"

    print(f"\n{'='*65}")
    print(f"  Walk-Forward Validation: {label}")
    print(f"{'='*65}")
    print(f"  Training window:   {TRAINING_SIZE} candles (~{TRAINING_SIZE//24} days)")
    print(f"  Validation window: {VALIDATION_SIZE} candles (~{VALIDATION_SIZE//24} days)")
    print(f"  Step size:         {STEP_SIZE} candles (~{STEP_SIZE//24} days)")
    print(f"  Mode:              {'Auto-optimize each training window' if auto_optimize else 'Fixed params'}")
    print(f"{'='*65}\n")

    # ── Slide windows ─────────────────────────────────────────────
    results = []
    start   = 0

    while start + TRAINING_SIZE + VALIDATION_SIZE <= n_snaps:
        train_snap = snapshots[start : start + TRAINING_SIZE]
        val_snap   = snapshots[start + TRAINING_SIZE : start + TRAINING_SIZE + VALIDATION_SIZE]
        w_num      = len(results) + 1

        if auto_optimize:
            params = find_best_params(train_snap, kind, balance)
        else:
            params = fixed_params

        # Training performance (in-sample)
        train_ret, train_trades, train_sharpe = run_single(train_snap, kind, params, balance)

        # Validation performance (out-of-sample — what matters)
        val_ret, val_trades, val_sharpe = run_single(val_snap, kind, params, balance)

        results.append({
            "window":        w_num,
            "train_start":   train_snap[0].timestamp.strftime("%Y-%m-%d"),
            "val_end":       val_snap[-1].timestamp.strftime("%Y-%m-%d"),
            "params":        params,
            "train_ret":     train_ret,
            "train_trades":  train_trades,
            "val_ret":       val_ret,
            "val_trades":    val_trades,
        })

        p_str = (f"fast={params['fast']}, slow={params['slow']}" if kind == "sma"
                 else f"period={params['period']}, {params['oversold']}/{params['overbought']}" if kind == "rsi"
                 else f"grid={params.get('grid_pct', '?')}%" if kind == "grid"
                 else f"interval={params.get('buy_interval','?')}, profit={params.get('profit_pct','?')}%")
        val_sign = "+" if val_ret >= 0 else ""
        train_sign = "+" if train_ret >= 0 else ""
        print(f"  Window {w_num}: [{train_snap[0].timestamp.strftime('%m-%d')} -> {val_snap[-1].timestamp.strftime('%m-%d')}]"
              f"  params=({p_str})")
        print(f"           Train: {train_sign}{train_ret:.2f}% ({train_trades} trades)  |"
              f"  Val: {val_sign}{val_ret:.2f}% ({val_trades} trades)")

        start += STEP_SIZE

    n_windows = len(results)
    if n_windows < MIN_WINDOWS:
        print(f"\n  Only {n_windows} window(s) — need {MIN_WINDOWS} for reliable analysis.")
        print(f"  Generate more data: python generate_realistic_data.py --candles 10000")
        return

    # ── Aggregate stats ───────────────────────────────────────────
    val_returns = [r["val_ret"] for r in results]
    train_returns = [r["train_ret"] for r in results]
    n_profitable = sum(1 for r in val_returns if r > 0)
    consistency  = Decimal(str(n_profitable)) / Decimal(str(n_windows))
    avg_val      = sum(val_returns, Decimal("0")) / Decimal(str(n_windows))
    avg_train    = sum(train_returns, Decimal("0")) / Decimal(str(n_windows))

    if avg_train != 0:
        degradation = (avg_train - avg_val) / abs(avg_train) * Decimal("100")
    else:
        degradation = Decimal("0")

    # ── Summary table ─────────────────────────────────────────────
    print(f"\n{'─'*65}")
    print(f"  WALK-FORWARD SUMMARY ({n_windows} windows)")
    print(f"{'─'*65}")

    sign_v = "+" if avg_val >= 0 else ""
    sign_t = "+" if avg_train >= 0 else ""
    print(f"  Avg training return:    {sign_t}{avg_train:.2f}%")
    print(f"  Avg validation return:  {sign_v}{avg_val:.2f}%")
    print(f"  Degradation:            {float(degradation):.1f}%  "
          f"(val vs train — lower is better)")
    print(f"  Profitable windows:     {n_profitable}/{n_windows} "
          f"({float(consistency*100):.0f}%)")

    # ── Per-window table ──────────────────────────────────────────
    print(f"\n  {'Win':<5} {'Period':<23} {'Train%':>8} {'Val%':>8} {'Trades':>7}  Status")
    print(f"  {'─'*5} {'─'*23} {'─'*8} {'─'*8} {'─'*7}  {'─'*6}")
    for r in results:
        status = "OK" if r["val_ret"] >= 0 else "LOSS"
        vs = "+" if r["val_ret"] >= 0 else ""
        ts = "+" if r["train_ret"] >= 0 else ""
        print(f"  {r['window']:<5} {r['train_start']+' -> '+r['val_end']:<23} "
              f"{ts}{r['train_ret']:>+7.2f}%  {vs}{r['val_ret']:>+7.2f}%  "
              f"{r['val_trades']:>6}  {status}")

    # ── Verdict ───────────────────────────────────────────────────
    passed = (consistency >= PASS_MIN_CONSISTENCY and degradation <= PASS_MAX_DEGRADATION)

    print(f"\n{'─'*65}")
    if passed:
        print(f"  RESULT: PASS")
        print(f"  Strategy performs consistently on out-of-sample data.")
        print(f"  Consistency {float(consistency*100):.0f}% >= {float(PASS_MIN_CONSISTENCY*100):.0f}%  |"
              f"  Degradation {float(degradation):.1f}% <= {float(PASS_MAX_DEGRADATION):.0f}%")
        print(f"\n  Ready for paper trading. Run:")
        cmd = f"  python paper_trade.py --strategy {kind}"
        p = results[-1]['params']
        if kind == "sma":
            cmd += f" --fast {p['fast']} --slow {p['slow']}"
        elif kind == "rsi":
            cmd += f" --period {p['period']} --oversold {p['oversold']} --overbought {p['overbought']}"
        elif kind == "grid":
            cmd += f" --grid-pct {p.get('grid_pct', 1.0)}"
        elif kind == "dca":
            cmd += f" --buy-interval {p.get('buy_interval', 24)} --profit-pct {p.get('profit_pct', 2.0)}"
        print(cmd)
    else:
        print(f"  RESULT: FAIL")
        reasons = []
        if consistency < PASS_MIN_CONSISTENCY:
            reasons.append(f"consistency {float(consistency*100):.0f}% < {float(PASS_MIN_CONSISTENCY*100):.0f}%")
        if degradation > PASS_MAX_DEGRADATION:
            reasons.append(f"degradation {float(degradation):.1f}% > {float(PASS_MAX_DEGRADATION):.0f}%")
        print(f"  Reasons: {', '.join(reasons)}")
        print(f"\n  Strategy is likely overfitting. Try:")
        print(f"  1. Different parameters: python run_optimizer.py --strategy {kind}")
        print(f"  2. Different strategy:   python run_optimizer.py --strategy both")
        print(f"  3. More data:            python generate_realistic_data.py --candles 15000")

    print(f"{'─'*65}\n")


# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="QuantumTrade Walk-Forward Validator",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python run_walkforward.py --strategy sma --fast 12 --slow 60
  python run_walkforward.py --strategy rsi --period 14 --oversold 30 --overbought 70
  python run_walkforward.py --auto-optimize --csv data/BTCUSDT_1h.csv
        """,
    )
    parser.add_argument("--strategy",      type=str,   default="sma",  choices=["sma", "rsi", "grid", "dca"])
    parser.add_argument("--fast",          type=int,   default=12)
    parser.add_argument("--slow",          type=int,   default=60)
    parser.add_argument("--period",        type=int,   default=14)
    parser.add_argument("--oversold",      type=float, default=30.0)
    parser.add_argument("--overbought",    type=float, default=70.0)
    parser.add_argument("--grid-pct",      type=float, default=1.0,    help="Grid spacing %% (default: 1.0)")
    parser.add_argument("--buy-interval",  type=int,   default=24,     help="DCA buy interval in candles (default: 24)")
    parser.add_argument("--profit-pct",    type=float, default=2.0,    help="DCA profit target %% (default: 2.0)")
    parser.add_argument("--balance",       type=float, default=14.0)
    parser.add_argument("--csv",           type=str,   default="data/BTCUSDT_1h.csv")
    parser.add_argument("--seed",          type=int,   default=42)
    parser.add_argument("--auto-optimize", action="store_true",
                        help="Optimize params on each training window (slower but more realistic)")
    args = parser.parse_args()
    run_walkforward(args)
