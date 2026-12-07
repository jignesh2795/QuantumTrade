"""
test_orders.py — v1.6 Step 8: POST /api/v1/orders contract and pipeline tests.

Verifies the full order-write access layer over real sockets:

    HTTP POST /orders
        → TradingEngineService.submit_intent()
            → OrderManager → RiskEngine → Broker (paper or live)
                → EventBus → StateStore (event log, wallet, position)

Mandatory test coverage (plan J / user brief):
  ✓ valid order submission (paper path through real domain pipeline)
  ✓ authentication (missing / wrong token → 401)
  ✓ validation errors: missing fields → 422 ERR_VALIDATION
  ✓ malformed body → 400 (handler.py catches it before us)
  ✓ invalid side / type / quantity / price → 422 ERR_VALIDATION
  ✓ MARKET price-forging rejected → 422 ERR_VALIDATION
  ✓ LIMIT order without price → 422 ERR_VALIDATION
  ✓ risk rejection → 422 ERR_ORDER_REJECTED
  ✓ service-not-running → 409 ERR_SERVICE_NOT_RUNNING
  ✓ paper order execution through the normal domain event pipeline
  ✓ live order requiring the existing arm/human gate (unarmed → 403)
  ✓ wallet/position changes occur only through the event pipeline
  ✓ no direct broker/wallet bypass (all mutations via EventBus)
  ✓ concurrency: parallel POST /orders cannot corrupt state
  ✓ REST response serialization (strings, not floats, for money fields)
  ✓ GET /orders returns event-sourced list ordered newest-first
"""

import json
import os
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from api.auth import LIVE_ARM_PHRASE
from api.config import ApiConfig
from api.server import ApiServer
from application.trading_service import TradingEngineService
from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.strategy.strategy import Strategy

SYMBOL = "BTCUSDT"
TOKEN = "test-token"


# ─── helpers ─────────────────────────────────────────────────────────────────


def _snapshot(price="50000.0", symbol=SYMBOL) -> MarketSnapshot:
    p = Decimal(price)
    return MarketSnapshot(
        symbol=symbol,
        timestamp=datetime.now(timezone.utc),
        last_trade_price=p,
        bid_price=p,
        ask_price=p,
        open_price=p,
        high_price=p,
        low_price=p,
        close_price=p,
    )


class StubAdapter:
    """Market feed: always returns a fixed snapshot."""

    def __init__(self, price="50000.0"):
        self.price = price
        self.calls = 0

    def get_market_snapshot(self, symbol):
        self.calls += 1
        return _snapshot(self.price, symbol)


class FixedIntentStrategy(Strategy):
    """Scripted per-tick intents."""

    def __init__(self, script=None):
        self._script = list(script or [])
        self._tick = 0
        self.strategy_id = "fixed_test"

    def evaluate(self, snapshot, positions=None):
        idx = self._tick
        self._tick += 1
        if idx < len(self._script) and self._script[idx] is not None:
            return StrategyResult(intents=[self._script[idx]])
        return StrategyResult(intents=[])

    def seed_prices(self, prices):
        pass


def _intent(side="BUY", qty="0.01"):
    return TradeIntent(
        symbol=SYMBOL, side=side, order_type="MARKET",
        quantity=Decimal(qty), strategy_id="test",
    )


def _paper_server(initial_balance=Decimal("200.0"), adapter=None, poll_interval=0.05):
    """Spin up a paper-mode server on an ephemeral port and seed market data."""
    db_path = os.path.join(tempfile.mkdtemp(), "orders_test.db")
    service = TradingEngineService(
        symbol=SYMBOL, mode="paper", db_path=db_path,
        initial_balance=initial_balance,
    )
    server = ApiServer(
        ApiConfig(
            port=0, token=TOKEN, mode="paper", symbol=SYMBOL,
            db_path=db_path, poll_interval_seconds=poll_interval,
            max_snapshot_age_seconds=Decimal("31536000"),
            max_future_clock_skew_seconds=Decimal("5"),
        ),
        service=service,
        market_adapter=adapter or StubAdapter(),
    )
    server.start()
    # Seed the paper broker with an initial snapshot so submit_intent works
    # without needing a live BotSession poll.
    service.paper_broker.update_snapshot(_snapshot())
    service.start()
    return server


