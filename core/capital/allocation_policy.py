"""
Capital Allocation Policy - Deterministic capital allocation decisions.

This module defines the capital allocation policy that converts robustness
scores into concrete capital allocation percentages.

Classes:
    CapitalAllocationDecision: Immutable allocation decision
    CapitalAllocationPolicy: Policy engine for allocation decisions

Architectural rationale:
    - Deterministic allocation rules
    - Immutable decisions
    - Pure functions (no side effects)
    - Robustness-score driven
"""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class CapitalAllocationDecision:
    """
    Immutable capital allocation decision for a strategy.

    Attributes:
        strategy_id: Unique identifier for the strategy
        allocation_pct: Percentage of total capital to allocate (0-100)
        max_position_pct: Maximum position size percentage (0-100)
        approved: True if strategy is approved for trading
        reason: Human-readable explanation for decision

    Example:
        >>> decision = CapitalAllocationDecision(
        ...     strategy_id="SMA_10_20",
        ...     allocation_pct=Decimal("75"),
        ...     max_position_pct=Decimal("10"),
        ...     approved=True,
        ...     reason="High robustness score (82)",
        ... )
    """

    strategy_id: str
    allocation_pct: Decimal  # 0-100
    max_position_pct: Decimal  # 0-100
    approved: bool
    reason: str


class CapitalAllocationPolicy:
    """
    Deterministic policy for capital allocation based on robustness scores.

    Converts robustness scores into concrete capital allocation decisions
    using predefined thresholds.

    Allocation Rules:
        Robustness >= 85: 100% allocation (Fully approved)
        Robustness 70-84: 50-75% allocation (Scaled)
        Robustness 60-69: 25% allocation (Caution)
        Robustness < 60: 0% allocation (REJECTED)

    Example:
        >>> policy = CapitalAllocationPolicy()
        >>> decision = policy.decide(
        ...     strategy_id="SMA_Strategy",
        ...     robustness_score=Decimal("82"),
        ... )
        >>> print(decision.allocation_pct)
        75.0
    """

    def decide(
        self,
        strategy_id: str,
        robustness_score: Decimal,
    ) -> CapitalAllocationDecision:
        """
        Determine capital allocation for a strategy.

        Args:
            strategy_id: Unique strategy identifier
            robustness_score: Robustness score (0-100)

        Returns:
            CapitalAllocationDecision with allocation percentages

        Note:
            This is a pure function - deterministic and side-effect free.
        """
        # Fully approved (>= 85)
        if robustness_score >= Decimal("85"):
            return CapitalAllocationDecision(
                strategy_id=strategy_id,
                allocation_pct=Decimal("100"),
                max_position_pct=Decimal("20"),
                approved=True,
                reason=f"Fully approved (robustness: {robustness_score})",
            )

        # Scaled allocation (70-84)
        if robustness_score >= Decimal("70"):
            # Linear interpolation: 70 → 50%, 84 → 75%
            allocation = Decimal("50") + (
                (robustness_score - Decimal("70")) / Decimal("14")
            ) * Decimal("25")
            return CapitalAllocationDecision(
                strategy_id=strategy_id,
                allocation_pct=allocation,
                max_position_pct=Decimal("15"),
                approved=True,
                reason=f"Scaled allocation (robustness: {robustness_score})",
            )

        # Caution (60-69)
        if robustness_score >= Decimal("60"):
            return CapitalAllocationDecision(
                strategy_id=strategy_id,
                allocation_pct=Decimal("25"),
                max_position_pct=Decimal("10"),
                approved=True,
                reason=f"Caution - limited allocation (robustness: {robustness_score})",
            )

        # Rejected (< 60)
        return CapitalAllocationDecision(
            strategy_id=strategy_id,
            allocation_pct=Decimal("0"),
            max_position_pct=Decimal("0"),
            approved=False,
            reason=f"REJECTED - insufficient robustness (score: {robustness_score})",
        )
