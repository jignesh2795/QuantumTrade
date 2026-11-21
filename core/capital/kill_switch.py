"""
Kill-Switch - Automatic strategy disable rules.

This module implements hard safety rules that automatically disable
strategies under unsafe conditions.

Classes:
    KillSwitchDecision: Immutable kill decision
    KillSwitchConfig: Kill-switch threshold configuration
    KillSwitch: Rules engine for strategy safety

Architectural rationale:
    - Hard safety boundaries
    - Immediate strategy disable
    - Deterministic rule evaluation
    - Multiple safety checks
"""

from dataclasses import dataclass
from decimal import Decimal

from core.robustness.regime import MarketRegime


@dataclass(frozen=True)
class KillSwitchDecision:
    """
    Immutable kill-switch decision for a strategy.

    Attributes:
        strategy_id: Strategy identifier
        killed: True if strategy should be immediately disabled
        reason: Human-readable explanation

    Example:
        >>> decision = KillSwitchDecision(
        ...     strategy_id="High_Risk_Strategy",
        ...     killed=True,
        ...     reason="Max drawdown exceeded (35% > 30%)",
        ... )
    """

    strategy_id: str
    killed: bool
    reason: str


@dataclass(frozen=True)
class KillSwitchConfig:
    """
    Kill-switch threshold configuration.

    Attributes:
        min_robustness_score: Minimum acceptable robustness score
        max_drawdown_pct: Maximum allowed drawdown percentage
        max_stress_degradation_pct: Maximum acceptable stress degradation
        allowed_regimes: Set of regimes strategy is approved for
        max_consecutive_losses: Maximum consecutive loss windows

    Example:
        >>> config = KillSwitchConfig(
        ...     min_robustness_score=Decimal("50"),
        ...     max_drawdown_pct=Decimal("30"),
        ...     max_stress_degradation_pct=Decimal("50"),
        ...     allowed_regimes={MarketRegime.TRENDING, MarketRegime.RANGING},
        ...     max_consecutive_losses=3,
        ... )
    """

    min_robustness_score: Decimal
    max_drawdown_pct: Decimal
    max_stress_degradation_pct: Decimal
    allowed_regimes: set[MarketRegime]
    max_consecutive_losses: int


class KillSwitch:
    """
    Automatic strategy disable rules engine.

    Evaluates multiple safety conditions and triggers immediate
    strategy disable if any critical threshold is breached.

    Safety Checks:
        1. Robustness score minimum
        2. Maximum drawdown limit
        3. Stress test degradation limit
        4. Market regime compatibility
        5. Consecutive loss streak

    Example:
        >>> config = KillSwitchConfig(
        ...     min_robustness_score=Decimal("50"),
        ...     max_drawdown_pct=Decimal("30"),
        ...     max_stress_degradation_pct=Decimal("50"),
        ...     allowed_regimes={MarketRegime.TRENDING},
        ...     max_consecutive_losses=3,
        ... )
        >>> kill_switch = KillSwitch(config)
        >>> decision = kill_switch.evaluate(
        ...     strategy_id="Test_Strategy",
        ...     robustness_score=Decimal("45"),
        ...     current_drawdown_pct=Decimal("25"),
        ...     stress_degradation_pct=Decimal("30"),
        ...     current_regime=MarketRegime.TRENDING,
        ...     consecutive_losses=1,
        ... )
        >>> if decision.killed:
        ...     print(f"KILL: {decision.reason}")
    """

    def __init__(self, config: KillSwitchConfig):
        """
        Initialize kill-switch with configuration.

        Args:
            config: Kill-switch threshold configuration
        """
        self.config = config

    def evaluate(
        self,
        strategy_id: str,
        robustness_score: Decimal,
        current_drawdown_pct: Decimal,
        stress_degradation_pct: Decimal,
        current_regime: MarketRegime,
        consecutive_losses: int,
    ) -> KillSwitchDecision:
        """
        Evaluate strategy against kill-switch rules.

        Args:
            strategy_id: Strategy identifier
            robustness_score: Current robustness score (0-100)
            current_drawdown_pct: Current drawdown percentage
            stress_degradation_pct: Performance degradation under stress
            current_regime: Current market regime
            consecutive_losses: Number of consecutive loss windows

        Returns:
            KillSwitchDecision indicating whether to kill strategy

        Note:
            This is a pure function - deterministic and side-effect free.
            ANY single rule violation triggers kill.
        """
        # Check 1: Robustness score minimum
        if robustness_score < self.config.min_robustness_score:
            return KillSwitchDecision(
                strategy_id=strategy_id,
                killed=True,
                reason=f"Robustness score too low ({robustness_score} < {self.config.min_robustness_score})",
            )

        # Check 2: Maximum drawdown
        if current_drawdown_pct > self.config.max_drawdown_pct:
            return KillSwitchDecision(
                strategy_id=strategy_id,
                killed=True,
                reason=f"Max drawdown exceeded ({current_drawdown_pct}% > {self.config.max_drawdown_pct}%)",
            )

        # Check 3: Stress degradation
        if stress_degradation_pct > self.config.max_stress_degradation_pct:
            return KillSwitchDecision(
                strategy_id=strategy_id,
                killed=True,
                reason=f"Stress degradation too high ({stress_degradation_pct}% > {self.config.max_stress_degradation_pct}%)",
            )

        # Check 4: Regime compatibility
        # Empty allowed_regimes = all regimes allowed; None regime = skip check
        if self.config.allowed_regimes and current_regime is not None:
            if current_regime not in self.config.allowed_regimes:
                return KillSwitchDecision(
                    strategy_id=strategy_id,
                    killed=True,
                    reason=f"Incompatible market regime ({current_regime.value} not in {[r.value for r in self.config.allowed_regimes]})",
                )

        # Check 5: Consecutive losses
        if consecutive_losses >= self.config.max_consecutive_losses:
            return KillSwitchDecision(
                strategy_id=strategy_id,
                killed=True,
                reason=f"Too many consecutive losses ({consecutive_losses} >= {self.config.max_consecutive_losses})",
            )

        # All checks passed
        return KillSwitchDecision(
            strategy_id=strategy_id,
            killed=False,
            reason="All safety checks passed",
        )
