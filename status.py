"""
status.py — Trading bot status dashboard.

Reads from the SQLite StateStore (paper or live) and prints a
clean terminal snapshot: wallet balance, open positions, recent fills,
session P&L, and audit trail.

Usage:
  python status.py               # paper trading state (default)
  python status.py --live        # live trading state
  python status.py --watch       # refresh every 10s (like watch)
  python status.py --watch --interval 30
  python status.py --log 50      # show last 50 audit log entries
"""

import argparse
import os
import sys
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from infra.persistence.state_store import StateStore

PAPER_DB = Path(__file__).parent / "data" / "paper_trading_state.db"
LIVE_DB  = Path(__file__).parent / "data" / "live_trading_state.db"

# ANSI colours
GREEN  = "\033[92m"
RED    = "\033[91m"
YELLOW = "\033[93m"
BLUE   = "\033[94m"
BOLD   = "\033[1m"
DIM    = "\033[2m"
RESET  = "\033[0m"
CLEAR  = "\033[2J\033[H"


def coloured_pnl(value: Decimal) -> str:
    s = f"${value:+.4f}"
    if value > 0:
        return f"{GREEN}{s}{RESET}"
    if value < 0:
        return f"{RED}{s}{RESET}"
    return s


def coloured_side(side: str) -> str:
    if side.upper() == "BUY":
        return f"{GREEN}BUY {RESET}"
    return f"{RED}SELL{RESET}"


def render_dashboard(store: StateStore, mode: str) -> str:
    """Build the full dashboard string."""
    lines = []
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    # ── Header ────────────────────────────────────────────────────────────────
    lines.append(f"{BOLD}{'─'*58}{RESET}")
    lines.append(f"{BOLD}  QuantumTrade Status  [{mode.upper()}]        {DIM}{ts}{RESET}")
    lines.append(f"{BOLD}{'─'*58}{RESET}")

    # ── Wallet ────────────────────────────────────────────────────────────────
    wallet, positions = store.load()

    if wallet is None:
        lines.append(f"\n  {YELLOW}⚠️  No state found. Has trading started yet?{RESET}")
        lines.append(f"  Run: python paper_trade.py")
        return "\n".join(lines)

    avail = wallet.balance - wallet.reserved
    lines.append(f"\n  {BOLD}Wallet{RESET}")
    lines.append(f"    Balance:    {BOLD}${wallet.balance:.4f}{RESET} USDT")
    lines.append(f"    Reserved:   ${wallet.reserved:.4f} USDT")
    lines.append(f"    Available:  {BLUE}${avail:.4f}{RESET} USDT")

    # ── Positions ─────────────────────────────────────────────────────────────
    open_pos = {s: p for s, p in positions.items() if not p.is_closed}
    lines.append(f"\n  {BOLD}Open Positions{RESET}  ({len(open_pos)})")
    if open_pos:
        for sym, pos in open_pos.items():
            notional = pos.quantity * pos.avg_price
            lines.append(
                f"    {BLUE}{sym}{RESET}  "
                f"qty={pos.quantity}  "
                f"@ ${pos.avg_price:,.2f}  "
                f"notional=${notional:.4f}"
            )
    else:
        lines.append(f"    {DIM}None{RESET}")

    # ── Recent Fills (from event log) ─────────────────────────────────────────
    events = store.get_event_log(limit=50)
    fills = [e for e in events
             if e["event_type"] in ("OrderFilled", "WalletFeeDebited", "WalletDebited", "WalletCredited")]
    fills = fills[:10]  # last 10 relevant events

    lines.append(f"\n  {BOLD}Recent Activity{RESET}  (last {len(fills)})")
    if fills:
        for e in reversed(fills):
            import json
            try:
                meta = json.loads(e["metadata"]) if isinstance(e["metadata"], str) else e["metadata"]
            except Exception:
                meta = {}
            ts_short = e["recorded_at"][:16].replace("T", " ")
            ev = e["event_type"]

            if ev == "OrderFilled":
                side  = meta.get("side", "?")
                qty   = meta.get("filled_quantity", "?")
                price = meta.get("price", "?")
                sym   = meta.get("symbol", "?")
                lines.append(
                    f"    {ts_short}  {coloured_side(side)}  "
                    f"{qty} {sym} @ ${price}"
                )
            elif ev == "WalletFeeDebited":
                fee = meta.get("fee", "?")
                lines.append(f"    {ts_short}  {DIM}Fee  -${fee}{RESET}")
    else:
        lines.append(f"    {DIM}No activity yet{RESET}")

    # ── Session P&L ───────────────────────────────────────────────────────────
    # Read meta from DB for creation time
    all_events = store.get_event_log(limit=1000)
    fill_events = [e for e in all_events if e["event_type"] == "OrderFilled"]
    n_fills = len(fill_events)

    # Estimate session start from first event
    if all_events:
        first_ts = all_events[-1]["recorded_at"][:16].replace("T", " ")
    else:
        first_ts = "—"

    lines.append(f"\n  {BOLD}Session Stats{RESET}")
    lines.append(f"    Total fills:  {n_fills}")
    lines.append(f"    First event:  {first_ts} UTC")
    lines.append(f"    DB:           {store.db_path}")

    lines.append(f"\n{BOLD}{'─'*58}{RESET}")
    return "\n".join(lines)