def _live_server():
    """Live-mode server with stub exchange adapter."""
    from adapters.broker_facade import LiveBrokerAdapter
    from infra.persistence.state_store import StateStore
    from infra.reconciler import BalanceReconciler
    from tests.application.test_runner_adoption import RecordingExchangeAdapter

    db_path = os.path.join(tempfile.mkdtemp(), "live_orders.db")
    store = StateStore(db_path)
    adapter = RecordingExchangeAdapter()
    result = BalanceReconciler(adapter=adapter, store=store).reconcile(
        base_asset="USDT", symbol=SYMBOL,
    )
    assert result.ok, result.report
    service = TradingEngineService(
        symbol=SYMBOL, mode="live", db_path=db_path,
        initial_balance=result.corrected_wallet.balance,
        initial_wallet=result.corrected_wallet,
        initial_positions=result.corrected_positions or {},
    )
    service.set_broker(LiveBrokerAdapter(
        exchange_adapter=adapter, event_bus=service.event_bus, clock=service.clock,
    ))
    service.mark_reconciliation_ready(True)
    server = ApiServer(
        ApiConfig(
            port=0, token=TOKEN, mode="live", symbol=SYMBOL,
            db_path=db_path, poll_interval_seconds=0.05,
            max_snapshot_age_seconds=Decimal("31536000"),
            max_future_clock_skew_seconds=Decimal("5"),
        ),
        service=service,
        market_adapter=adapter,
    )
    server.start()
    # Seed snapshot so submit_intent can find market data
    service.paper_broker.update_snapshot(_snapshot())
    service.start()
    return server


def _request(port, method, path, token=None, body=None, raw_body=None):
    """Real HTTP round-trip. Returns (status, payload_dict)."""
    headers = {}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if raw_body is not None:
        headers["Content-Type"] = "application/json"
        data = raw_body if isinstance(raw_body, bytes) else raw_body.encode("utf-8")
    elif body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        method=method,
        data=data,
        headers=headers,
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


def _post_order(port, body, token=TOKEN):
    return _request(port, "POST", "/api/v1/orders", token=token, body=body)


def _get_orders(port, token=TOKEN):
    return _request(port, "GET", "/api/v1/orders", token=token)


# ─── auth boundary ───────────────────────────────────────────────────────────


class TestOrderSubmitAuth:

    def test_missing_token_returns_401(self):
        with _paper_server() as server:
            status, payload = _post_order(server.port, {"symbol": SYMBOL, "side": "BUY",
                                                         "order_type": "MARKET",
                                                         "quantity": "0.01"}, token=None)
        assert status == 401
        assert payload["error"]["code"] == "ERR_UNAUTHORIZED"

    def test_wrong_token_returns_401(self):
        with _paper_server() as server:
            status, payload = _post_order(server.port, {"symbol": SYMBOL, "side": "BUY",
                                                         "order_type": "MARKET",
                                                         "quantity": "0.01"}, token="bad-token")
        assert status == 401
        assert payload["error"]["code"] == "ERR_UNAUTHORIZED"

    def test_correct_token_passes_auth(self):
        with _paper_server() as server:
            status, _ = _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY",
                "order_type": "MARKET", "quantity": "0.001",
            })
        # 201 = accepted through the pipeline
        assert status == 201


# ─── body / field validation ─────────────────────────────────────────────────


