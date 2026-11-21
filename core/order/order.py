"""
Order - Domain model representing a trade order.

This module defines the Order dataclass which represents an order in the system.
Orders are created from TradeIntent and progress through state transitions.

Classes:
    Order: Immutable order with controlled state transitions

Architectural rationale:
    - Immutable by default (frozen dataclass)
    - State transitions via explicit methods only
    - No execution logic (pure domain model)
    - No exchange knowledge
"""

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4

from core.order.order_state import OrderState


@dataclass(frozen=True)
class Order:
    """
    Immutable representation of a trade order.

    Orders are created from TradeIntent and progress through defined states.
    State transitions are controlled via OrderLifecycle.

    Attributes:
        order_id: Unique identifier for this order (auto-generated UUID4)
        intent_id: UUID of the TradeIntent that created this order
        symbol: Trading pair symbol (e.g., "BTCUSDT")
        side: Trade direction ("BUY" or "SELL")
        order_type: Order type ("MARKET" or "LIMIT")
        price: Limit price (required for LIMIT, None for MARKET)
        quantity: Total amount to trade
        filled_quantity: Amount filled so far (starts at 0)
        state: Current order state
        created_at: UTC timestamp when order was created
        updated_at: UTC timestamp of last state change

    Invariants:
        - Immutable (frozen dataclass)
        - quantity > 0
        - filled_quantity >= 0
        - filled_quantity <= quantity
        - UTC-aware timestamps
        - State transitions validated by OrderLifecycle

    Example:
        >>> from decimal import Decimal
        >>> from datetime import datetime, timezone
        >>> from uuid import uuid4
        >>>
        >>> order = Order.create(
        ...     intent_id=uuid4(),
        ...     symbol="BTCUSDT",
        ...     side="BUY",
        ...     order_type="MARKET",
        ...     price=None,
        ...     quantity=Decimal("0.1"),
        ... )
    """

    intent_id: UUID
    symbol: str
    side: Literal["BUY", "SELL"]
    order_type: Literal["MARKET", "LIMIT"]
    quantity: Decimal
    state: OrderState = OrderState.NEW
    filled_quantity: Decimal = Decimal("0")
    price: Decimal | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    order_id: UUID = field(default_factory=uuid4)

    def __post_init__(self) -> None:
        """
        Validate invariants after initialization.

        Raises:
            ValueError: If any invariant is violated
        """
        self._validate_positive_quantity()
        self._validate_filled_quantity()
        self._validate_utc_timestamps()

    def _validate_positive_quantity(self) -> None:
        """
        Validate that quantity is positive.

        Raises:
            ValueError: If quantity <= 0
        """
        if self.quantity <= 0:
            raise ValueError(
                f"Quantity must be positive. "
                f"Got quantity={self.quantity} for order {self.order_id}"
            )

    def _validate_filled_quantity(self) -> None:
        """
        Validate filled_quantity constraints.

        Raises:
            ValueError: If filled_quantity < 0 or > quantity
        """
        if self.filled_quantity < 0:
            raise ValueError(
                f"Filled quantity must be non-negative. "
                f"Got filled_quantity={self.filled_quantity} for order {self.order_id}"
            )

        if self.filled_quantity > self.quantity:
            raise ValueError(
                f"Filled quantity cannot exceed total quantity. "
                f"Got filled_quantity={self.filled_quantity}, quantity={self.quantity} "
                f"for order {self.order_id}"
            )

    def _validate_utc_timestamps(self) -> None:
        """
        Validate that timestamps are UTC-aware.

        Raises:
            ValueError: If timestamps are naive or non-UTC
        """
        for timestamp_name, timestamp in [
            ("created_at", self.created_at),
            ("updated_at", self.updated_at),
        ]:
            if timestamp.tzinfo is None:
                raise ValueError(
                    f"{timestamp_name} must be UTC-aware. "
                    f"Got naive datetime: {timestamp}. "
                    f"Use datetime(..., tzinfo=timezone.utc)"
                )

            if timestamp.tzinfo.utcoffset(timestamp) != timedelta(0):
                raise ValueError(
                    f"{timestamp_name} must be in UTC timezone. "
                    f"Got timezone with offset: {timestamp.tzinfo.utcoffset(timestamp)}. "
                    f"Use datetime(..., tzinfo=timezone.utc)"
                )

    def with_state(self, new_state: OrderState) -> "Order":
        """
        Create new Order with updated state and timestamp.

        This method does NOT validate state transitions.
        Use OrderLifecycle for transition validation.

        Args:
            new_state: New order state

        Returns:
            New Order instance with updated state and updated_at
        """
        return replace(
            self,
            state=new_state,
            updated_at=datetime.now(timezone.utc),
        )

    def with_fill(self, fill_quantity: Decimal, new_state: OrderState) -> "Order":
        """
        Create new Order with updated fill quantity and state.

        This method does NOT validate state transitions.
        Use OrderLifecycle for transition validation.

        Args:
            fill_quantity: Additional quantity filled (not cumulative)
            new_state: New order state

        Returns:
            New Order instance with updated filled_quantity, state, and updated_at

        Raises:
            ValueError: If resulting filled_quantity would exceed quantity
        """
        new_filled = self.filled_quantity + fill_quantity

        if new_filled > self.quantity:
            raise ValueError(
                f"Fill would exceed order quantity. "
                f"Current filled: {self.filled_quantity}, "
                f"Fill amount: {fill_quantity}, "
                f"Total quantity: {self.quantity}"
            )

        return replace(
            self,
            filled_quantity=new_filled,
            state=new_state,
            updated_at=datetime.now(timezone.utc),
        )

    @classmethod
    def create(
        cls,
        intent_id: UUID,
        symbol: str,
        side: Literal["BUY", "SELL"],
        order_type: Literal["MARKET", "LIMIT"],
        quantity: Decimal,
        price: Decimal | None = None,
    ) -> "Order":
        """
        Factory method to create a new Order in NEW state.

        Args:
            intent_id: UUID of the TradeIntent that created this order
            symbol: Trading pair symbol
            side: "BUY" or "SELL"
            order_type: "MARKET" or "LIMIT"
            quantity: Total amount to trade
            price: Limit price (required for LIMIT, must be None for MARKET)

        Returns:
            Order instance in NEW state

        Example:
            >>> from uuid import uuid4
            >>> from decimal import Decimal
            >>>
            >>> order = Order.create(
            ...     intent_id=uuid4(),
            ...     symbol="BTCUSDT",
            ...     side="BUY",
            ...     order_type="MARKET",
            ...     quantity=Decimal("0.1"),
            ... )
        """
        return cls(
            intent_id=intent_id,
            symbol=symbol,
            side=side,
            order_type=order_type,
            price=price,
            quantity=quantity,
        )

    @property
    def remaining_quantity(self) -> Decimal:
        """
        Calculate remaining unfilled quantity.

        Returns:
            Quantity not yet filled
        """
        return self.quantity - self.filled_quantity

    @property
    def is_terminal(self) -> bool:
        """
        Check if order is in a terminal state.

        Terminal states: FILLED, CANCELLED, REJECTED, FAILED

        Returns:
            True if order is in terminal state
        """
        return self.state in {
            OrderState.FILLED,
            OrderState.CANCELLED,
            OrderState.REJECTED,
            OrderState.FAILED,
        }

    @property
    def is_open(self) -> bool:
        """
        Check if order is in an open (fillable) state.

        Open states: SUBMITTED, PARTIALLY_FILLED

        Returns:
            True if order can still be filled
        """
        return self.state in {OrderState.SUBMITTED, OrderState.PARTIALLY_FILLED}
