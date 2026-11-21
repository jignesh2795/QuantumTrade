"""
analytics_commands.py — CLI commands for trading analytics.

Commands:
  qt analytics balance        Current wallet balance(s)
  qt analytics performance    P&L, Sharpe, drawdown
  qt analytics trades         Recent trade history
  qt analytics summary        Daily / weekly summary
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import click

ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(ROOT))

from frontend.cli.display import (
    BOLD, CYAN, DIM, GREEN, RED, RESET, YELLOW,
    Table, bold, cyan, dim, done_msg, error_msg, green, info_msg,
    money, panel, pct_col, red, section, success_msg, warn_msg,
)

DATA_DIR = ROOT / "data"
PAPER_DB = DATA_DIR / "paper_trading_state.db"
LIVE_DB  = DATA_DIR / "live_trading_state.db"


def _open_store(live: bool):
    """Return (StateStore, mode_label) or (None, label) if DB missing."""
    from infra.persistence.state_store import StateStore

    db_path = LIVE_DB if live else PAPER_DB
    mode    = "live" if live else "paper"
    if not db_path.exists():
        return None, mode
    return StateStore(db_path), mode


def _fill_pnl(fills: list[dict]) -> tuple[float, float, list[dict]]:
    """
    Compute approximate realised P&L from fill events.
    Returns (total_pnl_usdt, total_pnl_pct, annotated_fills).
    Pairs BUY → SELL fills and estimates per-trade return.
    """
    buys:  list[dict] = []
    sells: list[dict] = []
    pnl_list: list[dict] = []

    for f in fills:
        try:
            meta = json.loads(f["metadata"]) if isinstance(f["metadata"], str) else f["metadata"]
        except Exception:
            meta = {}
        side  = meta.get("side", "?").upper()
        qty   = float(meta.get("filled_quantity", 0) or 0)
        price = float(meta.get("price", 0) or 0)
        ts    = f.get("recorded_at", "")[:16].replace("T", " ")
        entry = {"side": side, "qty": qty, "price": price, "ts": ts, "meta": meta}
        if side == "BUY":
            buys.append(entry)
        else:
            sells.append(entry)

    total_pnl = 0.0
    # Pair sequentially
    n_pairs = min(len(buys), len(sells))
    for i in range(n_pairs):
        b, s = buys[i], sells[i]
        notional_in  = b["qty"] * b["price"]
        notional_out = s["qty"] * s["price"]
        trade_pnl    = notional_out - notional_in
        trade_pct    = (trade_pnl / notional_in * 100) if notional_in else 0.0
        total_pnl   += trade_pnl
        pnl_list.append({
            "buy_ts":  b["ts"], "sell_ts": s["ts"],
            "qty":     b["qty"], "buy_px": b["price"], "sell_px": s["price"],
            "pnl":     trade_pnl, "pnl_pct": trade_pct,
        })

    total_usdt = total_pnl
    total_pct  = (total_pnl / 14.0 * 100) if total_pnl else 0.0   # relative to $14 start
    return total_usdt, total_pct, pnl_list


# ── Commands ──────────────────────────────────────────────────────────────────

@click.group("analytics")
def analytics_group():
    """View trading performance, balance, and trade history."""


@analytics_group.command("balance")
@click.option("--live", is_flag=True, help="Show live trading balance")
@click.option("--both", is_flag=True, help="Show paper and live side-by-side")
def analytics_balance(live: bool, both: bool):
    """Current wallet balance(s) and open positions."""
    print(section("Balance"))
    print()

    modes_to_show = []
    if both:
        modes_to_show = [False, True]   # paper, then live
    else:
        modes_to_show = [live]

    for is_live in modes_to_show:
        store, mode = _open_store(is_live)
        if not store:
            warn_msg(f"No {mode} trading state — has the bot run yet?")
            info_msg(f"Start bot: qt bot start <n>")
            print()
            continue

        wallet, positions = store.load()

        lines = []
        if wallet:
            avail = float(wallet.available)
            col   = GREEN if avail >= 14.0 else (YELLOW if avail >= 10.0 else RED)
            lines.append(f"  USDT Available:  {col}{money(avail)}{RESET}")
            if hasattr(wallet, "reserved"):
                lines.append(f"  USDT Reserved:   {money(float(wallet.reserved))}")
        else:
            lines.append(f"  {DIM}Wallet not initialised yet.{RESET}")

        lines.append("")
        if positions:
            lines.append(f"  {bold('Open Positions:')}")
            for sym, pos in positions.items():
                avg   = float(pos.average_price)
                qty   = float(pos.quantity)
                value = qty * avg
                lines.append(f"    {sym:<12}  {qty:.6f} units @ ${avg:>10,.2f}  ≈ {money(value)}")
        else:
            lines.append(f"  {DIM}No open positions.{RESET}")

        print(panel(f"{mode.upper()} Balance", "\n".join(lines), colour=CYAN))
        print()


@analytics_group.command("performance")
@click.option("--live", is_flag=True, help="Show live trading performance")
def analytics_performance(live: bool):
    """P&L, Sharpe ratio, max drawdown, and win rate."""
    print(section("Performance"))
    print()

    store, mode = _open_store(live)
    if not store:
        warn_msg(f"No {mode} trading state found.")
        return

    wallet, positions = store.load()
    events = store.get_event_log(limit=10000)
    fills  = [e for e in events if e["event_type"] == "OrderFilled"]

    if len(fills) < 2:
        info_msg(f"Not enough fills ({len(fills)}) to calculate performance.")
        info_msg("Keep trading — metrics become meaningful after 10+ trades.")
        return

    total_pnl_usdt, total_pnl_pct, pnl_list = _fill_pnl(fills)

    wins   = [t for t in pnl_list if t["pnl"] > 0]
    losses = [t for t in pnl_list if t["pnl"] <= 0]
    win_rate = len(wins) / len(pnl_list) * 100 if pnl_list else 0

    # Approximate Sharpe: mean(returns) / std(returns) * sqrt(252)
    import statistics, math
    pcts = [t["pnl_pct"] for t in pnl_list]
    try:
        avg  = statistics.mean(pcts)
        std  = statistics.stdev(pcts) if len(pcts) > 1 else 0
        sharpe = (avg / std * math.sqrt(len(pcts))) if std > 0 else 0
    except Exception:
        sharpe = 0

    # Max drawdown (on pnl sequence)
    cumulative = 0.0
    peak = 0.0
    max_dd = 0.0
    for t in pnl_list:
        cumulative += t["pnl"]
        peak = max(peak, cumulative)
        dd = (peak - cumulative) / peak * 100 if peak > 0 else 0
        max_dd = max(max_dd, dd)

    # Best and worst trade
    if pnl_list:
        best  = max(pnl_list, key=lambda x: x["pnl"])
        worst = min(pnl_list, key=lambda x: x["pnl"])
    else:
        best = worst = None

    t = Table("Metric", "Value")
    t.add_row("Mode",                  bold(mode.upper()))
    t.add_row("Total Trades (pairs)",  str(len(pnl_list)))
    t.add_row("Total Fills",           str(len(fills)))
    t.add_row("Total P&L",             pct_col(total_pnl_pct) + f"  ({'+' if total_pnl_usdt >= 0 else ''}{total_pnl_usdt:.4f} USDT)")
    t.add_row("Win Rate",              f"{win_rate:.1f}%  ({len(wins)}W / {len(losses)}L)")
    t.add_row("Sharpe Ratio",          f"{sharpe:.3f}")
    t.add_row("Max Drawdown",          f"{max_dd:.2f}%")
    if best:
        t.add_row("Best Trade",        pct_col(best["pnl_pct"]) + f"  @ {best['sell_ts']}")
    if worst:
        t.add_row("Worst Trade",       pct_col(worst["pnl_pct"]) + f"  @ {worst['sell_ts']}")
    if wallet:
        t.add_row("Current Balance",   f"${float(wallet.available):.4f} USDT")

    print(t.render())
    print()


@analytics_group.command("trades")
@click.option("--live",  is_flag=True,         help="Show live trading history")
@click.option("--limit", default=20, type=int,  help="Number of fills to show")
@click.option("--csv",   is_flag=True,          help="Output as CSV")
def analytics_trades(live: bool, limit: int, csv: bool):
    """Recent trade fills ordered newest-first."""
    store, mode = _open_store(live)
    if not store:
        warn_msg(f"No {mode} trading state found.")
        return

    events = store.get_event_log(limit=limit * 3)   # extra to filter
    fills  = [e for e in events if e["event_type"] == "OrderFilled"][:limit]

    if not fills:
        info_msg("No fills recorded yet.")
        return

    if csv:
        print("ts,side,qty,symbol,price,fee")
        for f in fills:
            try:
                meta = json.loads(f["metadata"]) if isinstance(f["metadata"], str) else f["metadata"]
            except Exception:
                meta = {}
            print(f"{f.get('recorded_at','')[:16]},"
                  f"{meta.get('side','?')},"
                  f"{meta.get('filled_quantity','?')},"
                  f"{meta.get('symbol','?')},"
                  f"{meta.get('price','?')},"
                  f"{meta.get('fee','0')}")
        return

    print(section(f"Trade History ({mode.upper()}, last {len(fills)})"))
    print()

    t = Table("#", "Time", "Side", "Qty", "Symbol", "Price", "Fee")
    for i, f in enumerate(fills, 1):
        try:
            meta = json.loads(f["metadata"]) if isinstance(f["metadata"], str) else f["metadata"]
        except Exception:
            meta = {}
        side    = meta.get("side", "?").upper()
        qty     = meta.get("filled_quantity", "?")
        sym     = meta.get("symbol", "?")
        price   = meta.get("price", "?")
        fee     = meta.get("fee", "0")
        ts      = f.get("recorded_at", "")[:16].replace("T", " ")
        side_col = (green if side == "BUY" else red)(side)
        try:
            price_str = f"${float(price):,.2f}"
        except Exception:
            price_str = str(price)
        t.add_row(str(i), ts, side_col, str(qty), sym, price_str, str(fee))

    print(t.render())
    print()


@analytics_group.command("summary")
@click.option("--live",   is_flag=True, help="Summarise live trading")
@click.option("--period", default="week", type=click.Choice(["day", "week", "month"]),
              show_default=True, help="Summary period")
def analytics_summary(live: bool, period: str):
    """Daily, weekly, or monthly performance summary."""
    print(section(f"Summary — {period.capitalize()}"))
    print()

    store, mode = _open_store(live)
    if not store:
        warn_msg(f"No {mode} trading state found.")
        return

    events = store.get_event_log(limit=50000)
    fills  = [e for e in events if e["event_type"] == "OrderFilled"]
    fees   = [e for e in events if e["event_type"] == "WalletFeeDebited"]
    wallet, positions = store.load()

    # Group fills by period
    from collections import defaultdict
    buckets: dict[str, list] = defaultdict(list)

    def bucket_key(ts_str: str) -> str:
        try:
            ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
            if period == "day":
                return ts.strftime("%Y-%m-%d")
            elif period == "week":
                return f"{ts.year}-W{ts.isocalendar()[1]:02d}"
            else:
                return ts.strftime("%Y-%m")
        except Exception:
            return "unknown"

    for f in fills:
        key = bucket_key(f.get("recorded_at", ""))
        try:
            meta = json.loads(f["metadata"]) if isinstance(f["metadata"], str) else f["metadata"]
        except Exception:
            meta = {}
        buckets[key].append(meta)

    if not buckets:
        info_msg("No trading activity found.")
        return

    t = Table("Period", "Buys", "Sells", "Volume (est)", "Avg Price")
    for bk in sorted(buckets.keys()):
        bucket_fills = buckets[bk]
        buys  = [m for m in bucket_fills if str(m.get("side","")).upper() == "BUY"]
        sells = [m for m in bucket_fills if str(m.get("side","")).upper() == "SELL"]
        volume = sum(float(m.get("filled_quantity", 0) or 0) * float(m.get("price", 0) or 0)
                     for m in bucket_fills)
        prices = [float(m.get("price", 0)) for m in bucket_fills if m.get("price")]
        avg_p  = sum(prices) / len(prices) if prices else 0
        t.add_row(bk, str(len(buys)), str(len(sells)),
                  f"${volume:,.2f}", f"${avg_p:,.2f}" if avg_p else dim("—"))
    print(t.render())

    print()
    # Fee summary
    total_fees = 0.0
    for f in fees:
        try:
            meta = json.loads(f["metadata"]) if isinstance(f["metadata"], str) else f["metadata"]
            total_fees += float(meta.get("fee", 0) or 0)
        except Exception:
            pass

    total_trades = len(fills)
    info_msg(f"Total fills in period data: {total_trades}")
    info_msg(f"Estimated total fees paid:  ${total_fees:.4f} USDT")
    if wallet:
        info_msg(f"Current balance:           ${float(wallet.available):.4f} USDT")
    print()