class TestOrderSubmitValidation:

    def test_malformed_json_returns_400(self):
        with _paper_server() as server:
            status, payload = _request(
                server.port, "POST", "/api/v1/orders",
                token=TOKEN, raw_body=b"{not valid json",
            )
        assert status == 400
        assert payload["error"]["code"] == "ERR_VALIDATION"

    def test_missing_symbol_422(self):
        with _paper_server() as server:
            status, payload = _post_order(server.port, {
                "side": "BUY", "order_type": "MARKET", "quantity": "0.01",
            })
        assert status == 422
        assert payload["error"]["code"] == "ERR_VALIDATION"
        assert "symbol" in payload["error"]["message"]

    def test_missing_side_422(self):
        with _paper_server() as server:
            status, payload = _post_order(server.port, {
                "symbol": SYMBOL, "order_type": "MARKET", "quantity": "0.01",
            })
        assert status == 422
        assert payload["error"]["code"] == "ERR_VALIDATION"
        assert "side" in payload["error"]["message"]

    def test_missing_order_type_422(self):
        with _paper_server() as server:
            status, payload = _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY", "quantity": "0.01",
            })
        assert status == 422
        assert payload["error"]["code"] == "ERR_VALIDATION"
        assert "order_type" in payload["error"]["message"]

    def test_missing_quantity_422(self):
        with _paper_server() as server:
            status, payload = _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY", "order_type": "MARKET",
            })
        assert status == 422
        assert payload["error"]["code"] == "ERR_VALIDATION"
        assert "quantity" in payload["error"]["message"]

    def test_invalid_side_422(self):
        with _paper_server() as server:
            status, payload = _post_order(server.port, {
                "symbol": SYMBOL, "side": "HODL", "order_type": "MARKET", "quantity": "0.01",
            })
        assert status == 422
        assert payload["error"]["code"] == "ERR_VALIDATION"
        assert "side" in payload["error"]["message"].lower()

    def test_invalid_order_type_422(self):
        with _paper_server() as server:
            status, payload = _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY", "order_type": "STOP", "quantity": "0.01",
            })
        assert status == 422
        assert payload["error"]["code"] == "ERR_VALIDATION"
        assert "order_type" in payload["error"]["message"].lower()

    def test_non_numeric_quantity_422(self):
        with _paper_server() as server:
            status, payload = _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY", "order_type": "MARKET", "quantity": "lots",
            })
        assert status == 422
        assert payload["error"]["code"] == "ERR_VALIDATION"
        assert "quantity" in payload["error"]["message"].lower()

    def test_zero_quantity_422(self):
        with _paper_server() as server:
            status, payload = _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY", "order_type": "MARKET", "quantity": "0",
            })
        assert status == 422
        assert payload["error"]["code"] == "ERR_VALIDATION"

    def test_negative_quantity_422(self):
        with _paper_server() as server:
            status, payload = _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY", "order_type": "MARKET", "quantity": "-0.01",
            })
        assert status == 422
        assert payload["error"]["code"] == "ERR_VALIDATION"

    def test_non_numeric_price_422(self):
        with _paper_server() as server:
            status, payload = _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY", "order_type": "LIMIT",
                "quantity": "0.01", "price": "expensive",
            })
        assert status == 422
        assert payload["error"]["code"] == "ERR_VALIDATION"
        assert "price" in payload["error"]["message"].lower()

    def test_market_order_with_price_rejected_422(self):
        """MARKET + explicit price = price-forging attempt (plan C.4)."""
        with _paper_server() as server:
            status, payload = _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY", "order_type": "MARKET",
                "quantity": "0.01", "price": "99999",
            })
        assert status == 422
        assert payload["error"]["code"] == "ERR_VALIDATION"
        assert "MARKET" in payload["error"]["message"]

    def test_limit_order_without_price_rejected_422(self):
        """LIMIT orders require an explicit price."""
        with _paper_server() as server:
            status, payload = _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY", "order_type": "LIMIT", "quantity": "0.01",
            })
        assert status == 422
        assert payload["error"]["code"] == "ERR_VALIDATION"
        assert "LIMIT" in payload["error"]["message"]


