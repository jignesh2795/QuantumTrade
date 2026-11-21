"""
Portfolio Allocation Policy - Portfolio-level capital allocation strategies.

This module implements portfolio-level allocation policies that coordinate
multiple approved strategies and ensure total allocation never exceeds 100%.

Classes:
    PortfolioAllocationDecision: Immutable portfolio allocation result
    AllocationPolicy: Enum of allocation policy types
    PortfolioPolicy: Policy engine for portfolio allocation

Architectural rationale:
    - Pure functions (deterministic)
    - Multiple policy strategies
    - Global capital constraint enforcement
    - Immutable results
"""

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum


@dataclass(frozen=True)
class PortfolioAllocationDecision:
    """
    Immutable portfolio allocation decision.

    Attributes:
        strategy_allocations: Final allocation percentage for each strategy
        total_allocation_pct: Total portfolio allocation (must be <= 100)
        scaled: True if allocations were scaled down
        policy_used: Name of policy that produced this allocation

    Example:
        >>> decision = PortfolioAllocationDecision(
        ...     strategy_allocations={
        ...         "Strategy_A": Decimal("50"),
        ...         "Strategy_B": Decimal("30"),
        ...     },
        ...     total_allocation_pct=Decimal("80"),
        ...     scaled=False,
        ...     policy_used="ROBUSTNESS_WEIGHTED",
        ... )
    """

    strategy_allocations: dict[str, Decimal]
    total_allocation_pct: Decimal
    scaled: bool
    policy_used: str


class AllocationPolicy(Enum):
    """
    Portfolio allocation policy types.

    Policies:
        EQUAL_WEIGHT: Allocate equally across all approved strategies
        ROBUSTNESS_WEIGHTED: Weight by robustness score
        CAPITAL_PRESERVING: Scale down if total > 100%
        PRIORITY_BASED: Higher robustness gets priority
    """

    EQUAL_WEIGHT = "EQUAL_WEIGHT"
    ROBUSTNESS_WEIGHTED = "ROBUSTNESS_WEIGHTED"
    CAPITAL_PRESERVING = "CAPITAL_PRESERVING"
    PRIORITY_BASED = "PRIORITY_BASED"


