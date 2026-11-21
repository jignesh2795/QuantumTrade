"""
bot_commands.py — CLI commands for managing trading bots.

Commands:
  qt bot list          List all bots (paper + live)
  qt bot status        Detailed status for a bot
  qt bot create        Create a new bot configuration
  qt bot start         Launch a bot process
  qt bot stop          Stop a running bot

Bots are stored as JSON configs in data/bots/<name>.json.
Running state is tracked via PID files in data/bots/pids/.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import click

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from frontend.cli.display import (
    BOLD, CYAN, DIM, GREEN, RED, RESET, YELLOW,
    Table, bold, cyan, dim, done_msg, error_msg, green,
    info_msg, pct_col, panel, red, section, success_msg, warn_msg,
)
from infra.persistence.state_store import StateStore

ROOT = Path(__file__).parent.parent.parent
DATA_DIR = ROOT / "data"
BOTS_DIR = DATA_DIR / "bots"
PIDS_DIR = BOTS_DIR / "pids"

PAPER_DB = DATA_DIR / "paper_trading_state.db"
LIVE_DB  = DATA_DIR / "live_trading_state.db"


def _ensure_dirs() -> None:
    BOTS_DIR.mkdir(parents=True, exist_ok=True)
    PIDS_DIR.mkdir(parents=True, exist_ok=True)


def _bot_configs() -> list[dict]:
    _ensure_dirs()
    configs = []
    for p in sorted(BOTS_DIR.glob("*.json")):
        try:
            configs.append(json.loads(p.read_text()))
        except Exception:
            pass
    return configs


def _is_running(pid: int) -> bool:
    """Check if PID is alive (POSIX)."""
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def _load_pid(name: str) -> int | None:
    pid_file = PIDS_DIR / f"{name}.pid"
    if pid_file.exists():
        try:
            return int(pid_file.read_text().strip())
        except Exception:
            pass
    return None


def _save_pid(name: str, pid: int) -> None:
    (PIDS_DIR / f"{name}.pid").write_text(str(pid))


def _clear_pid(name: str) -> None:
    p = PIDS_DIR / f"{name}.pid"
    if p.exists():
        p.unlink()


def _bot_status_str(cfg: dict) -> tuple[str, str]:
    """Return (state_label, colour)."""
    name = cfg.get("name", "?")
    pid = _load_pid(name)
    if pid and _is_running(pid):
        return f"RUNNING (pid {pid})", GREEN
    if pid:
        _clear_pid(name)
    return "STOPPED", DIM


# ── Commands ──────────────────────────────────────────────────────────────────

@click.group("bot")
def bot_group():
    """Manage trading bots (create, start, stop, monitor)."""


@bot_group.command("list")
def bot_list():
    """List all configured bots and their running state."""
    configs = _bot_configs()

    print(section("Bots"))

    if not configs:
        info_msg("No bots configured yet. Run:  qt bot create")
        return

    t = Table("Name", "Mode", "Strategy", "Symbol", "Balance", "State")
    for cfg in configs:
        name = cfg.get("name", "?")
        mode = cfg.get("mode", "paper")
        strategy = cfg.get("strategy", "?")
        symbol = cfg.get("symbol", "BTCUSDT")
        balance = f"${cfg.get('balance', 14.0):.2f}"
        label, colour = _bot_status_str(cfg)
        state_str = f"{colour}{label}{RESET}"
        t.add_row(bold(name), mode, strategy, symbol, balance, state_str)

    print(t.render())
    print()


@bot_group.command("status")
@click.argument("name")
def bot_status(name: str):
    """Show detailed status for bot NAME."""
    _ensure_dirs()
    cfg_path = BOTS_DIR / f"{name}.json"
    if not cfg_path.exists():
        error_msg(f"Bot '{name}' not found. Run  qt bot list  to see all bots.")
        return

    cfg = json.loads(cfg_path.read_text())
    mode = cfg.get("mode", "paper")
    db_path = LIVE_DB if mode == "live" else PAPER_DB

    # Runtime state
    pid = _load_pid(name)
    running = pid and _is_running(pid)
    state_str = (f"{GREEN}RUNNING{RESET} (pid {pid})" if running
                 else f"{DIM}STOPPED{RESET}")

    lines = []
    lines.append(f"  Mode:      {CYAN}{mode.upper()}{RESET}")
    lines.append(f"  Strategy:  {bold(cfg.get('strategy', '?'))}")
    params = cfg.get("params", {})
    if params:
        p_str = "  ".join(f"{k}={v}" for k, v in params.items())
        lines.append(f"  Params:    {p_str}")
    lines.append(f"  Symbol:    {cfg.get('symbol', 'BTCUSDT')}")
    lines.append(f"  Balance:   ${cfg.get('balance', 14.0):.2f}")
    lines.append(f"  State:     {state_str}")

    # Load trading metrics from DB if available
    if db_path.exists():
        try:
            store = StateStore(db_path)
            wallet, positions = store.load()
            events = store.get_event_log(limit=200)
            fills = [e for e in events if e["event_type"] == "OrderFilled"]

            lines.append("")
            if wallet:
                lines.append(f"  Wallet:    ${float(wallet.available):.4f} available")
            if positions:
                for sym, pos in positions.items():
                    avg = float(pos.average_price)
                    qty = float(pos.quantity)
                    lines.append(f"  Position:  {qty:.6f} {sym} @ ${avg:,.2f}")
            lines.append(f"  Fills:     {len(fills)} completed trades")
        except Exception as exc:
            lines.append(f"  {DIM}(state DB not readable: {exc}){RESET}")
    else:
        lines.append("")
        lines.append(f"  {DIM}No trading state found — bot hasn't run yet.{RESET}")

    print()
    print(panel(f"Bot: {name}", "\n".join(lines)))
    print()


@bot_group.command("create")
@click.option("--name",     prompt="Bot name",           help="Unique bot name")
@click.option("--strategy", prompt="Strategy", type=click.Choice(["sma", "rsi", "macd", "bollinger", "grid", "dca"]),
              help="Trading strategy")
@click.option("--mode",     default="paper", type=click.Choice(["paper", "live"]),
              prompt="Mode (paper/live)", help="Trading mode")
@click.option("--symbol",   default="BTCUSDT", show_default=True, help="Trading pair")
@click.option("--balance",  default=14.0, show_default=True, help="Starting balance (USDT)")
@click.pass_context
def bot_create(ctx, name: str, strategy: str, mode: str, symbol: str, balance: float):
    """Interactively create a new bot configuration."""
    _ensure_dirs()
    cfg_path = BOTS_DIR / f"{name}.json"
    if cfg_path.exists():
        error_msg(f"Bot '{name}' already exists. Delete {cfg_path} first to recreate.")
        return

    # Collect strategy-specific params
    params: dict = {}
    if strategy == "sma":
        params["fast"] = click.prompt("  Fast period", default=12, type=int)
        params["slow"] = click.prompt("  Slow period", default=60, type=int)
    elif strategy == "rsi":
        params["period"]    = click.prompt("  RSI period", default=14, type=int)
        params["oversold"]  = click.prompt("  Oversold threshold", default=30.0, type=float)
        params["overbought"]= click.prompt("  Overbought threshold", default=70.0, type=float)
    elif strategy == "macd":
        params["fast"] = click.prompt("  Fast EMA", default=12, type=int)
        params["slow"] = click.prompt("  Slow EMA", default=26, type=int)
        params["signal"] = click.prompt("  Signal period", default=9, type=int)
    elif strategy == "bollinger":
        params["period"] = click.prompt("  Bollinger period", default=20, type=int)
        params["std_dev"] = click.prompt("  Std dev multiplier", default=2.0, type=float)
    elif strategy == "grid":
        params["grid_pct"] = click.prompt("  Grid spacing %", default=1.0, type=float)
    elif strategy == "dca":
        params["buy_interval"] = click.prompt("  Buy interval (candles)", default=24, type=int)
        params["profit_pct"]   = click.prompt("  Profit target %", default=2.0, type=float)

    cfg = {
        "name":      name,
        "strategy":  strategy,
        "mode":      mode,
        "symbol":    symbol,
        "balance":   balance,
        "params":    params,
        "created":   datetime.now(timezone.utc).isoformat(),
    }
    cfg_path.write_text(json.dumps(cfg, indent=2))

    print()
    success_msg(f"Bot '{name}' created  →  {cfg_path}")
    info_msg(f"Start it with:  qt bot start {name}")
    print()


@bot_group.command("start")
@click.argument("name")
@click.option("--foreground", "-f", is_flag=True, help="Run in foreground (blocking)")
def bot_start(name: str, foreground: bool):
    """Launch bot NAME.  Defaults to background process."""
    _ensure_dirs()
    cfg_path = BOTS_DIR / f"{name}.json"
    if not cfg_path.exists():
        error_msg(f"Bot '{name}' not found.")
        return

    pid = _load_pid(name)
    if pid and _is_running(pid):
        warn_msg(f"Bot '{name}' is already running (pid {pid}).")
        return

    cfg = json.loads(cfg_path.read_text())
    strategy = cfg["strategy"]
    params   = cfg.get("params", {})
    mode     = cfg.get("mode", "paper")
    symbol   = cfg.get("symbol", "BTCUSDT")
    balance  = cfg.get("balance", 14.0)

    # Build command for paper_trade.py / live_trade.py
    script = "live_trade.py" if mode == "live" else "paper_trade.py"
    cmd = [sys.executable, str(ROOT / script), "--strategy", strategy,
           "--symbol", symbol, "--balance", str(balance)]

    # Append strategy params
    for k, v in params.items():
        flag = "--" + k.replace("_", "-")
        cmd += [flag, str(v)]

    log_dir = ROOT / "logs"
    log_dir.mkdir(exist_ok=True)
    log_path = log_dir / f"{mode}_{name}.log"

    if foreground:
        info_msg(f"Starting {name} in foreground (Ctrl+C to stop) …")
        print(dim(f"  Command: {' '.join(cmd)}\n"))
        try:
            subprocess.run(cmd, cwd=str(ROOT))
        except KeyboardInterrupt:
            print("\n  Stopped.")
    else:
        log_f = open(log_path, "a")
        proc = subprocess.Popen(cmd, cwd=str(ROOT), stdout=log_f, stderr=log_f)
        _save_pid(name, proc.pid)
        success_msg(f"Bot '{name}' started  (pid {proc.pid})")
        info_msg(f"Logs:  tail -f {log_path}")
        info_msg(f"Stop:  qt bot stop {name}")
    print()


@bot_group.command("stop")
@click.argument("name")
@click.option("--force", "-9", is_flag=True, help="Force kill (SIGKILL)")
def bot_stop(name: str, force: bool):
    """Stop bot NAME gracefully (SIGTERM) or forcefully (--force)."""
    pid = _load_pid(name)
    if not pid:
        warn_msg(f"Bot '{name}' has no recorded PID — may not be running.")
        return

    if not _is_running(pid):
        warn_msg(f"Bot '{name}' (pid {pid}) is not running. Cleaning up.")
        _clear_pid(name)
        return

    sig = signal.SIGKILL if force else signal.SIGTERM
    try:
        os.kill(pid, sig)
        _clear_pid(name)
        verb = "Force-killed" if force else "Stopped"
        success_msg(f"{verb} bot '{name}' (pid {pid}).")
    except PermissionError:
        error_msg(f"Permission denied killing pid {pid}. Try sudo.")
    except ProcessLookupError:
        warn_msg(f"PID {pid} already gone.")
        _clear_pid(name)
    print()
