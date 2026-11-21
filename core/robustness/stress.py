"""
Stress Testing Framework.

This module defines stress scenarios and configuration for testing
strategy resilience under adverse market conditions.

Enums:
    StressScenario: Types of stress tests

Classes:
    StressConfig: Stress test configuration
    StressResult: Stress test result

Architectural rationale:
    - Deterministic stress simulation
    - No randomness
    - Equity curve transformation only
"""

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum

from core.analytics.metrics_result import MetricsResult


class StressScenario(Enum):
    """
    Stress test scenario types.

    Values:
        PRICE_GAP_UP: Sudden upward price movement
        PRICE_GAP_DOWN: Sudden downward price movement
        HIGH_VOLATILITY: Increased price variance
        LOW_LIQUIDITY: Simulated slippage
        FEE_SPIKE: Increased trading costs
    """

    PRICE_GAP_UP = "PRICE_GAP_UP"
    PRICE_GAP_DOWN = "PRICE_GAP_DOWN"
    HIGH_VOLATILITY = "HIGH_VOLATILITY"
    LOW_LIQUIDITY = "LOW_LIQUIDITY"
    FEE_SPIKE = "FEE_SPIKE"


@dataclass(frozen=True)
class StressConfig:
    """
    Immutable stress test configuration.

    Defines parameters for various stress scenarios.

    Attributes:
        gap_pct: Price gap percentage for gap scenarios
        volatility_multiplier: Volatility increase factor
        liquidity_impact_pct: Slippage percentage for low liquidity
        fee_multiplier: Fee increase factor

    Example:
        >>> config = StressConfig(
        ...     gap_pct=Decimal("10.0"),
        ...     volatility_multiplier=Decimal("2.0"),
        ...     liquidity_impact_pct=Decimal("1.0"),
        ...     fee_multiplier=Decimal("3.0"),
        ... )
    """

    gap_pct: Decimal = Decimal("5.0")
    volatility_multiplier: Decimal = Decimal("2.0")
    liquidity_impact_pct: Decimal = Decimal("0.5")
    fee_multiplier: Decimal = Decimal("2.0")


@dataclass(frozen=True)
class StressResult:
    """
    Immutable stress test result.

    Contains metrics after applying stress scenario.

    Attributes:
        scenario: Stress scenario applied
        stressed_metrics: Performance metrics under stress
        delta_return_pct: Change in return vs baseline
        delta_drawdown_pct: Change in max drawdown vs baseline

    Example:
        >>> result = StressResult(
        ...     scenario=StressScenario.PRICE_GAP_DOWN,
        ...     stressed_metrics=metrics,
        ...     delta_return_pct=Decimal("-15.5"),
        ...     delta_drawdown_pct=Decimal("25.0"),
        ... )
    """

    scenario: StressScenario
    stressed_metrics: MetricsResult
    delta_return_pct: Decimal
    delta_drawdown_pct: Decimal
