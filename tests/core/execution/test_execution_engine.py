"""
Unit tests for core.execution.execution_engine module.

Tests cover:
    - Market order execution
    - Limit order execution
    - Immediate vs partial fill policies
    - Event emission
    - Determinism
    - Immutability
    - Precondition validation
"""

from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from core.contracts.market_snapshot import MarketSnapshot
from core.events.domain_event import DomainEvent
from core.events.event_bus import EventBus
from core.execution.execution_engine import ExecutionConfig, ExecutionEngine
from core.order.order import Order
from core.order.order_lifecycle import OrderLifecycle
from core.order.order_state import OrderState
from core.time.clock import SimulatedClock


class TestExecutionConfig:
    """Test ExecutionConfig validation."""

    def test_create_immediate_config(self) -> None:
        """Test creating IMMEDIATE fill config."""
        config = ExecutionConfig(fill_policy="IMMEDIATE")
        assert config.fill_policy == "IMMEDIATE"

    def test_create_partial_config(self) -> None:
        """Test creating PARTIAL fill config."""
        config = ExecutionConfig(
            fill_policy="PARTIAL",
            partial_fill_ratio=Decimal("0.5"),
        )
        assert config.fill_policy == "PARTIAL"
        assert config.partial_fill_ratio == Decimal("0.5")

    def test_reject_invalid_partial_ratio_zero(self) -> None:
        """Test that partial_fill_ratio = 0 is rejected."""
        with pytest.raises(ValueError, match="must be 0 < ratio < 1"):
            ExecutionConfig(fill_policy="PARTIAL", partial_fill_ratio=Decimal("0"))

    def test_reject_invalid_partial_ratio_one(self) -> None:
        """Test that partial_fill_ratio = 1 is rejected."""
        with pytest.raises(ValueError, match="must be 0 < ratio < 1"):
            ExecutionConfig(fill_policy="PARTIAL", partial_fill_ratio=Decimal("1"))

    def test_reject_invalid_partial_ratio_negative(self) -> None:
        """Test that negative partial_fill_ratio is rejected."""
        with pytest.raises(ValueError, match="must be 0 < ratio < 1"):
            ExecutionConfig(fill_policy="PARTIAL", partial_fill_ratio=Decimal("-0.5"))


class TestMarketOrderImmediate:
    """Test market order execution with immediate fill."""

    def test_execute_market_buy_order(self) -> None:
        """Test executing market BUY order with immediate fill."""
        config = ExecutionConfig(fill_policy="IMMEDIATE")
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        engine = ExecutionEngine(event_bus, clock, config)

        # Create approved order
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )
        approved_order = OrderLifecycle.approve(order)

        # Create market snapshot
        snapshot = MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=clock.now(),
            last_trade_price=Decimal("50000.00"),
        )

        # Execute
        result = engine.execute(approved_order, snapshot)

        # Verify
        assert len(result) == 1
        filled_order = result[0]
        assert filled_order.state == OrderState.FILLED
        assert filled_order.filled_quantity == Decimal("1.0")
        assert filled_order.remaining_quantity == Decimal("0")

    def test_execute_market_sell_order(self) -> None:
        """Test executing market SELL order with immediate fill."""
        config = ExecutionConfig(fill_policy="IMMEDIATE")
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        engine = ExecutionEngine(event_bus, clock, config)

        order = Order.create(
            intent_id=uuid4(),
            symbol="ETHUSDT",
            side="SELL",
            order_type="MARKET",
            quantity=Decimal("2.0"),
        )
        approved_order = OrderLifecycle.approve(order)

        snapshot = MarketSnapshot(
            symbol="ETHUSDT",
            timestamp=clock.now(),
            last_trade_price=Decimal("2500.00"),
        )

        result = engine.execute(approved_order, snapshot)

        assert len(result) == 1
        assert result[0].state == OrderState.FILLED
        assert result[0].filled_quantity == Decimal("2.0")


