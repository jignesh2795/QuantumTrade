"""
tests/api/websocket/test_bridge.py — EventBusBridge unit tests (v1.6 Step 9).

Covers:
    - EventBus subscription and unsubscription lifecycle.
    - Routing DomainEvents to appropriate stream topics (wallet, positions, orders, trades).
    - OrderFilled fan-out to both "orders" and "trades" topics.
    - Name normalization (OrderCanceled -> OrderCancelled).
    - Exception safety: EventBus is synchronous; bridge catches all errors without re-raising.
    - Serialization safety (Decimals -> strings, UUIDs -> strings, ISO datetimes).
    - Synthetic broadcast helpers (session, safety, market, status).
"""

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, List, Tuple
from uuid import uuid4

from api.websocket.bridge import EVENT_TOPICS, EventBusBridge, normalize_event_type
from api.websocket.manager import ConnectionManager
from core.events.domain_event import DomainEvent
from core.events.event_bus import EventBus


class _MockConnectionManager(ConnectionManager):
    """Mock ConnectionManager that records all broadcast() calls."""

    def __init__(self) -> None:
        super().__init__()
        self.broadcasts: List[Tuple[str, Any]] = []
        self.raise_on_broadcast = False

    def broadcast(self, topic: str, payload: Any) -> int:
        if self.raise_on_broadcast:
            raise RuntimeError("Forced broadcast failure")
        self.broadcasts.append((topic, payload))
        return 1


def _make_event(event_type: str, payload: Any = None, metadata: Any = None) -> DomainEvent:
    return DomainEvent(
        event_type=event_type,
        timestamp=datetime.now(timezone.utc),
        payload=payload if payload is not None else {"status": "ok"},
        metadata=metadata if metadata is not None else {},
    )


class TestBridgeLifecycle:
    def test_start_and_stop(self):
        bus = EventBus()
        mgr = _MockConnectionManager()
        bridge = EventBusBridge(bus, mgr)

        assert not bridge.is_active
        bridge.start()
        assert bridge.is_active

        # Idempotent start
        bridge.start()
        assert bridge.is_active

        # Handlers are registered for all topics
        for event_type in EVENT_TOPICS:
            assert bridge._safe_handle_event in bus._handlers[event_type]

        bridge.stop()
        assert not bridge.is_active

        # Idempotent stop
        bridge.stop()
        assert not bridge.is_active

        # Handlers are unregistered
        for event_type in EVENT_TOPICS:
            assert bridge._safe_handle_event not in bus._handlers[event_type]


class TestBridgeEventRouting:
    def test_wallet_events_routed_to_wallet_topic(self):
        bus = EventBus()
        mgr = _MockConnectionManager()
        bridge = EventBusBridge(bus, mgr)
        bridge.start()

        event = _make_event("WalletDebited", payload={"amount": Decimal("50.00"), "currency": "USDT"})
        bus.publish(event)

        assert len(mgr.broadcasts) == 1
        topic, payload = mgr.broadcasts[0]
        assert topic == "wallet"
        assert payload["type"] == "WalletDebited"
        assert payload["payload"]["amount"] == "50.00"
        assert payload["payload"]["currency"] == "USDT"

    def test_position_events_routed_to_positions_topic(self):
        bus = EventBus()
        mgr = _MockConnectionManager()
        bridge = EventBusBridge(bus, mgr)
        bridge.start()

        event = _make_event("PositionOpened", payload={"symbol": "BTCUSDT", "size": Decimal("0.1")})
        bus.publish(event)

        assert len(mgr.broadcasts) == 1
        topic, payload = mgr.broadcasts[0]
        assert topic == "positions"
        assert payload["type"] == "PositionOpened"
        assert payload["payload"]["symbol"] == "BTCUSDT"
        assert payload["payload"]["size"] == "0.1"

    def test_order_approved_and_rejected_routed_to_orders_topic(self):
        bus = EventBus()
        mgr = _MockConnectionManager()
        bridge = EventBusBridge(bus, mgr)
        bridge.start()

        bus.publish(_make_event("OrderApproved", payload={"order_id": "ord-1"}))
        bus.publish(_make_event("OrderRejected", payload={"reason": "MIN_NOTIONAL"}))

        assert len(mgr.broadcasts) == 2
        assert mgr.broadcasts[0][0] == "orders"
        assert mgr.broadcasts[0][1]["type"] == "OrderApproved"
        assert mgr.broadcasts[1][0] == "orders"
        assert mgr.broadcasts[1][1]["type"] == "OrderRejected"

    def test_order_filled_broadcasts_to_both_orders_and_trades(self):
        bus = EventBus()
        mgr = _MockConnectionManager()
        bridge = EventBusBridge(bus, mgr)
        bridge.start()

        event = _make_event("OrderFilled", payload={
            "symbol": "BTCUSDT",
            "side": "BUY",
            "quantity": Decimal("0.05"),
            "price": Decimal("50000.00"),
        })
        bus.publish(event)

        # Must broadcast to BOTH "orders" and "trades"
        assert len(mgr.broadcasts) == 2
        topics = [b[0] for b in mgr.broadcasts]
        assert "orders" in topics
        assert "trades" in topics

        # Verify payload consistency
        orders_payload = next(b[1] for b in mgr.broadcasts if b[0] == "orders")
        trades_payload = next(b[1] for b in mgr.broadcasts if b[0] == "trades")
        assert orders_payload["type"] == "OrderFilled"
        assert trades_payload["type"] == "OrderFilled"
        assert orders_payload["payload"]["quantity"] == "0.05"
        assert trades_payload["payload"]["price"] == "50000.00"

    def test_trade_fee_charged_routed_to_trades_topic(self):
        bus = EventBus()
        mgr = _MockConnectionManager()
        bridge = EventBusBridge(bus, mgr)
        bridge.start()

        bus.publish(_make_event("TradeFeeCharged", payload={"fee": Decimal("0.05"), "asset": "USDT"}))

        assert len(mgr.broadcasts) == 1
        topic, payload = mgr.broadcasts[0]
        assert topic == "trades"
        assert payload["type"] == "TradeFeeCharged"
        assert payload["payload"]["fee"] == "0.05"

    def test_normalization_order_canceled_to_cancelled(self):
        bus = EventBus()
        mgr = _MockConnectionManager()
        bridge = EventBusBridge(bus, mgr)
        bridge.start()

        bus.publish(_make_event("OrderCanceled", payload={"order_id": "c-1"}))

        assert len(mgr.broadcasts) == 1
        topic, payload = mgr.broadcasts[0]
        assert topic == "orders"
        assert payload["type"] == "OrderCancelled"


