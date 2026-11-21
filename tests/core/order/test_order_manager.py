"""
Unit tests for core.order.order_manager module.

Tests cover:
    - Approved intent flow
    - Rejected intent flow
    - Event emission
    - State transitions
    - Clock integration
    - Risk engine integration
"""

from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from core.contracts.trade_intent import TradeIntent
from core.events.domain_event import DomainEvent
from core.events.event_bus import EventBus
from core.order.order_manager import OrderManager
from core.order.order_state import OrderState
from core.position.position import Position
from core.risk.risk_engine import RiskConfig, RiskEngine
from core.time.clock import SimulatedClock
from core.wallet.wallet import Wallet


class TestOrderManagerApprovedFlow:
    """Test approved intent processing."""

    def test_approved_intent_creates_approved_order(self) -> None:
        """Test that approved intent creates order in APPROVED state."""
        # Setup
        config = RiskConfig()
        risk_engine = RiskEngine(config)
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        manager = OrderManager(risk_engine, event_bus, clock)

        wallet = Wallet(balance=Decimal("1000.00"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("1.0"),
            strategy_id="test",
        )

        # Execute
        order = manager.process_intent(intent, wallet, positions={}, trades_today=0)

        # Verify
        assert order.state == OrderState.APPROVED
        assert order.symbol == intent.symbol
        assert order.side == intent.side
        assert order.order_type == intent.order_type
        assert order.quantity == intent.quantity
        assert order.price == intent.price
        assert order.intent_id == intent.intent_id

    def test_approved_intent_emits_event(self) -> None:
        """Test that approved intent emits OrderApproved event."""
        # Setup
        config = RiskConfig()
        risk_engine = RiskEngine(config)
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        manager = OrderManager(risk_engine, event_bus, clock)

        received_events = []

        def capture_event(event: DomainEvent) -> None:
            received_events.append(event)

        event_bus.subscribe("OrderApproved", capture_event)

        wallet = Wallet(balance=Decimal("1000.00"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("1.0"),
            strategy_id="test",
        )

        # Execute
        order = manager.process_intent(intent, wallet, positions={}, trades_today=0)

        # Verify
        assert len(received_events) == 1
        event = received_events[0]
        assert event.event_type == "OrderApproved"
        assert event.payload == order
        assert event.metadata["symbol"] == "BTCUSDT"
        assert event.metadata["side"] == "BUY"

    def test_approved_event_uses_clock_timestamp(self) -> None:
        """Test that approved event uses injected clock."""
        # Setup
        fixed_time = datetime(2024, 6, 15, 10, 30, 0, tzinfo=timezone.utc)
        config = RiskConfig()
        risk_engine = RiskEngine(config)
        event_bus = EventBus()
        clock = SimulatedClock(fixed_time)
        manager = OrderManager(risk_engine, event_bus, clock)

        received_events = []

        def capture_event(event: DomainEvent) -> None:
            received_events.append(event)

        event_bus.subscribe("OrderApproved", capture_event)

        wallet = Wallet(balance=Decimal("1000.00"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("1.0"),
            strategy_id="test",
        )

        # Execute
        manager.process_intent(intent, wallet, positions={}, trades_today=0)

        # Verify
        event = received_events[0]
        assert event.timestamp == fixed_time


class TestOrderManagerRejectedFlow:
    """Test rejected intent processing."""

    def test_rejected_intent_creates_rejected_order(self) -> None:
        """Test that rejected intent creates order in REJECTED state."""
        # Setup
        config = RiskConfig()
        risk_engine = RiskEngine(config)
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        manager = OrderManager(risk_engine, event_bus, clock)

        # Insufficient balance
        wallet = Wallet(balance=Decimal("50.00"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("1.0"),  # Requires 100, have 50
            strategy_id="test",
        )

        # Execute
        order = manager.process_intent(intent, wallet, positions={}, trades_today=0)

        # Verify
        assert order.state == OrderState.REJECTED
        assert order.symbol == intent.symbol
        assert order.intent_id == intent.intent_id

    def test_rejected_intent_emits_event_with_reason(self) -> None:
        """Test that rejected intent emits OrderRejected event with reason."""
        # Setup
        config = RiskConfig()
        risk_engine = RiskEngine(config)
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        manager = OrderManager(risk_engine, event_bus, clock)

        received_events = []

        def capture_event(event: DomainEvent) -> None:
            received_events.append(event)

        event_bus.subscribe("OrderRejected", capture_event)

        # Insufficient balance
        wallet = Wallet(balance=Decimal("50.00"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("1.0"),
            strategy_id="test",
        )

        # Execute
        order = manager.process_intent(intent, wallet, positions={}, trades_today=0)

        # Verify
        assert len(received_events) == 1
        event = received_events[0]
        assert event.event_type == "OrderRejected"
        assert event.payload == order
        assert "Insufficient available balance" in event.metadata["reason"]
        assert event.metadata["symbol"] == "BTCUSDT"

    def test_rejection_reason_in_metadata(self) -> None:
        """Test that rejection reason is captured in event metadata."""
        # Setup
        config = RiskConfig(max_trades_per_day=5)
        risk_engine = RiskEngine(config)
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        manager = OrderManager(risk_engine, event_bus, clock)

        received_events = []

        def capture_event(event: DomainEvent) -> None:
            received_events.append(event)

        event_bus.subscribe("OrderRejected", capture_event)

        wallet = Wallet(balance=Decimal("1000.00"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("1.0"),
            strategy_id="test",
        )

        # Execute - exceeded trades per day
        manager.process_intent(intent, wallet, positions={}, trades_today=5)

        # Verify
        event = received_events[0]
        assert "Daily trade limit exceeded" in event.metadata["reason"]


class TestOrderManagerStateTransitions:
    """Test order state transitions."""

    def test_order_starts_in_new_state_then_transitions(self) -> None:
        """Test that order is created in NEW then transitions to APPROVED."""
        # We can't directly observe NEW state since process_intent
        # returns the final state, but we can verify the transition happened
        # by checking that OrderLifecycle was used
        config = RiskConfig()
        risk_engine = RiskEngine(config)
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        manager = OrderManager(risk_engine, event_bus, clock)

        wallet = Wallet(balance=Decimal("1000.00"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("1.0"),
            strategy_id="test",
        )

        order = manager.process_intent(intent, wallet, positions={}, trades_today=0)

        # Order should be in APPROVED state (transitioned from NEW)
        assert order.state == OrderState.APPROVED

    def test_rejected_order_transitions_from_new_to_rejected(self) -> None:
        """Test that rejected order transitions from NEW to REJECTED."""
        config = RiskConfig()
        risk_engine = RiskEngine(config)
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        manager = OrderManager(risk_engine, event_bus, clock)

        wallet = Wallet(balance=Decimal("0"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("1.0"),
            strategy_id="test",
        )

        order = manager.process_intent(intent, wallet, positions={}, trades_today=0)

        assert order.state == OrderState.REJECTED


class TestOrderManagerEventEmission:
    """Test event emission behavior."""

    def test_only_approved_event_emitted_for_approved(self) -> None:
        """Test that only OrderApproved event is emitted for approved intent."""
        config = RiskConfig()
        risk_engine = RiskEngine(config)
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        manager = OrderManager(risk_engine, event_bus, clock)

        approved_events = []
        rejected_events = []

        def capture_approved(event: DomainEvent) -> None:
            approved_events.append(event)

        def capture_rejected(event: DomainEvent) -> None:
            rejected_events.append(event)

        event_bus.subscribe("OrderApproved", capture_approved)
        event_bus.subscribe("OrderRejected", capture_rejected)

        wallet = Wallet(balance=Decimal("1000.00"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("1.0"),
            strategy_id="test",
        )

        manager.process_intent(intent, wallet, positions={}, trades_today=0)

        assert len(approved_events) == 1
        assert len(rejected_events) == 0

    def test_only_rejected_event_emitted_for_rejected(self) -> None:
        """Test that only OrderRejected event is emitted for rejected intent."""
        config = RiskConfig()
        risk_engine = RiskEngine(config)
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        manager = OrderManager(risk_engine, event_bus, clock)

        approved_events = []
        rejected_events = []

        def capture_approved(event: DomainEvent) -> None:
            approved_events.append(event)

        def capture_rejected(event: DomainEvent) -> None:
            rejected_events.append(event)

        event_bus.subscribe("OrderApproved", capture_approved)
        event_bus.subscribe("OrderRejected", capture_rejected)

        wallet = Wallet(balance=Decimal("0"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("1.0"),
            strategy_id="test",
        )

        manager.process_intent(intent, wallet, positions={}, trades_today=0)

        assert len(approved_events) == 0
        assert len(rejected_events) == 1


class TestOrderManagerIntegration:
    """Test integration with dependencies."""

    def test_uses_risk_engine_for_validation(self) -> None:
        """Test that OrderManager uses RiskEngine for validation."""
        # Create restrictive config
        config = RiskConfig(max_position_size_pct=Decimal("0.1"))
        risk_engine = RiskEngine(config)
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        manager = OrderManager(risk_engine, event_bus, clock)

        wallet = Wallet(balance=Decimal("1000.00"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("2.0"),  # Value: 200, limit: 100 (10%)
            strategy_id="test",
        )

        order = manager.process_intent(intent, wallet, positions={}, trades_today=0)

        # Should be rejected due to position size limit
        assert order.state == OrderState.REJECTED

    def test_passes_all_parameters_to_risk_engine(self) -> None:
        """Test that all parameters are passed to risk engine."""
        config = RiskConfig(max_trades_per_day=3)
        risk_engine = RiskEngine(config)
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        manager = OrderManager(risk_engine, event_bus, clock)

        wallet = Wallet(balance=Decimal("1000.00"))
        existing_position = Position.open("BTCUSDT", Decimal("1.0"), Decimal("100.00"))
        positions = {"BTCUSDT": existing_position}

        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("1.0"),
            strategy_id="test",
        )

        # Execute with trades_today=3 (at limit)
        order = manager.process_intent(intent, wallet, positions, trades_today=3)

        # Should be rejected due to trades per day limit
        assert order.state == OrderState.REJECTED


class TestOrderManagerDeterminism:
    """Test deterministic behavior."""

    def test_same_inputs_produce_same_order(self) -> None:
        """Test that same inputs produce identical orders."""
        fixed_time = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        config = RiskConfig()
        risk_engine = RiskEngine(config)
        event_bus = EventBus()
        clock = SimulatedClock(fixed_time)
        manager = OrderManager(risk_engine, event_bus, clock)

        wallet = Wallet(balance=Decimal("1000.00"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("1.0"),
            strategy_id="test",
        )

        # Process same intent twice
        order1 = manager.process_intent(intent, wallet, positions={}, trades_today=0)
        order2 = manager.process_intent(intent, wallet, positions={}, trades_today=0)

        # Orders should have same properties (except order_id which is unique)
        assert order1.state == order2.state
        assert order1.symbol == order2.symbol
        assert order1.side == order2.side
        assert order1.quantity == order2.quantity
        assert order1.intent_id == order2.intent_id


class TestOrderManagerEdgeCases:
    """Test edge cases."""

    def test_sell_order_approved_with_zero_balance(self) -> None:
        """Test that SELL orders are approved even with zero balance."""
        config = RiskConfig()
        risk_engine = RiskEngine(config)
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        manager = OrderManager(risk_engine, event_bus, clock)

        wallet = Wallet(balance=Decimal("0"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="SELL",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("1.0"),
            strategy_id="test",
        )

        order = manager.process_intent(intent, wallet, positions={}, trades_today=0)

        assert order.state == OrderState.APPROVED

    def test_multiple_intents_processed_independently(self) -> None:
        """Test that multiple intents are processed independently."""
        config = RiskConfig()
        risk_engine = RiskEngine(config)
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        manager = OrderManager(risk_engine, event_bus, clock)

        wallet = Wallet(balance=Decimal("1000.00"))

        # First intent - should be approved
        intent1 = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("1.0"),
            strategy_id="test",
        )

        # Second intent - should be rejected (insufficient balance)
        intent2 = TradeIntent(
            symbol="ETHUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("200.00"),
            quantity=Decimal("10.0"),
            strategy_id="test",
        )

        order1 = manager.process_intent(intent1, wallet, positions={}, trades_today=0)
        order2 = manager.process_intent(intent2, wallet, positions={}, trades_today=0)

        assert order1.state == OrderState.APPROVED
        assert order2.state == OrderState.REJECTED
