"""
test_rest_contract.py — REST contract tests over real sockets (v1.6 Step 2).

Brings up ApiServer on an ephemeral port and exercises every read-only route:
envelope shape, string money, auth boundary, 404/405/400/413/500 handling,
and proof that GET handlers never mutate trading state.
"""

import json
import os
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal

from api.config import ApiConfig
from api.server import ApiServer
from core.contracts.market_snapshot import MarketSnapshot
from core.position.position import Position


def _make_server() -> ApiServer:
    return ApiServer(ApiConfig(
        port=0,
        token="test-token",
        mode="paper",
        symbol="BTCUSDT",
        db_path=os.path.join(tempfile.mkdtemp(), "test_state.db"),
    ))


def _request(port, method, path, token=None, body=None, content_type=None):
    """Real HTTP round-trip. Returns (status, payload, headers)."""
    headers = {}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        headers["Content-Type"] = content_type or "application/json"
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        method=method,
        data=body,
        headers=headers,
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8")), dict(resp.headers)
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8")), dict(err.headers)


def _snapshot(price="50000.25") -> MarketSnapshot:
    return MarketSnapshot(
        symbol="BTCUSDT",
        timestamp=datetime.now(timezone.utc),
        last_trade_price=Decimal(price),
    )


class TestHealthRoute:
    def test_health_is_public(self):
        with _make_server() as server:
            status, payload, _ = _request(server.port, "GET", "/health")
        assert status == 200
        assert payload == {"ok": True, "data": {"status": "ok"}}

    def test_health_ignores_bad_token(self):
        with _make_server() as server:
            status, payload, _ = _request(server.port, "GET", "/health", token="nope")
        assert status == 200
        assert payload["ok"] is True


class TestAuthBoundary:
    def test_missing_token_unauthorized(self):
        with _make_server() as server:
            status, payload, headers = _request(server.port, "GET", "/api/v1/status")
        assert status == 401
        assert payload["ok"] is False
        assert payload["error"]["code"] == "ERR_UNAUTHORIZED"
        assert "Bearer" in headers.get("WWW-Authenticate", "")

    def test_wrong_token_unauthorized(self):
        with _make_server() as server:
            status, payload, _ = _request(server.port, "GET", "/api/v1/status", token="wrong")
        assert status == 401
        assert payload["error"]["code"] == "ERR_UNAUTHORIZED"

    def test_health_exempt_from_auth(self):
        with _make_server() as server:
            status, _, _ = _request(server.port, "GET", "/health")
        assert status == 200


class TestStatusRoute:
    def test_status_contract(self):
        with _make_server() as server:
            status, payload, _ = _request(server.port, "GET", "/api/v1/status", token="test-token")
        assert status == 200
        data = payload["data"]
        assert set(data) >= {
            "mode", "symbol", "is_running", "active_strategy", "balance",
            "available_balance", "reserved", "trade_count",
            "trailing_stop_enabled", "started_at",
        }
        assert data["mode"] == "paper"
        assert data["symbol"] == "BTCUSDT"
        assert data["is_running"] is False
        assert data["balance"] == "14.0"
        assert data["available_balance"] == "14.0"
        assert data["reserved"] == "0"
        assert isinstance(data["balance"], str)
        assert data["started_at"] is not None

    def test_health_and_status_envelopes(self):
        with _make_server() as server:
            _, status_payload, _ = _request(server.port, "GET", "/api/v1/status", token="test-token")
        assert status_payload["ok"] is True
        assert isinstance(status_payload["data"], dict)


