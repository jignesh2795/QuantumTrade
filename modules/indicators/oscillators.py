"""
Momentum and Volatility Indicators — Pure functions, no side effects.

All functions accept list[Decimal] and return Decimal (or None on insufficient data).
Deterministic: same inputs always produce same outputs.

Functions:
    rsi(prices, period)                     — Relative Strength Index (0-100)
    atr(highs, lows, closes, period)        — Average True Range (volatility)
    bollinger(prices, period, std_dev)      — Bollinger Bands (upper, mid, lower)
    macd(prices, fast, slow, signal)        — MACD line + signal + histogram
    stochastic(highs, lows, closes, k, d)   — Stochastic Oscillator %K and %D
    cci(highs, lows, closes, period)        — Commodity Channel Index
    williams_r(highs, lows, closes, period) — Williams %R (-100 to 0)
    obv(closes, volumes)                    — On-Balance Volume series
    adx(highs, lows, closes, period)        — Average Directional Index + DI+/-
    keltner(closes, highs, lows, period, mult) — Keltner Channels
    donchian(highs, lows, period)           — Donchian Channel (upper, mid, lower)
    supertrend(highs, lows, closes, period, mult) — Supertrend line + direction
    zscore(prices, period)                  — Rolling Z-score (mean reversion signal)
    vwap(highs, lows, closes, volumes)      — Volume-Weighted Average Price
"""

from decimal import Decimal


def rsi(prices: list[Decimal], period: int = 14) -> Decimal | None:
    """
    Relative Strength Index (Wilder's smoothed method).

    RSI measures momentum: overbought > 70, oversold < 30.

    Args:
        prices: Close price series (oldest first)
        period: Lookback period (default: 14)

    Returns:
        RSI value 0–100, or None if insufficient data

    Example:
        >>> prices = [Decimal(str(x)) for x in [44,46,47,43,44,46,48,45,47,49,52,50,51,53,55]]
        >>> rsi(prices, 14)  # approximately 72
    """
    if len(prices) < period + 1:
        return None

    changes = [prices[i] - prices[i - 1] for i in range(1, len(prices))]

    gains = [max(c, Decimal("0")) for c in changes]
    losses = [abs(min(c, Decimal("0"))) for c in changes]

    # First average: simple mean of first `period` values
    avg_gain = sum(gains[:period], Decimal("0")) / Decimal(period)
    avg_loss = sum(losses[:period], Decimal("0")) / Decimal(period)

    # Wilder smoothing for remaining values
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * Decimal(period - 1) + gains[i]) / Decimal(period)
        avg_loss = (avg_loss * Decimal(period - 1) + losses[i]) / Decimal(period)

    if avg_loss == Decimal("0"):
        return Decimal("100")

    rs = avg_gain / avg_loss
    return Decimal("100") - (Decimal("100") / (Decimal("1") + rs))


def atr(
    highs: list[Decimal],
    lows: list[Decimal],
    closes: list[Decimal],
    period: int = 14,
) -> Decimal | None:
    """
    Average True Range — measures market volatility.

    True Range = max(High-Low, |High-PrevClose|, |Low-PrevClose|)
    ATR = Wilder smoothed average of True Range

    Args:
        highs:  High price series (oldest first)
        lows:   Low price series (oldest first)
        closes: Close price series (oldest first)
        period: ATR period (default: 14)

    Returns:
        ATR value in price units, or None if insufficient data
    """
    if len(closes) < period + 1:
        return None
    if not (len(highs) == len(lows) == len(closes)):
        raise ValueError("highs, lows, closes must have equal length")

    true_ranges: list[Decimal] = []
    for i in range(1, len(closes)):
        hl = highs[i] - lows[i]
        hpc = abs(highs[i] - closes[i - 1])
        lpc = abs(lows[i] - closes[i - 1])
        true_ranges.append(max(hl, hpc, lpc))

    # First ATR: simple mean
    atr_val = sum(true_ranges[:period], Decimal("0")) / Decimal(period)

    # Wilder smoothing
    for tr in true_ranges[period:]:
        atr_val = (atr_val * Decimal(period - 1) + tr) / Decimal(period)

    return atr_val


