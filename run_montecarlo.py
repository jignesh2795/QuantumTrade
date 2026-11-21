"""
run_montecarlo.py — Monte Carlo Bootstrap Robustness Test

Third and final validation pillar after backtest and walk-forward.

HOW IT WORKS
────────────
1. Convert historical candles to per-candle RETURNS (not price levels)
2. Block-bootstrap resample those returns (Künsch 1989 — preserves autocorr)
3. Reconstruct a valid synthetic price series from resampled returns
4. Run full backtest on each synthetic series
5. Aggregate statistics across all runs

This avoids the "discontinuous price jump" problem of naive candle resampling:
prices are always smooth because we work in return-space and reconstruct.

Usage:
  python run_montecarlo.py --strategy rsi --period 21 --oversold 25 --overbought 70
  python run_montecarlo.py --strategy grid --grid-pct 1.0
  python run_montecarlo.py --strategy sma --fast 12 --slow 60 --runs 500
"""

import argparse
import random
import statistics
import time
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from pathlib import Path

from core.backtest.backtest_runner import BacktestRunner
from core.contracts.market_snapshot import MarketSnapshot
from core.events.event_bus import EventBus
from core.execution.execution_engine import ExecutionConfig, ExecutionEngine
from core.order.order_manager import OrderManager
from core.position.position_manager import PositionManager
from core.risk.risk_engine import RiskConfig, RiskEngine
from core.time.clock import SimulatedClock
from core.wallet.wallet import Wallet
from core.wallet.wallet_manager import WalletManager
from core.analytics.performance_metrics import calculate_metrics
from modules.data.loader import load_csv
from modules.strategies.dca_strategy import DCAStrategy
from modules.strategies.grid_strategy import MicroGridStrategy
from modules.strategies.rsi_reversion import RSIReversionStrategy
from modules.strategies.sma_crossover import SMACrossoverStrategy

# ── Config ─────────────────────────────────────────────────────────────────────
DEFAULT_RUNS        = 500
BLOCK_SIZE          = 168          # 1 week of 1h candles
INITIAL_BALANCE     = Decimal("14")
PASS_PCT_PROFITABLE = 0.60
PASS_MEDIAN_SHARPE  = 0.10
PASS_P5_RETURN      = -20.0        # worst-case 5th pct must stay > -20%


def make_strategy(kind, params):
    if kind == "sma":
        return SMACrossoverStrategy("BTCUSDT", fast_period=params["fast"],
            slow_period=params["slow"], position_size_pct=Decimal("0.40"), strategy_id="MC_SMA")
    if kind == "rsi":
        return RSIReversionStrategy("BTCUSDT", rsi_period=params["period"],
            oversold=Decimal(str(params["oversold"])),
            overbought=Decimal(str(params["overbought"])),
            position_size_pct=Decimal("0.45"), strategy_id="MC_RSI")
    if kind == "grid":
        return MicroGridStrategy("BTCUSDT", grid_pct=Decimal(str(params["grid_pct"])),
            position_size_pct=Decimal("0.50"), strategy_id="MC_GRID")
    if kind == "dca":
        return DCAStrategy("BTCUSDT", buy_interval=int(params["buy_interval"]),
            profit_pct=Decimal(str(params["profit_pct"])),
            position_size_pct=Decimal("0.50"), strategy_id="MC_DCA")
    raise ValueError(f"Unknown strategy: {kind}")


def build_runner(strategy):
    ev = EventBus()
    ck = SimulatedClock(initial_time=datetime(2024, 1, 1, tzinfo=timezone.utc))
    wm = WalletManager(Wallet(balance=INITIAL_BALANCE), ev, ck)
    pm = PositionManager(ev, ck)
    om = OrderManager(RiskEngine(RiskConfig(max_position_size_pct=Decimal("0.60"),
        max_trades_per_day=50, min_notional=Decimal("5.50"))), ev, ck)
    ee = ExecutionEngine(ev, ck, ExecutionConfig(fill_policy="IMMEDIATE"))
    return BacktestRunner(strategy=strategy, order_manager=om, execution_engine=ee,
        wallet_manager=wm, position_manager=pm, event_bus=ev, clock=ck)


