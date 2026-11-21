"""
Position - Domain model for tracking holdings.

This module defines the Position dataclass which tracks quantity, average price,
and realized PnL for a trading position.

Classes:
    Position: Immutable position with quantity tracking

Architectural rationale:
    - Immutable (frozen dataclass)
    - Automatic average price calculation
    - Realized PnL tracking on reductions
    - No execution or exchange logic
    - Pure domain model
"""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Position:
    """
    Immutable representation of a trading position.

    Position tracks quantity held, average entry price, and realized profit/loss.

    Attributes:
        symbol: Trading pair symbol (e.g., "BTCUSDT")
        quantity: Current position quantity (positive = long, negative = short)
        avg_price: Average entry price
        realized_pnl: Cumulative realized profit/loss

    Invariants:
        - quantity can be positive, negative, or zero
        - avg_price > 0 (when quantity != 0)
        - All amounts use Decimal for precision

    Example:
        >>> from decimal import Decimal
        >>>
        >>> # Open position (buy 1.0 @ $100)
        >>> pos = Position.open("BTCUSDT", Decimal("1.0"), Decimal("100"))
        >>> assert pos.quantity == Decimal("1.0")
        >>> assert pos.avg_price == Decimal("100")
        >>>
        >>> # Add to position (buy 0.5 @ $110)
        >>> pos2 = pos.increase(Decimal("0.5"), Decimal("110"))
        >>> assert pos2.quantity == Decimal("1.5")
        >>> assert pos2.avg_price == Decimal("103.33333333")
        >>>
        >>> # Reduce position (sell 0.5 @ $120)
        >>> pos3 = pos2.decrease(Decimal("0.5"), Decimal("120"))
        >>> assert pos3.quantity == Decimal("1.0")
        >>> # PnL = 0.5 * (120 - 103.33) = 8.33
    """

    symbol: str
    quantity: Decimal
    avg_price: Decimal
    realized_pnl: Decimal = Decimal("0")

    def __post_init__(self) -> None:
        """
        Validate invariants after initialization.

        Raises:
            ValueError: If any invariant is violated
        """
        self._validate_symbol()
        self._validate_avg_price()

    def _validate_symbol(self) -> None:
        """
        Validate that symbol is non-empty.

        Raises:
            ValueError: If symbol is empty or whitespace-only
        """
        if not self.symbol or not self.symbol.strip():
            raise ValueError(
                "Symbol must be a non-empty string. "
                f"Got symbol='{self.symbol}'"
            )

    def _validate_avg_price(self) -> None:
        """
        Validate that avg_price is positive when quantity is non-zero.

        Raises:
            ValueError: If avg_price <= 0 when quantity != 0
        """
        if self.quantity != 0 and self.avg_price <= 0:
            raise ValueError(
                f"Average price must be positive when quantity is non-zero. "
                f"Got avg_price={self.avg_price}, quantity={self.quantity}"
            )

    @classmethod
    def open(
        cls,
        symbol: str,
        quantity: Decimal,
        price: Decimal,
    ) -> "Position":
        """
        Open a new position.

        Args:
            symbol: Trading pair symbol
            quantity: Initial quantity (positive for long, negative for short)
            price: Entry price

        Returns:
            New Position instance

        Raises:
            ValueError: If quantity is zero
            ValueError: If price is non-positive

        Example:
            >>> pos = Position.open("BTCUSDT", Decimal("1.0"), Decimal("50000"))
        """
        if quantity == 0:
            raise ValueError("Cannot open position with zero quantity")

        if price <= 0:
            raise ValueError(
                f"Price must be positive. Got price={price}"
            )

        return cls(
            symbol=symbol,
            quantity=quantity,
            avg_price=price,
            realized_pnl=Decimal("0"),
        )

    @classmethod
    def closed(cls, symbol: str, realized_pnl: Decimal = Decimal("0")) -> "Position":
        """
        Create a closed position (zero quantity).

        Args:
            symbol: Trading pair symbol
            realized_pnl: Realized PnL from closed position

        Returns:
            Position with zero quantity

        Example:
            >>> pos = Position.closed("BTCUSDT", Decimal("100.50"))
        """
        return cls(
            symbol=symbol,
            quantity=Decimal("0"),
            avg_price=Decimal("0"),
            realized_pnl=realized_pnl,
        )

    def increase(self, quantity: Decimal, price: Decimal) -> "Position":
        """
        Increase position size (add to position).

        Recalculates average price using weighted average.

        Args:
            quantity: Additional quantity (must have same sign as position)
            price: Entry price for new quantity

        Returns:
            New Position instance with updated quantity and avg_price

        Raises:
            ValueError: If quantity is zero or negative
            ValueError: If price is non-positive
            ValueError: If adding would flip position direction

        Example:
            >>> pos = Position.open("BTCUSDT", Decimal("1.0"), Decimal("100"))
            >>> pos2 = pos.increase(Decimal("0.5"), Decimal("110"))
            >>> # New avg = (1.0*100 + 0.5*110) / 1.5 = 103.33
        """
        if price <= 0:
            raise ValueError(
                f"Price must be positive. Got price={price}"
            )

        # If position is closed, open new position
        if self.quantity == 0:
            return Position.open(self.symbol, quantity, price)

        # quantity sign must match existing position direction
        # (positive for longs, negative for shorts, zero not allowed)
        if quantity == 0:
            raise ValueError("Increase quantity must be positive")

        # For non-closed positions: quantity must match the position direction.
        # Long positions increase with positive qty; short positions with negative qty.
        # Using the wrong sign means caller should use decrease() instead.
        if self.quantity != 0:
            position_is_long = self.quantity > 0
            quantity_is_long = quantity > 0
            if position_is_long != quantity_is_long:
                raise ValueError(
                    "Cannot increase position in opposite direction. "
                    f"Position direction: {'long' if position_is_long else 'short'}, "
                    f"Quantity sign: {'positive' if quantity_is_long else 'negative'}"
                )

        new_quantity = self.quantity + quantity

        # Detect flip: position changed sign
        if (self.quantity > 0) != (new_quantity > 0):
            raise ValueError(
                f"Cannot increase position in opposite direction. "
                f"Current quantity: {self.quantity}, Adding: {quantity}"
            )

        # Calculate new weighted average price
        total_cost = abs(self.quantity) * self.avg_price + abs(quantity) * price
        new_avg_price = total_cost / abs(new_quantity)

        return Position(
            symbol=self.symbol,
            quantity=new_quantity,
            avg_price=new_avg_price,
            realized_pnl=self.realized_pnl,
        )

    def decrease(self, quantity: Decimal, price: Decimal) -> "Position":
        """
        Decrease position size (reduce or close position).

        Calculates realized PnL on the reduced quantity.

        Args:
            quantity: Quantity to reduce (positive value)
            price: Exit price

        Returns:
            New Position instance with updated quantity and realized_pnl

        Raises:
            ValueError: If quantity is zero or negative
            ValueError: If price is non-positive
            ValueError: If quantity exceeds position size

        Example:
            >>> pos = Position.open("BTCUSDT", Decimal("1.0"), Decimal("100"))
            >>> pos2 = pos.decrease(Decimal("0.5"), Decimal("120"))
            >>> # PnL = 0.5 * (120 - 100) = 10.0
        """
        if quantity <= 0:
            raise ValueError(
                f"Decrease quantity must be positive. Got quantity={quantity}"
            )

        if price <= 0:
            raise ValueError(
                f"Price must be positive. Got price={price}"
            )

        if self.quantity == 0:
            raise ValueError("Cannot decrease closed position")

        if quantity > abs(self.quantity):
            raise ValueError(
                f"Cannot decrease by more than position size. "
                f"Position: {abs(self.quantity)}, Requested: {quantity}"
            )

        # Calculate realized PnL on reduced quantity
        # For long: PnL = quantity * (exit_price - avg_price)
        # For short: PnL = quantity * (avg_price - exit_price)
        if self.quantity > 0:
            pnl = quantity * (price - self.avg_price)
        else:
            pnl = quantity * (self.avg_price - price)

        new_realized_pnl = self.realized_pnl + pnl

        # Calculate new quantity
        if self.quantity > 0:
            new_quantity = self.quantity - quantity
        else:
            new_quantity = self.quantity + quantity

        # If position is fully closed, return closed position
        if new_quantity == 0:
            return Position.closed(self.symbol, new_realized_pnl)

        # Otherwise return reduced position with same avg_price
        return Position(
            symbol=self.symbol,
            quantity=new_quantity,
            avg_price=self.avg_price,
            realized_pnl=new_realized_pnl,
        )

    def close(self, price: Decimal) -> "Position":
        """
        Close entire position.

        Convenience method equivalent to decrease(abs(quantity), price).

        Args:
            price: Exit price

        Returns:
            Closed Position instance

        Raises:
            ValueError: If position is already closed
            ValueError: If price is non-positive

        Example:
            >>> pos = Position.open("BTCUSDT", Decimal("1.0"), Decimal("100"))
            >>> closed = pos.close(Decimal("120"))
            >>> assert closed.quantity == 0
        """
        if self.quantity == 0:
            raise ValueError("Position is already closed")

        return self.decrease(abs(self.quantity), price)

    @property
    def is_long(self) -> bool:
        """Check if position is long (quantity > 0)."""
        return self.quantity > 0

    @property
    def is_short(self) -> bool:
        """Check if position is short (quantity < 0)."""
        return self.quantity < 0

    @property
    def is_closed(self) -> bool:
        """Check if position is closed (quantity == 0)."""
        return self.quantity == 0

    @property
    def market_value(self) -> Decimal:
        """
        Calculate current market value (not implemented - requires current price).

        This is a placeholder. In practice, market value calculation
        requires current market price from external source.
        """
        raise NotImplementedError(
            "Market value calculation requires current market price. "
            "Use: abs(quantity) * current_price"
        )
