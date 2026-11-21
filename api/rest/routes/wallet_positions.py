"""
api.rest.routes.wallet_positions — GET /api/v1/wallet, /api/v1/positions.

Read-only: wallet state and open positions with mark-to-market vs the last
known price (null when no snapshot has been seen yet). Never mutates.
"""

from decimal import Decimal
from typing import Any, Dict, Optional

from api.rest.context import ApiContext
from api.rest.routes._utils import money, position_view


def _last_known_price(ctx: ApiContext) -> Optional[Decimal]:
    """Current mark price from the active broker, or None if unknown."""
    try:
        snapshot = ctx.service.broker.get_market_snapshot(ctx.config.symbol)
    except (ValueError, RuntimeError):
        return None
    return snapshot.last_trade_price


def handle_wallet(ctx: ApiContext, query: Dict[str, Any]) -> Dict[str, Any]:
    wallet = ctx.service.get_wallet()
    return {
        "balance": money(wallet.balance),
        "reserved": money(wallet.reserved),
        "available": money(wallet.available),
    }


def handle_positions(ctx: ApiContext, query: Dict[str, Any]) -> Dict[str, Any]:
    last_price = _last_known_price(ctx)
    positions = [
        position_view(pos, last_price)
        for pos in ctx.service.get_positions().values()
        if not pos.is_closed
    ]
    return {"positions": positions, "mark_price": money(last_price) if last_price else None}