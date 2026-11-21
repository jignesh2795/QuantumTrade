"""
api.rest.routes._utils — shared read-only view helpers (v1.6, private).

Pure presentation: converts domain objects into JSONable payloads.
Called only by route handlers; never mutates domain state.
"""

import json
from decimal import Decimal
from typing import Any, Optional

from api.rest.router import ApiError
from core.position.position import Position
from infra.persistence.state_store import StateStore


def read_event_rows(db_path: str, limit: int) -> list[dict]:
    """
    Read the event_log with a thread-local StateStore instance.

    StateStore keeps ONE sqlite connection for its lifetime and sqlite forbids
    cross-thread use; routes run on request threads, so we open a short-lived
    store per request (same file, same schema — infra/ stays untouched).
    """
    store = StateStore(db_path)
    try:
        return store.get_event_log(limit=limit)
    finally:
        store.close()


def money(value: Any) -> str:
    """Every monetary value leaves the API as a string — never float."""
    if value is None:
        return "0"
    return str(Decimal(str(value)))


def parse_limit(query: dict, default: int = 100, maximum: int = 1000) -> int:
    """Validate the ?limit= query parameter (1..maximum).

    The handler flattens query values to plain strings; tolerate lists too
    (defensive: router-level callers may pass raw parse_qs output).
    """
    raw = query.get("limit", str(default))
    if isinstance(raw, (list, tuple)):
        raw = raw[0] if raw else str(default)
    try:
        limit = int(raw)
    except (TypeError, ValueError):
        raise ApiError(400, "ERR_VALIDATION", f"limit must be an integer, got {raw!r}")
    if not (1 <= limit <= maximum):
        raise ApiError(400, "ERR_VALIDATION", f"limit must be between 1 and {maximum}")
    return limit


def parse_type(query: dict) -> Optional[str]:
    """Optional ?type= event-type filter; empty string means no filter."""
    raw = query.get("type", "")
    if isinstance(raw, (list, tuple)):
        raw = raw[0] if raw else ""
    return raw or None


def event_log_view(row: dict) -> dict:
    """event_log row -> JSONable event view (metadata JSON parsed)."""
    try:
        metadata = json.loads(row.get("metadata", "{}"))
    except (TypeError, ValueError):
        metadata = {}
    return {
        "id": row.get("id"),
        "type": row.get("event_type"),
        "timestamp": row.get("recorded_at"),
        "metadata": metadata,
    }


def position_view(position: Position, last_price: Optional[Decimal]) -> dict:
    """Position -> JSONable view. Mark fields are null when no price is known."""
    view: dict[str, Any] = {
        "symbol": position.symbol,
        "quantity": money(position.quantity),
        "avg_price": money(position.avg_price),
        "realized_pnl": money(position.realized_pnl),
        "is_closed": position.is_closed,
        "mark_price": None,
        "notional": None,
        "mark_pnl": None,
    }
    if last_price is not None and not position.is_closed:
        notional = position.quantity * last_price
        mark_pnl = (last_price - position.avg_price) * position.quantity
        view["mark_price"] = money(last_price)
        view["notional"] = money(notional)
        view["mark_pnl"] = money(mark_pnl)
    return view