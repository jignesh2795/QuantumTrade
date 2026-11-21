"""
Portfolio Events - Domain events for portfolio operations.

This module defines immutable domain events emitted during portfolio
allocation and rebalancing operations.

Classes:
    PortfolioRebalanced: Portfolio allocations changed
    PortfolioAllocationReduced: Total allocation reduced
    PortfolioBlocked: No safe allocation possible

Architectural rationale:
    - Event-driven architecture
    - Immutable events
    - Observable portfolio changes
    - Audit trail
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from core.events.domain_event import DomainEvent
from core.portfolio.portfolio_policy import PortfolioAllocationDecision


@dataclass(frozen=True)
class PortfolioRebalanced(DomainEvent):
    """
    Event emitted when portfolio allocations are rebalanced.

    Attributes:
        event_type: Always "PortfolioRebalanced"
        timestamp: Event timestamp
        payload: PortfolioAllocationDecision with new allocations
        metadata: Additional context including previous state

    Example:
        >>> decision = PortfolioAllocationDecision(...)
        >>> event = PortfolioRebalanced(
        ...     timestamp=datetime.now(),
        ...     payload=decision,
        ...     metadata={
        ...         "previous_total": Decimal("80"),
        ...         "new_total": Decimal("100"),
        ...     },
        ... )
    """

    def __init__(
        self,
        timestamp: datetime,
        payload: PortfolioAllocationDecision,
        metadata: dict[str, object] | None = None,
    ):
        """Initialize event with rebalancing decision."""
        super().__init__(
            event_type="PortfolioRebalanced",
            timestamp=timestamp,
            payload=payload,
            metadata=metadata or {},
        )


@dataclass(frozen=True)
class PortfolioAllocationReduced(DomainEvent):
    """
    Event emitted when total portfolio allocation is reduced.

    Emitted when strategies are killed or scaled down, reducing
    total portfolio exposure.

    Attributes:
        event_type: Always "PortfolioAllocationReduced"
        timestamp: Event timestamp
        payload: PortfolioAllocationDecision with reduced allocations
        metadata: Additional context including reduction details

    Example:
        >>> decision = PortfolioAllocationDecision(...)
        >>> event = PortfolioAllocationReduced(
        ...     timestamp=datetime.now(),
        ...     payload=decision,
        ...     metadata={
        ...         "previous_total": Decimal("100"),
        ...         "new_total": Decimal("60"),
        ...         "reduction_pct": Decimal("40"),
        ...         "reason": "Strategy_A killed",
        ...     },
        ... )
    """

    def __init__(
        self,
        timestamp: datetime,
        payload: PortfolioAllocationDecision,
        metadata: dict[str, object] | None = None,
    ):
        """Initialize event with reduction details."""
        super().__init__(
            event_type="PortfolioAllocationReduced",
            timestamp=timestamp,
            payload=payload,
            metadata=metadata or {},
        )


@dataclass(frozen=True)
class PortfolioBlocked(DomainEvent):
    """
    Event emitted when no safe portfolio allocation is possible.

    Emitted when all strategies are killed or no valid allocation
    can be computed.

    Attributes:
        event_type: Always "PortfolioBlocked"
        timestamp: Event timestamp
        payload: Reason for blocking
        metadata: Additional context

    Example:
        >>> event = PortfolioBlocked(
        ...     timestamp=datetime.now(),
        ...     payload="All strategies killed - no safe allocation",
        ...     metadata={
        ...         "previous_num_strategies": 3,
        ...         "current_num_strategies": 0,
        ...     },
        ... )
    """

    def __init__(
        self,
        timestamp: datetime,
        payload: str,
        metadata: dict[str, object] | None = None,
    ):
        """Initialize event with blocking reason."""
        super().__init__(
            event_type="PortfolioBlocked",
            timestamp=timestamp,
            payload=payload,
            metadata=metadata or {},
        )