def bollinger(
    prices: list[Decimal],
    period: int = 20,
    std_multiplier: Decimal = Decimal("2"),
) -> tuple[Decimal, Decimal, Decimal] | None:
    """
    Bollinger Bands — middle band ± std_multiplier standard deviations.

    Args:
        prices: Close price series (oldest first)
        period: Lookback period (default: 20)
        std_multiplier: Number of standard deviations (default: 2)

    Returns:
        Tuple of (upper_band, middle_band, lower_band), or None if insufficient data
    """
    if len(prices) < period:
        return None

    window = prices[-period:]
    middle = sum(window, Decimal("0")) / Decimal(period)

    variance = sum((p - middle) ** 2 for p in window) / Decimal(period)
    std_dev = variance.sqrt()

    upper = middle + (std_multiplier * std_dev)
    lower = middle - (std_multiplier * std_dev)

    return upper, middle, lower


def macd(
    prices: list[Decimal],
    fast_period: int = 12,
    slow_period: int = 26,
    signal_period: int = 9,
) -> tuple[Decimal, Decimal, Decimal] | None:
    """
    MACD — Moving Average Convergence Divergence.

    Args:
        prices: Close price series (oldest first)
        fast_period: Fast EMA period (default: 12)
        slow_period: Slow EMA period (default: 26)
        signal_period: Signal EMA period (default: 9)

    Returns:
        Tuple of (macd_line, signal_line, histogram), or None if insufficient data
    """
    from modules.indicators.moving_averages import ema_series

    if len(prices) < slow_period + signal_period:
        return None

    fast_emas = ema_series(prices, fast_period)
    slow_emas = ema_series(prices, slow_period)

    # MACD line = fast EMA - slow EMA (only where both exist)
    macd_values: list[Decimal] = []
    for f, s in zip(fast_emas, slow_emas):
        if f is not None and s is not None:
            macd_values.append(f - s)

    if len(macd_values) < signal_period:
        return None

    # Signal line = EMA of MACD line
    signal_emas = ema_series(macd_values, signal_period)
    signal = signal_emas[-1]

    if signal is None:
        return None

    macd_line = macd_values[-1]
    histogram = macd_line - signal

    return macd_line, signal, histogram


def stochastic(
    highs: list[Decimal],
    lows: list[Decimal],
    closes: list[Decimal],
    k_period: int = 14,
    d_period: int = 3,
) -> tuple[Decimal, Decimal] | None:
    """
    Stochastic Oscillator (%K and %D).

    %K = (Close - Lowest Low) / (Highest High - Lowest Low) * 100
    %D = SMA(%K, d_period)

    Overbought: %K > 80. Oversold: %K < 20.
    Signal: %K crosses %D.

    Args:
        highs:    High price series
        lows:     Low price series
        closes:   Close price series
        k_period: %K lookback period (default: 14)
        d_period: %D smoothing period (default: 3)

    Returns:
        Tuple of (%K, %D) or None if insufficient data
    """
    if len(closes) < k_period + d_period - 1:
        return None

    # Calculate %K for the last d_period values
    k_values: list[Decimal] = []
    for i in range(d_period):
        idx = len(closes) - d_period + i
        window_h = highs[idx - k_period + 1 : idx + 1]
        window_l = lows[idx - k_period + 1 : idx + 1]
        highest = max(window_h)
        lowest = min(window_l)
        price_range = highest - lowest
        if price_range == Decimal("0"):
            k_values.append(Decimal("50"))
        else:
            k = (closes[idx] - lowest) / price_range * Decimal("100")
            k_values.append(k)

    current_k = k_values[-1]
    d = sum(k_values, Decimal("0")) / Decimal(d_period)
    return current_k, d