class TestBridgeExceptionSafety:
    def test_bridge_swallows_broadcast_exception_and_bus_continues(self):
        bus = EventBus()
        mgr = _MockConnectionManager()
        mgr.raise_on_broadcast = True
        bridge = EventBusBridge(bus, mgr)
        bridge.start()

        other_handler_called = False

        def other_handler(event: DomainEvent):
            nonlocal other_handler_called
            other_handler_called = True

        bus.subscribe("WalletDebited", other_handler)

        # publish must NOT raise even though mgr.broadcast raised RuntimeError
        bus.publish(_make_event("WalletDebited", payload={"amount": Decimal("10")}))

        assert other_handler_called is True


class TestBridgeSyntheticBroadcasts:
    def test_synthetic_session_broadcast(self):
        mgr = _MockConnectionManager()
        bridge = EventBusBridge(EventBus(), mgr)

        res = bridge.broadcast_session("SessionStarted", {"strategy": "sma", "symbol": "BTCUSDT"})
        assert res == 1
        assert len(mgr.broadcasts) == 1
        topic, payload = mgr.broadcasts[0]
        assert topic == "session"
        assert payload["type"] == "SessionStarted"
        assert payload["payload"]["strategy"] == "sma"

    def test_synthetic_safety_broadcast(self):
        mgr = _MockConnectionManager()
        bridge = EventBusBridge(EventBus(), mgr)

        res = bridge.broadcast_safety({"breaker_tripped": False, "daily_loss_pct": Decimal("0.015")})
        assert res == 1
        assert len(mgr.broadcasts) == 1
        topic, payload = mgr.broadcasts[0]
        assert topic == "safety"
        assert payload["type"] == "SafetyStateChanged"
        assert payload["payload"]["daily_loss_pct"] == "0.015"

    def test_synthetic_market_broadcast(self):
        mgr = _MockConnectionManager()
        bridge = EventBusBridge(EventBus(), mgr)

        res = bridge.broadcast_market({"symbol": "BTCUSDT", "bid": Decimal("50000.0"), "ask": Decimal("50001.0")})
        assert res == 1
        assert len(mgr.broadcasts) == 1
        topic, payload = mgr.broadcasts[0]
        assert topic == "market"
        assert payload["type"] == "MarketSnapshot"
        assert payload["payload"]["bid"] == "50000.0"

    def test_synthetic_status_broadcast(self):
        mgr = _MockConnectionManager()
        bridge = EventBusBridge(EventBus(), mgr)

        res = bridge.broadcast_status({"is_running": True, "trade_count": 5})
        assert res == 1
        assert len(mgr.broadcasts) == 1
        topic, payload = mgr.broadcasts[0]
        assert topic == "status"
        assert payload["type"] == "StatusUpdate"
        assert payload["payload"]["trade_count"] == 5
