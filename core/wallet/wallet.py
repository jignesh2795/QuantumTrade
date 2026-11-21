"""
Wallet - Domain model for capital management.

This module defines the Wallet dataclass which tracks available and reserved capital.

Classes:
    Wallet: Immutable wallet with capital reservation

Architectural rationale:
    - Immutable (frozen dataclass)
    - Capital reservation prevents overspending
    - No execution or exchange logic
    - Pure domain model
"""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Wallet:
    """
    Immutable representation of trading capital.

    Wallet tracks total balance and reserved amounts, calculating available capital
    for new trades.

    Attributes:
        balance: Total capital in wallet
        reserved: Capital reserved for pending orders

    Derived:
        available: balance - reserved (unreserved capital)

    Invariants:
        - balance >= 0
        - reserved >= 0
        - reserved <= balance
        - All amounts use Decimal for precision

    Example:
        >>> from decimal import Decimal
        >>>
        >>> # Create wallet with initial capital
        >>> wallet = Wallet(balance=Decimal("100.00"), reserved=Decimal("0"))
        >>> assert wallet.available == Decimal("100.00")
        >>>
        >>> # Reserve capital for order
        >>> wallet2 = wallet.reserve(Decimal("30.00"))
        >>> assert wallet2.available == Decimal("70.00")
        >>>
        >>> # Release reserved capital
        >>> wallet3 = wallet2.release(Decimal("30.00"))
        >>> assert wallet3.available == Decimal("100.00")
    """

    balance: Decimal
    reserved: Decimal = Decimal("0")

    def __post_init__(self) -> None:
        """
        Validate invariants after initialization.

        Raises:
            ValueError: If any invariant is violated
        """
        self._validate_non_negative_balance()
        self._validate_non_negative_reserved()
        self._validate_reserved_not_exceeding_balance()

    def _validate_non_negative_balance(self) -> None:
        """
        Validate that balance is non-negative.

        Raises:
            ValueError: If balance < 0
        """
        if self.balance < 0:
            raise ValueError(
                f"Balance must be non-negative. Got balance={self.balance}"
            )

    def _validate_non_negative_reserved(self) -> None:
        """
        Validate that reserved is non-negative.

        Raises:
            ValueError: If reserved < 0
        """
        if self.reserved < 0:
            raise ValueError(
                f"Reserved must be non-negative. Got reserved={self.reserved}"
            )

    def _validate_reserved_not_exceeding_balance(self) -> None:
        """
        Validate that reserved does not exceed balance.

        Raises:
            ValueError: If reserved > balance
        """
        if self.reserved > self.balance:
            raise ValueError(
                f"Reserved cannot exceed balance. "
                f"Got balance={self.balance}, reserved={self.reserved}"
            )

    @property
    def available(self) -> Decimal:
        """
        Calculate available (unreserved) capital.

        Returns:
            Amount of capital available for new trades
        """
        return self.balance - self.reserved

    def reserve(self, amount: Decimal) -> "Wallet":
        """
        Reserve capital for pending order.

        Creates new Wallet instance with increased reserved amount.

        Args:
            amount: Amount to reserve

        Returns:
            New Wallet instance with updated reserved amount

        Raises:
            ValueError: If amount is negative
            ValueError: If insufficient available capital
        """
        if amount < 0:
            raise ValueError(
                f"Cannot reserve negative amount. Got amount={amount}"
            )

        if amount > self.available:
            raise ValueError(
                f"Insufficient available capital to reserve. "
                f"Available: {self.available}, Requested: {amount}"
            )

        return Wallet(balance=self.balance, reserved=self.reserved + amount)

    def release(self, amount: Decimal) -> "Wallet":
        """
        Release reserved capital.

        Creates new Wallet instance with decreased reserved amount.

        Args:
            amount: Amount to release

        Returns:
            New Wallet instance with updated reserved amount

        Raises:
            ValueError: If amount is negative
            ValueError: If amount exceeds reserved
        """
        if amount < 0:
            raise ValueError(
                f"Cannot release negative amount. Got amount={amount}"
            )

        if amount > self.reserved:
            raise ValueError(
                f"Cannot release more than reserved. "
                f"Reserved: {self.reserved}, Requested: {amount}"
            )

        return Wallet(balance=self.balance, reserved=self.reserved - amount)

    def add_balance(self, amount: Decimal) -> "Wallet":
        """
        Add capital to wallet.

        Creates new Wallet instance with increased balance.

        Args:
            amount: Amount to add

        Returns:
            New Wallet instance with updated balance

        Raises:
            ValueError: If amount is negative
        """
        if amount < 0:
            raise ValueError(
                f"Cannot add negative amount. Got amount={amount}"
            )

        return Wallet(balance=self.balance + amount, reserved=self.reserved)

    def subtract_balance(self, amount: Decimal) -> "Wallet":
        """
        Subtract capital from wallet.

        Creates new Wallet instance with decreased balance.
        Reserved amount is automatically adjusted if it exceeds new balance.

        Args:
            amount: Amount to subtract

        Returns:
            New Wallet instance with updated balance

        Raises:
            ValueError: If amount is negative
            ValueError: If amount exceeds balance
        """
        if amount < 0:
            raise ValueError(
                f"Cannot subtract negative amount. Got amount={amount}"
            )

        new_balance = self.balance - amount

        if new_balance < 0:
            raise ValueError(
                f"Insufficient balance. "
                f"Balance: {self.balance}, Requested: {amount}"
            )

        # Adjust reserved if it exceeds new balance
        new_reserved = min(self.reserved, new_balance)

        return Wallet(balance=new_balance, reserved=new_reserved)