class TestWalletPositionsRoutes:
    def test_wallet_money_strings(self):
        with _make_server() as server:
            _, payload, _ = _request(server.port, "GET", "/api/v1/wallet", token="test-token")
        assert payload["data"] == {
            "balance": "14.0", "reserved": "0", "available": "14.0",
        }

    def test_positions_empty_by_default(self):
        with _make_server() as server:
            _, payload, _ = _request(server.port, "GET", "/api/v1/positions", token="test-token")
        data = payload["data"]
        assert data["positions"] == []
        assert data["mark_price"] is None

    def test_positions_with_mark_to_market(self):
        with _make_server() as server:
            server.service.paper_broker.update_snapshot(_snapshot())
            server.service.position_manager.restore_position(
                Position.open("BTCUSDT", Decimal("0.0002"), Decimal("50000"))
            )
            _, payload, _ = _request(server.port, "GET", "/api/v1/positions", token="test-token")
        positions = payload["data"]["positions"]
        assert len(positions) == 1
        pos = positions[0]
        assert pos["symbol"] == "BTCUSDT"
        assert pos["quantity"] == "0.0002"
        assert pos["avg_price"] == "50000"
        assert pos["notional"] == "10.000050"
        assert pos["mark_price"] == "50000.25"
        assert pos["mark_pnl"] == "0.000050"
        assert pos["is_closed"] is False
        assert payload["data"]["mark_price"] == "50000.25"

    def test_positions_skip_closed(self):
        with _make_server() as server:
            server.service.paper_broker.update_snapshot(_snapshot())
            server.service.position_manager.restore_position(
                Position.open("BTCUSDT", Decimal("0.0002"), Decimal("50000"))
            )
            server.service.position_manager.restore_position(Position.closed("ETHUSDT"))
            _, payload, _ = _request(server.port, "GET", "/api/v1/positions", token="test-token")
        assert [p["symbol"] for p in payload["data"]["positions"]] == ["BTCUSDT"]
        assert all(p["is_closed"] is False for p in payload["data"]["positions"])


class TestMarketRoute:
    def test_market_404_without_data(self):
        with _make_server() as server:
            status, payload, _ = _request(
                server.port, "GET", "/api/v1/market/snapshot", token="test-token"
            )
        assert status == 404
        assert payload["error"]["code"] == "ERR_NO_MARKET_DATA"

    def test_market_returns_snapshot(self):
        with _make_server() as server:
            server.service.paper_broker.update_snapshot(_snapshot("50100.50"))
            _, payload, _ = _request(
                server.port, "GET", "/api/v1/market/snapshot", token="test-token"
            )
        data = payload["data"]
        assert data["symbol"] == "BTCUSDT"
        assert data["last_trade_price"] == "50100.50"


class TestEventsTradesOrdersRoutes:
    def test_events_empty(self):
        with _make_server() as server:
            _, payload, _ = _request(server.port, "GET", "/api/v1/events", token="test-token")
        assert payload["data"] == {"events": [], "limit": 100, "filter": None}

    def test_events_list_and_type_filter(self):
        with _make_server() as server:
            store = server.service.state_store
            store.log_event("OrderFilled", {"symbol": "BTCUSDT", "quantity": "0.0005"})
            store.log_event("WalletCredited", {"balance_after": "14.5"})
            store.log_event("OrderFilled", {"symbol": "BTCUSDT", "quantity": "0.0007"})
            _, all_payload, _ = _request(server.port, "GET", "/api/v1/events", token="test-token")
            _, filtered, _ = _request(
                server.port, "GET", "/api/v1/events?type=OrderFilled", token="test-token"
            )
        assert len(all_payload["data"]["events"]) == 3
        assert all_payload["data"]["filter"] is None
        assert [e["type"] for e in filtered["data"]["events"]] == [
            "OrderFilled", "OrderFilled",
        ]
        assert filtered["data"]["filter"] == "OrderFilled"

    def test_events_limit_validation(self):
        with _make_server() as server:
            for bad in ("abc", "0", "1001", "-3"):
                status, payload, _ = _request(
                    server.port, "GET", f"/api/v1/events?limit={bad}", token="test-token"
                )
                assert status == 400, bad
                assert payload["error"]["code"] == "ERR_VALIDATION", bad

    def test_trades_from_fill_events(self):
        with _make_server() as server:
            server.service.state_store.log_event("OrderFilled", {
                "symbol": "BTCUSDT", "side": "BUY",
                "quantity": "0.0005", "price": "50000", "fee": "0",
            })
            _, payload, _ = _request(server.port, "GET", "/api/v1/trades", token="test-token")
        trades = payload["data"]["trades"]
        assert len(trades) == 1
        trade = trades[0]
        assert trade["side"] == "BUY"
        assert trade["quantity"] == "0.0005"
        assert trade["price"] == "50000"
        assert trade["fee"] == "0"
        assert trade["id"] is not None
        assert trade["timestamp"] is not None

    def test_orders_list_includes_order_events_only(self):
        with _make_server() as server:
            store = server.service.state_store
            store.log_event("OrderSubmitted", {"symbol": "BTCUSDT"})
            store.log_event("OrderFilled", {"symbol": "BTCUSDT"})
            store.log_event("OrderRejected", {"symbol": "BTCUSDT", "reason": "min_notional"})
            store.log_event("PositionOpened", {"symbol": "BTCUSDT"})
            _, payload, _ = _request(server.port, "GET", "/api/v1/orders", token="test-token")
        types = [o["type"] for o in payload["data"]["orders"]]
        assert types == ["OrderRejected", "OrderFilled", "OrderSubmitted"]
        assert "PositionOpened" not in types


