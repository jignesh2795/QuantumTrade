"""
api.rest.routes.orders — GET /api/v1/orders + POST /api/v1/orders (Step 8).

GET  /api/v1/orders — event-sourced order list (newest first, ?limit=N).
POST /api/v1/orders — submit an order intent through the domain pipeline:

    REST → BotSession.service.submit_intent()
              → TradingEngineService._execute_intent()
                  → OrderManager → RiskEngine → Broker

No REST handler may directly mutate Wallet, Position, StateStore, or call
BrokerAdapter.  All mutations flow through the shared TradingEngineService
event pipeline (plan B.1/C.4/I.1-#8).

Error codes (plan K):
    ERR_BAD_REQUEST       400  malformed JSON body (caught by handler.py)
    ERR_VALIDATION        422  missing/invalid field values
    ERR_UNARMED           403  live mode not armed
    ERR_SERVICE_NOT_RUNNING 409  service stopped or no market data yet
    ERR_ORDER_REJECTED    422  risk engine rejected the intent
"""

from decimal import Decimal, InvalidOperation
from typing import Any, Dict

from api.rest.context import ApiContext
from api.rest.router import ApiError
from api.rest.routes._utils import event_log_view, parse_limit, read_event_rows

_ORDER_EVENTS = (
    "OrderSubmitted",
    "OrderPartiallyFilled",
    "OrderFilled",
    "OrderRejected",
)

_VALID_SIDES = ("BUY", "SELL")
_VALID_ORDER_TYPES = ("MARKET", "LIMIT")


# ─── GET /api/v1/orders ──────────────────────────────────────────────────────


def handle_order_list(ctx: ApiContext, query: Dict[str, Any]) -> Dict[str, Any]:
    """Return order events from the audit log, newest first."""
    limit = parse_limit(query)
    orders = []
    for row in read_event_rows(ctx.config.resolved_db_path(), limit):
        if row.get("event_type") in _ORDER_EVENTS:
            view = event_log_view(row)
            orders.append(
                {
                    "id": view["id"],
                    "timestamp": view["timestamp"],
                    "type": view["type"],
                    "metadata": view["metadata"],
                }
            )
    return {"orders": orders, "limit": limit}


# ─── POST /api/v1/orders ─────────────────────────────────────────────────────


