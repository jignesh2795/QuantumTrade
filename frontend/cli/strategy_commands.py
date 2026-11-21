"""
strategy_commands.py — CLI commands for strategy management.

Commands:
  qt strategy list              Show all available strategies with descriptions
  qt strategy backtest          Run a backtest for a strategy
  qt strategy optimize          Run parameter optimisation
  qt strategy compare           Compare two strategies head-to-head
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import click

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from frontend.cli.display import (
    BOLD, CYAN, DIM, GREEN, RED, RESET, YELLOW,
    Table, bold, cyan, dim, done_msg, error_msg, green,
    info_msg, pct_col, panel, red, section, success_msg, warn_msg,
)

ROOT = Path(__file__).parent.parent.parent

# ── Strategy registry ─────────────────────────────────────────────────────────

STRATEGIES = {
    "sma": {
        "name":        "SMA Crossover",
        "class":       "SMACrossoverStrategy",
        "description": "Buy when fast SMA crosses above slow SMA, sell on cross below.",
        "params": {
            "fast":  ("int",   12,   "Fast SMA period"),
            "slow":  ("int",   60,   "Slow SMA period"),
        },
        "best_for":    "Trending markets.  Low trade frequency.",
        "risk":        "Low",
    },
    "rsi": {
        "name":        "RSI Reversion",
        "class":       "RSIReversionStrategy",
        "description": "Buy on oversold RSI signal, sell on overbought. Mean-reversion approach.",
        "params": {
            "period":     ("int",   14,   "RSI calculation period"),
            "oversold":   ("float", 30.0, "Oversold threshold (buy trigger)"),
            "overbought": ("float", 70.0, "Overbought threshold (sell trigger)"),
        },
        "best_for":    "Range-bound markets.  Moderate frequency.",
        "risk":        "Medium",
    },
    "macd": {
        "name":        "MACD Crossover",
        "class":       "MACDCrossoverStrategy",
        "description": "Buy/sell on MACD line crossing the signal line. Momentum-based.",
        "params": {
            "fast":   ("int", 12, "Fast EMA period"),
            "slow":   ("int", 26, "Slow EMA period"),
            "signal": ("int", 9,  "Signal line period"),
        },
        "best_for":    "Trending or momentum markets.",
        "risk":        "Medium",
    },
    "bollinger": {
        "name":        "Bollinger Reversion",
        "class":       "BollingerReversionStrategy",
        "description": "Buy at lower band, sell at upper band. Statistical mean-reversion.",
        "params": {
            "period":  ("int",   20,  "Bollinger period"),
            "std_dev": ("float", 2.0, "Standard deviation multiplier"),
        },
        "best_for":    "Range-bound or low-volatility markets.",
        "risk":        "Medium",
    },
    "grid": {
        "name":        "Micro Grid",
        "class":       "MicroGridStrategy",
        "description": "Places buy/sell orders at fixed % intervals. Profits from oscillation.",
        "params": {
            "grid_pct": ("float", 1.0, "Grid spacing percentage"),
        },
        "best_for":    "Sideways/oscillating markets.  High frequency.",
        "risk":        "Medium-High",
    },
    "dca": {
        "name":        "Dollar-Cost Average",
        "class":       "DCAStrategy",
        "description": "Buy on a fixed schedule, sell when profit target is reached.",
        "params": {
            "buy_interval": ("int",   24,  "Candles between buys"),
            "profit_pct":   ("float", 2.0, "Profit target % to trigger sell"),
        },
        "best_for":    "Any market.  Reduces timing risk by averaging in.",
        "risk":        "Low",
    },
}

RISK_COLOURS = {"Low": GREEN, "Medium": YELLOW, "Medium-High": YELLOW, "High": RED}


# ── Commands ──────────────────────────────────────────────────────────────────

@click.group("strategy")
def strategy_group():
    """Manage and evaluate trading strategies."""


@strategy_group.command("list")
@click.option("--verbose", "-v", is_flag=True, help="Show full parameter details")
def strategy_list(verbose: bool):
    """List all available strategies with descriptions."""
    print(section("Available Strategies"))
    print()

    if verbose:
        for key, info in STRATEGIES.items():
            risk_col = RISK_COLOURS.get(info["risk"], "")
            lines = []
            lines.append(f"  {bold(info['name'])}  {DIM}({info['class']}){RESET}")
            lines.append(f"  {info['description']}")
            lines.append(f"  Best for:  {info['best_for']}")
            lines.append(f"  Risk:      {risk_col}{info['risk']}{RESET}")
            lines.append("")
            lines.append(f"  {bold('Parameters:')}")
            for pname, (ptype, default, pdesc) in info["params"].items():
                lines.append(f"    --{pname:<16} {dim(ptype):<14}  default={default}   {dim(pdesc)}")
            lines.append(f"\n  {DIM}Run: qt strategy backtest --strategy {key}{RESET}")
            print(panel(key.upper(), "\n".join(lines), colour=CYAN))
            print()
    else:
        t = Table("Key", "Name", "Description", "Risk", "Params")
        for key, info in STRATEGIES.items():
            risk_col = RISK_COLOURS.get(info["risk"], "")
            risk_str = f"{risk_col}{info['risk']}{RESET}"
            desc = info["description"][:55] + "…" if len(info["description"]) > 55 else info["description"]
            param_names = ", ".join(f"--{p}" for p in info["params"])
            t.add_row(bold(key), info["name"], desc, risk_str, dim(param_names))
        print(t.render())
        print()
        info_msg("Use  qt strategy list --verbose  for full parameter details.")
    print()


@strategy_group.command("backtest")
@click.option("--strategy", "-s", required=True,
              type=click.Choice(list(STRATEGIES)), help="Strategy to test")
@click.option("--fast",         type=int,   default=None)
@click.option("--slow",         type=int,   default=None)
@click.option("--period",       type=int,   default=None)
@click.option("--oversold",     type=float, default=None)
@click.option("--overbought",   type=float, default=None)
@click.option("--signal",       type=int,   default=None)
@click.option("--std-dev",      type=float, default=None)
@click.option("--grid-pct",     type=float, default=None)
@click.option("--buy-interval", type=int,   default=None)
@click.option("--profit-pct",   type=float, default=None)
@click.option("--balance",      type=float, default=14.0, show_default=True)
@click.option("--csv",          type=str,   default=None, help="CSV path (default: data/BTCUSDT_1h.csv)")
def strategy_backtest(strategy, fast, slow, period, oversold, overbought,
                      signal, std_dev, grid_pct, buy_interval, profit_pct,
                      balance, csv):
    """Run a backtest for STRATEGY and print results."""
    print(section(f"Backtest: {STRATEGIES[strategy]['name']}"))
    print()

    # Build run_backtest.py command
    cmd = [sys.executable, str(ROOT / "run_backtest.py"),
           "--strategy", strategy, "--balance", str(balance)]
    if csv:          cmd += ["--csv", csv]
    if fast:         cmd += ["--fast", str(fast)]
    if slow:         cmd += ["--slow", str(slow)]
    if period:       cmd += ["--period", str(period)]
    if oversold:     cmd += ["--oversold", str(oversold)]
    if overbought:   cmd += ["--overbought", str(overbought)]
    if signal:       cmd += ["--signal", str(signal)]
    if std_dev:      cmd += ["--std-dev", str(std_dev)]
    if grid_pct:     cmd += ["--grid-pct", str(grid_pct)]
    if buy_interval: cmd += ["--buy-interval", str(buy_interval)]
    if profit_pct:   cmd += ["--profit-pct", str(profit_pct)]

    info_msg(f"Running: {' '.join(cmd[2:])}")
    print()
    t0 = time.time()
    result = subprocess.run(cmd, cwd=str(ROOT))
    elapsed = time.time() - t0

    print()
    if result.returncode == 0:
        done_msg(f"Backtest completed in {elapsed:.1f}s")
    else:
        error_msg("Backtest failed — check output above.")
    print()


@strategy_group.command("optimize")
@click.option("--strategy", "-s", default="both",
              type=click.Choice(["sma", "rsi", "macd", "bollinger", "grid", "dca", "both"]),
              show_default=True, help="Strategy or 'both' for all")
@click.option("--balance",  type=float, default=14.0, show_default=True)
@click.option("--csv",      type=str,   default=None)
@click.option("--top",      type=int,   default=10, show_default=True, help="Show N best results")
def strategy_optimize(strategy, balance, csv, top):
    """Run parameter optimisation and rank results by Sharpe ratio."""
    print(section(f"Parameter Optimisation: {strategy.upper()}"))
    print()

    cmd = [sys.executable, str(ROOT / "run_optimizer.py"),
           "--strategy", strategy, "--balance", str(balance), "--top", str(top)]
    if csv: cmd += ["--csv", csv]

    info_msg(f"Running optimizer (this may take 20-60s) …")
    print()
    t0 = time.time()
    result = subprocess.run(cmd, cwd=str(ROOT))
    elapsed = time.time() - t0

    print()
    if result.returncode == 0:
        done_msg(f"Optimisation completed in {elapsed:.1f}s")
    else:
        error_msg("Optimiser failed — check output above.")
    print()


@strategy_group.command("compare")
@click.argument("strategy_a")
@click.argument("strategy_b")
@click.option("--csv",     type=str,   default=None)
@click.option("--balance", type=float, default=14.0, show_default=True)
def strategy_compare(strategy_a, strategy_b, csv, balance):
    """Compare two strategies by running both backtests.

    STRATEGY_A and STRATEGY_B are strategy keys (sma, rsi, grid, dca …).

    Example:
        qt strategy compare sma rsi
        qt strategy compare grid dca
    """
    valid = set(STRATEGIES.keys())
    for s in (strategy_a, strategy_b):
        if s not in valid:
            error_msg(f"Unknown strategy '{s}'. Valid: {', '.join(valid)}")
            return

    print(section(f"Strategy Comparison: {strategy_a.upper()} vs {strategy_b.upper()}"))

    results = {}
    for s in (strategy_a, strategy_b):
        print()
        info_msg(f"Running {s.upper()} backtest …")
        # Use default params for each
        info = STRATEGIES[s]
        cmd = [sys.executable, str(ROOT / "run_backtest.py"),
               "--strategy", s, "--balance", str(balance)]
        if csv: cmd += ["--csv", csv]
        proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True)
        # Parse key metrics from output
        metrics = _parse_backtest_output(proc.stdout)
        metrics["strategy"] = s
        metrics["name"] = info["name"]
        results[s] = metrics

        if proc.returncode != 0:
            warn_msg(f"Backtest for {s} had errors. Results may be incomplete.")

    # Print comparison table
    print()
    print(section("Comparison Summary"))
    print()
    t = Table("Metric", strategy_a.upper(), strategy_b.upper(), "Winner")
    a, b = results[strategy_a], results[strategy_b]

    def row(metric: str, ka: str, kb: str, higher_is_better: bool = True):
        va = a.get(ka, "—")
        vb = b.get(kb, "—")
        try:
            fa, fb = float(str(va).replace("%", "").replace("+", "")), float(str(vb).replace("%", "").replace("+", ""))
            if higher_is_better:
                winner = green(strategy_a) if fa > fb else (green(strategy_b) if fb > fa else dim("tie"))
            else:
                winner = green(strategy_a) if fa < fb else (green(strategy_b) if fb < fa else dim("tie"))
        except Exception:
            winner = dim("—")
        t.add_row(bold(metric), str(va), str(vb), winner)

    row("Return",   "return_pct",  "return_pct",  True)
    row("Sharpe",   "sharpe",      "sharpe",       True)
    row("Max DD",   "max_dd",      "max_dd",       False)
    row("Trades",   "trades",      "trades",       True)
    print(t.render())
    print()


def _parse_backtest_output(output: str) -> dict:
    """Extract key metrics from run_backtest.py stdout."""
    metrics: dict = {}
    for line in output.splitlines():
        line = line.strip()
        if "Return:" in line or "return:" in line.lower():
            # e.g. "Return:    +1.76%"
            try:
                val = line.split()[-1].replace("%", "")
                metrics["return_pct"] = float(val)
            except Exception:
                pass
        if "Sharpe" in line:
            try:
                metrics["sharpe"] = float(line.split()[-1])
            except Exception:
                pass
        if "Max DD" in line or "MaxDD" in line:
            try:
                val = line.split()[-1].replace("%", "")
                metrics["max_dd"] = float(val)
            except Exception:
                pass
        if "Trades:" in line or "trades:" in line.lower():
            try:
                metrics["trades"] = int(line.split()[-1])
            except Exception:
                pass
    return metrics
