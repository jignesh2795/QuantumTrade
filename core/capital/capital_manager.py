"""
CapitalManager - Event-driven capital allocation coordinator.

This module implements the CapitalManager which maintains read-only
views of strategy approvals and capital allocations.

Classes:
    CapitalManager: Central capital allocation authority

Architectural rationale:
    - Event-driven coordination
    - Read-only state views
    - No direct wallet/position mutation
    - Observable decisions via events
"""

from datetime import datetime
from decimal import Decimal

from core.capital.allocation_policy import (
    CapitalAllocationDecision,
    CapitalAllocationPolicy,
)
from core.capital.events import (
    StrategyCapitalApproved,
    StrategyCapitalScaled,
    StrategyKilled,
)
from core.capital.kill_switch import KillSwitch, KillSwitchConfig, KillSwitchDecision
from core.events.event_bus import EventBus
from core.robustness.regime import MarketRegime
from core.time.clock import Clock


class CapitalManager:
    """
    Event-driven capital allocation coordinator.

    Maintains read-only views of:
    - Approved strategies
    - Capital allocation percentages
    - Kill-switch states

    Emits events for:
    - Strategy approvals
    - Allocation scaling
    - Strategy kills

    Does NOT:
    - Touch Wallet directly
    - Modify Positions
    - Execute trades
    - Run backtests

    Example:
        >>> policy = CapitalAllocationPolicy()
        >>> kill_config = KillSwitchConfig(...)
        >>> kill_switch = KillSwitch(kill_config)
        >>>
        >>> manager = CapitalManager(
        ...     allocation_policy=policy,
        ...     kill_switch=kill_switch,
        ...     event_bus=event_bus,
        ...     clock=clock,
        ... )
        >>>
        >>> # Evaluate strategy for capital allocation
        >>> manager.evaluate_strategy(
        ...     strategy_id="SMA_Strategy",
        ...     robustness_score=Decimal("82"),
        ...     current_drawdown_pct=Decimal("10"),
        ...     stress_degradation_pct=Decimal("20"),
        ...     current_regime=MarketRegime.TRENDING,
        ...     consecutive_losses=0,
        ... )
    """

    def __init__(
        self,
        allocation_policy: CapitalAllocationPolicy,
        kill_switch: KillSwitch,
        event_bus: EventBus,
        clock: Clock,
    ):
        """
        Initialize capital manager with dependencies.

        Args:
            allocation_policy: Policy for capital allocation decisions
            kill_switch: Kill-switch rules engine
            event_bus: Event bus for publishing decisions
            clock: Clock for timestamps
        """
        self.allocation_policy = allocation_policy
        self.kill_switch = kill_switch
        self.event_bus = event_bus
        self.clock = clock

        # Read-only state views
        self._approved_strategies: dict[str, CapitalAllocationDecision] = {}
        self._killed_strategies: set[str] = set()

    def evaluate_strategy(
        self,
        strategy_id: str,
        robustness_score: Decimal,
        current_drawdown_pct: Decimal,
        stress_degradation_pct: Decimal,
        current_regime: MarketRegime,
        consecutive_losses: int,
    ) -> None:
        """
        Evaluate strategy for capital allocation and safety.

        Checks kill-switch rules first, then determines allocation.
        Emits appropriate events based on evaluation.

        Args:
            strategy_id: Strategy identifier
            robustness_score: Current robustness score (0-100)
            current_drawdown_pct: Current drawdown percentage
            stress_degradation_pct: Performance degradation under stress
            current_regime: Current market regime
            consecutive_losses: Number of consecutive loss windows

        Note:
            This method has side effects (emits events) but does not
            mutate trading state directly.
        """
        # Check kill-switch first
        kill_decision = self.kill_switch.evaluate(
            strategy_id=strategy_id,
            robustness_score=robustness_score,
            current_drawdown_pct=current_drawdown_pct,
            stress_degradation_pct=stress_degradation_pct,
            current_regime=current_regime,
            consecutive_losses=consecutive_losses,
        )

        if kill_decision.killed:
            self._handle_kill(kill_decision, current_drawdown_pct, robustness_score)
            return

        # If not killed, determine allocation
        allocation_decision = self.allocation_policy.decide(
            strategy_id=strategy_id,
            robustness_score=robustness_score,
        )

        self._handle_allocation(allocation_decision)

    def is_strategy_approved(self, strategy_id: str) -> bool:
        """
        Check if strategy is approved for trading.

        Args:
            strategy_id: Strategy identifier

        Returns:
            True if strategy is approved and not killed
        """
        if strategy_id in self._killed_strategies:
            return False

        decision = self._approved_strategies.get(strategy_id)
        return decision is not None and decision.approved

    def get_allocation(self, strategy_id: str) -> Decimal:
        """
        Get current capital allocation percentage for strategy.

        Args:
            strategy_id: Strategy identifier

        Returns:
            Allocation percentage (0-100), or 0 if not approved/killed
        """
        if strategy_id in self._killed_strategies:
            return Decimal("0")

        decision = self._approved_strategies.get(strategy_id)
        return decision.allocation_pct if decision else Decimal("0")

    def _handle_allocation(self, decision: CapitalAllocationDecision) -> None:
        """
        Handle allocation decision and emit appropriate event.

        Args:
            decision: Capital allocation decision
        """
        strategy_id = decision.strategy_id
        previous = self._approved_strategies.get(strategy_id)

        # Update state
        if decision.approved:
            self._approved_strategies[strategy_id] = decision
        else:
            # Remove if rejected
            self._approved_strategies.pop(strategy_id, None)

        # Emit event
        timestamp = self.clock.now()

        if previous is None and decision.approved:
            # New approval
            event = StrategyCapitalApproved(
                timestamp=timestamp,
                payload=decision,
                metadata={"source": "CapitalManager"},
            )
            self.event_bus.publish(event)

        elif previous and decision.approved:
            # Allocation scaled
            event = StrategyCapitalScaled(
                timestamp=timestamp,
                payload=decision,
                metadata={
                    "source": "CapitalManager",
                    "previous_allocation_pct": previous.allocation_pct,
                    "new_allocation_pct": decision.allocation_pct,
                },
            )
            self.event_bus.publish(event)

    def _handle_kill(
        self,
        decision: KillSwitchDecision,
        final_drawdown_pct: Decimal,
        final_robustness_score: Decimal,
    ) -> None:
        """
        Handle kill decision and emit event.

        Args:
            decision: Kill-switch decision
            final_drawdown_pct: Final drawdown before kill
            final_robustness_score: Final robustness score before kill
        """
        strategy_id = decision.strategy_id

        # Update state
        self._killed_strategies.add(strategy_id)
        self._approved_strategies.pop(strategy_id, None)

        # Emit event
        timestamp = self.clock.now()
        event = StrategyKilled(
            timestamp=timestamp,
            payload=decision,
            metadata={
                "source": "CapitalManager",
                "final_drawdown_pct": final_drawdown_pct,
                "final_robustness_score": final_robustness_score,
            },
        )
        self.event_bus.publish(event)