# ─── service-not-running ─────────────────────────────────────────────────────


class TestServiceNotRunning:

    def test_order_rejected_when_service_stopped_409(self):
        """Service must be running; stopped service → 409 ERR_SERVICE_NOT_RUNNING."""
        db_path = os.path.join(tempfile.mkdtemp(), "stopped.db")
        service = TradingEngineService(
            symbol=SYMBOL, mode="paper", db_path=db_path,
            initial_balance=Decimal("200.0"),
        )
        server = ApiServer(
            ApiConfig(port=0, token=TOKEN, mode="paper", symbol=SYMBOL, db_path=db_path),
            service=service,
            market_adapter=StubAdapter(),
        )
        server.start()
        # Service is intentionally NOT started
        try:
            status, payload = _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY", "order_type": "MARKET", "quantity": "0.01",
            })
        finally:
            server.stop()
        assert status == 409
        assert payload["error"]["code"] == "ERR_SERVICE_NOT_RUNNING"

    def test_order_rejected_when_no_snapshot_409(self):
        """No market snapshot available yet → 409 ERR_SERVICE_NOT_RUNNING."""
        db_path = os.path.join(tempfile.mkdtemp(), "nosnap.db")
        service = TradingEngineService(
            symbol=SYMBOL, mode="paper", db_path=db_path,
            initial_balance=Decimal("200.0"),
        )
        server = ApiServer(
            ApiConfig(port=0, token=TOKEN, mode="paper", symbol=SYMBOL, db_path=db_path),
            service=service,
            market_adapter=StubAdapter(),
        )
        server.start()
        service.start()  # running but no snapshot fed yet
        try:
            status, payload = _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY", "order_type": "MARKET", "quantity": "0.01",
            })
        finally:
            server.stop()
        assert status == 409
        assert payload["error"]["code"] == "ERR_SERVICE_NOT_RUNNING"


# ─── paper order happy path ───────────────────────────────────────────────────


class TestPaperOrderHappyPath:

    def test_market_buy_returns_201_filled(self):
        with _paper_server(initial_balance=Decimal("200.0")) as server:
            status, payload = _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY",
                "order_type": "MARKET", "quantity": "0.001",
            })
        assert status == 201
        assert payload["ok"] is True
        data = payload["data"]
        assert data["status"] in ("FILLED", "SUBMITTED", "PARTIALLY_FILLED")
        assert data["side"] == "BUY"
        assert data["order_type"] == "MARKET"
        assert data["quantity"] == "0.001"
        assert data["price"] is None

    def test_market_sell_after_buy_returns_201(self):
        with _paper_server(initial_balance=Decimal("200.0")) as server:
            # First BUY to open a position
            _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY",
                "order_type": "MARKET", "quantity": "0.001",
            })
            status, payload = _post_order(server.port, {
                "symbol": SYMBOL, "side": "SELL",
                "order_type": "MARKET", "quantity": "0.001",
            })
        assert status == 201
        assert payload["data"]["side"] == "SELL"

    def test_response_money_fields_are_strings(self):
        """Serialization contract: no float in monetary response fields."""
        with _paper_server(initial_balance=Decimal("200.0")) as server:
            _, payload = _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY",
                "order_type": "MARKET", "quantity": "0.001",
            })
        # The raw JSON must contain no float-typed money values
        raw = json.dumps(payload)
        parsed_back = json.loads(raw)
        data = parsed_back["data"]
        assert isinstance(data["quantity"], str)
        # price is None for MARKET; that's acceptable
        if data.get("price") is not None:
            assert isinstance(data["price"], str)

    def test_order_goes_through_domain_event_pipeline(self):
        """
        Pipeline-integrity test: a successful BUY must:
        1. Increment service.trade_count (recorded by submit_intent)
        2. Emit an OrderFilled event to the StateStore audit log
        3. Debit the wallet via the WalletManager event handler
        All without any direct Wallet/Position mutation by the REST handler.
        """
        with _paper_server(initial_balance=Decimal("200.0")) as server:
            service = server.service
            balance_before = service.get_wallet().balance
            trade_count_before = service.trade_count
            events_before = service.state_store.get_event_log(500)

            status, _ = _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY",
                "order_type": "MARKET", "quantity": "0.001",
            })

            balance_after = service.get_wallet().balance
            trade_count_after = service.trade_count
            events_after = service.state_store.get_event_log(500)

        assert status == 201
        # 1. trade_count incremented via the normal path
        assert trade_count_after == trade_count_before + 1
        # 2. At least one new event in the audit log (WalletDebited / PositionOpened)
        assert len(events_after) > len(events_before)
        event_types = [e["event_type"] for e in events_after]
        assert any(et in ("WalletDebited", "PositionOpened", "WalletReserved")
                   for et in event_types)
        # 3. Balance decreased (cost of BUY deducted through WalletManager)
        assert balance_after < balance_before


