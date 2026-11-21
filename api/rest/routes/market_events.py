"""
api.rest.routes.market_events — GET /api/v1/market/snapshot, /events, /trades.

- market/snapshot: fetched on demand from the active broker until the
  BotSession poll loop lands (Step 5); 404 when no data is available.
- events: append-only audit log from StateStore with ?limit and ?type filters.
- trades: OrderFilled events flattened into trade rows.
"""

from typing import Any, Dict

from api.rest.context import ApiContext
from api.rest.router import ApiError
from api.rest.routes._utils import (
    event_log_view,
    parse_limit,
    parse_type,
    read_event_rows,
)


def handle_market(ctx: ApiContext, query: Dict[str, Any]) -> Dict[str, Any]:
    try:
        snapshot = ctx.service.broker.get_market_snapshot(ctx.config.symbol)
    except (ValueError, RuntimeError):
        raise ApiError(
            404,
            "ERR_NO_MARKET_DATA",
            f"No market snapshot available for {ctx.config.symbol} — "
            "no session is polling yet.",
        )
    return snapshot.to_dict()


def _event_rows(ctx: ApiContext, limit: int, event_type: Any) -> list:
    rows = read_event_rows(ctx.config.resolved_db_path(), limit)
    if event_type:
        rows = [row for row in rows if row.get("event_type") == event_type]
    return [event_log_view(row) for row in rows]


def handle_events(ctx: ApiContext, query: Dict[str, Any]) -> Dict[str, Any]:
    limit = parse_limit(query)
    event_type = parse_type(query)
    return {
        "events": _event_rows(ctx, limit, event_type),
        "limit": limit,
        "filter": event_type,
    }


def handle_trades(ctx: ApiContext, query: Dict[str, Any]) -> Dict[str, Any]:
    limit = parse_limit(query)
    trades = []
    for view in _event_rows(ctx, limit, "OrderFilled"):
        meta = view["metadata"]
        trades.append(
            {
                "id": view["id"],
                "timestamp": view["timestamp"],
                "symbol": meta.get("symbol"),
                "side": meta.get("side"),
                "quantity": meta.get("quantity"),
                "price": meta.get("price"),
                "fee": meta.get("fee"),
            }
        )
    return {"trades": trades, "limit": limit}