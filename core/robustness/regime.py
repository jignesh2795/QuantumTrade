"""
Market Regime Classification.

This module defines market regime types and regime detection results
for analyzing strategy performance under different market conditions.

Enums:
    MarketRegime: Types of market conditions

Classes:
    RegimeResult: Single regime detection result

Architectural rationale:
    - Deterministic regime classification
    - No external indicators
    - Pure price-based analysis
"""

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum


class MarketRegime(Enum):
    """
    Market regime classification types.

    Used to categorize market conditions for regime-specific
    strategy analysis.

    Values:
        TRENDING: Sustained directional movement (up or down)
        RANGING: Price oscillates within bounded range
        VOLATILE: High variance, large price swings
        CALM: Low variance, minimal movement
    """

    TRENDING = "TRENDING"
    RANGING = "RANGING"
    VOLATILE = "VOLATILE"
    CALM = "CALM"


@dataclass(frozen=True)
class RegimeResult:
    """
    Immutable market regime detection result.

    Contains regime classification for a specific time window.

    Attributes:
        regime: Detected market regime type
        start_index: Start index in snapshot list
        end_index: End index in snapshot list (exclusive)
        confidence: Classification confidence (0-100)

    Example:
        >>> result = RegimeResult(
        ...     regime=MarketRegime.TRENDING,
        ...     start_index=0,
        ...     end_index=50,
        ...     confidence=Decimal("85.5"),
        ... )
    """

    regime: MarketRegime
    start_index: int
    end_index: int
    confidence: Decimal