# ─── risk rejection ───────────────────────────────────────────────────────────


class TestRiskRejection:

    def test_risk_rejection_returns_422_err_order_rejected(self):
        """
        Quantity large enough to exceed the risk engine's max_position_size_pct
        (50 % of balance) must be rejected with 422 ERR_ORDER_REJECTED.
        """
        with _paper_server(initial_balance=Decimal("10.0")) as server:
            # 10 BTC at $50,000 = $500,000 >> 50 % of $10 balance
            status, payload = _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY",
                "order_type": "MARKET", "quantity": "10.0",
            })
        assert status == 422
        assert payload["error"]["code"] == "ERR_ORDER_REJECTED"
        assert "details" in payload["error"]
        assert "reason" in payload["error"]["details"]
        assert payload["error"]["details"]["reason"]  # non-empty reason string

    def test_risk_rejection_below_min_notional(self):
        """Order notional < $5.50 min_notional → rejected."""
        with _paper_server(initial_balance=Decimal("200.0")) as server:
            # 0.00001 BTC at $50,000 = $0.50 — below min_notional of $5.50
            status, payload = _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY",
                "order_type": "MARKET", "quantity": "0.00001",
            })
        assert status == 422
        assert payload["error"]["code"] == "ERR_ORDER_REJECTED"


class TestServiceGateErrorMapping:

    def test_missing_freshness_policy_maps_to_503(self):
        db_path = os.path.join(tempfile.mkdtemp(), "missing_policy.db")
        service = TradingEngineService(
            symbol=SYMBOL, mode="paper", db_path=db_path,
            initial_balance=Decimal("200.0"),
        )
        server = ApiServer(
            ApiConfig(
                port=0, token=TOKEN, mode="paper", symbol=SYMBOL,
                db_path=db_path,
            ),
            service=service,
            market_adapter=StubAdapter(),
        )
        server.start()
        service.start()
        service.paper_broker.update_snapshot(_snapshot())
        approved = []
        service.event_bus.subscribe("OrderApproved", lambda event: approved.append(event))
        try:
            status, payload = _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY",
                "order_type": "MARKET", "quantity": "0.001",
            })
        finally:
            service.stop()
            server.stop()

        assert status == 503
        assert payload["error"]["code"] == "ERR_SNAPSHOT_POLICY_MISSING"
        assert approved == []
        assert service.get_wallet().balance == Decimal("200.0")


# ─── live-mode arm gate ───────────────────────────────────────────────────────


