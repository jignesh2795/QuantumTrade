"""
RobustnessResult - Immutable strategy robustness evaluation result.

This module defines the RobustnessResult dataclass which contains
the robustness evaluation for a strategy across walk-forward windows.

Classes:
    RobustnessResult: Strategy robustness evaluation

Architectural rationale:
    - Immutable results
    - Complete robustness snapshot
    - No calculation logic (pure data)
    - Pass/fail threshold decision
"""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class RobustnessResult:
    """
    Immutable evaluation of strategy robustness across walk-forward windows.

    Contains comprehensive metrics to assess whether a strategy is stable
    across time or merely overfit to historical data.

    Attributes:
        strategy_name: Name of the strategy evaluated
        parameters: Parameter configuration tested
        stability_score: Overall stability score (0-100)
        oos_consistency_score: Out-of-sample consistency score (0-100)
        parameter_stability_score: Parameter stability across windows (0-100)
        sharpe_decay_pct: Average Sharpe ratio decay from training to validation (%)
        drawdown_expansion_pct: Average drawdown increase from training to validation (%)
        pass_threshold: True if strategy passes robustness criteria

    Interpretation:
        - stability_score >= 65: Generally robust
        - oos_consistency_score >= 60: Consistent out-of-sample performance
        - sharpe_decay_pct <= 50: Limited overfitting
        - pass_threshold == True: Approved for production use

    Example:
        >>> result = RobustnessResult(
        ...     strategy_name="SMA_Crossover",
        ...     parameters={"fast": 10, "slow": 20},
        ...     stability_score=Decimal("72.5"),
        ...     oos_consistency_score=Decimal("80.0"),
        ...     parameter_stability_score=Decimal("100.0"),
        ...     sharpe_decay_pct=Decimal("15.3"),
        ...     drawdown_expansion_pct=Decimal("22.1"),
        ...     pass_threshold=True,
        ... )
        >>> if result.pass_threshold:
        ...     print("Strategy approved for production")
    """

    strategy_name: str
    parameters: dict[str, object]
    
    stability_score: Decimal
    oos_consistency_score: Decimal
    parameter_stability_score: Decimal
    
    sharpe_decay_pct: Decimal
    drawdown_expansion_pct: Decimal
    
    pass_threshold: bool
