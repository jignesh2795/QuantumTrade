"""
Extended Robustness Scoring.

This module defines extended robustness scoring that includes
regime consistency and stress resilience analysis.

Classes:
    RobustnessScore: Extended robustness metrics
    RobustnessReport: Complete robustness evaluation

Architectural rationale:
    - Immutable results
    - Comprehensive robustness assessment
    - No calculation logic (pure data)
"""

from dataclasses import dataclass
from decimal import Decimal

from core.analytics.metrics_result import MetricsResult
from core.robustness.regime import MarketRegime
from core.robustness.stress import StressResult


@dataclass(frozen=True)
class RobustnessScore:
    """
    Extended robustness scoring metrics.

    Attributes:
        regime_consistency: Strategy stability across market regimes (0-100)
        stress_resilience: Strategy resilience under stress tests (0-100)
        drawdown_stability: Drawdown consistency across conditions (0-100)
        overall_score: Composite robustness score (0-100)

    Example:
        >>> score = RobustnessScore(
        ...     regime_consistency=Decimal("75.5"),
        ...     stress_resilience=Decimal("65.0"),
        ...     drawdown_stability=Decimal("80.0"),
        ...     overall_score=Decimal("72.8"),
        ... )
    """

    regime_consistency: Decimal
    stress_resilience: Decimal
    drawdown_stability: Decimal
    overall_score: Decimal


@dataclass(frozen=True)
class RobustnessReport:
    """
    Complete robustness evaluation report.

    Contains baseline metrics, regime-specific performance,
    stress test results, and robustness scoring.

    Attributes:
        base_metrics: Baseline performance metrics
        regime_breakdown: Performance by market regime
        stress_results: Results from stress scenarios
        score: Robustness score

    Example:
        >>> report = RobustnessReport(
        ...     base_metrics=base_metrics,
        ...     regime_breakdown={
        ...         MarketRegime.TRENDING: trending_metrics,
        ...         MarketRegime.RANGING: ranging_metrics,
        ...     },
        ...     stress_results=[stress1, stress2],
        ...     score=robustness_score,
        ... )
    """

    base_metrics: MetricsResult
    regime_breakdown: dict[MarketRegime, MetricsResult]
    stress_results: list[StressResult]
    score: RobustnessScore