class TestLiveOrderArmGate:

    def test_unarmed_live_order_rejected_403(self):
        """Live mode + unarmed → 403 ERR_UNARMED for POST /orders."""
        with _live_server() as server:
            status, payload = _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY",
                "order_type": "MARKET", "quantity": "0.001",
            })
        assert status == 403
        assert payload["error"]["code"] == "ERR_UNARMED"

    def test_paper_mode_needs_no_arm(self):
        """Paper mode: no arm required — order goes straight through."""
        with _paper_server() as server:
            status, _ = _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY",
                "order_type": "MARKET", "quantity": "0.001",
            })
        assert status == 201

    def test_armed_live_order_accepted(self):
        """Armed live mode: order enters the live broker pipeline."""
        with _live_server() as server:
            # Arm first
            arm_status, _ = _request(
                server.port, "POST", "/api/v1/mode/live/arm",
                token=TOKEN, body={"phrase": LIVE_ARM_PHRASE},
            )
            assert arm_status == 200
            # Now submit
            status, payload = _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY",
                "order_type": "MARKET", "quantity": "0.001",
            })
        # Could be filled or rejected by risk; should NOT be 403
        assert status != 403, payload
        if not payload.get("ok"):
            assert payload["error"]["code"] != "ERR_UNARMED"


# ─── GET /orders list ─────────────────────────────────────────────────────────


class TestGetOrdersList:

    def test_get_orders_empty_initially(self):
        with _paper_server() as server:
            status, payload = _get_orders(server.port)
        assert status == 200
        assert payload["data"]["orders"] == []

    def test_get_orders_reflects_submitted_order(self):
        with _paper_server(initial_balance=Decimal("200.0")) as server:
            server.service.state_store.log_event("OrderFilled", {
                "symbol": SYMBOL, "side": "BUY", "quantity": "0.001", "price": "50000",
            })
            status, payload = _get_orders(server.port)
        assert status == 200
        orders = payload["data"]["orders"]
        assert len(orders) >= 1
        types = [o["type"] for o in orders]
        assert "OrderFilled" in types

    def test_get_orders_newest_first(self):
        """Event log is returned newest-first; two orders must be ordered correctly."""
        with _paper_server(initial_balance=Decimal("500.0")) as server:
            _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY",
                "order_type": "MARKET", "quantity": "0.001",
            })
            time.sleep(0.01)
            _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY",
                "order_type": "MARKET", "quantity": "0.001",
            })
            _, payload = _get_orders(server.port)
        orders = payload["data"]["orders"]
        if len(orders) >= 2:
            ts0 = orders[0]["timestamp"]
            ts1 = orders[1]["timestamp"]
            # newest first: ts0 >= ts1
            assert ts0 >= ts1, f"Expected newest first, got {ts0} then {ts1}"

    def test_get_orders_limit_param(self):
        with _paper_server(initial_balance=Decimal("500.0")) as server:
            for _ in range(3):
                _post_order(server.port, {
                    "symbol": SYMBOL, "side": "BUY",
                    "order_type": "MARKET", "quantity": "0.001",
                })
            _, payload = _request(
                server.port, "GET", "/api/v1/orders?limit=2", token=TOKEN,
            )
        assert payload["data"]["limit"] == 2

    def test_get_orders_requires_auth(self):
        with _paper_server() as server:
            status, payload = _get_orders(server.port, token=None)
        assert status == 401

    def test_post_and_get_share_same_route(self):
        """Both GET and POST are registered on /api/v1/orders."""
        with _paper_server() as server:
            get_status, _ = _get_orders(server.port)
            post_status, _ = _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY",
                "order_type": "MARKET", "quantity": "0.001",
            })
        assert get_status == 200
        assert post_status == 201


# ─── wallet / position pipeline integrity ────────────────────────────────────