class PortfolioPolicy:
    """
    Portfolio allocation policy engine.

    Converts strategy-level allocations into portfolio-safe allocations
    that respect the global 100% capital constraint.

    Example:
        >>> policy = PortfolioPolicy()
        >>>
        >>> # Strategy allocations from CapitalManager
        >>> strategy_data = {
        ...     "Strategy_A": {
        ...         "allocation_pct": Decimal("100"),
        ...         "robustness_score": Decimal("85"),
        ...     },
        ...     "Strategy_B": {
        ...         "allocation_pct": Decimal("75"),
        ...         "robustness_score": Decimal("72"),
        ...     },
        ... }
        >>>
        >>> decision = policy.allocate(
        ...     strategy_data,
        ...     AllocationPolicy.ROBUSTNESS_WEIGHTED,
        ... )
    """

    def allocate(
        self,
        approved_strategies: dict[str, dict[str, Decimal]],
        policy: AllocationPolicy,
    ) -> PortfolioAllocationDecision:
        """
        Allocate capital across portfolio using specified policy.

        Args:
            approved_strategies: Dict mapping strategy_id to:
                - allocation_pct: Strategy-level allocation (0-100)
                - robustness_score: Strategy robustness score (0-100)
            policy: Allocation policy to use

        Returns:
            PortfolioAllocationDecision with final allocations

        Note:
            This is a pure function - deterministic and side-effect free.
        """
        if not approved_strategies:
            return PortfolioAllocationDecision(
                strategy_allocations={},
                total_allocation_pct=Decimal("0"),
                scaled=False,
                policy_used=policy.value,
            )

        if policy == AllocationPolicy.EQUAL_WEIGHT:
            return self._equal_weight(approved_strategies, policy.value)
        elif policy == AllocationPolicy.ROBUSTNESS_WEIGHTED:
            return self._robustness_weighted(approved_strategies, policy.value)
        elif policy == AllocationPolicy.CAPITAL_PRESERVING:
            return self._capital_preserving(approved_strategies, policy.value)
        elif policy == AllocationPolicy.PRIORITY_BASED:
            return self._priority_based(approved_strategies, policy.value)
        else:
            raise ValueError(f"Unknown policy: {policy}")

    def _equal_weight(
        self,
        approved_strategies: dict[str, dict[str, Decimal]],
        policy_name: str,
    ) -> PortfolioAllocationDecision:
        """
        Allocate equally across all approved strategies.

        If N strategies, each gets 100/N percent.
        """
        n_strategies = len(approved_strategies)
        allocation_per_strategy = Decimal("100") / Decimal(n_strategies)

        allocations = {
            strategy_id: allocation_per_strategy
            for strategy_id in sorted(approved_strategies.keys())
        }

        total = sum(allocations.values(), Decimal("0"))

        return PortfolioAllocationDecision(
            strategy_allocations=allocations,
            total_allocation_pct=total,
            scaled=False,
            policy_used=policy_name,
        )

    def _robustness_weighted(
        self,
        approved_strategies: dict[str, dict[str, Decimal]],
        policy_name: str,
    ) -> PortfolioAllocationDecision:
        """
        Weight allocation by robustness score, bounded by requested total.

        The robustness scores determine how allocation is *distributed* among
        strategies, but the *total* amount deployed is bounded by:
            min(100%, sum_of_allocation_pcts)

        This means:
          - A single strategy with allocation_pct=50 gets exactly 50%, not 100%.
          - Two strategies with allocation_pct=[60, 40] still sum to 100%,
            with each getting its robustness-weighted share of that 100%.
        """
        total_robustness = sum(
            data["robustness_score"]
            for data in approved_strategies.values()
        )

        if total_robustness == 0:
            return self._equal_weight(approved_strategies, policy_name)

        # The target total is capped at 100% but also respects requested amounts
        requested_total = sum(
            data.get("allocation_pct", Decimal("100"))
            for data in approved_strategies.values()
        )
        target_total = min(Decimal("100"), requested_total)

        allocations = {}
        for strategy_id in sorted(approved_strategies.keys()):
            robustness = approved_strategies[strategy_id]["robustness_score"]
            allocations[strategy_id] = (robustness / total_robustness) * target_total

        total = sum(allocations.values(), Decimal("0"))

        return PortfolioAllocationDecision(
            strategy_allocations=allocations,
            total_allocation_pct=total,
            scaled=False,
            policy_used=policy_name,
        )

    def _capital_preserving(
        self,
        approved_strategies: dict[str, dict[str, Decimal]],
        policy_name: str,
    ) -> PortfolioAllocationDecision:
        """
        Use strategy allocations, scale down if total > 100%.

        Preserves relative allocations while ensuring total <= 100%.
        """
        # Start with strategy-level allocations
        raw_allocations = {
            strategy_id: data["allocation_pct"]
            for strategy_id, data in approved_strategies.items()
        }

        total_raw = sum(raw_allocations.values(), Decimal("0"))

        # Check if scaling needed
        if total_raw <= Decimal("100"):
            # No scaling needed - use as-is
            return PortfolioAllocationDecision(
                strategy_allocations=dict(sorted(raw_allocations.items())),
                total_allocation_pct=total_raw,
                scaled=False,
                policy_used=policy_name,
            )

        # Scale down proportionally
        scale_factor = Decimal("100") / total_raw
        scaled_allocations = {
            strategy_id: allocation * scale_factor
            for strategy_id, allocation in raw_allocations.items()
        }

        total_scaled = sum(scaled_allocations.values(), Decimal("0"))

        return PortfolioAllocationDecision(
            strategy_allocations=dict(sorted(scaled_allocations.items())),
            total_allocation_pct=total_scaled,
            scaled=True,
            policy_used=policy_name,
        )

    def _priority_based(
        self,
        approved_strategies: dict[str, dict[str, Decimal]],
        policy_name: str,
    ) -> PortfolioAllocationDecision:
        """
        Allocate by priority - highest robustness gets allocation first.

        Strategies are sorted by robustness (descending).
        Each gets its requested allocation until 100% is reached.
        """
        # Sort by robustness (descending)
        sorted_strategies = sorted(
            approved_strategies.items(),
            key=lambda x: (x[1]["robustness_score"], x[0]),  # Tie-break by name
            reverse=True,
        )

        allocations = {}
        remaining_capital = Decimal("100")
        scaled = False

        for strategy_id, data in sorted_strategies:
            requested = data["allocation_pct"]

            if requested <= remaining_capital:
                # Can fulfill request
                allocations[strategy_id] = requested
                remaining_capital -= requested
            else:
                # Partial allocation with remaining capital
                if remaining_capital > 0:
                    allocations[strategy_id] = remaining_capital
                    scaled = True
                else:
                    allocations[strategy_id] = Decimal("0")
                remaining_capital = Decimal("0")

        total = sum(allocations.values(), Decimal("0"))

        return PortfolioAllocationDecision(
            strategy_allocations=dict(sorted(allocations.items())),
            total_allocation_pct=total,
            scaled=scaled,
            policy_used=policy_name,
        )
