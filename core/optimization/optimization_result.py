"""
OptimizationResult - Immutable single optimization run result.

This module defines the OptimizationResult dataclass which contains
the results from a single parameter combination optimization run.

Classes:
    OptimizationResult: Single optimization run result

Architectural rationale:
    - Immutable results
    - Complete snapshot of one run
    - No calculation logic (pure data)
    - Reusable for analysis and comparison
"""

from dataclasses import dataclass
from decimal import Decimal

from core.analytics.metrics_result import MetricsResult
from core.backtest.backtest_result import BacktestResult


@dataclass(frozen=True)
class OptimizationResult:
    """
    Immutable single optimization run result.

    Contains the complete results from testing one parameter combination.

    Attributes:
        strategy_name: Name of the strategy being optimized
        parameters: Parameter values used for this run
        metrics: Calculated performance metrics
        backtest_result: Complete backtest result

    Example:
        >>> result = OptimizationResult(
        ...     strategy_name="SMAStrategy",
        ...     parameters={"fast": 10, "slow": 20},
        ...     metrics=metrics_result,
        ...     backtest_result=backtest_result,
        ... )
    """

    strategy_name: str
    parameters: dict[str, Decimal | int | float | str]
    metrics: MetricsResult
    backtest_result: BacktestResult