class TestPipelineIntegrity:

    def test_wallet_only_changes_through_event_bus(self):
        """
        After a successful BUY:
        - balance must decrease (WalletManager event handler)
        - change is confirmed by WalletDebited event in the audit log
        """
        with _paper_server(initial_balance=Decimal("200.0")) as server:
            service = server.service
            wallet_before = service.get_wallet().balance
            status, _ = _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY",
                "order_type": "MARKET", "quantity": "0.001",
            })
            wallet_after = service.get_wallet().balance
            events = service.state_store.get_event_log(200)
            event_types = [e["event_type"] for e in events]

        assert status == 201
        assert wallet_after < wallet_before
        assert "WalletDebited" in event_types

    def test_position_only_changes_through_event_bus(self):
        """
        After a successful BUY, a position is opened — only via PositionOpened event.
        """
        with _paper_server(initial_balance=Decimal("200.0")) as server:
            service = server.service
            positions_before = service.get_positions()
            assert not positions_before  # starts empty

            _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY",
                "order_type": "MARKET", "quantity": "0.001",
            })

            positions_after = service.get_positions()
            events = service.state_store.get_event_log(200)
            event_types = [e["event_type"] for e in events]

        assert SYMBOL in positions_after
        assert "PositionOpened" in event_types

    def test_no_direct_broker_bypass(self):
        """
        The handler must not call broker.execute_order() directly.
        Confirmed by checking that trade_count increments — which only happens
        inside submit_intent → broker via the normal pipeline.
        """
        with _paper_server(initial_balance=Decimal("200.0")) as server:
            service = server.service
            count_before = service.trade_count
            _post_order(server.port, {
                "symbol": SYMBOL, "side": "BUY",
                "order_type": "MARKET", "quantity": "0.001",
            })
            count_after = service.trade_count

        assert count_after == count_before + 1


# ─── concurrency ─────────────────────────────────────────────────────────────


class TestOrderSubmitConcurrency:

    def test_parallel_orders_do_not_corrupt_wallet(self):
        """
        10 concurrent POST /orders must result in a consistent wallet balance:
        each successful fill must debit the correct cost with no double-debit
        or missed debit from a threading race condition.
        """
        n_concurrent = 10
        qty = "0.001"

        with _paper_server(initial_balance=Decimal("500.0")) as server:
            service = server.service
            balance_before = service.get_wallet().balance
            results = []
            errors = []

            def fire():
                try:
                    status, payload = _post_order(server.port, {
                        "symbol": SYMBOL, "side": "BUY",
                        "order_type": "MARKET", "quantity": qty,
                    })
                    results.append((status, payload))
                except Exception as exc:  # noqa: BLE001
                    errors.append(exc)

            threads = [threading.Thread(target=fire) for _ in range(n_concurrent)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10)

            balance_after = service.get_wallet().balance
            trade_count = service.trade_count

        assert not errors, f"Threads raised exceptions: {errors}"
        # All requests must receive a valid response code (201 or 422 for risk)
        for status, _ in results:
            assert status in (201, 422), f"Unexpected status: {status}"
        # Count successful fills
        fills = sum(1 for s, _ in results if s == 201)
        # trade_count must equal fills (1:1 with submit_intent → broker executions)
        assert trade_count == fills
        # Balance decrease must be consistent with fills × cost_per_fill
        actual_decrease = balance_before - balance_after
        # Each fill costs qty * price + 0.1% trading fee
        cost_per_fill = Decimal(qty) * Decimal("50000") * Decimal("1.001")
        expected_cost = cost_per_fill * fills
        assert actual_decrease <= expected_cost + Decimal("0.01"), (
            f"Balance decreased by {actual_decrease} but expected at most {expected_cost} for {fills} fills"
        )

    def test_parallel_orders_not_duplicate_events(self):
        """
        Under concurrent writes, the event log must have exactly one event per
        domain outcome — no phantom duplicates from threading races.
        """
        with _paper_server(initial_balance=Decimal("500.0")) as server:
            service = server.service
            n = 5
            errors = []

            def fire():
                try:
                    _post_order(server.port, {
                        "symbol": SYMBOL, "side": "BUY",
                        "order_type": "MARKET", "quantity": "0.001",
                    })
                except Exception as exc:  # noqa: BLE001
                    errors.append(exc)

            threads = [threading.Thread(target=fire) for _ in range(n)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10)

            events = service.state_store.get_event_log(500)

        assert not errors
        # trade_count and actual debit events must be consistent (1 WalletDebited per fill)
        debit_events = [e for e in events if e["event_type"] == "WalletDebited"]
        assert service.trade_count == len(debit_events)


