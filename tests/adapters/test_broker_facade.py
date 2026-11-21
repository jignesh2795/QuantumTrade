"""
test_broker_facade.py — Unit tests for broker adapters.

Covers:
    - PaperBrokerAdapter execution of APPROVED orders via ExecutionEngine
    - ExchangeOrder translation (status, filled qty, average fill price)
    - Non-buy market snapshot handling
"""

from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from core.contracts.market_snapshot import MarketSnapshot
from core.events.event_bus import EventBus
from core.execution.execution_engine import ExecutionConfig, ExecutionEngine
from core.order.order import Order
from core.order.order_state import OrderState
from core.time.clock import SimulatedClock
from adapters.broker_facade import PaperBrokerAdapter


class TestPaperBrokerAdapter:
    """Test PaperBrokerAdapter execution and translation."""

    def _make_broker(self):
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        config = ExecutionConfig(fill_policy="IMMEDIATE")
        engine = ExecutionEngine(event_bus, clock, config)
        return PaperBrokerAdapter(engine), clock

    def _make_snapshot(self, clock):
        return MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=clock.now(),
            last_trade_price=Decimal("50000.0"),
            bid_price=Decimal("49999.0"),
            ask_price=Decimal("50001.0"),
        )

    def test_execute_buy_market_returns_filled_exchange_order(self):
        """MARKET BUY returns a FILLED ExchangeOrder with average fill price."""
        broker, clock = self._make_broker()
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("0.01"),
        )
        approved = order.with_state(OrderState.APPROVED)
        snap = self._make_snapshot(clock)

        ex = broker.execute_order(approved, snap)

        assert ex is not None
        assert ex.side == "BUY"
        assert ex.status == "FILLED"
        assert ex.filled_quantity == Decimal("0.01")
        assert ex.average_fill_price == Decimal("50000.0")

    def test_execute_buy_limit_reports_limit_price(self):
        """LIMIT BUY uses the order's limit price as the fill reference."""
        broker, clock = self._make_broker()
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            quantity=Decimal("0.01"),
            price=Decimal("50000.0"),
        )
        approved = order.with_state(OrderState.APPROVED)
        snap = self._make_snapshot(clock)

        ex = broker.execute_order(approved, snap)

        assert ex is not None
        assert ex.status == "FILLED"
        assert ex.filled_quantity == Decimal("0.01")
        assert ex.average_fill_price == Decimal("50000.0")

    def test_execute_nonexecutable_limit_returns_none(self):
        """Limit price not reachable means no execution (None result)."""
        broker, clock = self._make_broker()
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            quantity=Decimal("0.01"),
            price=Decimal("49500.0"),
        )
        approved = order.with_state(OrderState.APPROVED)
        snap = self._make_snapshot(clock)

        ex = broker.execute_order(approved, snap)

        assert ex is None