def cci(
    highs: list[Decimal],
    lows: list[Decimal],
    closes: list[Decimal],
    period: int = 20,
) -> Decimal | None:
    """
    Commodity Channel Index.

    CCI = (Typical Price - SMA(TP)) / (0.015 * Mean Absolute Deviation)

    Overbought: > +100. Oversold: < -100.
    Useful for identifying cyclical trends.

    Args:
        highs:   High price series
        lows:    Low price series
        closes:  Close price series
        period:  Lookback period (default: 20)

    Returns:
        CCI value or None if insufficient data
    """
    if len(closes) < period:
        return None

    typical = [(h + l + c) / Decimal("3") for h, l, c in zip(highs, lows, closes)]
    window = typical[-period:]

    mean_tp = sum(window, Decimal("0")) / Decimal(period)
    mad = sum(abs(tp - mean_tp) for tp in window) / Decimal(period)

    if mad == Decimal("0"):
        return Decimal("0")

    return (window[-1] - mean_tp) / (Decimal("0.015") * mad)


def williams_r(
    highs: list[Decimal],
    lows: list[Decimal],
    closes: list[Decimal],
    period: int = 14,
) -> Decimal | None:
    """
    Williams %R — momentum indicator (inverse of raw Stochastic).

    %R = (Highest High - Close) / (Highest High - Lowest Low) * -100

    Overbought: > -20. Oversold: < -80.

    Args:
        highs:   High price series
        lows:    Low price series
        closes:  Close price series
        period:  Lookback period (default: 14)

    Returns:
        Williams %R value (-100 to 0), or None if insufficient data
    """
    if len(closes) < period:
        return None

    window_h = highs[-period:]
    window_l = lows[-period:]
    highest = max(window_h)
    lowest = min(window_l)
    price_range = highest - lowest

    if price_range == Decimal("0"):
        return Decimal("-50")

    return (highest - closes[-1]) / price_range * Decimal("-100")


def obv(
    closes: list[Decimal],
    volumes: list[Decimal],
) -> list[Decimal]:
    """
    On-Balance Volume — cumulative volume indicator.

    OBV rises when close > prev close (buying pressure),
    OBV falls when close < prev close (selling pressure).

    Args:
        closes:  Close price series
        volumes: Volume series (same length as closes)

    Returns:
        Full OBV series (same length as inputs)
    """
    if len(closes) != len(volumes) or len(closes) < 2:
        return []

    result: list[Decimal] = [Decimal("0")]
    for i in range(1, len(closes)):
        if closes[i] > closes[i - 1]:
            result.append(result[-1] + volumes[i])
        elif closes[i] < closes[i - 1]:
            result.append(result[-1] - volumes[i])
        else:
            result.append(result[-1])
    return result


