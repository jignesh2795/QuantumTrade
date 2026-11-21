"""
mode_commands.py — CLI commands for trading mode management.

Mode ladder (in order of progression):
  BACKTEST  →  PAPER  →  LIVE

Commands:
  qt mode status     Show current mode and readiness
  qt mode switch     Switch between paper and live (with safety checks)
  qt mode freeze     Lock parameters in paper mode (no more tuning)
  qt mode validate   Check all prerequisites for going live

Modes are tracked in data/mode_config.json.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import click

from frontend.cli.display import (
    BOLD, CYAN, DIM, GREEN, RED, RESET, YELLOW,
    Table, bold, cyan, dim, done_msg, error_msg, green,
    info_msg, pct_col, panel, red, section, success_msg, warn_msg,
)

ROOT      = Path(__file__).parent.parent.parent
DATA_DIR  = ROOT / "data"
MODE_FILE = DATA_DIR / "mode_config.json"
PAPER_DB  = DATA_DIR / "paper_trading_state.db"
LIVE_DB   = DATA_DIR / "live_trading_state.db"

# ── Mode ladder ───────────────────────────────────────────────────────────────

MODES = ["backtest", "paper", "live"]
PAPER_TRADE_DAYS_REQUIRED = 30
MIN_PAPER_TRADES = 10


def _load_mode_cfg() -> dict:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if MODE_FILE.exists():
        try:
            return json.loads(MODE_FILE.read_text())
        except Exception:
            pass
    # Default config
    return {
        "current_mode": "backtest",
        "paper_started": None,
        "paper_frozen":  False,
        "frozen_params": None,
        "live_approved": False,
        "history": [],
    }


def _save_mode_cfg(cfg: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    MODE_FILE.write_text(json.dumps(cfg, indent=2))


def _get_paper_stats() -> dict:
    """Read paper trading metrics from StateStore."""
    stats = {"days": 0, "trades": 0, "return_pct": None, "db_exists": False}
    if not PAPER_DB.exists():
        return stats

    stats["db_exists"] = True
    try:
        import sys
        sys.path.insert(0, str(ROOT))
        from infra.persistence.state_store import StateStore
        store = StateStore(PAPER_DB)
        wallet, _ = store.load()
        events = store.get_event_log(limit=10000)
        fills = [e for e in events if e["event_type"] == "OrderFilled"]
        stats["trades"] = len(fills)

        if events:
            oldest = events[-1]["recorded_at"]
            newest = events[0]["recorded_at"]
            try:
                t0 = datetime.fromisoformat(oldest.replace("Z", "+00:00"))
                t1 = datetime.fromisoformat(newest.replace("Z", "+00:00"))
                stats["days"] = max(1, (t1 - t0).days)
            except Exception:
                stats["days"] = 1

        if wallet:
            stats["wallet_usdt"] = float(wallet.available)
    except Exception:
        pass
    return stats


def _run_walkforward_check(strategy: str | None, params: dict | None) -> dict:
    """Quick walk-forward check to confirm validation pass."""
    result = {"passed": None, "consistency": None, "degradation": None}
    if not strategy:
        return result

    import subprocess
    cmd = ["python", str(ROOT / "run_walkforward.py"), "--strategy", strategy]
    if params:
        for k, v in params.items():
            flag = "--" + k.replace("_", "-")
            cmd += [flag, str(v)]

    try:
        proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=120)
        for line in proc.stdout.splitlines():
            if "RESULT: PASS" in line:
                result["passed"] = True
            elif "RESULT: FAIL" in line:
                result["passed"] = False
            if "Consistency" in line and ">=" in line:
                try:
                    result["consistency"] = line.split("%")[0].split()[-1] + "%"
                except Exception:
                    pass
            if "Degradation" in line and "<=" in line:
                try:
                    result["degradation"] = line.split("%")[1].strip().split()[0] + "%"
                except Exception:
                    pass
    except Exception:
        pass
    return result


# ── Commands ──────────────────────────────────────────────────────────────────

@click.group("mode")
def mode_group():
    """Manage the trading mode ladder (backtest → paper → live)."""


@mode_group.command("status")
def mode_status():
    """Show current trading mode and readiness indicators."""
    cfg   = _load_mode_cfg()
    mode  = cfg.get("current_mode", "backtest")
    stats = _get_paper_stats()

    # Mode ladder visual
    def mode_badge(m: str) -> str:
        if m == mode:
            return f"{CYAN}{BOLD}▶ {m.upper()}{RESET}"
        idx_cur = MODES.index(mode)
        idx_m   = MODES.index(m)
        if idx_m < idx_cur:
            return f"{GREEN}✔ {m.upper()}{RESET}"
        return f"{DIM}  {m.upper()}{RESET}"

    ladder = "  →  ".join(mode_badge(m) for m in MODES)

    lines = []
    lines.append(f"  {ladder}")
    lines.append("")
    lines.append(f"  Current:       {CYAN}{BOLD}{mode.upper()}{RESET}")

    if mode == "backtest":
        lines.append(f"  Next step:     Run optimizer then walk-forward validation.")
        lines.append(f"  Command:       qt strategy optimize")
    elif mode == "paper":
        days   = stats["days"]
        trades = stats["trades"]
        frozen = cfg.get("paper_frozen", False)

        days_colour   = GREEN if days   >= PAPER_TRADE_DAYS_REQUIRED else YELLOW
        trades_colour = GREEN if trades >= MIN_PAPER_TRADES          else YELLOW

        lines.append(f"  Paper days:    {days_colour}{days}{RESET} / {PAPER_TRADE_DAYS_REQUIRED} required")
        lines.append(f"  Paper trades:  {trades_colour}{trades}{RESET} / {MIN_PAPER_TRADES} required")
        lines.append(f"  Frozen:        {'Yes — params locked' if frozen else 'No (still tuning)'}")

        if not frozen:
            lines.append("")
            lines.append(f"  {YELLOW}⚠  Freeze params before going live:{RESET}  qt mode freeze")
        if days < PAPER_TRADE_DAYS_REQUIRED or trades < MIN_PAPER_TRADES:
            lines.append("")
            lines.append(f"  {DIM}Keep running paper trading. Validate when ready:{RESET}")
            lines.append(f"  qt mode validate")
    elif mode == "live":
        lines.append(f"  {GREEN}Live trading is active.{RESET}")
        lines.append(f"  Monitor:  qt analytics performance --live")
        lines.append(f"            python status.py --live --watch")

    print()
    print(panel("Mode Status", "\n".join(lines), colour=CYAN))
    print()


@mode_group.command("switch")
@click.argument("target_mode", type=click.Choice(["paper", "live", "backtest"]))
@click.option("--force", is_flag=True, help="Skip safety checks (dangerous!)")
def mode_switch(target_mode: str, force: bool):
    """Switch to TARGET_MODE.  Safety checks enforce the progression order."""
    cfg  = _load_mode_cfg()
    curr = cfg.get("current_mode", "backtest")

    if target_mode == curr:
        info_msg(f"Already in {curr.upper()} mode.")
        return

    curr_idx   = MODES.index(curr)
    target_idx = MODES.index(target_mode)

    # Prevent skipping levels
    if target_idx > curr_idx + 1 and not force:
        error_msg(f"Cannot jump from {curr.upper()} to {target_mode.upper()} — must go through {MODES[curr_idx+1].upper()} first.")
        return

    # Going backwards
    if target_idx < curr_idx:
        if not force and not click.confirm(f"  Step back from {curr.upper()} to {target_mode.upper()}?"):
            return

    # Paper → Live safety checks
    if target_mode == "live" and not force:
        print()
        info_msg("Running live-readiness checks …")
        stats  = _get_paper_stats()
        frozen = cfg.get("paper_frozen", False)
        issues = []

        if not frozen:
            issues.append("Parameters not frozen. Run:  qt mode freeze")
        if stats["days"] < PAPER_TRADE_DAYS_REQUIRED:
            issues.append(f"Need {PAPER_TRADE_DAYS_REQUIRED} days paper trading (have {stats['days']})")
        if stats["trades"] < MIN_PAPER_TRADES:
            issues.append(f"Need {MIN_PAPER_TRADES} paper trades (have {stats['trades']})")

        if issues:
            error_msg("Cannot switch to LIVE — unmet requirements:")
            for i in issues:
                print(f"    {RED}•{RESET}  {i}")
            print()
            info_msg("Fix issues above, or use --force to override (not recommended).")
            return

        # Confirmation gate
        print()
        warn_msg("You are about to activate LIVE trading with REAL money!")
        if not click.confirm(f"  {YELLOW}Confirm switch to LIVE mode?{RESET}", default=False):
            info_msg("Aborted.")
            return

    # Commit switch
    prev = curr
    cfg["current_mode"] = target_mode
    cfg["history"].append({
        "from": prev,
        "to":   target_mode,
        "at":   datetime.now(timezone.utc).isoformat(),
        "force": force,
    })
    if target_mode == "paper" and not cfg.get("paper_started"):
        cfg["paper_started"] = datetime.now(timezone.utc).isoformat()
    if target_mode == "live":
        cfg["live_approved"] = True

    _save_mode_cfg(cfg)
    success_msg(f"Mode switched: {prev.upper()} → {target_mode.upper()}")
    print()


@mode_group.command("freeze")
@click.option("--strategy", "-s", help="Strategy key to freeze (e.g. rsi, grid)")
def mode_freeze(strategy: str | None):
    """Freeze strategy parameters for paper trading.

    Once frozen, params are locked so the transition to live is apples-to-apples.
    Run qt mode freeze after optimisation and before 30-day paper trading period.
    """
    cfg = _load_mode_cfg()
    if cfg.get("paper_frozen"):
        warn_msg("Parameters already frozen.")
        info_msg("Frozen params:")
        fp = cfg.get("frozen_params", {})
        for k, v in fp.items():
            print(f"    {k}: {v}")
        return

    if cfg.get("current_mode") != "paper":
        warn_msg("Freeze is only meaningful in PAPER mode.")
        if not click.confirm("  Freeze anyway?", default=False):
            return

    if not strategy:
        strategy = click.prompt("  Strategy to freeze", type=click.Choice(
            ["sma", "rsi", "macd", "bollinger", "grid", "dca"]))

    # Prompt for params
    params: dict = {}
    print()
    info_msg("Enter the validated parameter values to freeze:")
    if strategy == "sma":
        params["fast"] = click.prompt("  fast", default=12, type=int)
        params["slow"] = click.prompt("  slow", default=60, type=int)
    elif strategy == "rsi":
        params["period"]     = click.prompt("  period",     default=21,   type=int)
        params["oversold"]   = click.prompt("  oversold",   default=25.0, type=float)
        params["overbought"] = click.prompt("  overbought", default=70.0, type=float)
    elif strategy == "macd":
        params["fast"]   = click.prompt("  fast",   default=12, type=int)
        params["slow"]   = click.prompt("  slow",   default=26, type=int)
        params["signal"] = click.prompt("  signal", default=9,  type=int)
    elif strategy == "bollinger":
        params["period"]  = click.prompt("  period",  default=20,  type=int)
        params["std_dev"] = click.prompt("  std_dev", default=2.0, type=float)
    elif strategy == "grid":
        params["grid_pct"] = click.prompt("  grid_pct", default=1.0, type=float)
    elif strategy == "dca":
        params["buy_interval"] = click.prompt("  buy_interval", default=24,  type=int)
        params["profit_pct"]   = click.prompt("  profit_pct",   default=2.0, type=float)

    cfg["paper_frozen"]  = True
    cfg["frozen_params"] = {"strategy": strategy, **params}
    cfg["frozen_at"]     = datetime.now(timezone.utc).isoformat()
    _save_mode_cfg(cfg)

    print()
    success_msg(f"Parameters frozen for {strategy.upper()}:")
    for k, v in params.items():
        print(f"    {k}: {v}")
    print()
    info_msg("Start 30-day paper trading:  qt bot start <name>")
    info_msg("Check progress:              qt mode status")
    print()


@mode_group.command("validate")
@click.option("--strategy", "-s", default=None, help="Strategy to validate")
def mode_validate(strategy: str | None):
    """Check all requirements before switching to LIVE trading.

    Runs walk-forward validation and checks paper trading duration.
    """
    print(section("Live-Readiness Validation"))
    print()

    cfg    = _load_mode_cfg()
    stats  = _get_paper_stats()
    frozen = cfg.get("paper_frozen", False)
    fp     = cfg.get("frozen_params", {})
    strat  = strategy or fp.get("strategy")

    checks: list[tuple[str, bool, str]] = []

    # 1. Paper mode active
    checks.append((
        "Paper mode active",
        cfg.get("current_mode") == "paper",
        "Run: qt mode switch paper"
    ))

    # 2. Parameters frozen
    checks.append((
        "Parameters frozen",
        frozen,
        "Run: qt mode freeze"
    ))

    # 3. Enough paper days
    days = stats.get("days", 0)
    checks.append((
        f"Paper trading ≥ {PAPER_TRADE_DAYS_REQUIRED} days  ({days} elapsed)",
        days >= PAPER_TRADE_DAYS_REQUIRED,
        f"Keep paper trading — need {PAPER_TRADE_DAYS_REQUIRED - days} more days"
    ))

    # 4. Enough paper trades
    trades = stats.get("trades", 0)
    checks.append((
        f"Paper trades ≥ {MIN_PAPER_TRADES}  ({trades} completed)",
        trades >= MIN_PAPER_TRADES,
        "Ensure strategy is generating trades"
    ))

    # 5. Walk-forward pass
    if strat:
        info_msg(f"Running walk-forward validation for {strat.upper()} …")
        params = {k: v for k, v in fp.items() if k != "strategy"}
        wf = _run_walkforward_check(strat, params)
        wf_passed = wf.get("passed", None)
        if wf_passed is True:
            checks.append(("Walk-forward validation PASS", True, ""))
        elif wf_passed is False:
            checks.append(("Walk-forward validation PASS", False,
                          "Re-optimise parameters: qt strategy optimize"))
        else:
            checks.append(("Walk-forward validation PASS", False,
                          f"Could not run — specify strategy: --strategy {strat}"))
    else:
        checks.append(("Walk-forward validation", False,
                       "Specify strategy: qt mode validate --strategy rsi"))

    # Print checklist
    all_passed = True
    for label, passed, fix in checks:
        icon  = f"{GREEN}✔{RESET}" if passed else f"{RED}✘{RESET}"
        label_col = label if passed else f"{YELLOW}{label}{RESET}"
        print(f"  {icon}  {label_col}")
        if not passed and fix:
            print(f"       {DIM}→ {fix}{RESET}")
        if not passed:
            all_passed = False
    print()

    if all_passed:
        print(f"  {GREEN}{BOLD}✔ ALL CHECKS PASSED — Ready for live trading!{RESET}")
        print()
        info_msg("Switch to live: qt mode switch live")
    else:
        print(f"  {RED}✘ Not ready for live. Resolve issues above.{RESET}")
    print()
