"""
TradeIntent - Immutable contract for strategy-to-execution communication.

This module defines the TradeIntent dataclass, which represents a strategy's
desire to execute a trade. It serves as the fundamental communication contract
between the strategy layer and the execution layer.

Classes:
    TradeIntent: Immutable data structure capturing all information needed
                 to create an order, with zero execution logic.

Architectural rationale:
    - Enforces boundary between strategies and exchange execution
    - Enables uniform risk evaluation across all strategies
    - Provides immutable audit trail of strategy intentions
    - Supports deterministic testing without order execution
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, Literal
from uuid import UUID, uuid4

from core.time.clock import Clock


@dataclass(frozen=True)
class TradeIntent:
    """
    Immutable representation of a strategy's trading intention.

    TradeIntent flows through the pipeline: Strategy → Risk → Execution.
    It contains all information needed to create an order but has no
    execution logic itself.

    Attributes:
        intent_id: Unique identifier for this intent (auto-generated UUID4)
        symbol: Trading pair symbol (e.g., "BTCUSDT")
        side: Trade direction ("BUY" or "SELL")
        order_type: Order type ("MARKET" or "LIMIT")
        price: Limit price (required for LIMIT, must be None for MARKET)
        quantity: Amount to trade (must be positive)
        time_in_force: Order duration ("GTC", "IOC", or "FOK")
        strategy_id: Identifier of originating strategy
        created_at: UTC timestamp when intent was created

    Invariants:
        - Immutable (frozen dataclass)
        - Price/order_type consistency (LIMIT requires price, MARKET requires None)
        - Positive quantities and prices
        - Non-empty symbol and strategy_id
        - UTC-aware timestamps
        - Valid enum values for side, order_type, time_in_force

    Example:
        >>> from decimal import Decimal
        >>> from datetime import datetime, timezone
        >>>
        >>> # Market buy order
        >>> intent = TradeIntent(
        ...     symbol="BTCUSDT",
        ...     side="BUY",
        ...     order_type="MARKET",
        ...     price=None,
        ...     quantity=Decimal("0.001"),
        ...     strategy_id="sma_crossover",
        ... )
        >>>
        >>> # Limit sell order
        >>> intent = TradeIntent(
        ...     symbol="ETHUSDT",
        ...     side="SELL",
        ...     order_type="LIMIT",
        ...     price=Decimal("2500.00"),
        ...     quantity=Decimal("0.5"),
        ...     strategy_id="grid_trading",
        ... )
    """

    symbol: str
    side: Literal["BUY", "SELL"]
    order_type: Literal["MARKET", "LIMIT"]
    quantity: Decimal
    strategy_id: str
    price: Decimal | None = None
    time_in_force: Literal["GTC", "IOC", "FOK"] = "GTC"
    intent_id: UUID = field(default_factory=uuid4)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        """
        Validate invariants after initialization.

        Raises:
            ValueError: If any invariant is violated

        Invariants checked:
            - Price/order_type consistency
            - Positive quantity and price
            - Non-empty symbol and strategy_id
            - UTC-aware timestamp
        """
        # Validate price/order_type consistency (INV-2)
        self._validate_price_order_type_consistency()

        # Validate positive quantity (INV-3)
        self._validate_positive_quantity()

        # Validate positive price if provided (INV-4)
        self._validate_positive_price()

        # Validate non-empty strings (INV-5)
        self._validate_non_empty_strings()

        # Validate UTC timestamp (INV-6)
        self._validate_utc_timestamp()

    def _validate_price_order_type_consistency(self) -> None:
        """
        Validate that price and order_type are consistent.

        LIMIT orders require price, MARKET orders require price=None.

        Raises:
            ValueError: If price/order_type combination is invalid
        """
        if self.order_type == "LIMIT" and self.price is None:
            raise ValueError(
                "LIMIT orders require a price. "
                f"Got order_type='LIMIT' with price=None. "
                f"Intent: {self.symbol} {self.side}"
            )

        if self.order_type == "MARKET" and self.price is not None:
            raise ValueError(
                "MARKET orders must not have a price. "
                f"Got order_type='MARKET' with price={self.price}. "
                f"Intent: {self.symbol} {self.side}"
            )

    def _validate_positive_quantity(self) -> None:
        """
        Validate that quantity is positive.

        Raises:
            ValueError: If quantity <= 0
        """
        if self.quantity <= 0:
            raise ValueError(
                f"Quantity must be positive. "
                f"Got quantity={self.quantity} for {self.symbol} {self.side}"
            )

    def _validate_positive_price(self) -> None:
        """
        Validate that price is positive (if provided).

        Raises:
            ValueError: If price is provided and <= 0
        """
        if self.price is not None and self.price <= 0:
            raise ValueError(
                f"Price must be positive. "
                f"Got price={self.price} for {self.symbol} {self.side} {self.order_type}"
            )

    def _validate_non_empty_strings(self) -> None:
        """
        Validate that symbol and strategy_id are non-empty.

        Raises:
            ValueError: If symbol or strategy_id is empty or whitespace-only
        """
        if not self.symbol or not self.symbol.strip():
            raise ValueError(
                "Symbol must be a non-empty string. "
                f"Got symbol='{self.symbol}'"
            )

        if not self.strategy_id or not self.strategy_id.strip():
            raise ValueError(
                "Strategy ID must be a non-empty string. "
                f"Got strategy_id='{self.strategy_id}'"
            )

    def _validate_utc_timestamp(self) -> None:
        """
        Validate that created_at is UTC-aware.

        Raises:
            ValueError: If created_at is naive or non-UTC

        Rationale:
            Follows Master Architecture v3.0 Section 10 UTC mandate.
            Consistent with Clock abstraction.
        """
        if self.created_at.tzinfo is None:
            raise ValueError(
                f"created_at must be UTC-aware. "
                f"Got naive datetime: {self.created_at}. "
                f"Use datetime(..., tzinfo=timezone.utc)"
            )

        # Check if timezone is UTC (offset must be zero)
        from datetime import timedelta

        if self.created_at.tzinfo.utcoffset(self.created_at) != timedelta(0):
            raise ValueError(
                f"created_at must be in UTC timezone. "
                f"Got timezone with offset: {self.created_at.tzinfo.utcoffset(self.created_at)}. "
                f"Use datetime(..., tzinfo=timezone.utc)"
            )

    def to_dict(self) -> Dict[str, Any]:
        """
        Convert TradeIntent to dictionary representation.

        Returns:
            Dictionary containing all intent fields with serializable types

        Note:
            Decimal values are converted to strings to preserve precision.
            UUID and datetime are converted to strings.
        """
        return {
            "intent_id": str(self.intent_id),
            "symbol": self.symbol,
            "side": self.side,
            "order_type": self.order_type,
            "price": str(self.price) if self.price is not None else None,
            "quantity": str(self.quantity),
            "time_in_force": self.time_in_force,
            "strategy_id": self.strategy_id,
            "created_at": self.created_at.isoformat(),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any], clock: Clock | None = None) -> "TradeIntent":
        """
        Reconstruct TradeIntent from dictionary representation.

        Args:
            data: Dictionary containing intent fields
            clock: Optional Clock for timestamp (uses system time if None)

        Returns:
            TradeIntent instance

        Raises:
            KeyError: If required fields are missing
            ValueError: If field values are invalid

        Note:
            If created_at is in data, it will be used directly.
            If not provided, current time from clock (or system) is used.
        """
        # Parse created_at if provided, otherwise will use default
        created_at = None
        if "created_at" in data:
            created_at = datetime.fromisoformat(data["created_at"])
        elif clock is not None:
            created_at = clock.now()

        # Parse price (may be None)
        price = Decimal(data["price"]) if data.get("price") is not None else None

        # Build kwargs
        kwargs: Dict[str, Any] = {
            "symbol": data["symbol"],
            "side": data["side"],
            "order_type": data["order_type"],
            "price": price,
            "quantity": Decimal(data["quantity"]),
            "time_in_force": data.get("time_in_force", "GTC"),
            "strategy_id": data["strategy_id"],
        }

        # Add optional fields if provided
        if "intent_id" in data:
            kwargs["intent_id"] = UUID(data["intent_id"])

        if created_at is not None:
            kwargs["created_at"] = created_at

        return cls(**kwargs)

    @classmethod
    def create(
        cls,
        symbol: str,
        side: Literal["BUY", "SELL"],
        order_type: Literal["MARKET", "LIMIT"],
        quantity: Decimal,
        strategy_id: str,
        price: Decimal | None = None,
        time_in_force: Literal["GTC", "IOC", "FOK"] = "GTC",
        clock: Clock | None = None,
    ) -> "TradeIntent":
        """
        Factory method to create TradeIntent with optional clock injection.

        This is the preferred way to create intents when you need to control
        the timestamp (e.g., in testing with SimulatedClock).

        Args:
            symbol: Trading pair (e.g., "BTCUSDT")
            side: "BUY" or "SELL"
            order_type: "MARKET" or "LIMIT"
            quantity: Amount to trade
            strategy_id: Originating strategy identifier
            price: Limit price (required for LIMIT, must be None for MARKET)
            time_in_force: Order duration (default: "GTC")
            clock: Optional Clock for deterministic timestamps

        Returns:
            TradeIntent instance

        Example:
            >>> from core.time.clock import SimulatedClock
            >>> clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
            >>> intent = TradeIntent.create(
            ...     symbol="BTCUSDT",
            ...     side="BUY",
            ...     order_type="MARKET",
            ...     quantity=Decimal("0.001"),
            ...     strategy_id="test_strategy",
            ...     clock=clock,
            ... )
        """
        created_at = clock.now() if clock is not None else datetime.now(timezone.utc)

        return cls(
            symbol=symbol,
            side=side,
            order_type=order_type,
            price=price,
            quantity=quantity,
            time_in_force=time_in_force,
            strategy_id=strategy_id,
            created_at=created_at,
        )
