"""
Unit tests for core.wallet.wallet_manager module.

Tests cover:
    - BUY order reservation
    - Insufficient funds rejection
    - Capital release on cancellation/rejection/failure
    - Debit on fills
    - Partial fill handling
    - SELL order credit flow
    - Deterministic behavior
    - Event emission
    - Immutability
"""

from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from core.events.domain_event import DomainEvent
from core.events.event_bus import EventBus
from core.order.order import Order
from core.order.order_state import OrderState
from core.time.clock import SimulatedClock
from core.wallet.wallet import Wallet
from core.wallet.wallet_manager import WalletManager


class TestWalletManagerReservation:
    """Test capital reservation for BUY orders."""

    def test_reserve_capital_on_order_submitted(self) -> None:
        """Test that capital is reserved when BUY order is submitted."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        wallet = Wallet(balance=Decimal("10000"))
        manager = WalletManager(wallet, event_bus, clock)

        # Create BUY order
        order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100"),
            quantity=Decimal("10"),
            state=OrderState.SUBMITTED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )

        # Emit OrderSubmitted event
        event = DomainEvent(
            event_type="OrderSubmitted",
            timestamp=clock.now(),
            payload=order,
            metadata={"order_id": str(order.order_id)},
        )
        event_bus.publish(event)

        # Verify reservation
        assert manager.current_wallet.reserved == Decimal("1000")  # 10 * 100
        assert manager.current_wallet.available == Decimal("9000")

    def test_no_reservation_for_sell_orders(self) -> None:
        """Test that SELL orders don't reserve capital."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        wallet = Wallet(balance=Decimal("10000"))
        manager = WalletManager(wallet, event_bus, clock)

        # Create SELL order
        order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="SELL",
            order_type="LIMIT",
            price=Decimal("100"),
            quantity=Decimal("10"),
            state=OrderState.SUBMITTED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )

        # Emit OrderSubmitted event
        event = DomainEvent(
            event_type="OrderSubmitted",
            timestamp=clock.now(),
            payload=order,
            metadata={"order_id": str(order.order_id)},
        )
        event_bus.publish(event)

        # Verify no reservation
        assert manager.current_wallet.reserved == Decimal("0")
        assert manager.current_wallet.available == Decimal("10000")

    def test_reject_reservation_if_insufficient_funds(self) -> None:
        """Test that reservation fails if insufficient funds."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        wallet = Wallet(balance=Decimal("500"))  # Not enough
        manager = WalletManager(wallet, event_bus, clock)

        # Create BUY order requiring 1000
        order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100"),
            quantity=Decimal("10"),
            state=OrderState.SUBMITTED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )

        # Emit OrderSubmitted event
        event = DomainEvent(
            event_type="OrderSubmitted",
            timestamp=clock.now(),
            payload=order,
            metadata={"order_id": str(order.order_id)},
        )

        # Should raise ValueError
        with pytest.raises(ValueError, match="Insufficient funds"):
            event_bus.publish(event)


class TestWalletManagerRelease:
    """Test capital release on cancellation/rejection/failure."""

    def test_release_on_order_cancelled(self) -> None:
        """Test that reserved capital is released on cancellation."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        wallet = Wallet(balance=Decimal("10000"), reserved=Decimal("1000"))
        manager = WalletManager(wallet, event_bus, clock)

        # Create cancelled BUY order
        order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100"),
            quantity=Decimal("10"),
            filled_quantity=Decimal("0"),
            state=OrderState.CANCELLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )

        # Emit OrderCancelled event
        event = DomainEvent(
            event_type="OrderCancelled",
            timestamp=clock.now(),
            payload=order,
            metadata={"order_id": str(order.order_id)},
        )
        event_bus.publish(event)

        # Verify release
        assert manager.current_wallet.reserved == Decimal("0")
        assert manager.current_wallet.available == Decimal("10000")

    def test_release_on_order_failed(self) -> None:
        """Test that reserved capital is released on failure."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        wallet = Wallet(balance=Decimal("10000"), reserved=Decimal("1000"))
        manager = WalletManager(wallet, event_bus, clock)

        # Create failed BUY order
        order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100"),
            quantity=Decimal("10"),
            filled_quantity=Decimal("0"),
            state=OrderState.FAILED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )

        # Emit OrderFailed event
        event = DomainEvent(
            event_type="OrderFailed",
            timestamp=clock.now(),
            payload=order,
            metadata={"order_id": str(order.order_id)},
        )
        event_bus.publish(event)

        # Verify release
        assert manager.current_wallet.reserved == Decimal("0")
        assert manager.current_wallet.available == Decimal("10000")


class TestWalletManagerFills:
    """Test wallet updates on order fills."""

    def test_debit_on_buy_order_filled(self) -> None:
        """Test that balance is debited when BUY order fills."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        wallet = Wallet(balance=Decimal("10000"), reserved=Decimal("1000"))
        manager = WalletManager(wallet, event_bus, clock)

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

        # Verify: reserved released, balance debited
        assert manager.current_wallet.reserved == Decimal("0")
        assert manager.current_wallet.balance == Decimal("9000")  # 10000 - 1000
        assert manager.current_wallet.available == Decimal("9000")

    def test_credit_on_sell_order_filled(self) -> None:
        """Test that balance is credited when SELL order fills."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        wallet = Wallet(balance=Decimal("10000"))
        manager = WalletManager(wallet, event_bus, clock)

        # Create filled SELL order
        order = Order(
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

        # Verify: balance credited
        assert manager.current_wallet.balance == Decimal("11000")  # 10000 + 1000
        assert manager.current_wallet.available == Decimal("11000")


class TestWalletManagerPartialFills:
    """Test wallet updates on partial fills."""

    def test_partial_fill_buy_order(self) -> None:
        """Test partial fill handling for BUY order."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        wallet = Wallet(balance=Decimal("10000"), reserved=Decimal("1000"))
        manager = WalletManager(wallet, event_bus, clock)

        # Create partially filled BUY order (filled 6 out of 10)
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

        # Emit OrderPartiallyFilled event
        event = DomainEvent(
            event_type="OrderPartiallyFilled",
            timestamp=clock.now(),
            payload=order,
            metadata={
                "order_id": str(order.order_id),
                "price": "100",
                "filled_quantity": "6",
            },
        )
        event_bus.publish(event)

        # Verify: 600 released and debited
        # Started: balance=10000, reserved=1000
        # After: balance=9400 (10000-600), reserved=400 (1000-600)
        assert manager.current_wallet.balance == Decimal("9400")
        assert manager.current_wallet.reserved == Decimal("400")
        assert manager.current_wallet.available == Decimal("9000")

    def test_partial_fill_sell_order(self) -> None:
        """Test partial fill handling for SELL order."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        wallet = Wallet(balance=Decimal("10000"))
        manager = WalletManager(wallet, event_bus, clock)

        # Create partially filled SELL order (filled 6 out of 10)
        order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="SELL",
            order_type="LIMIT",
            price=Decimal("100"),
            quantity=Decimal("10"),
            filled_quantity=Decimal("6"),
            state=OrderState.PARTIALLY_FILLED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )

        # Emit OrderPartiallyFilled event
        event = DomainEvent(
            event_type="OrderPartiallyFilled",
            timestamp=clock.now(),
            payload=order,
            metadata={
                "order_id": str(order.order_id),
                "price": "100",
                "filled_quantity": "6",
            },
        )
        event_bus.publish(event)

        # Verify: 600 credited
        assert manager.current_wallet.balance == Decimal("10600")
        assert manager.current_wallet.available == Decimal("10600")


class TestWalletManagerEventEmission:
    """Test that wallet events are emitted correctly."""

    def test_emit_wallet_reserved_event(self) -> None:
        """Test that WalletReserved event is emitted."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        wallet = Wallet(balance=Decimal("10000"))
        manager = WalletManager(wallet, event_bus, clock)

        wallet_events = []

        def capture_wallet_event(event: DomainEvent) -> None:
            wallet_events.append(event)

        event_bus.subscribe("WalletReserved", capture_wallet_event)

        # Create BUY order
        order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100"),
            quantity=Decimal("10"),
            state=OrderState.SUBMITTED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )

        # Emit OrderSubmitted
        event = DomainEvent(
            event_type="OrderSubmitted",
            timestamp=clock.now(),
            payload=order,
            metadata={},
        )
        event_bus.publish(event)

        # Verify WalletReserved emitted
        assert len(wallet_events) == 1
        assert wallet_events[0].event_type == "WalletReserved"
        assert wallet_events[0].metadata["amount"] == "1000"

    def test_emit_wallet_debited_event(self) -> None:
        """Test that WalletDebited event is emitted."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        wallet = Wallet(balance=Decimal("10000"), reserved=Decimal("1000"))
        manager = WalletManager(wallet, event_bus, clock)

        wallet_events = []

        def capture_wallet_event(event: DomainEvent) -> None:
            wallet_events.append(event)

        event_bus.subscribe("WalletDebited", capture_wallet_event)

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

        # Emit OrderFilled
        event = DomainEvent(
            event_type="OrderFilled",
            timestamp=clock.now(),
            payload=order,
            metadata={"price": "100", "filled_quantity": "10"},
        )
        event_bus.publish(event)

        # Verify WalletDebited emitted
        assert len(wallet_events) == 1
        assert wallet_events[0].event_type == "WalletDebited"
        assert wallet_events[0].metadata["amount"] == "1000"


class TestWalletManagerDeterminism:
    """Test deterministic behavior."""

    def test_deterministic_wallet_evolution(self) -> None:
        """Test that same event sequence produces same wallet state."""
        # Setup 1
        clock1 = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus1 = EventBus()
        wallet1 = Wallet(balance=Decimal("10000"))
        manager1 = WalletManager(wallet1, event_bus1, clock1)

        # Setup 2
        clock2 = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus2 = EventBus()
        wallet2 = Wallet(balance=Decimal("10000"))
        manager2 = WalletManager(wallet2, event_bus2, clock2)

        # Same sequence of events
        order_id = uuid4()

        for event_bus in [event_bus1, event_bus2]:
            # Submit
            order = Order(
                order_id=order_id,
                intent_id=uuid4(),
                symbol="BTCUSDT",
                side="BUY",
                order_type="LIMIT",
                price=Decimal("100"),
                quantity=Decimal("10"),
                state=OrderState.SUBMITTED,
                created_at=clock1.now(),
                updated_at=clock1.now(),
            )
            event_bus.publish(
                DomainEvent(
                    event_type="OrderSubmitted",
                    timestamp=clock1.now(),
                    payload=order,
                    metadata={},
                )
            )

        # Both should have identical state
        assert manager1.current_wallet.balance == manager2.current_wallet.balance
        assert manager1.current_wallet.reserved == manager2.current_wallet.reserved
        assert manager1.current_wallet.available == manager2.current_wallet.available


class TestWalletManagerImmutability:
    """Test that wallet immutability is preserved."""

    def test_wallet_instance_changes_on_update(self) -> None:
        """Test that wallet updates create new instances."""
        # Setup
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        wallet = Wallet(balance=Decimal("10000"))
        manager = WalletManager(wallet, event_bus, clock)

        original_wallet = manager.current_wallet

        # Emit event that updates wallet
        order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100"),
            quantity=Decimal("10"),
            state=OrderState.SUBMITTED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderSubmitted",
                timestamp=clock.now(),
                payload=order,
                metadata={},
            )
        )

        # Verify new instance
        assert manager.current_wallet is not original_wallet
        assert manager.current_wallet.reserved == Decimal("1000")
        assert original_wallet.reserved == Decimal("0")


class TestWalletManagerClockTimestamps:
    """Test that clock is used for event timestamps."""

    def test_events_use_clock_timestamp(self) -> None:
        """Test that emitted events use injected clock."""
        # Setup
        fixed_time = datetime(2024, 6, 15, 10, 30, 0, tzinfo=timezone.utc)
        clock = SimulatedClock(fixed_time)
        event_bus = EventBus()
        wallet = Wallet(balance=Decimal("10000"))
        manager = WalletManager(wallet, event_bus, clock)

        wallet_events = []

        def capture_event(event: DomainEvent) -> None:
            wallet_events.append(event)

        event_bus.subscribe("WalletReserved", capture_event)

        # Emit order event
        order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100"),
            quantity=Decimal("10"),
            state=OrderState.SUBMITTED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderSubmitted",
                timestamp=clock.now(),
                payload=order,
                metadata={},
            )
        )

        # Verify timestamp
        assert wallet_events[0].timestamp == fixed_time


class TestWalletManagerMarketOrderLifecycle:
    """Test MARKET order reservation lifecycle (v1.5.1 regression fixes)."""

    def test_market_submit_reserves_using_metadata_price(self) -> None:
        """MARKET BUY order reserves capital using the engine-provided price."""
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        wallet = Wallet(balance=Decimal("10000"))
        manager = WalletManager(wallet, event_bus, clock)

        order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            price=None,
            quantity=Decimal("10"),
            state=OrderState.SUBMITTED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderSubmitted",
                timestamp=clock.now(),
                payload=order,
                metadata={"order_id": str(order.order_id), "price": "100"},
            )
        )

        assert manager.current_wallet.reserved == Decimal("1000")
        assert manager.current_wallet.available == Decimal("9000")

    def test_market_cancel_releases_full_reservation(self) -> None:
        """Cancelled MARKET order must release its reservation (no leak)."""
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        wallet = Wallet(balance=Decimal("10000"))
        manager = WalletManager(wallet, event_bus, clock)

        order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            price=None,
            quantity=Decimal("10"),
            state=OrderState.SUBMITTED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderSubmitted",
                timestamp=clock.now(),
                payload=order,
                metadata={"order_id": str(order.order_id), "price": "100"},
            )
        )

        cancelled = order.with_state(OrderState.CANCELLED)
        event_bus.publish(
            DomainEvent(
                event_type="OrderCancelled",
                timestamp=clock.now(),
                payload=cancelled,
                metadata={"order_id": str(order.order_id)},
            )
        )

        assert manager.current_wallet.reserved == Decimal("0")
        assert manager.current_wallet.available == Decimal("10000")

    def test_market_fill_releases_reservation(self) -> None:
        """Filled MARKET order releases reservation and debits cost once."""
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        wallet = Wallet(balance=Decimal("10000"))
        manager = WalletManager(wallet, event_bus, clock)

        order = Order(
            order_id=uuid4(),
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            price=None,
            quantity=Decimal("10"),
            state=OrderState.SUBMITTED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        event_bus.publish(
            DomainEvent(
                event_type="OrderSubmitted",
                timestamp=clock.now(),
                payload=order,
                metadata={"order_id": str(order.order_id), "price": "100"},
            )
        )

        filled = order.with_fill(Decimal("10"), OrderState.FILLED)
        event_bus.publish(
            DomainEvent(
                event_type="OrderFilled",
                timestamp=clock.now(),
                payload=filled,
                metadata={"order_id": str(order.order_id), "price": "100",
                          "filled_quantity": "10"},
            )
        )

        assert manager.current_wallet.reserved == Decimal("0")
        assert manager.current_wallet.balance == Decimal("9000")
        assert manager.current_wallet.available == Decimal("9000")


class TestWalletManagerPartialFillSequence:
    """Test LIMIT order partial-fill → final-fill sequences (no double debit)."""

    def _make_submitted_order(self, clock, order_id):
        return Order(
            order_id=order_id,
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100"),
            quantity=Decimal("10"),
            filled_quantity=Decimal("0"),
            state=OrderState.SUBMITTED,
            created_at=clock.now(),
            updated_at=clock.now(),
        )

    def _publish(self, event_bus, clock, order_id, event_type, order,
                 filled_quantity=None):
        metadata = {"order_id": str(order_id), "price": "100"}
        if filled_quantity is not None:
            metadata["filled_quantity"] = str(filled_quantity)
        event_bus.publish(
            DomainEvent(
                event_type=event_type,
                timestamp=clock.now(),
                payload=order,
                metadata=metadata,
            )
        )

    def test_partial_then_fill_debits_cost_exactly_once(self) -> None:
        """Final fill must only debit the remaining cost (no double debit)."""
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        wallet = Wallet(balance=Decimal("10000"))
        manager = WalletManager(wallet, event_bus, clock)
        order_id = uuid4()

        submitted = self._make_submitted_order(clock, order_id)
        self._publish(event_bus, clock, order_id, "OrderSubmitted", submitted)
        assert manager.current_wallet.reserved == Decimal("1000")

        partial = submitted.with_fill(Decimal("6"), OrderState.PARTIALLY_FILLED)
        self._publish(event_bus, clock, order_id, "OrderPartiallyFilled",
                      partial, filled_quantity="6")
        assert manager.current_wallet.balance == Decimal("9400")
        assert manager.current_wallet.reserved == Decimal("400")

        filled = partial.with_fill(Decimal("4"), OrderState.FILLED)
        self._publish(event_bus, clock, order_id, "OrderFilled",
                      filled, filled_quantity="10")

        assert manager.current_wallet.balance == Decimal("9000")
        assert manager.current_wallet.reserved == Decimal("0")
        assert manager.current_wallet.available == Decimal("9000")

    def test_partial_then_cancel_releases_remainder(self) -> None:
        """Cancel after partial fill releases only the unfilled reservation."""
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        event_bus = EventBus()
        wallet = Wallet(balance=Decimal("10000"))
        manager = WalletManager(wallet, event_bus, clock)
        order_id = uuid4()

        submitted = self._make_submitted_order(clock, order_id)
        self._publish(event_bus, clock, order_id, "OrderSubmitted", submitted)

        partial = submitted.with_fill(Decimal("6"), OrderState.PARTIALLY_FILLED)
        self._publish(event_bus, clock, order_id, "OrderPartiallyFilled",
                      partial, filled_quantity="6")

        cancelled = partial.with_state(OrderState.CANCELLED)
        self._publish(event_bus, clock, order_id, "OrderCancelled", cancelled)

        assert manager.current_wallet.balance == Decimal("9400")
        assert manager.current_wallet.reserved == Decimal("0")
        assert manager.current_wallet.available == Decimal("9400")