def show_log(store: StateStore, limit: int) -> None:
    """Print full audit log."""
    events = store.get_event_log(limit=limit)
    import json

    print(f"\n{'─'*70}")
    print(f"  Audit Log  (last {len(events)} entries)")
    print(f"{'─'*70}")
    print(f"  {'#':>4}  {'Time':>16}  {'Event':<28}  Details")
    print(f"  {'─'*4}  {'─'*16}  {'─'*28}  {'─'*20}")

    for e in reversed(events):
        try:
            meta = json.loads(e["metadata"]) if isinstance(e["metadata"], str) else e["metadata"]
        except Exception:
            meta = {}
        ts = e["recorded_at"][:16].replace("T", " ")
        ev = e["event_type"]

        detail = ""
        if ev == "OrderFilled":
            detail = (f"{meta.get('side','?')} {meta.get('filled_quantity','?')} "
                      f"{meta.get('symbol','?')} @ ${meta.get('price','?')}")
        elif ev == "WalletFeeDebited":
            detail = f"fee=${meta.get('fee','?')}"
        elif ev in ("WalletDebited", "WalletCredited"):
            detail = f"amount=${meta.get('amount', meta.get('fee', '?'))}"
        elif ev in ("PositionOpened", "PositionClosed", "PositionIncreased", "PositionReduced"):
            detail = (f"qty={meta.get('quantity','?')} "
                      f"price=${meta.get('avg_price','?')}")

        print(f"  {e['id']:>4}  {ts}  {ev:<28}  {detail}")

    print(f"{'─'*70}\n")


def main():
    parser = argparse.ArgumentParser(
        description="QuantumTrade status dashboard",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python status.py               # paper trading state
  python status.py --live        # live trading state
  python status.py --watch       # auto-refresh every 10s
  python status.py --log 100     # show 100 audit log entries
        """,
    )
    parser.add_argument("--live",     action="store_true", help="Show live trading state")
    parser.add_argument("--watch",    action="store_true", help="Auto-refresh dashboard")
    parser.add_argument("--interval", type=int,  default=10,  help="Refresh interval (seconds)")
    parser.add_argument("--log",      type=int,  default=0,   help="Show N audit log entries then exit")
    args = parser.parse_args()

    db_path = LIVE_DB if args.live else PAPER_DB
    mode    = "live" if args.live else "paper"

    if not db_path.exists():
        print(f"\n  ⚠️  No state DB found at: {db_path}")
        print(f"  Trading hasn't started yet.")
        print(f"  Run: python paper_trade.py\n")
        return

    store = StateStore(db_path)

    if args.log > 0:
        show_log(store, limit=args.log)
        return

    if args.watch:
        try:
            while True:
                print(CLEAR, end="")
                print(render_dashboard(store, mode))
                print(f"\n  {DIM}Auto-refreshing every {args.interval}s — Ctrl+C to exit{RESET}")
                time.sleep(args.interval)
        except KeyboardInterrupt:
            print("\n  Stopped.\n")
    else:
        print(render_dashboard(store, mode))


if __name__ == "__main__":
    main()
