"""
QuantumTrade Indicator Library — Pure functions, zero side effects.

All indicators accept list[Decimal] and return Decimal (or None if insufficient data).
They are deterministic, stateless, and can be used in any context.

Usage:
    from modules.indicators import sma, ema, rsi, atr, bollinger, macd
"""

from modules.indicators.moving_averages import (
    ema,
    ema_series,
    sma,
    sma_series,
    wma,
)
from modules.indicators.oscillators import (
    atr,
    bollinger,
    macd,
    rsi,
)

__all__ = [
    "sma",
    "sma_series",
    "ema",
    "ema_series",
    "wma",
    "rsi",
    "atr",
    "bollinger",
    "macd",
]