def adx(
    highs: list[Decimal],
    lows: list[Decimal],
    closes: list[Decimal],
    period: int = 14,
) -> tuple[Decimal, Decimal, Decimal] | None:
    """
    Average Directional Index — measures trend strength (not direction).

    Returns ADX, +DI, -DI.
    ADX > 25: strong trend. ADX < 20: no trend (ranging).
    +DI > -DI: bullish trend. -DI > +DI: bearish trend.

    Args:
        highs:   High price series
        lows:    Low price series
        closes:  Close price series
        period:  Smoothing period (default: 14)

    Returns:
        Tuple of (ADX, +DI, -DI), or None if insufficient data
    """
    if len(closes) < period * 2 + 1:
        return None

    # Directional movement and true range
    plus_dm: list[Decimal] = []
    minus_dm: list[Decimal] = []
    tr_list: list[Decimal] = []

    for i in range(1, len(closes)):
        up_move = highs[i] - highs[i - 1]
        down_move = lows[i - 1] - lows[i]

        plus_dm.append(up_move if up_move > down_move and up_move > 0 else Decimal("0"))
        minus_dm.append(down_move if down_move > up_move and down_move > 0 else Decimal("0"))

        hl = highs[i] - lows[i]
        hpc = abs(highs[i] - closes[i - 1])
        lpc = abs(lows[i] - closes[i - 1])
        tr_list.append(max(hl, hpc, lpc))

    # Wilder-smoothed sums
    def _wilder_sum(data: list[Decimal]) -> Decimal:
        s = sum(data[:period], Decimal("0"))
        for v in data[period:]:
            s = s - s / Decimal(period) + v
        return s

    tr_smoothed = _wilder_sum(tr_list)
    plus_smoothed = _wilder_sum(plus_dm)
    minus_smoothed = _wilder_sum(minus_dm)

    if tr_smoothed == Decimal("0"):
        return Decimal("0"), Decimal("0"), Decimal("0")

    plus_di = Decimal("100") * plus_smoothed / tr_smoothed
    minus_di = Decimal("100") * minus_smoothed / tr_smoothed

    dx_list: list[Decimal] = []
    p_dm_running = sum(plus_dm[:period], Decimal("0"))
    m_dm_running = sum(minus_dm[:period], Decimal("0"))
    tr_running = sum(tr_list[:period], Decimal("0"))

    for i in range(period, len(tr_list)):
        p_dm_running = p_dm_running - p_dm_running / Decimal(period) + plus_dm[i]
        m_dm_running = m_dm_running - m_dm_running / Decimal(period) + minus_dm[i]
        tr_running = tr_running - tr_running / Decimal(period) + tr_list[i]
        if tr_running == Decimal("0"):
            continue
        pdi = Decimal("100") * p_dm_running / tr_running
        mdi = Decimal("100") * m_dm_running / tr_running
        di_diff = abs(pdi - mdi)
        di_sum = pdi + mdi
        dx_list.append(di_diff / di_sum * Decimal("100") if di_sum != 0 else Decimal("0"))

    if len(dx_list) < period:
        return None

    adx_val = sum(dx_list[:period], Decimal("0")) / Decimal(period)
    for dx in dx_list[period:]:
        adx_val = (adx_val * Decimal(period - 1) + dx) / Decimal(period)

    return adx_val, plus_di, minus_di


def keltner(
    closes: list[Decimal],
    highs: list[Decimal],
    lows: list[Decimal],
    period: int = 20,
    multiplier: Decimal = Decimal("2"),
) -> tuple[Decimal, Decimal, Decimal] | None:
    """
    Keltner Channels — EMA ± multiplier * ATR.

    Similar to Bollinger Bands but uses ATR for width (less noisy).
    Price outside channels = strong trend. Price inside = consolidation.

    Args:
        closes:     Close price series
        highs:      High price series
        lows:       Low price series
        period:     EMA and ATR period (default: 20)
        multiplier: ATR multiplier for channel width (default: 2)

    Returns:
        Tuple of (upper, middle EMA, lower), or None if insufficient data
    """
    from modules.indicators.moving_averages import ema
    if len(closes) < period + 1:
        return None

    middle = ema(closes, period)
    atr_val = atr(highs, lows, closes, period)

    if middle is None or atr_val is None:
        return None

    upper = middle + multiplier * atr_val
    lower = middle - multiplier * atr_val
    return upper, middle, lower


def donchian(
    highs: list[Decimal],
    lows: list[Decimal],
    period: int = 20,
) -> tuple[Decimal, Decimal, Decimal] | None:
    """
    Donchian Channel — highest high and lowest low over N periods.

    Breakout above upper band = strong bullish signal.
    Breakout below lower band = strong bearish signal.
    Middle = (upper + lower) / 2.

    Args:
        highs:  High price series
        lows:   Low price series
        period: Lookback period (default: 20)

    Returns:
        Tuple of (upper, middle, lower), or None if insufficient data
    """
    if len(highs) < period:
        return None

    upper = max(highs[-period:])
    lower = min(lows[-period:])
    middle = (upper + lower) / Decimal("2")
    return upper, middle, lower