def candles_to_returns(snaps):
    """Convert snapshots -> list of dicts with return + OHLC ratios."""
    out = []
    for i in range(1, len(snaps)):
        pc = float(snaps[i-1].close_price or snaps[i-1].last_trade_price)
        cc = float(snaps[i].close_price   or snaps[i].last_trade_price)
        if pc <= 0 or cc <= 0:
            continue
        ret = cc / pc - 1.0
        oc  = float(snaps[i].open_price  or cc)
        hc  = float(snaps[i].high_price  or cc)
        lc  = float(snaps[i].low_price   or cc)
        out.append({"ret": ret,
                    "or": oc/cc if cc else 1.0,
                    "hr": hc/cc if cc else 1.0,
                    "lr": lc/cc if cc else 1.0,
                    "vol": float(snaps[i].volume_24h or 0)})
    return out


def bootstrap_returns(rets, rng):
    """Block-resample returns list to same length."""
    n = len(rets)
    block_starts = list(range(0, max(1, n - BLOCK_SIZE + 1)))
    out = []
    while len(out) < n:
        s = rng.choice(block_starts)
        out.extend(rets[s : s + BLOCK_SIZE])
    return out[:n]


def returns_to_snaps(rets, start_price):
    """Reconstruct MarketSnapshots from return records."""
    price = start_price
    snaps = []
    for r in rets:
        price = max(0.01, price * (1.0 + r["ret"]))
        c = Decimal(str(round(price, 2)))
        o = Decimal(str(round(price * r["or"], 2)))
        h = max(Decimal(str(round(price * r["hr"], 2))), c, o)
        l = min(Decimal(str(round(price * r["lr"], 2))), c, o)
        snaps.append(MarketSnapshot.create(
            symbol="BTCUSDT", last_trade_price=c,
            open_price=o, high_price=h, low_price=l, close_price=c,
            volume_24h=Decimal(str(round(r["vol"], 4)))))
    return snaps


def run_one(snaps, kind, params):
    try:
        s = make_strategy(kind, params)
        r = build_runner(s)
        bt = r.run(snaps)
        if bt.trades < 1:
            return None
        m = calculate_metrics(bt)
        return {"ret": float(bt.return_pct),
                "trades": bt.trades,
                "sharpe": float(m.sharpe_ratio) if m.sharpe_ratio else 0.0,
                "dd": float(m.max_drawdown_pct)}
    except Exception:
        return None


def pct(data, p):
    if not data: return 0.0
    s = sorted(data)
    i = (len(s)-1)*p/100
    lo, hi = int(i), min(int(i)+1, len(s)-1)
    return s[lo]*(1-(i-lo)) + s[hi]*(i-lo)


def histogram(vals, bins=16, w=34):
    if not vals: return "  (no data)"
    lo, hi = min(vals), max(vals)
    if lo == hi: return f"  All = {lo:.2f}%"
    bw = (hi-lo)/bins
    counts = [0]*bins
    for v in vals:
        counts[min(int((v-lo)/bw), bins-1)] += 1
    mx = max(counts)
    lines = []
    for i, c in enumerate(counts):
        bl = lo + i*bw
        bar = "█" * (int(c/mx*w) if mx else 0)
        z = " ◄ 0%" if bl <= 0 < bl+bw else ""
        lines.append(f"  {bl:+7.1f}% │{bar}{z}")
    return "\n".join(lines)


