"""
Moving Average Indicators — Pure functions, no side effects.

All functions accept list[Decimal] and return Decimal.
They are deterministic: same inputs always produce same outputs.

Functions:
    sma(prices, period)         — Simple Moving Average
    ema(prices, period)         — Exponential Moving Average
    wma(prices, period)         — Weighted Moving Average (linear)
    dema(prices, period)        — Double EMA (2*EMA - EMA of EMA)
    tema(prices, period)        — Triple EMA (3*EMA - 3*DEMA + EMA of DEMA of EMA)
    hma(prices, period)         — Hull Moving Average (fast + low lag)
    vwma(closes, volumes, period) — Volume-Weighted Moving Average
    sma_series(prices, period)  — Full SMA series
    ema_series(prices, period)  — Full EMA series
"""

from decimal import Decimal


def wma(prices: list[Decimal], period: int) -> Decimal | None:
    """
    Weighted Moving Average — linearly weights recent prices more heavily.

    Args:
        prices: Price series (oldest first)
        period: Lookback period

    Returns:
        WMA value, or None if insufficient data
    """
    if len(prices) < period:
        return None
    window = prices[-period:]
    weights = [Decimal(i + 1) for i in range(period)]
    weighted_sum = sum(p * w for p, w in zip(window, weights))
    weight_total = sum(weights, Decimal("0"))
    return weighted_sum / weight_total


def sma(prices: list[Decimal], period: int) -> Decimal | None:
    """
    Simple Moving Average of the last `period` prices.

    Args:
        prices: Price series (oldest first)
        period: Lookback period

    Returns:
        SMA value, or None if insufficient data

    Example:
        >>> prices = [Decimal("10"), Decimal("11"), Decimal("12")]
        >>> sma(prices, 3)
        Decimal('11')
    """
    if len(prices) < period:
        return None
    window = prices[-period:]
    return sum(window, Decimal("0")) / Decimal(period)


def sma_series(prices: list[Decimal], period: int) -> list[Decimal | None]:
    """
    Full SMA series — one value per price point.
    First (period-1) values are None (insufficient data).

    Args:
        prices: Price series (oldest first)
        period: Lookback period

    Returns:
        List of SMA values, same length as prices
    """
    result: list[Decimal | None] = []
    for i in range(len(prices)):
        if i < period - 1:
            result.append(None)
        else:
            window = prices[i - period + 1 : i + 1]
            result.append(sum(window, Decimal("0")) / Decimal(period))
    return result


def ema(prices: list[Decimal], period: int) -> Decimal | None:
    """
    Exponential Moving Average — gives more weight to recent prices.

    Uses standard EMA formula with smoothing factor k = 2/(period+1).

    Args:
        prices: Price series (oldest first)
        period: Lookback period

    Returns:
        EMA value, or None if insufficient data
    """
    series = ema_series(prices, period)
    if not series:
        return None
    return series[-1]


def ema_series(prices: list[Decimal], period: int) -> list[Decimal | None]:
    """
    Full EMA series — one value per price point.
    First (period-1) values are None.

    Args:
        prices: Price series (oldest first)
        period: Lookback period

    Returns:
        List of EMA values, same length as prices
    """
    if len(prices) < period:
        return [None] * len(prices)

    k = Decimal("2") / Decimal(period + 1)
    result: list[Decimal | None] = [None] * (period - 1)

    # First EMA value is the SMA of first `period` prices
    first_sma = sum(prices[:period], Decimal("0")) / Decimal(period)
    result.append(first_sma)

    for price in prices[period:]:
        prev_ema = result[-1]
        current_ema = (price * k) + (prev_ema * (Decimal("1") - k))  # type: ignore
        result.append(current_ema)

    return result


