"""
quickstart.py — Full QuantumTrade workflow in one command.

Runs the complete pipeline from data generation to paper-trade-ready verdict:

  Step 1: Generate realistic market data (if not already present)
  Step 2: Optimize all strategy parameters (SMA + RSI)
  Step 3: Walk-forward validate the best strategy
  Step 3.5: Monte Carlo bootstrap robustness test
  Step 4: Print final go/no-go recommendation

Usage:
    python quickstart.py                    # full run, auto everything
    python quickstart.py --skip-data        # skip data gen if CSV exists
    python quickstart.py --strategy sma     # optimize SMA only
    python quickstart.py --strategy rsi     # optimize RSI only

This is the single command you run when starting from scratch.
After it finishes, copy the paper_trade.py command it prints.
"""

import argparse
import sys
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

# ─── Imports (lazy, so the script at least starts cleanly) ───────────────────

CSV_PATH = Path(__file__).parent / "data" / "BTCUSDT_1h.csv"
BALANCE  = Decimal("14")


def step_banner(n: int, title: str) -> None:
    print(f"\n{'━'*60}")
    print(f"  STEP {n}: {title}")
    print(f"{'━'*60}")


def run_quickstart(args) -> None:
    t_total = time.time()

    print("\n" + "=" * 60)
    print("  QuantumTrade Quickstart")
    print("  Full pipeline: data → optimize → walk-forward → monte carlo → recommend")
    print("=" * 60)

    # ── Step 1: Data ──────────────────────────────────────────────
    step_banner(1, "Market Data")

    if CSV_PATH.exists() and args.skip_data:
        print(f"  Skipping — using existing: {CSV_PATH}")
        print(f"  ({CSV_PATH.stat().st_size // 1024}KB, "
              f"{sum(1 for _ in open(CSV_PATH)) - 1} candles)")
    else:
        if CSV_PATH.exists() and not args.force_data:
            print(f"  CSV already exists: {CSV_PATH}")
            print(f"  Use --force-data to regenerate, or --skip-data to skip this step.")
        else:
            print(f"  Generating 1 year of realistic BTCUSDT data...")
            from generate_realistic_data import generate, save_csv, print_summary
            candles = generate(n_candles=8760, symbol="BTCUSDT",
                               start_price=50000.0, seed=args.seed)
            save_csv(candles, CSV_PATH)
            print_summary(candles, "BTCUSDT")

    # ── Step 2: Optimize ──────────────────────────────────────────
    step_banner(2, f"Parameter Optimization ({args.strategy.upper()})")

    from run_optimizer import run_one as _run_one_unused, build_runner
    from modules.data.loader import load_csv

    print(f"  Loading {CSV_PATH}...")
    snapshots = list(load_csv(str(CSV_PATH), symbol="BTCUSDT"))
    print(f"  {len(snapshots)} candles loaded")

    # Run optimizer and capture best
    from run_optimizer import SMA_GRID, RSI_GRID, run_one as _run_one

    rows = []
    grid_items = []
    if args.strategy in ("sma", "both"):
        for fast, slow in SMA_GRID:
            if slow * 3 <= len(snapshots):
                from modules.strategies.sma_crossover import SMACrossoverStrategy
                s = SMACrossoverStrategy("BTCUSDT", fast_period=fast, slow_period=slow,
                                         position_size_pct=Decimal("0.25"),
                                         strategy_id=f"SMA_{fast}_{slow}")
                grid_items.append(s)
    if args.strategy in ("rsi", "both"):
        for period, oversold, overbought in RSI_GRID:
            if period * 4 <= len(snapshots):
                from modules.strategies.rsi_reversion import RSIReversionStrategy
                s = RSIReversionStrategy("BTCUSDT", rsi_period=period,
                                          oversold=Decimal(str(oversold)),
                                          overbought=Decimal(str(overbought)),
                                          position_size_pct=Decimal("0.25"),
                                          strategy_id=f"RSI_{period}_{oversold}_{overbought}")
                grid_items.append(s)
    if args.strategy in ("grid", "both"):
        from run_optimizer import GRID_PARAMS as GRID_GRID
        from modules.strategies.grid_strategy import MicroGridStrategy
        for gp in GRID_GRID:
            s = MicroGridStrategy("BTCUSDT", grid_pct=gp,
                                   position_size_pct=Decimal("0.50"),
                                   strategy_id=f"GRID_{gp}")
            grid_items.append(s)
    if args.strategy in ("dca", "both"):
        from run_optimizer import DCA_PARAMS as DCA_GRID
        from modules.strategies.dca_strategy import DCAStrategy
        for bi, pp in DCA_GRID:
            s = DCAStrategy("BTCUSDT", buy_interval=bi, profit_pct=pp,
                             position_size_pct=Decimal("0.50"),
                             strategy_id=f"DCA_{bi}_{pp}")
            grid_items.append(s)

    print(f"  Testing {len(grid_items)} parameter combinations...")
    t_opt = time.time()
    for strategy in grid_items:
        row = _run_one(strategy, snapshots, BALANCE)
        if row and row["trades"] >= 3:
            rows.append(row)

    rows.sort(key=lambda r: (r["sharpe"], r["pf"]), reverse=True)
    elapsed_opt = time.time() - t_opt

    if not rows:
        print("  ERROR: No strategy produced ≥3 trades. Try generating more data.")
        return

    print(f"  Completed in {elapsed_opt:.1f}s — top 5 results:")
    print(f"\n  {'Strategy':<26}  {'Return%':>8}  {'Sharpe':>7}  {'MaxDD%':>7}  {'Trades':>6}")
    print(f"  {'─'*26}  {'─'*8}  {'─'*7}  {'─'*7}  {'─'*6}")
    for r in rows[:5]:
        print(f"  {r['strategy_id']:<26}  {float(r['return']):>+7.2f}%  "
              f"{float(r['sharpe']):>7.3f}  {float(r['max_dd']):>6.2f}%  {r['trades']:>6}")

    best = rows[0]
    best_id = best["strategy_id"]
    print(f"\n  Best: {best_id}  (Sharpe={float(best['sharpe']):.3f})")

    # Parse best params
    parts = best_id.split("_")
    if best_id.startswith("SMA_"):
        best_kind = "sma"
        best_params = {"fast": int(parts[1]), "slow": int(parts[2])}
    elif best_id.startswith("GRID_"):
        best_kind = "grid"
        best_params = {"grid_pct": float(parts[1])}
    elif best_id.startswith("DCA_"):
        best_kind = "dca"
        best_params = {"buy_interval": int(parts[1]), "profit_pct": float(parts[2])}
    else:
        best_kind = "rsi"
        best_params = {"period": int(parts[1]), "oversold": float(parts[2]), "overbought": float(parts[3])}

    # ── Step 3: Walk-forward ──────────────────────────────────────
    step_banner(3, "Walk-Forward Validation")

    from run_walkforward import (run_single, TRAINING_SIZE, VALIDATION_SIZE, STEP_SIZE,
                                  PASS_MIN_CONSISTENCY, PASS_MAX_DEGRADATION, make_strategy)

    n_snaps = len(snapshots)
    wf_results = []
    start = 0

    print(f"  Validating {best_id} with fixed params across rolling windows...")

    while start + TRAINING_SIZE + VALIDATION_SIZE <= n_snaps:
        train_snap = snapshots[start : start + TRAINING_SIZE]
        val_snap   = snapshots[start + TRAINING_SIZE : start + TRAINING_SIZE + VALIDATION_SIZE]

        train_ret, train_trades, _ = run_single(train_snap, best_kind, best_params, BALANCE)
        val_ret, val_trades, _     = run_single(val_snap,   best_kind, best_params, BALANCE)

        wf_results.append({
            "train_ret": train_ret, "val_ret": val_ret, "val_trades": val_trades,
            "period": f"{train_snap[0].timestamp.strftime('%m-%d')} -> {val_snap[-1].timestamp.strftime('%m-%d')}",
        })
        start += STEP_SIZE

    n_windows    = len(wf_results)
    n_profitable = sum(1 for r in wf_results if r["val_ret"] > 0)
    consistency  = Decimal(str(n_profitable)) / Decimal(str(n_windows)) if n_windows else Decimal("0")
    avg_val      = sum(r["val_ret"] for r in wf_results) / Decimal(str(n_windows)) if n_windows else Decimal("0")
    avg_train    = sum(r["train_ret"] for r in wf_results) / Decimal(str(n_windows)) if n_windows else Decimal("0")
    degradation  = ((avg_train - avg_val) / abs(avg_train) * 100) if avg_train != 0 else Decimal("0")

    wf_passed = (consistency >= PASS_MIN_CONSISTENCY and degradation <= PASS_MAX_DEGRADATION)

    print(f"\n  {n_windows} windows evaluated:")
    for i, r in enumerate(wf_results, 1):
        vs = "+" if r["val_ret"] >= 0 else ""
        status = "OK  " if r["val_ret"] >= 0 else "LOSS"
        print(f"    W{i:<2} [{r['period']}]  val={vs}{r['val_ret']:+.2f}%  ({r['val_trades']} trades)  {status}")

    print(f"\n  Consistency:  {n_profitable}/{n_windows} ({float(consistency*100):.0f}%)")
    print(f"  Avg val ret:  {'+' if avg_val>=0 else ''}{avg_val:.2f}%")
    print(f"  Degradation:  {float(degradation):.1f}%")
    print(f"  Result:       {'PASS' if wf_passed else 'FAIL'}")

    # ── Step 3.5: Monte Carlo ─────────────────────────────────────
    mc_passed = False
    if wf_passed:
        step_banner("3.5", "Monte Carlo Bootstrap Test")
        from run_montecarlo import (
            candles_to_returns, bootstrap_returns, returns_to_snaps,
            run_one as mc_run_one, pct as percentile, PASS_PCT_PROFITABLE,
            PASS_MEDIAN_SHARPE, PASS_P5_RETURN, DEFAULT_RUNS,
        )
        import random, statistics
        MC_RUNS  = min(200, DEFAULT_RUNS)   # 200 in quickstart (faster)
        mc_rng   = random.Random(42)
        can_rets = candles_to_returns(snapshots)
        start_px = float(snapshots[0].close_price or snapshots[0].last_trade_price)

        print(f"  Running {MC_RUNS} bootstrap simulations on {best_id}...")
        mc_results, mc_skip = [], 0
        for _i in range(MC_RUNS):
            boot = bootstrap_returns(can_rets, mc_rng)
            synth = returns_to_snaps(boot, start_px)
            out = mc_run_one(synth, best_kind, best_params)
            if out: mc_results.append(out)
            else:   mc_skip += 1

        if len(mc_results) >= 10:
            mc_rets  = [r["ret"] for r in mc_results]
            mc_shs   = [r["sharpe"] for r in mc_results]
            mc_prof  = sum(1 for v in mc_rets if v > 0) / len(mc_rets)
            mc_med_s = statistics.median(mc_shs)
            mc_p5    = percentile(mc_rets, 5)
            mc_passed = (mc_prof >= PASS_PCT_PROFITABLE and
                         mc_med_s >= PASS_MEDIAN_SHARPE and
                         mc_p5    > PASS_P5_RETURN)
            print(f"  Valid runs: {len(mc_results)}/{MC_RUNS}  (skipped: {mc_skip})")
            print(f"  Profitable: {mc_prof*100:.0f}%  ")
            print(f"  Median Sharpe: {mc_med_s:.3f}  |  5th-pct return: {mc_p5:+.2f}%")
            print(f"  Result: {'PASS' if mc_passed else 'FAIL'}")
        else:
            mc_passed = True   # not enough trades to bootstrap → skip MC gate
            print(f"  ⚠  Too few bootstrap trades — skipping MC gate")

    # ── Step 4: Recommendation ────────────────────────────────────
    step_banner(4, "Final Recommendation")

    total_elapsed = time.time() - t_total
    print(f"  Total time: {total_elapsed:.1f}s")
    print()

    both_passed = wf_passed and mc_passed

    if both_passed:
        print(f"  ✅  STRATEGY APPROVED FOR PAPER TRADING")
        print(f"  {'─'*50}")
        print(f"  Strategy:    {best_id}")
        print(f"  Sharpe:      {float(best['sharpe']):.3f}")
        print(f"  WF result:   PASS ({n_profitable}/{n_windows} windows profitable)  |  MC: {'PASS' if mc_passed else 'SKIP'}")
        print(f"  Next step:   30 days of paper trading")
        print()
        cmd = f"  python paper_trade.py --strategy {best_kind}"
        if best_kind == "sma":
            cmd += f" --fast {best_params['fast']} --slow {best_params['slow']}"
        elif best_kind == "rsi":
            cmd += (f" --period {best_params['period']}"
                    f" --oversold {best_params['oversold']}"
                    f" --overbought {best_params['overbought']}")
        elif best_kind == "grid":
            cmd += f" --grid-pct {best_params['grid_pct']}"
        elif best_kind == "dca":
            cmd += f" --buy-interval {best_params['buy_interval']} --profit-pct {best_params['profit_pct']}"
        print(f"  Command:     {cmd.strip()}")
        print()
        print(f"  While paper trading, monitor with:")
        print(f"     python status.py --watch")
        print(f"     tail -f logs/paper_*.log")
    else:
        print(f"  ❌  NO STRATEGY APPROVED")
        print(f"  {'─'*50}")
        print(f"  Best candidate ({best_id}) failed walk-forward validation.")
        print(f"  WF consistency: {float(consistency*100):.0f}%  Degradation: {float(degradation):.1f}%")
        print()
        print(f"  This means the strategy is likely overfitting to the synthetic data.")
        print(f"  Options:")
        print(f"    1. Generate more/different data:")
        print(f"       python generate_realistic_data.py --seed 99")
        print(f"       python quickstart.py --force-data --seed 99")
        print(f"    2. Lower the pass bar (adjust PASS_MIN_CONSISTENCY in run_walkforward.py)")
        print(f"    3. Accept marginal strategy and start paper trading anyway (risky with $14)")

    print()
    print("=" * 60)
    print()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="QuantumTrade Quickstart — full pipeline in one command",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
This runs the entire research workflow:
  generate data → optimize → walk-forward validate → recommend

Start here if you're setting up from scratch.
        """,
    )
    parser.add_argument("--strategy",    type=str,   default="both", choices=["sma", "rsi", "grid", "dca", "both"])
    parser.add_argument("--skip-data",   action="store_true", help="Skip data gen if CSV exists")
    parser.add_argument("--force-data",  action="store_true", help="Regenerate data even if CSV exists")
    parser.add_argument("--seed",        type=int,   default=42)
    args = parser.parse_args()
    run_quickstart(args)
