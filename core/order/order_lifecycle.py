"""
OrderLifecycle - Centralized order state transition rules.

This module defines valid state transitions for orders and enforces them.

Classes:
    OrderLifecycle: State machine for order state transitions

State transition rules:
    NEW -> APPROVED, REJECTED
    APPROVED -> SUBMITTED, REJECTED
    SUBMITTED -> PARTIALLY_FILLED, FILLED, CANCELLED, FAILED
    PARTIALLY_FILLED -> PARTIALLY_FILLED, FILLED, CANCELLED, FAILED
    (Terminal states cannot transition)

Architectural rationale:
    - Centralized transition logic (no scattered rules)
    - Explicit state machine
    - Clear error messages for invalid transitions
    - No execution logic (pure state management)
"""

from decimal import Decimal

from core.order.order import Order
from core.order.order_state import OrderState


class OrderLifecycle:
    """
    State machine for order state transitions.

    Enforces valid transitions and rejects invalid ones.
    All state transition logic is centralized here.

    Valid transitions:
        NEW -> APPROVED, REJECTED
        APPROVED -> SUBMITTED, REJECTED
        SUBMITTED -> PARTIALLY_FILLED, FILLED, CANCELLED, FAILED
        PARTIALLY_FILLED -> PARTIALLY_FILLED, FILLED, CANCELLED, FAILED

    Terminal states (no transitions allowed):
        FILLED, CANCELLED, REJECTED, FAILED
    """

    # Define valid transitions as a mapping
    _VALID_TRANSITIONS = {
        OrderState.NEW: {OrderState.APPROVED, OrderState.REJECTED},
        OrderState.APPROVED: {OrderState.SUBMITTED, OrderState.REJECTED},
        OrderState.SUBMITTED: {
            OrderState.PARTIALLY_FILLED,
            OrderState.FILLED,
            OrderState.CANCELLED,
            OrderState.FAILED,
        },
        OrderState.PARTIALLY_FILLED: {
            OrderState.PARTIALLY_FILLED,
            OrderState.FILLED,
            OrderState.CANCELLED,
            OrderState.FAILED,
        },
        # Terminal states
        OrderState.FILLED: set(),
        OrderState.CANCELLED: set(),
        OrderState.REJECTED: set(),
        OrderState.FAILED: set(),
    }

    @classmethod
    def can_transition(cls, from_state: OrderState, to_state: OrderState) -> bool:
        """
        Check if transition is valid.

        Args:
            from_state: Current order state
            to_state: Desired new state

        Returns:
            True if transition is valid
        """
        valid_next_states = cls._VALID_TRANSITIONS.get(from_state, set())
        return to_state in valid_next_states

    @classmethod
    def validate_transition(cls, order: Order, new_state: OrderState) -> None:
        """
        Validate that transition is allowed.

        Args:
            order: Order to transition
            new_state: Desired new state

        Raises:
            ValueError: If transition is invalid
        """
        if not cls.can_transition(order.state, new_state):
            raise ValueError(
                f"Invalid state transition for order {order.order_id}. "
                f"Cannot transition from {order.state.name} to {new_state.name}. "
                f"Valid transitions from {order.state.name}: "
                f"{', '.join(s.name for s in cls._VALID_TRANSITIONS[order.state])}"
            )

    @classmethod
    def approve(cls, order: Order) -> Order:
        """
        Transition order from NEW to APPROVED.

        Args:
            order: Order to approve

        Returns:
            New Order instance in APPROVED state

        Raises:
            ValueError: If current state is not NEW
        """
        cls.validate_transition(order, OrderState.APPROVED)
        return order.with_state(OrderState.APPROVED)

    @classmethod
    def reject(cls, order: Order) -> Order:
        """
        Transition order to REJECTED state.

        Valid from: NEW, APPROVED

        Args:
            order: Order to reject

        Returns:
            New Order instance in REJECTED state

        Raises:
            ValueError: If transition is invalid
        """
        cls.validate_transition(order, OrderState.REJECTED)
        return order.with_state(OrderState.REJECTED)

    @classmethod
    def submit(cls, order: Order) -> Order:
        """
        Transition order from APPROVED to SUBMITTED.

        Args:
            order: Order to submit

        Returns:
            New Order instance in SUBMITTED state

        Raises:
            ValueError: If current state is not APPROVED
        """
        cls.validate_transition(order, OrderState.SUBMITTED)
        return order.with_state(OrderState.SUBMITTED)

    @classmethod
    def partial_fill(cls, order: Order, fill_quantity: Decimal) -> Order:
        """
        Record partial fill and transition to PARTIALLY_FILLED.

        Valid from: SUBMITTED, PARTIALLY_FILLED

        Args:
            order: Order to partially fill
            fill_quantity: Additional quantity filled (not cumulative)

        Returns:
            New Order instance in PARTIALLY_FILLED state

        Raises:
            ValueError: If transition is invalid
            ValueError: If fill would exceed order quantity
        """
        cls.validate_transition(order, OrderState.PARTIALLY_FILLED)
        return order.with_fill(fill_quantity, OrderState.PARTIALLY_FILLED)

    @classmethod
    def fill(cls, order: Order, fill_quantity: Decimal) -> Order:
        """
        Complete order fill and transition to FILLED.

        Valid from: SUBMITTED, PARTIALLY_FILLED

        Args:
            order: Order to fill
            fill_quantity: Final fill quantity (not cumulative)

        Returns:
            New Order instance in FILLED state

        Raises:
            ValueError: If transition is invalid
            ValueError: If fill would exceed order quantity
        """
        cls.validate_transition(order, OrderState.FILLED)
        return order.with_fill(fill_quantity, OrderState.FILLED)

    @classmethod
    def cancel(cls, order: Order) -> Order:
        """
        Cancel order and transition to CANCELLED.

        Valid from: SUBMITTED, PARTIALLY_FILLED

        Args:
            order: Order to cancel

        Returns:
            New Order instance in CANCELLED state

        Raises:
            ValueError: If transition is invalid
        """
        cls.validate_transition(order, OrderState.CANCELLED)
        return order.with_state(OrderState.CANCELLED)

    @classmethod
    def fail(cls, order: Order) -> Order:
        """
        Mark order as failed and transition to FAILED.

        Valid from: SUBMITTED, PARTIALLY_FILLED

        Args:
            order: Order that failed

        Returns:
            New Order instance in FAILED state

        Raises:
            ValueError: If transition is invalid
        """
        cls.validate_transition(order, OrderState.FAILED)
        return order.with_state(OrderState.FAILED)
