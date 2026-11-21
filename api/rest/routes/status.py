"""
api.rest.routes.status — GET /health, /api/v1/status, /api/v1/safety, /api/v1/session.

All handlers are read-only views over the service; money values are strings
(plan C.3). The session view is contract-compatible with the BotSession era
(Step 5 replaces its backing, not its shape).
"""

from decimal import Decimal
from typing import Any, Dict

from api.rest.context import ApiContext
from api.rest.routes._utils import money


def handle_health(ctx: ApiContext, query: Dict[str, Any]) -> Dict[str, Any]:
    """Liveness probe. Unversioned and unauthenticated by design."""
    return {"status": "ok"}


def handle_status(ctx: ApiContext, query: Dict[str, Any]) -> Dict[str, Any]:
    """Current engine status: balances, counts, running state (plan C.3)."""
    s = ctx.service.get_status()
    wallet = ctx.service.get_wallet()
    return {
        "mode": s["mode"],
        "symbol": s["symbol"],
        "is_running": s["is_running"],
        "active_strategy": s["active_strategy"],
        "balance": money(wallet.balance),
        "available_balance": money(wallet.available),
        "reserved": money(wallet.reserved),
        "trade_count": s["trade_count"],
        "trailing_stop_enabled": s["trailing_stop_enabled"],
        "started_at": ctx.started_at.isoformat() if ctx.started_at else None,
    }


def handle_safety(ctx: ApiContext, query: Dict[str, Any]) -> Dict[str, Any]:
    """Safety monitor state: circuit breaker, daily loss, rate limits."""
    monitor = ctx.service.safety_monitor
    wallet = ctx.service.get_wallet()
    daily_pct = Decimal("0")
    if monitor.daily_starting_balance > 0:
        daily_pct = (
            (monitor.daily_starting_balance - wallet.balance)
            / monitor.daily_starting_balance
            * Decimal("100")
        )
    return {
        "circuit_breaker_active": monitor.is_circuit_breaker_active(),
        "daily_starting_balance": money(monitor.daily_starting_balance),
        "daily_loss_pct": money(daily_pct),
        "max_loss_per_day_pct": money(monitor.config.max_loss_per_day_pct),
        "max_trades_per_hour": monitor.config.max_trades_per_hour,
        "max_spread_pct": money(monitor.config.max_spread_pct),
        "max_price_move_pct": money(monitor.config.max_price_move_pct),
    }


def handle_session(ctx: ApiContext, query: Dict[str, Any]) -> Dict[str, Any]:
    """Session overview. Backed by the shared BotSession (Step 7)."""
    s = ctx.service.get_status()
    session = ctx.session
    base = {
        "mode": s["mode"],
        "symbol": s["symbol"],
        "is_running": s["is_running"],
        "active_strategy": s["active_strategy"],
        "poll_interval_seconds": ctx.config.poll_interval_seconds,
        "db_path": ctx.config.resolved_db_path(),
        "started_at": ctx.started_at.isoformat() if ctx.started_at else None,
        "session_active": session is not None,
    }
    if session is None:
        base.update({
            "session_running": False,
            "poll_count": 0,
            "tick_count": 0,
            "last_snapshot": None,
            "halted_reason": None,
        })
        return base

    last = session.last_snapshot
    base.update({
        "session_running": session.is_running,
        "poll_count": session.poll_count,
        "tick_count": session.tick_count,
        "last_snapshot": (
            {
                "symbol": last.symbol,
                "timestamp": last.timestamp.isoformat(),
                "last_trade_price": money(last.last_trade_price),
            }
            if last is not None
            else None
        ),
        "halted_reason": session.halted_reason,
        "started_at": (
            session.started_at.isoformat()
            if session.started_at is not None
            else base["started_at"]
        ),
        "safety": session.safety_state(),
    })
    return base