def supertrend(
    highs: list[Decimal],
    lows: list[Decimal],
    closes: list[Decimal],
    period: int = 10,
    multiplier: Decimal = Decimal("3"),
) -> tuple[Decimal, int] | None:
    """
    Supertrend — ATR-based trailing stop and trend direction indicator.

    Returns the Supertrend line value and direction:
      direction = +1 → uptrend (price above supertrend → hold long)
      direction = -1 → downtrend (price below supertrend → hold short)

    Logic:
      Basic Upper Band = (High + Low) / 2 + multiplier * ATR
      Basic Lower Band = (High + Low) / 2 - multiplier * ATR
      Supertrend flips when price crosses the band.

    Args:
        highs:      High price series
        lows:       Low price series
        closes:     Close price series
        period:     ATR period (default: 10)
        multiplier: ATR multiplier (default: 3)

    Returns:
        Tuple of (supertrend_value, direction +1/-1), or None if insufficient data
    """
    if len(closes) < period + 2:
        return None

    # Compute ATR for each bar
    trs: list[Decimal] = []
    for i in range(1, len(closes)):
        hl = highs[i] - lows[i]
        hpc = abs(highs[i] - closes[i - 1])
        lpc = abs(lows[i] - closes[i - 1])
        trs.append(max(hl, hpc, lpc))

    if len(trs) < period:
        return None

    # Wilder ATR series
    atr_series: list[Decimal] = [sum(trs[:period], Decimal("0")) / Decimal(period)]
    for tr in trs[period:]:
        atr_series.append((atr_series[-1] * Decimal(period - 1) + tr) / Decimal(period))

    # Walk through to compute supertrend
    # Start from index period (first bar with ATR)
    st_start = period
    direction = 1
    upper_band: Decimal | None = None
    lower_band: Decimal | None = None

    for i, atr_val in enumerate(atr_series):
        bar = st_start + i
        if bar >= len(closes):
            break
        hl2 = (highs[bar] + lows[bar]) / Decimal("2")
        basic_upper = hl2 + multiplier * atr_val
        basic_lower = hl2 - multiplier * atr_val

        if upper_band is not None:
            basic_upper = min(basic_upper, upper_band) if closes[bar - 1] <= upper_band else basic_upper
            basic_lower = max(basic_lower, lower_band) if closes[bar - 1] >= lower_band else basic_lower  # type: ignore

        upper_band = basic_upper
        lower_band = basic_lower

        if closes[bar] <= upper_band:
            direction = -1
        if closes[bar] >= lower_band:
            direction = 1

    st_value = lower_band if direction == 1 else upper_band
    if st_value is None:
        return None
    return st_value, direction


def zscore(
    prices: list[Decimal],
    period: int = 20,
) -> Decimal | None:
    """
    Rolling Z-score — measures how many standard deviations current price
    is from the rolling mean. Used for mean reversion signals.

    Buy signal: z < -2 (price far below mean)
    Sell signal: z > +2 (price far above mean)

    Args:
        prices: Price series
        period: Lookback period (default: 20)

    Returns:
        Z-score value, or None if insufficient data
    """
    if len(prices) < period:
        return None

    window = prices[-period:]
    mean = sum(window, Decimal("0")) / Decimal(period)
    variance = sum((p - mean) ** 2 for p in window) / Decimal(period)
    std = variance.sqrt()

    if std == Decimal("0"):
        return Decimal("0")

    return (prices[-1] - mean) / std


def vwap(
    highs: list[Decimal],
    lows: list[Decimal],
    closes: list[Decimal],
    volumes: list[Decimal],
) -> Decimal | None:
    """
    Volume-Weighted Average Price — cumulative typical price * volume / cumulative volume.

    VWAP is a benchmark: price above VWAP = bullish, below = bearish.
    Institutions use VWAP as execution benchmark; breakouts from VWAP are significant.

    Args:
        highs:   High price series
        lows:    Low price series
        closes:  Close price series
        volumes: Volume series

    Returns:
        VWAP value, or None if no volume
    """
    if not closes or len(closes) != len(volumes):
        return None

    cum_tp_vol = Decimal("0")
    cum_vol = Decimal("0")
    for h, l, c, v in zip(highs, lows, closes, volumes):
        tp = (h + l + c) / Decimal("3")
        cum_tp_vol += tp * v
        cum_vol += v

    if cum_vol == Decimal("0"):
        return None

    return cum_tp_vol / cum_vol