class TestLimitOrderImmediate:
    """Test limit order execution with immediate fill."""

    def test_execute_limit_buy_when_price_matches(self) -> None:
        """Test executing limit BUY when market price <= limit price."""
        config = ExecutionConfig(fill_policy="IMMEDIATE")
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        engine = ExecutionEngine(event_bus, clock, config)

        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("50000.00"),
            quantity=Decimal("1.0"),
        )
        approved_order = OrderLifecycle.approve(order)

        # Market price at limit
        snapshot = MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=clock.now(),
            last_trade_price=Decimal("50000.00"),
        )

        result = engine.execute(approved_order, snapshot)

        assert len(result) == 1
        assert result[0].state == OrderState.FILLED

    def test_execute_limit_buy_when_price_below_limit(self) -> None:
        """Test executing limit BUY when market price < limit price."""
        config = ExecutionConfig(fill_policy="IMMEDIATE")
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        engine = ExecutionEngine(event_bus, clock, config)

        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("50000.00"),
            quantity=Decimal("1.0"),
        )
        approved_order = OrderLifecycle.approve(order)

        # Market price below limit (better for buyer)
        snapshot = MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=clock.now(),
            last_trade_price=Decimal("49000.00"),
        )

        result = engine.execute(approved_order, snapshot)

        assert len(result) == 1
        assert result[0].state == OrderState.FILLED

    def test_no_execution_limit_buy_when_price_above_limit(self) -> None:
        """Test no execution for limit BUY when market price > limit price."""
        config = ExecutionConfig(fill_policy="IMMEDIATE")
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        engine = ExecutionEngine(event_bus, clock, config)

        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("50000.00"),
            quantity=Decimal("1.0"),
        )
        approved_order = OrderLifecycle.approve(order)

        # Market price above limit (too expensive)
        snapshot = MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=clock.now(),
            last_trade_price=Decimal("51000.00"),
        )

        result = engine.execute(approved_order, snapshot)

        # No execution
        assert len(result) == 0

    def test_execute_limit_sell_when_price_above_limit(self) -> None:
        """Test executing limit SELL when market price >= limit price."""
        config = ExecutionConfig(fill_policy="IMMEDIATE")
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        engine = ExecutionEngine(event_bus, clock, config)

        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="SELL",
            order_type="LIMIT",
            price=Decimal("50000.00"),
            quantity=Decimal("1.0"),
        )
        approved_order = OrderLifecycle.approve(order)

        # Market price above limit (good for seller)
        snapshot = MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=clock.now(),
            last_trade_price=Decimal("51000.00"),
        )

        result = engine.execute(approved_order, snapshot)

        assert len(result) == 1
        assert result[0].state == OrderState.FILLED

    def test_no_execution_limit_sell_when_price_below_limit(self) -> None:
        """Test no execution for limit SELL when market price < limit price."""
        config = ExecutionConfig(fill_policy="IMMEDIATE")
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        engine = ExecutionEngine(event_bus, clock, config)

        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="SELL",
            order_type="LIMIT",
            price=Decimal("50000.00"),
            quantity=Decimal("1.0"),
        )
        approved_order = OrderLifecycle.approve(order)

        # Market price below limit (too cheap)
        snapshot = MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=clock.now(),
            last_trade_price=Decimal("49000.00"),
        )

        result = engine.execute(approved_order, snapshot)

        # No execution
        assert len(result) == 0


class TestPartialFill:
    """Test partial fill execution."""

    def test_partial_fill_first_execution(self) -> None:
        """Test first partial fill execution."""
        config = ExecutionConfig(
            fill_policy="PARTIAL",
            partial_fill_ratio=Decimal("0.5"),
        )
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        engine = ExecutionEngine(event_bus, clock, config)

        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("2.0"),
        )
        approved_order = OrderLifecycle.approve(order)

        snapshot = MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=clock.now(),
            last_trade_price=Decimal("50000.00"),
        )

        # First execution
        result = engine.execute(approved_order, snapshot)

        assert len(result) == 1
        partial_order = result[0]
        assert partial_order.state == OrderState.PARTIALLY_FILLED
        assert partial_order.filled_quantity == Decimal("1.0")
        assert partial_order.remaining_quantity == Decimal("1.0")

    def test_partial_fill_complete_execution(self) -> None:
        """Test completing a partially filled order."""
        config = ExecutionConfig(
            fill_policy="PARTIAL",
            partial_fill_ratio=Decimal("0.5"),
        )
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        engine = ExecutionEngine(event_bus, clock, config)

        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("2.0"),
        )
        approved_order = OrderLifecycle.approve(order)

        snapshot = MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=clock.now(),
            last_trade_price=Decimal("50000.00"),
        )

        # First execution
        result1 = engine.execute(approved_order, snapshot)
        partial_order = result1[0]

        # Second execution
        result2 = engine.execute(partial_order, snapshot)

        assert len(result2) == 1
        filled_order = result2[0]
        assert filled_order.state == OrderState.FILLED
        assert filled_order.filled_quantity == Decimal("2.0")
        assert filled_order.remaining_quantity == Decimal("0")


class TestPreconditionValidation:
    """Test precondition validation."""

    def test_reject_non_approved_order(self) -> None:
        """Test that non-APPROVED order is rejected."""
        config = ExecutionConfig(fill_policy="IMMEDIATE")
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        engine = ExecutionEngine(event_bus, clock, config)

        # Order in NEW state
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )

        snapshot = MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=clock.now(),
            last_trade_price=Decimal("50000.00"),
        )

        with pytest.raises(ValueError, match="Order must be in APPROVED state"):
            engine.execute(order, snapshot)

    def test_reject_symbol_mismatch(self) -> None:
        """Test that symbol mismatch is rejected."""
        config = ExecutionConfig(fill_policy="IMMEDIATE")
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        engine = ExecutionEngine(event_bus, clock, config)

        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )
        approved_order = OrderLifecycle.approve(order)

        # Different symbol
        snapshot = MarketSnapshot(
            symbol="ETHUSDT",
            timestamp=clock.now(),
            last_trade_price=Decimal("2500.00"),
        )

        with pytest.raises(ValueError, match="Order symbol must match snapshot symbol"):
            engine.execute(approved_order, snapshot)