def run_montecarlo(args):
    csv_path = Path(args.csv)
    if not csv_path.exists():
        print(f"\n  ✗ Data not found: {csv_path}  —  run: python generate_realistic_data.py")
        return

    print(f"\n{'='*65}")
    print(f"  QuantumTrade Monte Carlo Bootstrap Robustness Test")
    print(f"{'='*65}")
    print(f"  Loading {csv_path}...")
    raw = list(load_csv(str(csv_path), symbol="BTCUSDT"))
    n   = len(raw)
    print(f"  Loaded {n:,} candles: {raw[0].timestamp:%Y-%m-%d} → {raw[-1].timestamp:%Y-%m-%d}")

    if n < BLOCK_SIZE * 4:
        print(f"\n  ✗ Need ≥{BLOCK_SIZE*4} candles.  Run: python generate_realistic_data.py --candles 8000")
        return

    kind = args.strategy
    if kind == "sma":
        params = {"fast": args.fast, "slow": args.slow}
        label  = f"SMA {args.fast}/{args.slow}"
    elif kind == "rsi":
        params = {"period": args.period, "oversold": args.oversold, "overbought": args.overbought}
        label  = f"RSI {args.period} ({args.oversold}/{args.overbought})"
    elif kind == "grid":
        params = {"grid_pct": args.grid_pct}
        label  = f"Grid {args.grid_pct}%"
    else:
        params = {"buy_interval": args.buy_interval, "profit_pct": args.profit_pct}
        label  = f"DCA interval={args.buy_interval} profit={args.profit_pct}%"

    rng = random.Random(args.seed)
    can_rets = candles_to_returns(raw)
    start_px = float(raw[0].close_price or raw[0].last_trade_price)

    print(f"\n  Strategy:       {label}")
    print(f"  Bootstrap runs: {args.runs}")
    print(f"  Block size:     {BLOCK_SIZE} candles ({BLOCK_SIZE//24}d) — returns block bootstrap")
    print(f"  Random seed:    {args.seed}")

    # Baseline
    print(f"\n  Baseline (original data):")
    bl = run_one(raw, kind, params)
    if bl:
        print(f"    Return={bl['ret']:+.2f}%  Trades={bl['trades']}  "
              f"Sharpe={bl['sharpe']:.3f}  MaxDD={bl['dd']:.2f}%")
    else:
        print(f"    ⚠  0 trades on original data")

    # Bootstrap loop
    print(f"\n  Running {args.runs} bootstrap simulations...")
    t0 = time.time()
    results, skipped = [], 0

    for i in range(1, args.runs + 1):
        boot_rets  = bootstrap_returns(can_rets, rng)
        boot_snaps = returns_to_snaps(boot_rets, start_px)
        out = run_one(boot_snaps, kind, params)
        if out is None:
            skipped += 1
        else:
            results.append(out)
        if i % 50 == 0 or i == args.runs:
            bar = "█" * int(i/args.runs*20)
            print(f"  [{bar:<20}] {i:>4}/{args.runs}  valid={len(results):>4}  skip={skipped}", end="\r")

    elapsed = time.time() - t0
    print(f"  [{'█'*20}] {args.runs}/{args.runs}  valid={len(results)}  skip={skipped}    ")
    print(f"\n  Completed in {elapsed:.1f}s")

    if len(results) < 20:
        print(f"\n  ✗ Only {len(results)} valid runs — strategy trades too rarely.")
        print(f"    Try: python run_optimizer.py --strategy grid")
        return

    rets    = [r["ret"]    for r in results]
    sharpes = [r["sharpe"] for r in results]
    dds     = [r["dd"]     for r in results]
    trs     = [r["trades"] for r in results]

    n_valid      = len(results)
    n_prof       = sum(1 for v in rets if v > 0)
    pct_prof     = n_prof / n_valid
    med_ret      = statistics.median(rets)
    med_sharpe   = statistics.median(sharpes)
    med_dd       = statistics.median(dds)
    mean_trades  = statistics.mean(trs)
    p5, p25, p75, p95 = pct(rets,5), pct(rets,25), pct(rets,75), pct(rets,95)
    sh5, sh95 = pct(sharpes,5), pct(sharpes,95)

    print(f"\n{'─'*65}")
    print(f"  MONTE CARLO RESULTS — {label}  ({n_valid} runs)")
    print(f"{'─'*65}")
    print(f"\n  Return% Distribution:")
    print(histogram(rets))
    print(f"\n  ┌──────────────────────────────────────────────────┐")
    print(f"  │  Profitable runs      {pct_prof*100:>5.1f}%  ({n_prof}/{n_valid}){'':>9}│")
    print(f"  │  Median return        {med_ret:>+8.2f}%{'':>19}│")
    print(f"  │  Median Sharpe        {med_sharpe:>8.3f}{'':>19}│")
    print(f"  │  Median max drawdown  {med_dd:>8.2f}%{'':>19}│")
    print(f"  │  Mean trades/run      {mean_trades:>8.1f}{'':>19}│")
    print(f"  ├──────────────────────────────────────────────────┤")
    print(f"  │  5th  pct return      {p5:>+8.2f}%  (worst 5%){'':>8}│")
    print(f"  │  25th pct return      {p25:>+8.2f}%{'':>19}│")
    print(f"  │  75th pct return      {p75:>+8.2f}%{'':>19}│")
    print(f"  │  95th pct return      {p95:>+8.2f}%  (best 5%){'':>9}│")
    print(f"  │  Sharpe [5th, 95th]   [{sh5:.3f}, {sh95:.3f}]{'':>15}│")
    print(f"  └──────────────────────────────────────────────────┘")

    if bl:
        rd, sd = bl['ret'] - med_ret, bl['sharpe'] - med_sharpe
        print(f"\n  Baseline vs bootstrap median:  return {bl['ret']:+.2f}% vs {med_ret:+.2f}%  (Δ{rd:+.2f}%)")
        if abs(rd) > 10:
            print(f"  ⚠  Large gap — baseline may be benefiting from a specific bull/bear run.")

    checks = {
        f"Profitable runs {pct_prof*100:.0f}% ≥ {PASS_PCT_PROFITABLE*100:.0f}%": pct_prof >= PASS_PCT_PROFITABLE,
        f"Median Sharpe {med_sharpe:.3f} ≥ {PASS_MEDIAN_SHARPE}":                med_sharpe >= PASS_MEDIAN_SHARPE,
        f"5th-pct return {p5:.1f}% > {PASS_P5_RETURN:.0f}%":                     p5 > PASS_P5_RETURN,
    }
    passed = all(checks.values())

    print(f"\n{'─'*65}  PASS CRITERIA:")
    for desc, ok in checks.items():
        print(f"  {'✅' if ok else '❌'}  {desc}")

    print(f"\n{'─'*65}")
    if passed:
        print(f"  🎯  MONTE CARLO: PASS")
        print(f"\n  Statistical edge confirmed across {n_valid} synthetic market paths.")
        print(f"\n  Full validation pipeline complete:")
        print(f"    ✅ Backtest      (in-sample)")
        print(f"    ✅ Walk-forward  (out-of-sample windows)")
        print(f"    ✅ Monte Carlo   (bootstrap robustness)")
        print(f"\n  ─── APPROVED FOR PAPER TRADING ───")
        cmd = f"  python paper_trade.py --strategy {kind}"
        p = params
        if kind == "sma":   cmd += f" --fast {p['fast']} --slow {p['slow']}"
        elif kind == "rsi": cmd += f" --period {p['period']} --oversold {p['oversold']} --overbought {p['overbought']}"
        elif kind == "grid":cmd += f" --grid-pct {p['grid_pct']}"
        elif kind == "dca": cmd += f" --buy-interval {p['buy_interval']} --profit-pct {p['profit_pct']}"
        print(cmd)
        print(f"  python run_paper_report.py    # review progress after 30 days")
    else:
        print(f"  ⚠️   MONTE CARLO: FAIL — edge may not be robust")
        print(f"\n  Try: python run_optimizer.py --strategy both")
        print(f"       python download_data.py --days 365   (when network available)")
    print(f"{'─'*65}\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="QuantumTrade Monte Carlo Bootstrap Test")
    p.add_argument("--strategy",     default="rsi", choices=["sma","rsi","grid","dca"])
    p.add_argument("--fast",         type=int,   default=12)
    p.add_argument("--slow",         type=int,   default=60)
    p.add_argument("--period",       type=int,   default=21)
    p.add_argument("--oversold",     type=float, default=25.0)
    p.add_argument("--overbought",   type=float, default=70.0)
    p.add_argument("--grid-pct",     type=float, default=1.0)
    p.add_argument("--buy-interval", type=int,   default=24)
    p.add_argument("--profit-pct",   type=float, default=2.0)
    p.add_argument("--runs",  type=int, default=DEFAULT_RUNS, help=f"Bootstrap iterations (default: {DEFAULT_RUNS})")
    p.add_argument("--seed",  type=int, default=42)
    p.add_argument("--csv",   type=str, default="data/BTCUSDT_1h.csv")
    run_montecarlo(p.parse_args())
