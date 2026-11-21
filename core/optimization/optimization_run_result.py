"""
OptimizationRunResult - Immutable aggregate optimization results.

This module defines the OptimizationRunResult dataclass which contains
aggregated results from a complete optimization run.

Classes:
    OptimizationRunResult: Aggregate optimization results

Architectural rationale:
    - Immutable results
    - Pre-computed best strategies
    - Complete optimization snapshot
    - No calculation logic (pure data)
"""

from dataclasses import dataclass

from core.optimization.optimization_result import OptimizationResult


@dataclass(frozen=True)
class OptimizationRunResult:
    """
    Immutable aggregate optimization results.

    Contains all results from a complete optimization run plus
    pre-selected best strategies by different criteria.

    Attributes:
        results: All optimization results (one per parameter combination)
        best_by_sharpe: Best strategy by Sharpe ratio
        best_by_return: Best strategy by total return
        best_by_drawdown: Best strategy by lowest max drawdown
        total_runs: Total number of optimization runs

    Example:
        >>> run_result = OptimizationRunResult(
        ...     results=[result1, result2, result3],
        ...     best_by_sharpe=result2,
        ...     best_by_return=result1,
        ...     best_by_drawdown=result3,
        ...     total_runs=3,
        ... )
    """

    results: list[OptimizationResult]
    best_by_sharpe: OptimizationResult | None
    best_by_return: OptimizationResult | None
    best_by_drawdown: OptimizationResult | None
    total_runs: int
