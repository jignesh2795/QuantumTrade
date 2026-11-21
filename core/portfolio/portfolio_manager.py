"""
Portfolio Manager - Portfolio-level capital allocation coordinator.

This module implements the PortfolioManager which coordinates multiple
approved strategies and ensures total allocation never exceeds 100%.

Classes:
    PortfolioManager: Portfolio allocation orchestrator

Architectural rationale:
    - Sits above CapitalManager
    - Coordinates multiple strategies
    - Enforces global 100% constraint
    - Event-driven coordination
    - Read-only state views
"""

from decimal import Decimal

from core.capital.capital_manager import CapitalManager
from core.events.event_bus import EventBus
from core.portfolio.events import (
    PortfolioAllocationReduced,
    PortfolioBlocked,
    PortfolioRebalanced,
)
from core.portfolio.portfolio_policy import (
    AllocationPolicy,
    PortfolioAllocationDecision,
    PortfolioPolicy,
)
from core.portfolio.portfolio_state import PortfolioState
from core.time.clock import Clock


class PortfolioManager:
    """
    Portfolio-level capital allocation coordinator.

    Manages multiple approved strategies from CapitalManager and ensures
    total portfolio allocation never exceeds 100%.

    Responsibilities:
        - Query CapitalManager for approved strategies
        - Apply portfolio allocation policy
        - Maintain portfolio-level state view
        - Emit events on allocation changes

    Does NOT:
        - Execute trades
        - Modify Wallet or Positions
        - Override Kill-Switch decisions

    Example:
        >>> policy_engine = PortfolioPolicy()
        >>> portfolio_manager = PortfolioManager(
        ...     capital_manager=capital_manager,
        ...     portfolio_policy=policy_engine,
        ...     allocation_policy=AllocationPolicy.ROBUSTNESS_WEIGHTED,
        ...     event_bus=event_bus,
        ...     clock=clock,
        ... )
        >>>
        >>> # Rebalance portfolio
        >>> portfolio_manager.rebalance(
        ...     approved_strategies={
        ...         "Strategy_A": {
        ...             "allocation_pct": Decimal("100"),
        ...             "robustness_score": Decimal("85"),
        ...         },
        ...         "Strategy_B": {
        ...             "allocation_pct": Decimal("75"),
        ...             "robustness_score": Decimal("72"),
        ...         },
        ...     }
        ... )
        >>>
        >>> # Get effective allocation
        >>> allocation = portfolio_manager.get_effective_allocation("Strategy_A")
    """

    def __init__(
        self,
        capital_manager: CapitalManager,
        portfolio_policy: PortfolioPolicy,
        allocation_policy: AllocationPolicy,
        event_bus: EventBus,
        clock: Clock,
    ):
        """
        Initialize portfolio manager with dependencies.

        Args:
            capital_manager: Capital manager for strategy approvals
            portfolio_policy: Portfolio policy engine
            allocation_policy: Active allocation policy
            event_bus: Event bus for publishing portfolio events
            clock: Clock for timestamps
        """
        self.capital_manager = capital_manager
        self.portfolio_policy = portfolio_policy
        self.allocation_policy = allocation_policy
        self.event_bus = event_bus
        self.clock = clock

        # Initialize state
        self._current_state = PortfolioState(
            strategy_allocations={},
            total_allocation_pct=Decimal("0"),
            active_policy=allocation_policy,
            last_updated=clock.now(),
            num_active_strategies=0,
        )

    def rebalance(
        self,
        approved_strategies: dict[str, dict[str, Decimal]],
    ) -> None:
        """
        Rebalance portfolio allocations.

        Args:
            approved_strategies: Dict mapping strategy_id to:
                - allocation_pct: Strategy-level allocation (0-100)
                - robustness_score: Strategy robustness score (0-100)

        Note:
            This method has side effects (emits events, updates state)
            but does not mutate trading state directly.
        """
        if not approved_strategies:
            self._handle_empty_portfolio()
            return

        # Store previous state
        previous_total = self._current_state.total_allocation_pct

        # Apply portfolio policy
        decision = self.portfolio_policy.allocate(
            approved_strategies,
            self.allocation_policy,
        )

        # Update state
        self._current_state = PortfolioState(
            strategy_allocations=decision.strategy_allocations,
            total_allocation_pct=decision.total_allocation_pct,
            active_policy=self.allocation_policy,
            last_updated=self.clock.now(),
            num_active_strategies=len(
                [a for a in decision.strategy_allocations.values() if a > 0]
            ),
        )

        # Emit appropriate event
        if decision.total_allocation_pct < previous_total:
            # Allocation reduced
            self._emit_reduction_event(decision, previous_total)
        else:
            # Standard rebalance
            self._emit_rebalance_event(decision, previous_total)

    def get_effective_allocation(self, strategy_id: str) -> Decimal:
        """
        Get final effective allocation for strategy.

        Considers:
        - Kill-switch status (via CapitalManager)
        - Strategy-level allocation (via CapitalManager)
        - Portfolio-level allocation (this manager)

        Args:
            strategy_id: Strategy identifier

        Returns:
            Effective allocation percentage (0-100)

        Example:
            >>> allocation = portfolio_manager.get_effective_allocation("Strategy_A")
            >>> if allocation > 0:
            ...     # Strategy can trade with this allocation
            ...     deploy_capital(strategy_id, allocation)
        """
        # Check if strategy is approved by CapitalManager
        if not self.capital_manager.is_strategy_approved(strategy_id):
            return Decimal("0")

        # Get portfolio allocation
        portfolio_allocation = self._current_state.get_allocation(strategy_id)

        return portfolio_allocation

    def get_current_state(self) -> PortfolioState:
        """
        Get current portfolio state snapshot.

        Returns:
            Immutable PortfolioState
        """
        return self._current_state

    def is_strategy_active(self, strategy_id: str) -> bool:
        """
        Check if strategy is active in portfolio.

        Args:
            strategy_id: Strategy identifier

        Returns:
            True if strategy has non-zero allocation
        """
        return self._current_state.is_allocated(strategy_id)

    def _handle_empty_portfolio(self) -> None:
        """Handle case where no strategies are approved."""
        # Update state to empty
        previous_total = self._current_state.total_allocation_pct

        self._current_state = PortfolioState(
            strategy_allocations={},
            total_allocation_pct=Decimal("0"),
            active_policy=self.allocation_policy,
            last_updated=self.clock.now(),
            num_active_strategies=0,
        )

        # Emit blocked event
        timestamp = self.clock.now()
        event = PortfolioBlocked(
            timestamp=timestamp,
            payload="No approved strategies - portfolio blocked",
            metadata={
                "previous_total_allocation": previous_total,
                "previous_num_strategies": 0,
            },
        )
        self.event_bus.publish(event)

    def _emit_rebalance_event(
        self,
        decision: PortfolioAllocationDecision,
        previous_total: Decimal,
    ) -> None:
        """Emit portfolio rebalanced event."""
        timestamp = self.clock.now()
        event = PortfolioRebalanced(
            timestamp=timestamp,
            payload=decision,
            metadata={
                "previous_total": previous_total,
                "new_total": decision.total_allocation_pct,
                "scaled": decision.scaled,
            },
        )
        self.event_bus.publish(event)

    def _emit_reduction_event(
        self,
        decision: PortfolioAllocationDecision,
        previous_total: Decimal,
    ) -> None:
        """Emit portfolio allocation reduced event."""
        timestamp = self.clock.now()
        reduction_pct = previous_total - decision.total_allocation_pct

        event = PortfolioAllocationReduced(
            timestamp=timestamp,
            payload=decision,
            metadata={
                "previous_total": previous_total,
                "new_total": decision.total_allocation_pct,
                "reduction_pct": reduction_pct,
                "reason": "Strategy approval changes",
            },
        )
        self.event_bus.publish(event)


def get_effective_allocation(
    strategy_id: str,
    capital_manager: CapitalManager,
    portfolio_manager: PortfolioManager,
) -> Decimal:
    """
    Get final effective allocation for a strategy.

    This is a pure helper function that combines:
    - Kill-switch status (via capital_manager)
    - Strategy-level allocation (via capital_manager)
    - Portfolio-level allocation (via portfolio_manager)

    Args:
        strategy_id: Strategy identifier
        capital_manager: Capital manager instance
        portfolio_manager: Portfolio manager instance

    Returns:
        Final usable allocation percentage (0-100)

    Note:
        This is the allocation that should be used by OrderManager/Execution.

    Example:
        >>> effective = get_effective_allocation(
        ...     "Strategy_A",
        ...     capital_manager,
        ...     portfolio_manager,
        ... )
        >>> if effective > 0:
        ...     # Trade with this allocation
        ...     max_capital = total_capital * (effective / Decimal("100"))
    """
    return portfolio_manager.get_effective_allocation(strategy_id)