def dema(prices: list[Decimal], period: int) -> Decimal | None:
    """
    Double Exponential Moving Average — reduces lag vs EMA.

    DEMA = 2 * EMA(period) - EMA(EMA(period))

    Faster response than EMA with less noise than using a shorter EMA period.

    Args:
        prices: Price series (oldest first)
        period: Lookback period

    Returns:
        DEMA value, or None if insufficient data
    """
    if len(prices) < period * 2 - 1:
        return None

    ema1_series = ema_series(prices, period)
    ema1_valid = [x for x in ema1_series if x is not None]

    if len(ema1_valid) < period:
        return None

    ema2_series = ema_series(ema1_valid, period)
    ema2 = ema2_series[-1]

    if ema2 is None:
        return None

    ema1 = ema1_valid[-1]
    return Decimal("2") * ema1 - ema2


def tema(prices: list[Decimal], period: int) -> Decimal | None:
    """
    Triple Exponential Moving Average — very fast MA with minimal lag.

    TEMA = 3*EMA1 - 3*EMA2 + EMA3
    where EMA1 = EMA(price), EMA2 = EMA(EMA1), EMA3 = EMA(EMA2)

    Extremely responsive to price changes. Good for scalping on crypto.

    Args:
        prices: Price series (oldest first)
        period: Lookback period

    Returns:
        TEMA value, or None if insufficient data
    """
    if len(prices) < period * 3 - 2:
        return None

    ema1 = ema_series(prices, period)
    ema1_valid = [x for x in ema1 if x is not None]
    if len(ema1_valid) < period:
        return None

    ema2 = ema_series(ema1_valid, period)
    ema2_valid = [x for x in ema2 if x is not None]
    if len(ema2_valid) < period:
        return None

    ema3 = ema_series(ema2_valid, period)
    ema3_val = ema3[-1]
    if ema3_val is None:
        return None

    e1 = ema1_valid[-1]
    e2 = ema2_valid[-1]
    return Decimal("3") * e1 - Decimal("3") * e2 + ema3_val


def hma(prices: list[Decimal], period: int) -> Decimal | None:
    """
    Hull Moving Average — nearly eliminates lag while retaining smoothness.

    HMA = WMA(2 * WMA(period/2) - WMA(period), sqrt(period))

    Created by Alan Hull. Excellent for trend identification; crosses
    give fast and accurate signals. Very popular for crypto trading.

    Args:
        prices: Price series (oldest first)
        period: Lookback period (recommend 20-50)

    Returns:
        HMA value, or None if insufficient data
    """
    import math
    half = max(2, period // 2)
    sqrt_period = max(2, int(math.sqrt(period)))

    if len(prices) < period + sqrt_period:
        return None

    # WMA of full period and half period at each point
    # Build difference series: 2*WMA(n/2) - WMA(n)
    diff_series: list[Decimal] = []
    for i in range(period - 1, len(prices)):
        w_half = wma(prices[:i + 1], half)
        w_full = wma(prices[:i + 1], period)
        if w_half is None or w_full is None:
            continue
        diff_series.append(Decimal("2") * w_half - w_full)

    if len(diff_series) < sqrt_period:
        return None

    return wma(diff_series, sqrt_period)


def vwma(
    closes: list[Decimal],
    volumes: list[Decimal],
    period: int,
) -> Decimal | None:
    """
    Volume-Weighted Moving Average — SMA weighted by trading volume.

    Bars with high volume have more influence. Useful for confirming
    price moves: a breakout on high volume is more reliable.

    Args:
        closes:  Close price series
        volumes: Volume series (same length as closes)
        period:  Lookback period

    Returns:
        VWMA value, or None if insufficient data or zero volume
    """
    if len(closes) < period or len(closes) != len(volumes):
        return None

    window_c = closes[-period:]
    window_v = volumes[-period:]

    total_vol = sum(window_v, Decimal("0"))
    if total_vol == Decimal("0"):
        return sma(closes, period)  # fall back to SMA if no volume

    weighted = sum((c * v for c, v in zip(window_c, window_v)), Decimal("0"))
    return weighted / total_vol