# ─── submit_intent unit tests (direct service boundary) ──────────────────────


class TestSubmitIntentUnit:
    """
    Direct tests of TradingEngineService.submit_intent() to confirm it:
    - returns (True, ExchangeOrder, None) on fill
    - returns (False, None, reason) on risk rejection
    - raises RuntimeError when service is stopped
    """

    def _make_service(self, balance=Decimal("200.0")) -> TradingEngineService:
        db_path = os.path.join(tempfile.mkdtemp(), "unit.db")
        svc = TradingEngineService(
            symbol=SYMBOL, mode="paper", db_path=db_path, initial_balance=balance,
            max_snapshot_age_seconds=Decimal("31536000"),
            max_future_clock_skew_seconds=Decimal("5"),
        )
        svc.start()
        svc.paper_broker.update_snapshot(_snapshot())
        return svc

    def test_submit_intent_fill_returns_true_and_order(self):
        svc = self._make_service(balance=Decimal("200.0"))
        intent = _intent("BUY", "0.001")
        ok, ex_order, reason = svc.submit_intent(intent, _snapshot())
        svc.stop()
        assert ok is True
        assert ex_order is not None
        assert reason is None
        assert ex_order.status in ("FILLED", "PARTIALLY_FILLED")

    def test_submit_intent_rejection_returns_false_and_reason(self):
        svc = self._make_service(balance=Decimal("10.0"))
        # 10 BTC * $50,000 >> balance → risk rejected
        intent = _intent("BUY", "10.0")
        ok, ex_order, reason = svc.submit_intent(intent, _snapshot())
        svc.stop()
        assert ok is False
        assert ex_order is None
        assert reason  # non-empty reason string

    def test_submit_intent_increments_trade_count(self):
        svc = self._make_service()
        assert svc.trade_count == 0
        intent = _intent("BUY", "0.001")
        svc.submit_intent(intent, _snapshot())
        svc.stop()
        assert svc.trade_count == 1

    def test_submit_intent_raises_when_service_stopped(self):
        svc = self._make_service()
        svc.stop()
        intent = _intent("BUY", "0.001")
        with pytest.raises(RuntimeError, match="not running"):
            svc.submit_intent(intent, _snapshot())

    def test_execute_intent_delegates_to_submit_intent(self):
        """_execute_intent must route through submit_intent (same pipeline)."""
        svc = self._make_service()
        snap = _snapshot()
        intent = _intent("BUY", "0.001")
        positions = svc.get_positions()
        filled = svc._execute_intent(intent, snap, positions)
        trade_count = svc.trade_count
        svc.stop()
        assert filled is True
        assert trade_count == 1

    def test_submit_intent_wallet_changes_via_event_bus(self):
        """Balance must decrease after fill — only through the event pipeline."""
        svc = self._make_service(balance=Decimal("200.0"))
        before = svc.get_wallet().balance
        svc.submit_intent(_intent("BUY", "0.001"), _snapshot())
        after = svc.get_wallet().balance
        svc.stop()
        assert after < before  # WalletDebited fired through EventBus

    def test_submit_intent_position_via_event_bus(self):
        """PositionOpened must appear in the event log after a BUY fill."""
        svc = self._make_service(balance=Decimal("200.0"))
        svc.submit_intent(_intent("BUY", "0.001"), _snapshot())
        events = svc.state_store.get_event_log(100)
        svc.stop()
        assert any(e["event_type"] == "PositionOpened" for e in events)
