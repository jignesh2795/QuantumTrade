"""
Unit tests for core.position.position_manager module.

Tests cover:
    - BUY opens position
    - BUY increases position
    - SELL partially reduces position
    - SELL closes position
    - Realized PnL correctness
    - Multiple symbols tracked independently
    - Partial fills handling
    - Deterministic behavior
    - Event emission
    - Immutability
    - Error on over-sell
    - Error on sell without position
"""

from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from core.events.domain_event import DomainEvent
from core.events.event_bus import EventBus
from core.order.order import Order
from core.order.order_state import OrderState
from core.position.position_manager import PositionManager
from core.time.clock import SimulatedClock


class TestPositionManagerOpenPosition:
    """Test opening new positions."""

    def test_buy_opens_position(self) -> None:
        """Test that BUY order opens new position."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        manager = PositionManager(event_bus, clock)

        # Create filled BUY order
        order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100"),
            quantity=Decimal("10"),
            filled_quantity=Decimal("10"),
            state=OrderState.FILLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )

        # Emit OrderFilled event
        event = DomainEvent(
            event_type="OrderFilled",
            timestamp=clock.now(),
            payload=order,
            metadata={
                "order_id": str(order.order_id),
                "price": "100",
                "filled_quantity": "10",
            },
        )
        event_bus.publish(event)

        # Verify position opened
        position = manager.get_position("BTCUSDT")
        assert position is not None
        assert position.quantity == Decimal("10")
        assert position.avg_price == Decimal("100")
        assert position.realized_pnl == Decimal("0")

    def test_multiple_symbols_tracked_independently(self) -> None:
        """Test that multiple symbols are tracked independently."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        manager = PositionManager(event_bus, clock)

        # Buy BTC
        btc_order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("50000"),
            quantity=Decimal("1"),
            filled_quantity=Decimal("1"),
            state=OrderState.FILLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderFilled",
                timestamp=clock.now(),
                payload=btc_order,
                metadata={"price": "50000", "filled_quantity": "1"},
            )
        )

        # Buy ETH
        eth_order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="ETHUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("2500"),
            quantity=Decimal("5"),
            filled_quantity=Decimal("5"),
            state=OrderState.FILLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderFilled",
                timestamp=clock.now(),
                payload=eth_order,
                metadata={"price": "2500", "filled_quantity": "5"},
            )
        )

        # Verify both positions exist
        btc_position = manager.get_position("BTCUSDT")
        eth_position = manager.get_position("ETHUSDT")

        assert btc_position is not None
        assert btc_position.quantity == Decimal("1")
        assert btc_position.avg_price == Decimal("50000")

        assert eth_position is not None
        assert eth_position.quantity == Decimal("5")
        assert eth_position.avg_price == Decimal("2500")