def handle_order_submit(ctx: ApiContext, body: Dict[str, Any]):
    """
    Submit an order intent through the domain pipeline.

    Returns (201, {...}) on acceptance; raises ApiError on any error so the
    handler's single choke-point converts it to the standard envelope.
    """
    # ── 1. Required fields ────────────────────────────────────────────────
    symbol = body.get("symbol")
    side = body.get("side")
    order_type = body.get("order_type")
    quantity_raw = body.get("quantity")

    missing = [
        f for f, v in (
            ("symbol", symbol),
            ("side", side),
            ("order_type", order_type),
            ("quantity", quantity_raw),
        )
        if v is None or str(v).strip() == ""
    ]
    if missing:
        raise ApiError(
            422, "ERR_VALIDATION",
            f"Missing required fields: {', '.join(missing)}",
        )

    # ── 2. Enum validation ────────────────────────────────────────────────
    side_upper = str(side).upper()
    if side_upper not in _VALID_SIDES:
        raise ApiError(
            422, "ERR_VALIDATION",
            f"Invalid side {side!r}. Must be one of: {', '.join(_VALID_SIDES)}",
        )

    order_type_upper = str(order_type).upper()
    if order_type_upper not in _VALID_ORDER_TYPES:
        raise ApiError(
            422, "ERR_VALIDATION",
            f"Invalid order_type {order_type!r}. Must be one of: "
            f"{', '.join(_VALID_ORDER_TYPES)}",
        )

    # ── 3. Decimal parsing ────────────────────────────────────────────────
    try:
        quantity = Decimal(str(quantity_raw))
    except (InvalidOperation, ValueError, TypeError):
        raise ApiError(422, "ERR_VALIDATION", f"Invalid quantity: {quantity_raw!r}")

    if not quantity.is_finite() or quantity <= Decimal("0"):
        raise ApiError(422, "ERR_VALIDATION", "quantity must be finite and positive")

    price: Decimal | None = None
    price_raw = body.get("price")
    if price_raw is not None and str(price_raw).strip() not in ("", "0", "0.0"):
        try:
            price = Decimal(str(price_raw))
        except (InvalidOperation, ValueError, TypeError):
            raise ApiError(422, "ERR_VALIDATION", f"Invalid price: {price_raw!r}")
        if not price.is_finite() or price <= Decimal("0"):
            raise ApiError(422, "ERR_VALIDATION", "price must be finite and positive when specified")

    # ── 4. MARKET price-forging guard (plan C.4) ──────────────────────────
    if order_type_upper == "MARKET" and price is not None:
        raise ApiError(
            422, "ERR_VALIDATION",
            "MARKET orders must not specify a price (use null or omit the field)",
        )

    # LIMIT requires an explicit price
    if order_type_upper == "LIMIT" and price is None:
        raise ApiError(
            422, "ERR_VALIDATION",
            "LIMIT orders require a positive price",
        )

    # ── 5. Live-mode arm gate (plan K.4) ─────────────────────────────────
    if ctx.config.mode == "live" and not ctx.service.reconciliation_ready:
        raise ApiError(
            409, "ERR_RECONCILIATION_REQUIRED",
            "Live account startup reconciliation has not been confirmed",
        )
    if ctx.config.mode == "live" and (
        not ctx.arm.is_armed or not service.is_live_armed
    ):
        raise ApiError(
            403, "ERR_UNARMED",
            "Live-mode order submission requires prior arming "
            "(POST /api/v1/mode/live/arm with the exact confirmation phrase)",
        )

    # ── 6. Service + market data availability ─────────────────────────────
    service = ctx.service
    if not service.is_running:
        raise ApiError(
            409, "ERR_SERVICE_NOT_RUNNING",
            "Trading service is not running. Start a session first "
            "(POST /api/v1/session/start)",
        )

    # Market snapshot: prefer the live BotSession snapshot; fall back to
    # whatever the paper broker last received (e.g. from a direct tick in tests).
    snapshot = None
    session = ctx.session
    if session is not None:
        snapshot = session.last_snapshot
    if snapshot is None:
        from adapters.broker_facade import PaperBrokerAdapter
        if isinstance(service.broker, PaperBrokerAdapter):
            snapshot = service.paper_broker._latest_snapshots.get(service.symbol)
    if snapshot is None:
        raise ApiError(
            409, "ERR_SERVICE_NOT_RUNNING",
            "No market snapshot available yet. Wait for the first poll or "
            "seed the paper broker with a snapshot.",
        )

    # ── 7. Build intent + submit through the domain pipeline ──────────────
    from core.contracts.trade_intent import TradeIntent

    intent = TradeIntent(
        symbol=str(symbol),
        side=side_upper,
        order_type=order_type_upper,
        quantity=quantity,
        price=price,
        strategy_id=body.get("strategy_id") or "API",
    )

    try:
        ok, ex_order, reason = service.submit_intent(intent, snapshot)
    except RuntimeError as exc:
        raise ApiError(409, "ERR_SERVICE_NOT_RUNNING", str(exc)) from exc

    if not ok:
        reason_text = reason or "REJECTED"
        gate_code = reason_text.split(":", 1)[0] if reason_text.startswith("ERR_") else "ERR_ORDER_REJECTED"
        status_by_code = {
            "ERR_SAFETY_HALTED": 423,
            "ERR_DAILY_LOSS_LIMIT": 423,
            "ERR_CIRCUIT_BREAKER": 423,
            "ERR_LIVE_NOT_ARMED": 403,
            "ERR_RECONCILIATION_REQUIRED": 409,
            "ERR_SNAPSHOT_POLICY_MISSING": 503,
            "ERR_SNAPSHOT_POLICY_INVALID": 503,
            "ERR_SNAPSHOT_STALE": 422,
            "ERR_SNAPSHOT_FUTURE": 422,
            "ERR_SNAPSHOT_INVALID": 422,
            "ERR_SYMBOL_MISMATCH": 422,
            "ERR_INTENT_INVALID": 422,
            "ERR_SELL_NO_INVENTORY": 422,
            "ERR_SELL_EXCEEDS_POSITION": 422,
            "ERR_SELL_EXCEEDS_FREE_BASE": 422,
            "ERR_SPREAD_LIMIT": 422,
            "ERR_HOURLY_TRADE_LIMIT": 429,
            "ERR_EQUITY_INVALID": 409,
        }
        status = status_by_code.get(gate_code, 422)
        message = (
            reason_text.split(":", 1)[1].strip()
            if gate_code != "ERR_ORDER_REJECTED" and ":" in reason_text
            else "Order was rejected by the risk engine"
        )
        raise ApiError(
            status, gate_code, message,
            details={"reason": reason_text},
        )

    # ── 8. Build response ─────────────────────────────────────────────────
    status_val = ex_order.status if ex_order else "SUBMITTED"
    order_id = (
        getattr(ex_order, "exchange_order_id", None) if ex_order else None
    )
    return 201, {
        "status": status_val,
        "exchange_order_id": order_id,
        "symbol": str(symbol),
        "side": side_upper,
        "order_type": order_type_upper,
        "quantity": str(quantity),
        "price": str(price) if price is not None else None,
    }