class TestEventEmission:
    """Test event emission."""

    def test_emit_submitted_and_filled_events(self) -> None:
        """Test that OrderSubmitted and OrderFilled events are emitted."""
        config = ExecutionConfig(fill_policy="IMMEDIATE")
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        engine = ExecutionEngine(event_bus, clock, config)

        submitted_events = []
        filled_events = []

        def capture_submitted(event: DomainEvent) -> None:
            submitted_events.append(event)

        def capture_filled(event: DomainEvent) -> None:
            filled_events.append(event)

        event_bus.subscribe("OrderSubmitted", capture_submitted)
        event_bus.subscribe("OrderFilled", capture_filled)

        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )
        approved_order = OrderLifecycle.approve(order)

        snapshot = MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=clock.now(),
            last_trade_price=Decimal("50000.00"),
        )

        engine.execute(approved_order, snapshot)

        # Verify events
        assert len(submitted_events) == 1
        assert len(filled_events) == 1
        assert submitted_events[0].event_type == "OrderSubmitted"
        assert filled_events[0].event_type == "OrderFilled"

    def test_emit_partially_filled_event(self) -> None:
        """Test that OrderPartiallyFilled event is emitted."""
        config = ExecutionConfig(
            fill_policy="PARTIAL",
            partial_fill_ratio=Decimal("0.5"),
        )
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        engine = ExecutionEngine(event_bus, clock, config)

        partial_events = []

        def capture_partial(event: DomainEvent) -> None:
            partial_events.append(event)

        event_bus.subscribe("OrderPartiallyFilled", capture_partial)

        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("2.0"),
        )
        approved_order = OrderLifecycle.approve(order)

        snapshot = MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=clock.now(),
            last_trade_price=Decimal("50000.00"),
        )

        engine.execute(approved_order, snapshot)

        assert len(partial_events) == 1
        assert partial_events[0].event_type == "OrderPartiallyFilled"
        assert Decimal(partial_events[0].metadata["filled_quantity"]) == Decimal("1.0")


class TestDeterminism:
    """Test deterministic behavior."""

    def test_same_inputs_produce_same_outputs(self) -> None:
        """Test that same inputs produce same outputs."""
        fixed_time = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        config = ExecutionConfig(fill_policy="IMMEDIATE")
        event_bus = EventBus()
        clock = SimulatedClock(fixed_time)
        engine = ExecutionEngine(event_bus, clock, config)

        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )
        approved_order = OrderLifecycle.approve(order)

        snapshot = MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=clock.now(),
            last_trade_price=Decimal("50000.00"),
        )

        # Execute twice
        result1 = engine.execute(approved_order, snapshot)
        result2 = engine.execute(approved_order, snapshot)

        # Both should produce same result
        assert result1[0].state == result2[0].state
        assert result1[0].filled_quantity == result2[0].filled_quantity

    def test_clock_determines_event_timestamps(self) -> None:
        """Test that clock determines event timestamps."""
        fixed_time = datetime(2024, 6, 15, 10, 30, 0, tzinfo=timezone.utc)
        config = ExecutionConfig(fill_policy="IMMEDIATE")
        event_bus = EventBus()
        clock = SimulatedClock(fixed_time)
        engine = ExecutionEngine(event_bus, clock, config)

        submitted_events = []

        def capture_submitted(event: DomainEvent) -> None:
            submitted_events.append(event)

        event_bus.subscribe("OrderSubmitted", capture_submitted)

        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )
        approved_order = OrderLifecycle.approve(order)

        snapshot = MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=clock.now(),
            last_trade_price=Decimal("50000.00"),
        )

        engine.execute(approved_order, snapshot)

        assert submitted_events[0].timestamp == fixed_time


class TestImmutability:
    """Test immutability of orders."""

    def test_original_order_unchanged(self) -> None:
        """Test that original order is not mutated."""
        config = ExecutionConfig(fill_policy="IMMEDIATE")
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        engine = ExecutionEngine(event_bus, clock, config)

        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )
        approved_order = OrderLifecycle.approve(order)
        original_state = approved_order.state
        original_filled = approved_order.filled_quantity

        snapshot = MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=clock.now(),
            last_trade_price=Decimal("50000.00"),
        )

        engine.execute(approved_order, snapshot)

        # Original order unchanged
        assert approved_order.state == original_state
        assert approved_order.filled_quantity == original_filled

    def test_new_order_instances_returned(self) -> None:
        """Test that new order instances are returned."""
        config = ExecutionConfig(fill_policy="IMMEDIATE")
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        engine = ExecutionEngine(event_bus, clock, config)

        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )
        approved_order = OrderLifecycle.approve(order)

        snapshot = MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=clock.now(),
            last_trade_price=Decimal("50000.00"),
        )

        result = engine.execute(approved_order, snapshot)

        # Result is different instance
        assert result[0] is not approved_order
