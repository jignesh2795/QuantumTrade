"""
Unit tests for core.order module.

Tests cover:
    - Order creation and validation
    - OrderState enumeration
    - OrderLifecycle state transitions
    - Invariants enforcement
    - UTC timestamp validation
    - Fill quantity tracking
    - Immutability
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from core.order.order import Order
from core.order.order_lifecycle import OrderLifecycle
from core.order.order_state import OrderState


class TestOrderCreation:
    """Test Order creation and basic properties."""

    def test_create_market_order(self) -> None:
        """Test creating a MARKET order."""
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("0.1"),
        )

        assert order.state == OrderState.NEW
        assert order.side == "BUY"
        assert order.order_type == "MARKET"
        assert order.price is None
        assert order.quantity == Decimal("0.1")
        assert order.filled_quantity == Decimal("0")
        assert order.remaining_quantity == Decimal("0.1")

    def test_create_limit_order(self) -> None:
        """Test creating a LIMIT order."""
        order = Order.create(
            intent_id=uuid4(),
            symbol="ETHUSDT",
            side="SELL",
            order_type="LIMIT",
            quantity=Decimal("0.5"),
            price=Decimal("2500.00"),
        )

        assert order.order_type == "LIMIT"
        assert order.price == Decimal("2500.00")


class TestOrderInvariants:
    """Test order invariants enforcement."""

    def test_reject_zero_quantity(self) -> None:
        """Test that zero quantity is rejected."""
        with pytest.raises(ValueError, match="Quantity must be positive"):
            Order.create(
                intent_id=uuid4(),
                symbol="BTCUSDT",
                side="BUY",
                order_type="MARKET",
                quantity=Decimal("0"),
            )

    def test_reject_negative_quantity(self) -> None:
        """Test that negative quantity is rejected."""
        with pytest.raises(ValueError, match="Quantity must be positive"):
            Order.create(
                intent_id=uuid4(),
                symbol="BTCUSDT",
                side="BUY",
                order_type="MARKET",
                quantity=Decimal("-1"),
            )

    def test_reject_filled_exceeding_quantity(self) -> None:
        """Test that filled_quantity > quantity is rejected."""
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )

        with pytest.raises(ValueError, match="Fill would exceed order quantity"):
            order.with_fill(Decimal("1.5"), OrderState.FILLED)


class TestUTCTimestamps:
    """Test UTC timestamp validation."""

    def test_created_at_is_utc_aware(self) -> None:
        """Test that created_at is UTC-aware."""
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )

        assert order.created_at.tzinfo == timezone.utc
        assert order.updated_at.tzinfo == timezone.utc

    def test_reject_naive_timestamp(self) -> None:
        """Test that naive timestamps are rejected."""
        naive_time = datetime(2024, 1, 1, 12, 0, 0)

        with pytest.raises(ValueError, match="must be UTC-aware"):
            Order(
                intent_id=uuid4(),
                symbol="BTCUSDT",
                side="BUY",
                order_type="MARKET",
                quantity=Decimal("1.0"),
                created_at=naive_time,
                updated_at=datetime.now(timezone.utc),
            )


class TestOrderLifecycleApproval:
    """Test NEW -> APPROVED transition."""

    def test_approve_new_order(self) -> None:
        """Test approving a NEW order."""
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )

        approved = OrderLifecycle.approve(order)

        assert approved.state == OrderState.APPROVED
        assert approved.order_id == order.order_id
        assert approved.updated_at > order.updated_at

    def test_cannot_approve_non_new_order(self) -> None:
        """Test that only NEW orders can be approved."""
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )
        approved = OrderLifecycle.approve(order)

        with pytest.raises(ValueError, match="Invalid state transition"):
            OrderLifecycle.approve(approved)


class TestOrderLifecycleRejection:
    """Test rejection transitions."""

    def test_reject_new_order(self) -> None:
        """Test rejecting a NEW order."""
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )

        rejected = OrderLifecycle.reject(order)

        assert rejected.state == OrderState.REJECTED
        assert rejected.is_terminal

    def test_reject_approved_order(self) -> None:
        """Test rejecting an APPROVED order."""
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )
        approved = OrderLifecycle.approve(order)

        rejected = OrderLifecycle.reject(approved)

        assert rejected.state == OrderState.REJECTED


class TestOrderLifecycleSubmission:
    """Test APPROVED -> SUBMITTED transition."""

    def test_submit_approved_order(self) -> None:
        """Test submitting an APPROVED order."""
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )
        approved = OrderLifecycle.approve(order)

        submitted = OrderLifecycle.submit(approved)

        assert submitted.state == OrderState.SUBMITTED
        assert submitted.is_open

    def test_cannot_submit_new_order(self) -> None:
        """Test that NEW orders cannot be submitted."""
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )

        with pytest.raises(ValueError, match="Invalid state transition"):
            OrderLifecycle.submit(order)


class TestOrderLifecycleFilling:
    """Test fill transitions."""

    def test_partial_fill_submitted_order(self) -> None:
        """Test partially filling a SUBMITTED order."""
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )
        approved = OrderLifecycle.approve(order)
        submitted = OrderLifecycle.submit(approved)

        partial = OrderLifecycle.partial_fill(submitted, Decimal("0.3"))

        assert partial.state == OrderState.PARTIALLY_FILLED
        assert partial.filled_quantity == Decimal("0.3")
        assert partial.remaining_quantity == Decimal("0.7")

    def test_multiple_partial_fills(self) -> None:
        """Test multiple partial fills accumulate."""
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )
        approved = OrderLifecycle.approve(order)
        submitted = OrderLifecycle.submit(approved)

        partial1 = OrderLifecycle.partial_fill(submitted, Decimal("0.3"))
        partial2 = OrderLifecycle.partial_fill(partial1, Decimal("0.4"))

        assert partial2.filled_quantity == Decimal("0.7")
        assert partial2.remaining_quantity == Decimal("0.3")

    def test_complete_fill_submitted_order(self) -> None:
        """Test completely filling a SUBMITTED order."""
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )
        approved = OrderLifecycle.approve(order)
        submitted = OrderLifecycle.submit(approved)

        filled = OrderLifecycle.fill(submitted, Decimal("1.0"))

        assert filled.state == OrderState.FILLED
        assert filled.filled_quantity == Decimal("1.0")
        assert filled.remaining_quantity == Decimal("0")
        assert filled.is_terminal

    def test_fill_after_partial(self) -> None:
        """Test filling remaining quantity after partial fill."""
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )
        approved = OrderLifecycle.approve(order)
        submitted = OrderLifecycle.submit(approved)
        partial = OrderLifecycle.partial_fill(submitted, Decimal("0.6"))

        filled = OrderLifecycle.fill(partial, Decimal("0.4"))

        assert filled.state == OrderState.FILLED
        assert filled.filled_quantity == Decimal("1.0")


class TestOrderLifecycleCancellation:
    """Test cancellation transitions."""

    def test_cancel_submitted_order(self) -> None:
        """Test cancelling a SUBMITTED order."""
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )
        approved = OrderLifecycle.approve(order)
        submitted = OrderLifecycle.submit(approved)

        cancelled = OrderLifecycle.cancel(submitted)

        assert cancelled.state == OrderState.CANCELLED
        assert cancelled.is_terminal

    def test_cancel_partially_filled_order(self) -> None:
        """Test cancelling a PARTIALLY_FILLED order."""
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )
        approved = OrderLifecycle.approve(order)
        submitted = OrderLifecycle.submit(approved)
        partial = OrderLifecycle.partial_fill(submitted, Decimal("0.3"))

        cancelled = OrderLifecycle.cancel(partial)

        assert cancelled.state == OrderState.CANCELLED
        assert cancelled.filled_quantity == Decimal("0.3")


class TestOrderLifecycleFailure:
    """Test failure transitions."""

    def test_fail_submitted_order(self) -> None:
        """Test failing a SUBMITTED order."""
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )
        approved = OrderLifecycle.approve(order)
        submitted = OrderLifecycle.submit(approved)

        failed = OrderLifecycle.fail(submitted)

        assert failed.state == OrderState.FAILED
        assert failed.is_terminal


class TestTerminalStateTransitions:
    """Test that terminal states cannot transition."""

    def test_cannot_transition_from_filled(self) -> None:
        """Test that FILLED orders cannot transition."""
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )
        approved = OrderLifecycle.approve(order)
        submitted = OrderLifecycle.submit(approved)
        filled = OrderLifecycle.fill(submitted, Decimal("1.0"))

        with pytest.raises(ValueError, match="Invalid state transition"):
            OrderLifecycle.cancel(filled)

    def test_cannot_transition_from_cancelled(self) -> None:
        """Test that CANCELLED orders cannot transition."""
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )
        approved = OrderLifecycle.approve(order)
        submitted = OrderLifecycle.submit(approved)
        cancelled = OrderLifecycle.cancel(submitted)

        with pytest.raises(ValueError, match="Invalid state transition"):
            OrderLifecycle.fill(cancelled, Decimal("1.0"))


class TestOrderProperties:
    """Test order computed properties."""

    def test_is_open_for_submitted(self) -> None:
        """Test is_open is True for SUBMITTED."""
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )
        approved = OrderLifecycle.approve(order)
        submitted = OrderLifecycle.submit(approved)

        assert submitted.is_open

    def test_is_open_for_partially_filled(self) -> None:
        """Test is_open is True for PARTIALLY_FILLED."""
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )
        approved = OrderLifecycle.approve(order)
        submitted = OrderLifecycle.submit(approved)
        partial = OrderLifecycle.partial_fill(submitted, Decimal("0.5"))

        assert partial.is_open

    def test_is_terminal_for_filled(self) -> None:
        """Test is_terminal is True for FILLED."""
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )
        approved = OrderLifecycle.approve(order)
        submitted = OrderLifecycle.submit(approved)
        filled = OrderLifecycle.fill(submitted, Decimal("1.0"))

        assert filled.is_terminal
        assert not filled.is_open


class TestImmutability:
    """Test order immutability."""

    def test_order_is_immutable(self) -> None:
        """Test that order fields cannot be modified."""
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )

        with pytest.raises(Exception):  # FrozenInstanceError
            order.state = OrderState.APPROVED  # type: ignore

    def test_state_transitions_create_new_instances(self) -> None:
        """Test that transitions create new order instances."""
        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("1.0"),
        )
        approved = OrderLifecycle.approve(order)

        assert order is not approved
        assert order.state == OrderState.NEW
        assert approved.state == OrderState.APPROVED
