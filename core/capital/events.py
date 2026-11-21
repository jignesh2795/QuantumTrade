"""
Capital Events - Domain events for capital management.

This module defines immutable domain events emitted during capital
allocation and kill-switch decisions.

Classes:
    StrategyCapitalApproved: Strategy approved for capital allocation
    StrategyCapitalScaled: Strategy capital allocation scaled
    StrategyKilled: Strategy immediately disabled

Architectural rationale:
    - Event-driven architecture
    - Immutable events
    - Observable decisions
    - Audit trail
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from core.capital.allocation_policy import CapitalAllocationDecision
from core.capital.kill_switch import KillSwitchDecision
from core.events.domain_event import DomainEvent


@dataclass(frozen=True)
class StrategyCapitalApproved(DomainEvent):
    """
    Event emitted when strategy is approved for capital allocation.

    Attributes:
        event_type: Always "StrategyCapitalApproved"
        timestamp: Event timestamp
        payload: CapitalAllocationDecision with allocation details
        metadata: Additional context

    Example:
        >>> from core.capital.allocation_policy import CapitalAllocationDecision
        >>> decision = CapitalAllocationDecision(...)
        >>> event = StrategyCapitalApproved(
        ...     timestamp=datetime.now(),
        ...     payload=decision,
        ...     metadata={"source": "CapitalManager"},
        ... )
    """

    def __init__(
        self,
        timestamp: datetime,
        payload: CapitalAllocationDecision,
        metadata: dict[str, object] | None = None,
    ):
        """Initialize event with allocation decision."""
        super().__init__(
            event_type="StrategyCapitalApproved",
            timestamp=timestamp,
            payload=payload,
            metadata=metadata or {},
        )


@dataclass(frozen=True)
class StrategyCapitalScaled(DomainEvent):
    """
    Event emitted when strategy capital allocation is scaled.

    Emitted when robustness score changes trigger allocation adjustment.

    Attributes:
        event_type: Always "StrategyCapitalScaled"
        timestamp: Event timestamp
        payload: CapitalAllocationDecision with new allocation
        metadata: Additional context including previous allocation

    Example:
        >>> decision = CapitalAllocationDecision(...)
        >>> event = StrategyCapitalScaled(
        ...     timestamp=datetime.now(),
        ...     payload=decision,
        ...     metadata={
        ...         "previous_allocation_pct": Decimal("100"),
        ...         "new_allocation_pct": Decimal("75"),
        ...     },
        ... )
    """

    def __init__(
        self,
        timestamp: datetime,
        payload: CapitalAllocationDecision,
        metadata: dict[str, object] | None = None,
    ):
        """Initialize event with new allocation decision."""
        super().__init__(
            event_type="StrategyCapitalScaled",
            timestamp=timestamp,
            payload=payload,
            metadata=metadata or {},
        )


@dataclass(frozen=True)
class StrategyKilled(DomainEvent):
    """
    Event emitted when strategy is killed (immediately disabled).

    Emitted when kill-switch rules trigger strategy termination.

    Attributes:
        event_type: Always "StrategyKilled"
        timestamp: Event timestamp
        payload: KillSwitchDecision with kill reason
        metadata: Additional context including final state

    Example:
        >>> from core.capital.kill_switch import KillSwitchDecision
        >>> decision = KillSwitchDecision(
        ...     strategy_id="Unsafe_Strategy",
        ...     killed=True,
        ...     reason="Max drawdown exceeded",
        ... )
        >>> event = StrategyKilled(
        ...     timestamp=datetime.now(),
        ...     payload=decision,
        ...     metadata={
        ...         "final_drawdown_pct": Decimal("35"),
        ...         "final_robustness_score": Decimal("45"),
        ...     },
        ... )
    """

    def __init__(
        self,
        timestamp: datetime,
        payload: KillSwitchDecision,
        metadata: dict[str, object] | None = None,
    ):
        """Initialize event with kill decision."""
        super().__init__(
            event_type="StrategyKilled",
            timestamp=timestamp,
            payload=payload,
            metadata=metadata or {},
        )