class TestSessionAndSafetyRoutes:
    def test_session_overview(self):
        with _make_server() as server:
            _, payload, _ = _request(server.port, "GET", "/api/v1/session", token="test-token")
        data = payload["data"]
        assert data["mode"] == "paper"
        assert data["is_running"] is False
        assert data["poll_interval_seconds"] == 60.0
        assert data["db_path"] == server.config.resolved_db_path()
        assert data["started_at"] is not None

    def test_safety_state(self):
        with _make_server() as server:
            _, payload, _ = _request(server.port, "GET", "/api/v1/safety", token="test-token")
        data = payload["data"]
        assert data["circuit_breaker_active"] is False
        assert data["daily_starting_balance"] == "14.0"
        assert data["daily_loss_pct"] == "0"
        assert data["max_loss_per_day_pct"] == "10"
        assert data["max_trades_per_hour"] == 20


class TestErrorHandling:
    def test_unknown_route_404(self):
        with _make_server() as server:
            status, payload, _ = _request(
                server.port, "GET", "/api/v1/nope", token="test-token"
            )
        assert status == 404
        assert payload["error"]["code"] == "ERR_NOT_FOUND"

    def test_wrong_method_405_with_allow(self):
        with _make_server() as server:
            status, payload, headers = _request(
                server.port, "POST", "/api/v1/status", token="test-token"
            )
        assert status == 405
        assert payload["error"]["code"] == "ERR_METHOD_NOT_ALLOWED"
        assert "GET" in headers.get("Allow", "")

    def test_payload_too_large_413(self):
        with _make_server() as server:
            status, payload, _ = _request(
                server.port, "POST", "/api/v1/status",
                token="test-token", body=b"x" * (16 * 1024 + 1),
            )
        assert status == 413
        assert payload["error"]["code"] == "ERR_PAYLOAD_TOO_LARGE"

    def test_handler_exception_500_generic_body(self):
        with _make_server() as server:

            def boom(ctx, query):
                raise RuntimeError("boom-secret-detail")

            server.router.register("GET", "/api/v1/_boom", boom)
            status, payload, _ = _request(server.port, "GET", "/api/v1/_boom", token="test-token")
        assert status == 500
        assert payload["error"]["code"] == "ERR_INTERNAL"
        assert "boom-secret-detail" not in json.dumps(payload)

    def test_router_errors_become_envelopes(self):
        with _make_server() as server:
            status, payload, _ = _request(
                server.port, "GET", "/api/v1/events?limit=999", token="test-token"
            )
        assert status == 200
        assert len(payload["data"]["events"]) == 0


class TestReadOnlyGuarantee:
    def test_gets_do_not_mutate_state(self):
        with _make_server() as server:
            before_wallet = server.service.get_wallet()
            before_count = server.service.trade_count
            before_events = server.service.state_store.get_event_log(100)

            paths = [
                "/api/v1/status", "/api/v1/safety", "/api/v1/session",
                "/api/v1/wallet", "/api/v1/positions", "/api/v1/orders",
                "/api/v1/events", "/api/v1/trades",
            ]
            for path in paths:
                status, _, _ = _request(server.port, "GET", path, token="test-token")
                assert status == 200, path

            after_wallet = server.service.get_wallet()
            after_count = server.service.trade_count
            after_events = server.service.state_store.get_event_log(100)
        assert after_wallet.balance == before_wallet.balance
        assert after_wallet.reserved == before_wallet.reserved
        assert after_count == before_count
        assert len(after_events) == len(before_events)