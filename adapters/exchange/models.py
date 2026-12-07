"""
Exchange Models — Exchange-specific data models.

These represent the exchange's view of orders, positions, and balances.
They are translation-layer types, separate from core domain models.

All models are frozen (immutable) after construction.
ExchangeBalance auto-computes total from free + locked.
"""

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional

_VALID_SIDES = frozenset({"BUY", "SELL"})
_VALID_ORDER_TYPES = frozenset({"LIMIT", "MARKET", "LIMIT_MAKER", "STOP_LOSS", "STOP_LOSS_LIMIT",
                                 "TAKE_PROFIT", "TAKE_PROFIT_LIMIT"})
_VALID_STATUSES = frozenset({"NEW", "PARTIALLY_FILLED", "FILLED", "CANCELED", "REJECTED", "EXPIRED", "UNKNOWN"})


@dataclass(frozen=True)
class ExchangeOrder:
    """
    Immutable exchange order representation.

    Includes validation on construction and convenience properties for
    status checks.

    Raises:
        ValueError: If side, order_type, quantity, or filled_quantity are invalid.
    """

    exchange_order_id: str
    symbol: str
    side: str               # "BUY" or "SELL"
    order_type: str         # "LIMIT" or "MARKET"
    quantity: Decimal
    price: Optional[Decimal]
    status: str             # "NEW", "PARTIALLY_FILLED", "FILLED", "CANCELED", "REJECTED"
    filled_quantity: Decimal
    average_fill_price: Optional[Decimal]

    def __post_init__(self) -> None:
        if self.side not in _VALID_SIDES:
            raise ValueError(f"Invalid side: {self.side!r}. Must be one of {_VALID_SIDES}")
        if self.order_type not in _VALID_ORDER_TYPES:
            raise ValueError(f"Invalid order_type: {self.order_type!r}. Must be LIMIT or MARKET")
        if self.quantity <= Decimal("0"):
            raise ValueError(f"ExchangeOrder quantity must be positive, got {self.quantity}")
        if self.filled_quantity > self.quantity:
            raise ValueError(
                f"filled_quantity cannot exceed quantity: {self.filled_quantity} > {self.quantity}"
            )

    # ── Status helpers ────────────────────────────────────────────────────────

    @property
    def is_filled(self) -> bool:
        """True when the order is completely filled."""
        return self.status == "FILLED"

    @property
    def is_partially_filled(self) -> bool:
        """True when some quantity has been filled."""
        return self.status == "PARTIALLY_FILLED"

    @property
    def is_active(self) -> bool:
        """True when the order can still receive fills."""
        return self.status in ("NEW", "PARTIALLY_FILLED")

    @property
    def is_canceled(self) -> bool:
        return self.status == "CANCELED"

    @property
    def is_rejected(self) -> bool:
        return self.status == "REJECTED"

    @property
    def remaining_quantity(self) -> Decimal:
        """How much has not yet been filled."""
        return self.quantity - self.filled_quantity


@dataclass(frozen=True)
class ExchangePosition:
    """
    Immutable exchange position representation.

    Uses 'average_entry_price' as the primary field name (matching
    most exchange API naming conventions). 'entry_price' is a property
    alias for backward compatibility.
    """

    symbol: str
    quantity: Decimal
    average_entry_price: Decimal
    unrealized_pnl: Decimal
    free_quantity: Decimal | None = None

    def __post_init__(self) -> None:
        if self.free_quantity is not None:
            if not self.free_quantity.is_finite() or self.free_quantity < 0:
                raise ValueError("free_quantity must be finite and non-negative")
            if self.quantity >= 0 and self.free_quantity > self.quantity:
                raise ValueError("free_quantity cannot exceed total position quantity")

    # ── Position direction helpers ────────────────────────────────────────────

    @property
    def entry_price(self) -> Decimal:
        """Alias for average_entry_price."""
        return self.average_entry_price

    @property
    def is_long(self) -> bool:
        return self.quantity > Decimal("0")

    @property
    def is_short(self) -> bool:
        return self.quantity < Decimal("0")

    @property
    def is_flat(self) -> bool:
        return self.quantity == Decimal("0")


@dataclass(frozen=True)
class ExchangeBalance:
    """
    Immutable exchange account balance.

    total is auto-computed as free + locked if not explicitly provided.

    Example:
        >>> balance = ExchangeBalance(asset="USDT", free=Decimal("1000"), locked=Decimal("500"))
        >>> balance.total
        Decimal('1500')
    """

    asset: str
    free: Decimal
    locked: Decimal
    _total: Optional[Decimal] = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        # Frozen dataclass — use object.__setattr__ to set computed total
        computed = self._total if self._total is not None else (self.free + self.locked)
        object.__setattr__(self, "_total", computed)

    @property
    def total(self) -> Decimal:
        return self._total