class TestPositionManagerIncreasePosition:
    """Test increasing existing positions."""

    def test_buy_increases_position(self) -> None:
        """Test that subsequent BUY increases position."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        manager = PositionManager(event_bus, clock)

        # First buy - open position
        order1 = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100"),
            quantity=Decimal("10"),
            filled_quantity=Decimal("10"),
            state=OrderState.FILLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderFilled",
                timestamp=clock.now(),
                payload=order1,
                metadata={"price": "100", "filled_quantity": "10"},
            )
        )

        # Second buy - increase position
        order2 = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("110"),
            quantity=Decimal("5"),
            filled_quantity=Decimal("5"),
            state=OrderState.FILLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderFilled",
                timestamp=clock.now(),
                payload=order2,
                metadata={"price": "110", "filled_quantity": "5"},
            )
        )

        # Verify position increased
        position = manager.get_position("BTCUSDT")
        assert position.quantity == Decimal("15")
        # Avg price: (10*100 + 5*110) / 15 = 103.33...
        expected_avg = (Decimal("10") * Decimal("100") + Decimal("5") * Decimal("110")) / Decimal("15")
        assert position.avg_price == expected_avg


class TestPositionManagerReducePosition:
    """Test reducing positions."""

    def test_sell_partially_reduces_position(self) -> None:
        """Test that SELL partially reduces position."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        manager = PositionManager(event_bus, clock)

        # Open position
        buy_order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100"),
            quantity=Decimal("10"),
            filled_quantity=Decimal("10"),
            state=OrderState.FILLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderFilled",
                timestamp=clock.now(),
                payload=buy_order,
                metadata={"price": "100", "filled_quantity": "10"},
            )
        )

        # Partial sell
        sell_order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="SELL",
            order_type="LIMIT",
            price=Decimal("120"),
            quantity=Decimal("6"),
            filled_quantity=Decimal("6"),
            state=OrderState.FILLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderFilled",
                timestamp=clock.now(),
                payload=sell_order,
                metadata={"price": "120", "filled_quantity": "6"},
            )
        )

        # Verify position reduced
        position = manager.get_position("BTCUSDT")
        assert position.quantity == Decimal("4")  # 10 - 6
        assert position.avg_price == Decimal("100")  # Unchanged
        # PnL: 6 * (120 - 100) = 120
        assert position.realized_pnl == Decimal("120")

    def test_sell_closes_position(self) -> None:
        """Test that SELL closes position when quantity reaches zero."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        manager = PositionManager(event_bus, clock)

        # Open position
        buy_order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100"),
            quantity=Decimal("10"),
            filled_quantity=Decimal("10"),
            state=OrderState.FILLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderFilled",
                timestamp=clock.now(),
                payload=buy_order,
                metadata={"price": "100", "filled_quantity": "10"},
            )
        )

        # Full sell
        sell_order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="SELL",
            order_type="LIMIT",
            price=Decimal("120"),
            quantity=Decimal("10"),
            filled_quantity=Decimal("10"),
            state=OrderState.FILLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderFilled",
                timestamp=clock.now(),
                payload=sell_order,
                metadata={"price": "120", "filled_quantity": "10"},
            )
        )

        # Verify position closed
        position = manager.get_position("BTCUSDT")
        assert position.quantity == Decimal("0")
        assert position.is_closed
        # PnL: 10 * (120 - 100) = 200
        assert position.realized_pnl == Decimal("200")


class TestPositionManagerRealizedPnL:
    """Test realized PnL calculations."""

    def test_realized_pnl_profit(self) -> None:
        """Test realized PnL calculation for profit."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        manager = PositionManager(event_bus, clock)

        # Buy at 100
        buy_order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100"),
            quantity=Decimal("10"),
            filled_quantity=Decimal("10"),
            state=OrderState.FILLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderFilled",
                timestamp=clock.now(),
                payload=buy_order,
                metadata={"price": "100", "filled_quantity": "10"},
            )
        )

        # Sell at 150
        sell_order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="SELL",
            order_type="LIMIT",
            price=Decimal("150"),
            quantity=Decimal("10"),
            filled_quantity=Decimal("10"),
            state=OrderState.FILLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderFilled",
                timestamp=clock.now(),
                payload=sell_order,
                metadata={"price": "150", "filled_quantity": "10"},
            )
        )

        # Verify PnL
        position = manager.get_position("BTCUSDT")
        # PnL: 10 * (150 - 100) = 500
        assert position.realized_pnl == Decimal("500")

    def test_realized_pnl_loss(self) -> None:
        """Test realized PnL calculation for loss."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        manager = PositionManager(event_bus, clock)

        # Buy at 100
        buy_order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100"),
            quantity=Decimal("10"),
            filled_quantity=Decimal("10"),
            state=OrderState.FILLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderFilled",
                timestamp=clock.now(),
                payload=buy_order,
                metadata={"price": "100", "filled_quantity": "10"},
            )
        )

        # Sell at 80
        sell_order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="SELL",
            order_type="LIMIT",
            price=Decimal("80"),
            quantity=Decimal("10"),
            filled_quantity=Decimal("10"),
            state=OrderState.FILLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderFilled",
                timestamp=clock.now(),
                payload=sell_order,
                metadata={"price": "80", "filled_quantity": "10"},
            )
        )

        # Verify PnL
        position = manager.get_position("BTCUSDT")
        # PnL: 10 * (80 - 100) = -200
        assert position.realized_pnl == Decimal("-200")


class TestPositionManagerPartialFills:
    """Test partial fill handling."""

    def test_partial_fill_opens_position(self) -> None:
        """Test that partial fill can open position."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        manager = PositionManager(event_bus, clock)

        # Partial BUY
        order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100"),
            quantity=Decimal("10"),
            filled_quantity=Decimal("6"),
            state=OrderState.PARTIALLY_FILLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderPartiallyFilled",
                timestamp=clock.now(),
                payload=order,
                metadata={"price": "100", "filled_quantity": "6"},
            )
        )

        # Verify position with partial quantity
        position = manager.get_position("BTCUSDT")
        assert position.quantity == Decimal("6")
        assert position.avg_price == Decimal("100")

    def test_multiple_partial_fills_accumulate(self) -> None:
        """Test that multiple partial fills accumulate correctly."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        manager = PositionManager(event_bus, clock)

        order_id = uuid4()

        # First partial fill
        order1 = Order(
            order_id=order_id,
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100"),
            quantity=Decimal("10"),
            filled_quantity=Decimal("4"),
            state=OrderState.PARTIALLY_FILLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderPartiallyFilled",
                timestamp=clock.now(),
                payload=order1,
                metadata={"price": "100", "filled_quantity": "4"},
            )
        )

        # Second partial fill
        order2 = Order(
            order_id=order_id,
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100"),
            quantity=Decimal("10"),
            filled_quantity=Decimal("7"),  # 4 + 3
            state=OrderState.PARTIALLY_FILLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderPartiallyFilled",
                timestamp=clock.now(),
                payload=order2,
                metadata={"price": "100", "filled_quantity": "3"},  # Additional 3
            )
        )

        # Verify accumulated position
        position = manager.get_position("BTCUSDT")
        assert position.quantity == Decimal("7")  # 4 + 3


class TestPositionManagerEventEmission:
    """Test event emission."""

    def test_emit_position_opened_event(self) -> None:
        """Test that PositionOpened event is emitted."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        manager = PositionManager(event_bus, clock)

        position_events = []

        def capture_event(event: DomainEvent) -> None:
            position_events.append(event)

        event_bus.subscribe("PositionOpened", capture_event)

        # Open position
        order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100"),
            quantity=Decimal("10"),
            filled_quantity=Decimal("10"),
            state=OrderState.FILLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderFilled",
                timestamp=clock.now(),
                payload=order,
                metadata={"price": "100", "filled_quantity": "10"},
            )
        )

        # Verify event
        assert len(position_events) == 1
        assert position_events[0].event_type == "PositionOpened"
        assert position_events[0].metadata["symbol"] == "BTCUSDT"
        assert position_events[0].metadata["quantity"] == "10"

    def test_emit_position_closed_event(self) -> None:
        """Test that PositionClosed event is emitted."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        manager = PositionManager(event_bus, clock)

        position_events = []

        def capture_event(event: DomainEvent) -> None:
            position_events.append(event)

        event_bus.subscribe("PositionClosed", capture_event)

        # Open position
        buy_order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100"),
            quantity=Decimal("10"),
            filled_quantity=Decimal("10"),
            state=OrderState.FILLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderFilled",
                timestamp=clock.now(),
                payload=buy_order,
                metadata={"price": "100", "filled_quantity": "10"},
            )
        )

        # Close position
        sell_order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="SELL",
            order_type="LIMIT",
            price=Decimal("120"),
            quantity=Decimal("10"),
            filled_quantity=Decimal("10"),
            state=OrderState.FILLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderFilled",
                timestamp=clock.now(),
                payload=sell_order,
                metadata={"price": "120", "filled_quantity": "10"},
            )
        )

        # Verify event
        assert len(position_events) == 1
        assert position_events[0].event_type == "PositionClosed"
        assert position_events[0].metadata["symbol"] == "BTCUSDT"


class TestPositionManagerErrors:
    """Test error conditions."""

    def test_error_on_sell_without_position(self) -> None:
        """Test error when selling without open position."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        manager = PositionManager(event_bus, clock)

        # Attempt to sell without position
        sell_order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="SELL",
            order_type="LIMIT",
            price=Decimal("100"),
            quantity=Decimal("10"),
            filled_quantity=Decimal("10"),
            state=OrderState.FILLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )

        with pytest.raises(ValueError, match="no open position exists"):
            event_bus.publish(
                DomainEvent(
                    event_type="OrderFilled",
                    timestamp=clock.now(),
                    payload=sell_order,
                    metadata={"price": "100", "filled_quantity": "10"},
                )
            )

    def test_error_on_oversell(self) -> None:
        """Test error when selling more than position."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        manager = PositionManager(event_bus, clock)

        # Open position with 10
        buy_order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100"),
            quantity=Decimal("10"),
            filled_quantity=Decimal("10"),
            state=OrderState.FILLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderFilled",
                timestamp=clock.now(),
                payload=buy_order,
                metadata={"price": "100", "filled_quantity": "10"},
            )
        )

        # Attempt to sell 15 (more than position)
        sell_order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="SELL",
            order_type="LIMIT",
            price=Decimal("120"),
            quantity=Decimal("15"),
            filled_quantity=Decimal("15"),
            state=OrderState.FILLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )

        with pytest.raises(ValueError, match="Cannot sell 15"):
            event_bus.publish(
                DomainEvent(
                    event_type="OrderFilled",
                    timestamp=clock.now(),
                    payload=sell_order,
                    metadata={"price": "120", "filled_quantity": "15"},
                )
            )


class TestPositionManagerDeterminism:
    """Test deterministic behavior."""

    def test_deterministic_position_evolution(self) -> None:
        """Test that same events produce same position state."""
        # Setup 1
        clock1 = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus1 = EventBus()
        manager1 = PositionManager(event_bus1, clock1)

        # Setup 2
        clock2 = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus2 = EventBus()
        manager2 = PositionManager(event_bus2, clock2)

        # Same sequence of events
        order_id = uuid4()

        for event_bus in [event_bus1, event_bus2]:
            # Buy
            buy_order = Order(
                order_id=order_id,
                intent_id=uuid4(),
                symbol="BTCUSDT",
                side="BUY",
                order_type="LIMIT",
                price=Decimal("100"),
                quantity=Decimal("10"),
                filled_quantity=Decimal("10"),
                state=OrderState.FILLED,
                created_at=clock1.now(),
                updated_at=clock1.now(),
            )
            event_bus.publish(
                DomainEvent(
                    event_type="OrderFilled",
                    timestamp=clock1.now(),
                    payload=buy_order,
                    metadata={"price": "100", "filled_quantity": "10"},
                )
            )

            # Sell
            sell_order = Order(
                order_id=uuid4(),
                intent_id=uuid4(),
                symbol="BTCUSDT",
                side="SELL",
                order_type="LIMIT",
                price=Decimal("120"),
                quantity=Decimal("6"),
                filled_quantity=Decimal("6"),
                state=OrderState.FILLED,
                created_at=clock1.now(),
                updated_at=clock1.now(),
            )
            event_bus.publish(
                DomainEvent(
                    event_type="OrderFilled",
                    timestamp=clock1.now(),
                    payload=sell_order,
                    metadata={"price": "120", "filled_quantity": "6"},
                )
            )

        # Both should have identical state
        pos1 = manager1.get_position("BTCUSDT")
        pos2 = manager2.get_position("BTCUSDT")

        assert pos1.quantity == pos2.quantity
        assert pos1.avg_price == pos2.avg_price
        assert pos1.realized_pnl == pos2.realized_pnl


class TestPositionManagerImmutability:
    """Test immutability enforcement."""

    def test_positions_dict_returns_copy(self) -> None:
        """Test that all_positions returns copy."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        manager = PositionManager(event_bus, clock)

        # Open position
        order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100"),
            quantity=Decimal("10"),
            filled_quantity=Decimal("10"),
            state=OrderState.FILLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderFilled",
                timestamp=clock.now(),
                payload=order,
                metadata={"price": "100", "filled_quantity": "10"},
            )
        )

        # Get positions
        positions1 = manager.all_positions()
        positions2 = manager.all_positions()

        # Verify they're different objects
        assert positions1 is not positions2
        assert positions1 == positions2


class TestPositionManagerClockTimestamps:
    """Test clock usage for timestamps."""

    def test_events_use_clock_timestamp(self) -> None:
        """Test that emitted events use injected clock."""
        # Setup
        fixed_time = datetime(2024, 6, 15, 10, 30, 0, tzinfo=timezone.utc)
        clock = SimulatedClock(fixed_time)
        event_bus = EventBus()
        manager = PositionManager(event_bus, clock)

        position_events = []

        def capture_event(event: DomainEvent) -> None:
            position_events.append(event)

        event_bus.subscribe("PositionOpened", capture_event)

        # Open position
        order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100"),
            quantity=Decimal("10"),
            filled_quantity=Decimal("10"),
            state=OrderState.FILLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderFilled",
                timestamp=clock.now(),
                payload=order,
                metadata={"price": "100", "filled_quantity": "10"},
            )
        )

        # Verify timestamp
        assert position_events[0].timestamp == fixed_time
