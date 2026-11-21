"""
Portfolio State - Read-only portfolio allocation state.

This module defines the PortfolioState class which maintains a read-only
view of current portfolio allocations.

Classes:
    PortfolioState: Immutable portfolio state snapshot

Architectural rationale:
    - Read-only state view
    - No trading state mutation
    - Immutable snapshots
    - Observable state changes
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from core.portfolio.portfolio_policy import AllocationPolicy


@dataclass(frozen=True)
class PortfolioState:
    """
    Immutable portfolio allocation state snapshot.

    Attributes:
        strategy_allocations: Current allocation for each strategy
        total_allocation_pct: Total portfolio allocation percentage
        active_policy: Currently active allocation policy
        last_updated: Timestamp of last update
        num_active_strategies: Number of strategies with non-zero allocation

    Example:
        >>> state = PortfolioState(
        ...     strategy_allocations={
        ...         "Strategy_A": Decimal("60"),
        ...         "Strategy_B": Decimal("40"),
        ...     },
        ...     total_allocation_pct=Decimal("100"),
        ...     active_policy=AllocationPolicy.ROBUSTNESS_WEIGHTED,
        ...     last_updated=datetime.now(),
        ...     num_active_strategies=2,
        ... )
    """

    strategy_allocations: dict[str, Decimal]
    total_allocation_pct: Decimal
    active_policy: AllocationPolicy
    last_updated: datetime
    num_active_strategies: int

    def get_allocation(self, strategy_id: str) -> Decimal:
        """
        Get allocation for a specific strategy.

        Args:
            strategy_id: Strategy identifier

        Returns:
            Allocation percentage (0-100), or 0 if not allocated
        """
        return self.strategy_allocations.get(strategy_id, Decimal("0"))

    def is_allocated(self, strategy_id: str) -> bool:
        """
        Check if strategy has non-zero allocation.

        Args:
            strategy_id: Strategy identifier

        Returns:
            True if strategy has allocation > 0
        """
        return self.get_allocation(strategy_id) > 0

    @property
    def is_fully_allocated(self) -> bool:
        """
        Check if portfolio is fully allocated (100%).

        Returns:
            True if total allocation is 100%
        """
        return self.total_allocation_pct == Decimal("100")

    @property
    def remaining_capacity(self) -> Decimal:
        """
        Get remaining allocation capacity.

        Returns:
            Percentage of capital not yet allocated (0-100)
        """
        return Decimal("100") - self.total_allocation_pct
