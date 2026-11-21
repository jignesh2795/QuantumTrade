"""
api.rest.routes — route registration (v1.6, plan C.2).

Step 2 registers GET-only handlers. Step 7 adds the session-control POSTs
(start/stop/strategy/arm). Step 8 adds POST /api/v1/orders (order-write
access layer — all submissions enter via TradingEngineService.submit_intent).
The two empty scaffold dirs from the older handoff (api/rest/middleware/,
api/websocket/handlers/) are absorbed here — no middleware indirection
(handler.py is the single error wrapper) and WS frames live in
api/websocket/frames.py instead.
"""

from typing import TYPE_CHECKING

from api.rest.routes import (
    market_events,
    orders,
    session_control,
    status,
    wallet_positions,
)

if TYPE_CHECKING:
    from api.rest.router import Router


def register_read_routes(router: "Router") -> None:
    """Register every read-only (and /health) route."""
    router.register("GET", "/health", status.handle_health)
    router.register("GET", "/api/v1/status", status.handle_status)
    router.register("GET", "/api/v1/safety", status.handle_safety)
    router.register("GET", "/api/v1/session", status.handle_session)
    router.register("GET", "/api/v1/wallet", wallet_positions.handle_wallet)
    router.register("GET", "/api/v1/positions", wallet_positions.handle_positions)
    router.register("GET", "/api/v1/orders", orders.handle_order_list)
    router.register("GET", "/api/v1/market/snapshot", market_events.handle_market)
    router.register("GET", "/api/v1/events", market_events.handle_events)
    router.register("GET", "/api/v1/trades", market_events.handle_trades)


def register_control_routes(router: "Router") -> None:
    """Register every session-control and order-write POST route (Steps 7–8)."""
    router.register("POST", "/api/v1/session/start", session_control.handle_start)
    router.register("POST", "/api/v1/session/stop", session_control.handle_stop)
    router.register("POST", "/api/v1/session/strategy", session_control.handle_strategy)
    router.register("POST", "/api/v1/mode/live/arm", session_control.handle_arm)
    # Step 8: order-write access layer
    router.register("POST", "/api/v1/orders", orders.handle_order_submit)