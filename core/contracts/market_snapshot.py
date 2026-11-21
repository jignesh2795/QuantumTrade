"""
MarketSnapshot - Immutable representation of market state at a point in time.

This module defines the MarketSnapshot dataclass, which captures all market
information needed for strategy evaluation at a single timestamp.

Classes:
    MarketSnapshot: Immutable data structure representing market state

Architectural rationale:
    - Enforces strategy/exchange decoupling
    - Enables deterministic strategy execution
    - Supports time-travel debugging and event replay
    - Provides type-safe market data access
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict
from uuid import UUID, uuid4

from core.time.clock import Clock

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MarketSnapshot:
    """
    Immutable representation of market state at a specific point in time.

    MarketSnapshot is consumed by strategies to make trading decisions.
    It provides a uniform interface for both live and historical market data.

    Attributes:
        snapshot_id: Unique identifier for this snapshot (auto-generated UUID4)
        symbol: Trading pair symbol (e.g., "BTCUSDT")
        timestamp: When this snapshot was captured (UTC)
        last_trade_price: Most recent trade execution price (required)
        bid_price: Best bid (buy) price in order book (optional)
        ask_price: Best ask (sell) price in order book (optional)
        volume_24h: 24-hour trading volume (optional)
        open_price: Opening price for current period (optional)
        high_price: Highest price for current period (optional)
        low_price: Lowest price for current period (optional)
        close_price: Closing price for current period (optional)

    Invariants:
        - Immutable (frozen dataclass)
        - UTC-aware timestamp
        - Non-empty symbol
        - Positive last_trade_price (required)
        - Positive optional prices (if provided)
        - Non-negative volume (if provided)
        - Bid/ask spread warning if crossed

    Example:
        >>> from decimal import Decimal
        >>> from datetime import datetime, timezone
        >>>
        >>> # Minimal snapshot
        >>> snapshot = MarketSnapshot(
        ...     symbol="BTCUSDT",
        ...     timestamp=datetime.now(timezone.utc),
        ...     last_trade_price=Decimal("50000.00"),
        ... )
        >>>
        >>> # Full snapshot with order book
        >>> snapshot = MarketSnapshot(
        ...     symbol="ETHUSDT",
        ...     timestamp=datetime.now(timezone.utc),
        ...     last_trade_price=Decimal("2500.00"),
        ...     bid_price=Decimal("2499.50"),
        ...     ask_price=Decimal("2500.50"),
        ...     volume_24h=Decimal("1000000.0"),
        ... )
    """

    symbol: str
    timestamp: datetime
    last_trade_price: Decimal
    bid_price: Decimal | None = None
    ask_price: Decimal | None = None
    volume_24h: Decimal | None = None
    open_price: Decimal | None = None
    high_price: Decimal | None = None
    low_price: Decimal | None = None
    close_price: Decimal | None = None
    snapshot_id: UUID = field(default_factory=uuid4)

    def __post_init__(self) -> None:
        """
        Validate invariants after initialization.

        Raises:
            ValueError: If any invariant is violated

        Invariants checked:
            - Non-empty symbol
            - UTC-aware timestamp
            - Positive last_trade_price
            - Positive optional prices
            - Non-negative volume
        """
        self._validate_non_empty_symbol()
        self._validate_utc_timestamp()
        self._validate_last_trade_price()
        self._validate_optional_prices()
        self._validate_volume()
        self._validate_bid_ask_spread()

    def _validate_non_empty_symbol(self) -> None:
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

    def _validate_utc_timestamp(self) -> None:
        """
        Validate that timestamp is UTC-aware.

        Raises:
            ValueError: If timestamp is naive or non-UTC
        """
        if self.timestamp.tzinfo is None:
            raise ValueError(
                f"Timestamp must be UTC-aware. "
                f"Got naive datetime: {self.timestamp}. "
                f"Use datetime(..., tzinfo=timezone.utc)"
            )

        if self.timestamp.tzinfo.utcoffset(self.timestamp) != timedelta(0):
            raise ValueError(
                f"Timestamp must be in UTC timezone. "
                f"Got timezone with offset: {self.timestamp.tzinfo.utcoffset(self.timestamp)}. "
                f"Use datetime(..., tzinfo=timezone.utc)"
            )

    def _validate_last_trade_price(self) -> None:
        """
        Validate that last_trade_price is positive.

        Raises:
            ValueError: If last_trade_price <= 0
        """
        if self.last_trade_price <= 0:
            raise ValueError(
                f"Last trade price must be positive. "
                f"Got last_trade_price={self.last_trade_price} for {self.symbol}"
            )

    def _validate_optional_prices(self) -> None:
        """
        Validate that all optional prices are positive if provided.

        Raises:
            ValueError: If any optional price is provided and <= 0
        """
        price_fields = {
            "bid_price": self.bid_price,
            "ask_price": self.ask_price,
            "open_price": self.open_price,
            "high_price": self.high_price,
            "low_price": self.low_price,
            "close_price": self.close_price,
        }

        for field_name, price in price_fields.items():
            if price is not None and price <= 0:
                raise ValueError(
                    f"{field_name} must be positive if provided. "
                    f"Got {field_name}={price} for {self.symbol}"
                )

    def _validate_volume(self) -> None:
        """
        Validate that volume is non-negative if provided.

        Raises:
            ValueError: If volume_24h is provided and < 0
        """
        if self.volume_24h is not None and self.volume_24h < 0:
            raise ValueError(
                f"Volume must be non-negative. "
                f"Got volume_24h={self.volume_24h} for {self.symbol}"
            )

    def _validate_bid_ask_spread(self) -> None:
        """
        Validate bid/ask spread consistency.

        Logs a warning if ask < bid (crossed spread), but does not raise.
        This is a data quality issue but shouldn't block snapshot creation.
        """
        if (
            self.bid_price is not None
            and self.ask_price is not None
            and self.ask_price < self.bid_price
        ):
            logger.warning(
                f"Crossed spread detected for {self.symbol}: "
                f"bid={self.bid_price} > ask={self.ask_price}. "
                f"This may indicate a data quality issue."
            )

    def to_dict(self) -> Dict[str, Any]:
        """
        Convert MarketSnapshot to dictionary representation.

        Returns:
            Dictionary containing all snapshot fields with serializable types

        Note:
            Decimal values are converted to strings to preserve precision.
            UUID and datetime are converted to strings.
        """
        return {
            "snapshot_id": str(self.snapshot_id),
            "symbol": self.symbol,
            "timestamp": self.timestamp.isoformat(),
            "last_trade_price": str(self.last_trade_price),
            "bid_price": str(self.bid_price) if self.bid_price is not None else None,
            "ask_price": str(self.ask_price) if self.ask_price is not None else None,
            "volume_24h": str(self.volume_24h) if self.volume_24h is not None else None,
            "open_price": str(self.open_price) if self.open_price is not None else None,
            "high_price": str(self.high_price) if self.high_price is not None else None,
            "low_price": str(self.low_price) if self.low_price is not None else None,
            "close_price": str(self.close_price) if self.close_price is not None else None,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any], clock: Clock | None = None) -> "MarketSnapshot":
        """
        Reconstruct MarketSnapshot from dictionary representation.

        Args:
            data: Dictionary containing snapshot fields
            clock: Optional Clock for timestamp (uses system time if None)

        Returns:
            MarketSnapshot instance

        Raises:
            KeyError: If required fields are missing
            ValueError: If field values are invalid
        """
        timestamp = None
        if "timestamp" in data:
            timestamp = datetime.fromisoformat(data["timestamp"])
        elif clock is not None:
            timestamp = clock.now()

        kwargs: Dict[str, Any] = {
            "symbol": data["symbol"],
            "last_trade_price": Decimal(data["last_trade_price"]),
        }

        if timestamp is not None:
            kwargs["timestamp"] = timestamp

        if "snapshot_id" in data:
            kwargs["snapshot_id"] = UUID(data["snapshot_id"])

        optional_decimal_fields = [
            "bid_price",
            "ask_price",
            "volume_24h",
            "open_price",
            "high_price",
            "low_price",
            "close_price",
        ]

        for field_name in optional_decimal_fields:
            if field_name in data and data[field_name] is not None:
                kwargs[field_name] = Decimal(data[field_name])

        return cls(**kwargs)

    @classmethod
    def create(
        cls,
        symbol: str,
        last_trade_price: Decimal,
        clock: Clock | None = None,
        bid_price: Decimal | None = None,
        ask_price: Decimal | None = None,
        volume_24h: Decimal | None = None,
        open_price: Decimal | None = None,
        high_price: Decimal | None = None,
        low_price: Decimal | None = None,
        close_price: Decimal | None = None,
    ) -> "MarketSnapshot":
        """
        Factory method to create MarketSnapshot with optional clock injection.

        This is the preferred way to create snapshots when you need to control
        the timestamp (e.g., in testing with SimulatedClock).

        Args:
            symbol: Trading pair (e.g., "BTCUSDT")
            last_trade_price: Most recent trade price
            clock: Optional Clock for deterministic timestamps
            bid_price: Best bid price (optional)
            ask_price: Best ask price (optional)
            volume_24h: 24-hour volume (optional)
            open_price: Opening price (optional)
            high_price: Highest price (optional)
            low_price: Lowest price (optional)
            close_price: Closing price (optional)

        Returns:
            MarketSnapshot instance

        Example:
            >>> from core.time.clock import SimulatedClock
            >>> clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
            >>> snapshot = MarketSnapshot.create(
            ...     symbol="BTCUSDT",
            ...     last_trade_price=Decimal("50000"),
            ...     clock=clock,
            ... )
        """
        timestamp = clock.now() if clock is not None else datetime.now(timezone.utc)

        return cls(
            symbol=symbol,
            timestamp=timestamp,
            last_trade_price=last_trade_price,
            bid_price=bid_price,
            ask_price=ask_price,
            volume_24h=volume_24h,
            open_price=open_price,
            high_price=high_price,
            low_price=low_price,
            close_price=close_price,
        )
