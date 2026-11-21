"""
chart_patterns.py — Multi-bar structural chart pattern detection.

All functions are pure and deterministic. They analyse price history
and return a PatternResult (or None) describing what was found.

═══════════════════════════════════════════════════════════════════════
REVERSAL PATTERNS
  double_top       — Two peaks at similar highs → bearish reversal
  double_bottom    — Two troughs at similar lows → bullish reversal
  triple_top       — Three peaks → strong bearish reversal
  triple_bottom    — Three troughs → strong bullish reversal
  head_and_shoulders      — Peak-Trough-Higher Peak-Trough-Lower Peak
  inverse_head_and_shoulders — Mirror (bullish reversal)

CONTINUATION PATTERNS
  ascending_triangle   — Rising lows, flat resistance → bullish breakout
  descending_triangle  — Falling highs, flat support → bearish breakdown
  symmetrical_triangle — Converging highs and lows → neutral, awaiting breakout
  rising_wedge         — Both highs and lows rising but converging → bearish
  falling_wedge        — Both highs and lows falling but converging → bullish
  bull_flag            — Sharp move up, small consolidation → bull continuation
  bear_flag            — Sharp move down, small consolidation → bear continuation
  rectangle            — Price bouncing in flat channel → breakout imminent
═══════════════════════════════════════════════════════════════════════

Each detector returns a PatternResult namedtuple with:
    pattern    : str    — pattern name
    signal     : str    — "BULLISH" or "BEARISH"
    strength   : int    — 1-3 confidence level
    breakout_level : Decimal | None — price level to watch for confirmation

Usage:
    from modules.indicators.chart_patterns import double_bottom, head_and_shoulders
    result = double_bottom(highs, lows, closes, tolerance=0.02)
    if result:
        print(f"Double bottom detected, target: {result.breakout_level}")
"""

from decimal import Decimal
from typing import NamedTuple


class PatternResult(NamedTuple):
    pattern: str
    signal: str            # "BULLISH" or "BEARISH"
    strength: int          # 1=weak, 2=moderate, 3=strong
    breakout_level: Decimal | None = None  # price to watch for confirmation
    description: str = ""


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _find_swing_highs(highs: list[Decimal], lows: list[Decimal],
                      lookback: int = 3) -> list[tuple[int, Decimal]]:
    """Find local swing highs: index + value pairs."""
    result = []
    for i in range(lookback, len(highs) - lookback):
        window_h = highs[i - lookback: i + lookback + 1]
        if highs[i] == max(window_h):
            result.append((i, highs[i]))
    return result


def _find_swing_lows(highs: list[Decimal], lows: list[Decimal],
                     lookback: int = 3) -> list[tuple[int, Decimal]]:
    """Find local swing lows: index + value pairs."""
    result = []
    for i in range(lookback, len(lows) - lookback):
        window_l = lows[i - lookback: i + lookback + 1]
        if lows[i] == min(window_l):
            result.append((i, lows[i]))
    return result


def _linear_slope(values: list[Decimal]) -> Decimal:
    """Simple linear regression slope over a list of values."""
    n = len(values)
    if n < 2:
        return Decimal("0")
    x_mean = Decimal(n - 1) / Decimal("2")
    y_mean = sum(values, Decimal("0")) / Decimal(n)
    ss_xy = sum(((Decimal(i) - x_mean) * (v - y_mean) for i, v in enumerate(values)), Decimal("0"))
    ss_xx = sum(((Decimal(i) - x_mean) ** 2 for i in range(n)), Decimal("0"))
    return ss_xy / ss_xx if ss_xx != Decimal("0") else Decimal("0")


# ─── Reversal Patterns ────────────────────────────────────────────────────────

def double_top(
    highs: list[Decimal],
    lows: list[Decimal],
    closes: list[Decimal],
    tolerance: Decimal = Decimal("0.02"),
    min_bars_between: int = 5,
) -> PatternResult | None:
    """
    Double Top — Two peaks at similar levels with a trough between.

    Bearish reversal signal: price tried to break a resistance level
    twice but failed both times. After the second peak, expect a drop
    through the trough (neckline) to confirm.

    tolerance: how similar the two peaks must be (default: 2%)
    min_bars_between: minimum candles between the two peaks
    """
    swing_highs = _find_swing_highs(highs, lows, lookback=3)
    if len(swing_highs) < 2:
        return None

    # Check the last two swing highs
    for i in range(len(swing_highs) - 1, 0, -1):
        idx2, h2 = swing_highs[i]
        idx1, h1 = swing_highs[i - 1]

        if idx2 - idx1 < min_bars_between:
            continue

        # Are the peaks similar?
        avg = (h1 + h2) / Decimal("2")
        if avg == Decimal("0"):
            continue
        diff = abs(h1 - h2) / avg
        if diff > tolerance:
            continue

        # Find neckline (lowest low between the two peaks)
        between_lows = lows[idx1:idx2]
        if not between_lows:
            continue
        neckline = min(between_lows)

        # Current price should be near or below the second peak
        if closes[-1] >= h2 * (Decimal("1") + tolerance):
            continue

        strength = 3 if diff < Decimal("0.01") else 2
        return PatternResult(
            pattern="double_top",
            signal="BEARISH",
            strength=strength,
            breakout_level=neckline,
            description=f"Peaks at {h1:.0f} and {h2:.0f}, neckline at {neckline:.0f}",
        )
    return None


def double_bottom(
    highs: list[Decimal],
    lows: list[Decimal],
    closes: list[Decimal],
    tolerance: Decimal = Decimal("0.02"),
    min_bars_between: int = 5,
) -> PatternResult | None:
    """
    Double Bottom — Two troughs at similar levels with a peak between.

    Bullish reversal: price tested a support level twice and bounced.
    Confirmation: close above the neckline (peak between the two lows).

    tolerance: how similar the two troughs must be (default: 2%)
    """
    swing_lows = _find_swing_lows(highs, lows, lookback=3)
    if len(swing_lows) < 2:
        return None

    for i in range(len(swing_lows) - 1, 0, -1):
        idx2, l2 = swing_lows[i]
        idx1, l1 = swing_lows[i - 1]

        if idx2 - idx1 < min_bars_between:
            continue

        avg = (l1 + l2) / Decimal("2")
        if avg == Decimal("0"):
            continue
        diff = abs(l1 - l2) / avg
        if diff > tolerance:
            continue

        between_highs = highs[idx1:idx2]
        if not between_highs:
            continue
        neckline = max(between_highs)

        if closes[-1] <= l2 * (Decimal("1") - tolerance):
            continue

        strength = 3 if diff < Decimal("0.01") else 2
        return PatternResult(
            pattern="double_bottom",
            signal="BULLISH",
            strength=strength,
            breakout_level=neckline,
            description=f"Troughs at {l1:.0f} and {l2:.0f}, neckline at {neckline:.0f}",
        )
    return None


def head_and_shoulders(
    highs: list[Decimal],
    lows: list[Decimal],
    closes: list[Decimal],
    tolerance: Decimal = Decimal("0.03"),
) -> PatternResult | None:
    """
    Head and Shoulders — classic bearish reversal.

    Structure: Left Shoulder → Head (higher peak) → Right Shoulder
    The head must be higher than both shoulders.
    Shoulders should be at similar levels (within tolerance).
    Neckline = average of the two troughs between shoulder and head.

    Breakdown below neckline confirms the pattern.
    """
    swing_highs = _find_swing_highs(highs, lows, lookback=3)
    if len(swing_highs) < 3:
        return None

    # Look for three consecutive highs: left, head, right
    for i in range(len(swing_highs) - 2):
        idx_l, left = swing_highs[i]
        idx_h, head = swing_highs[i + 1]
        idx_r, right = swing_highs[i + 2]

        # Head must be higher than both shoulders
        if head <= left or head <= right:
            continue

        # Shoulders must be at similar levels
        avg_shoulders = (left + right) / Decimal("2")
        if avg_shoulders == Decimal("0"):
            continue
        if abs(left - right) / avg_shoulders > tolerance:
            continue

        # Find neckline: lows between left-head and head-right
        trough1 = min(lows[idx_l:idx_h]) if idx_l < idx_h else lows[idx_l]
        trough2 = min(lows[idx_h:idx_r]) if idx_h < idx_r else lows[idx_h]
        neckline = (trough1 + trough2) / Decimal("2")

        return PatternResult(
            pattern="head_and_shoulders",
            signal="BEARISH",
            strength=3,
            breakout_level=neckline,
            description=f"Head at {head:.0f}, shoulders ~{avg_shoulders:.0f}, neckline {neckline:.0f}",
        )
    return None


def inverse_head_and_shoulders(
    highs: list[Decimal],
    lows: list[Decimal],
    closes: list[Decimal],
    tolerance: Decimal = Decimal("0.03"),
) -> PatternResult | None:
    """
    Inverse Head and Shoulders — bullish reversal.

    Mirror of H&S: Left Trough → Lower Trough (head) → Right Trough.
    Breakout above neckline (peaks between troughs) confirms.
    """
    swing_lows = _find_swing_lows(highs, lows, lookback=3)
    if len(swing_lows) < 3:
        return None

    for i in range(len(swing_lows) - 2):
        idx_l, left = swing_lows[i]
        idx_h, head = swing_lows[i + 1]
        idx_r, right = swing_lows[i + 2]

        # Head must be lower than both shoulders
        if head >= left or head >= right:
            continue

        avg_shoulders = (left + right) / Decimal("2")
        if avg_shoulders == Decimal("0"):
            continue
        if abs(left - right) / avg_shoulders > tolerance:
            continue

        peak1 = max(highs[idx_l:idx_h]) if idx_l < idx_h else highs[idx_l]
        peak2 = max(highs[idx_h:idx_r]) if idx_h < idx_r else highs[idx_h]
        neckline = (peak1 + peak2) / Decimal("2")

        return PatternResult(
            pattern="inverse_head_and_shoulders",
            signal="BULLISH",
            strength=3,
            breakout_level=neckline,
            description=f"Head at {head:.0f}, shoulders ~{avg_shoulders:.0f}, neckline {neckline:.0f}",
        )
    return None


def triple_top(
    highs: list[Decimal],
    lows: list[Decimal],
    closes: list[Decimal],
    tolerance: Decimal = Decimal("0.02"),
) -> PatternResult | None:
    """Triple Top — three peaks at similar levels. Stronger than double top."""
    swing_highs = _find_swing_highs(highs, lows, lookback=3)
    if len(swing_highs) < 3:
        return None

    for i in range(len(swing_highs) - 2):
        _, h1 = swing_highs[i]
        _, h2 = swing_highs[i + 1]
        _, h3 = swing_highs[i + 2]
        avg = (h1 + h2 + h3) / Decimal("3")
        if avg == Decimal("0"):
            continue
        if (abs(h1 - avg) / avg <= tolerance
                and abs(h2 - avg) / avg <= tolerance
                and abs(h3 - avg) / avg <= tolerance):
            neckline = min(lows[swing_highs[i][0]:swing_highs[i + 2][0]])
            return PatternResult(
                pattern="triple_top", signal="BEARISH", strength=3,
                breakout_level=neckline,
                description=f"Triple top ~{avg:.0f}, neckline {neckline:.0f}",
            )
    return None


def triple_bottom(
    highs: list[Decimal],
    lows: list[Decimal],
    closes: list[Decimal],
    tolerance: Decimal = Decimal("0.02"),
) -> PatternResult | None:
    """Triple Bottom — three troughs at similar levels. Stronger than double bottom."""
    swing_lows = _find_swing_lows(highs, lows, lookback=3)
    if len(swing_lows) < 3:
        return None

    for i in range(len(swing_lows) - 2):
        _, l1 = swing_lows[i]
        _, l2 = swing_lows[i + 1]
        _, l3 = swing_lows[i + 2]
        avg = (l1 + l2 + l3) / Decimal("3")
        if avg == Decimal("0"):
            continue
        if (abs(l1 - avg) / avg <= tolerance
                and abs(l2 - avg) / avg <= tolerance
                and abs(l3 - avg) / avg <= tolerance):
            neckline = max(highs[swing_lows[i][0]:swing_lows[i + 2][0]])
            return PatternResult(
                pattern="triple_bottom", signal="BULLISH", strength=3,
                breakout_level=neckline,
                description=f"Triple bottom ~{avg:.0f}, neckline {neckline:.0f}",
            )
    return None


# ─── Continuation Patterns ────────────────────────────────────────────────────

def ascending_triangle(
    highs: list[Decimal],
    lows: list[Decimal],
    closes: list[Decimal],
    min_bars: int = 10,
) -> PatternResult | None:
    """
    Ascending Triangle — flat resistance, rising lows. Bullish breakout.

    Pattern: price repeatedly tests a horizontal resistance level
    while the lows form a rising trendline. Tension builds.
    Breakout above resistance is a high-probability bullish signal.
    """
    if len(highs) < min_bars:
        return None

    window_h = highs[-min_bars:]
    window_l = lows[-min_bars:]

    # Resistance: top should be flat (low slope of highs)
    high_slope = _linear_slope(window_h)
    avg_high = sum(window_h, Decimal("0")) / Decimal(len(window_h))
    if avg_high == Decimal("0"):
        return None
    if abs(high_slope) / avg_high > Decimal("0.002"):  # slope < 0.2% per bar
        return None

    # Support: lows should be rising
    low_slope = _linear_slope(window_l)
    if low_slope <= Decimal("0"):
        return None

    resistance = max(window_h)
    return PatternResult(
        pattern="ascending_triangle",
        signal="BULLISH",
        strength=2,
        breakout_level=resistance,
        description=f"Flat resistance at {resistance:.0f}, rising lows",
    )


def descending_triangle(
    highs: list[Decimal],
    lows: list[Decimal],
    closes: list[Decimal],
    min_bars: int = 10,
) -> PatternResult | None:
    """
    Descending Triangle — flat support, falling highs. Bearish breakdown.

    Mirror of ascending triangle. Breakout below support level.
    """
    if len(highs) < min_bars:
        return None

    window_h = highs[-min_bars:]
    window_l = lows[-min_bars:]

    # Support flat
    low_slope = _linear_slope(window_l)
    avg_low = sum(window_l, Decimal("0")) / Decimal(len(window_l))
    if avg_low == Decimal("0"):
        return None
    if abs(low_slope) / avg_low > Decimal("0.002"):
        return None

    # Highs falling
    high_slope = _linear_slope(window_h)
    if high_slope >= Decimal("0"):
        return None

    support = min(window_l)
    return PatternResult(
        pattern="descending_triangle",
        signal="BEARISH",
        strength=2,
        breakout_level=support,
        description=f"Flat support at {support:.0f}, falling highs",
    )


def symmetrical_triangle(
    highs: list[Decimal],
    lows: list[Decimal],
    closes: list[Decimal],
    min_bars: int = 10,
) -> PatternResult | None:
    """
    Symmetrical Triangle — converging highs and lows. Neutral until breakout.

    Highs falling + lows rising = compression. Usually resolves in the
    direction of the prior trend. Returns BULLISH if recent trend is up,
    BEARISH if recent trend is down.
    """
    if len(closes) < min_bars:
        return None

    window_h = highs[-min_bars:]
    window_l = lows[-min_bars:]

    high_slope = _linear_slope(window_h)
    low_slope = _linear_slope(window_l)

    if high_slope >= Decimal("0") or low_slope <= Decimal("0"):
        return None

    # Determine direction from recent close trend
    recent_close_slope = _linear_slope(closes[-min_bars:])
    signal = "BULLISH" if recent_close_slope > Decimal("0") else "BEARISH"
    apex = (max(window_h) + min(window_l)) / Decimal("2")

    return PatternResult(
        pattern="symmetrical_triangle",
        signal=signal,
        strength=2,
        breakout_level=max(window_h) if signal == "BULLISH" else min(window_l),
        description=f"Converging triangle, apex ~{apex:.0f}",
    )


def rising_wedge(
    highs: list[Decimal],
    lows: list[Decimal],
    closes: list[Decimal],
    min_bars: int = 10,
) -> PatternResult | None:
    """
    Rising Wedge — both highs and lows rising but converging. Bearish.

    Price is making higher highs AND higher lows, but the two trendlines
    are converging. This means buyers are losing steam. Typically resolves
    with a sharp drop.
    """
    if len(highs) < min_bars:
        return None

    window_h = highs[-min_bars:]
    window_l = lows[-min_bars:]

    high_slope = _linear_slope(window_h)
    low_slope = _linear_slope(window_l)

    if high_slope <= Decimal("0") or low_slope <= Decimal("0"):
        return None
    if low_slope <= high_slope:  # lows rising faster than highs = not converging
        return None

    support = min(window_l)
    return PatternResult(
        pattern="rising_wedge",
        signal="BEARISH",
        strength=2,
        breakout_level=support,
        description="Rising wedge — converging uptrend, bearish breakdown expected",
    )


def falling_wedge(
    highs: list[Decimal],
    lows: list[Decimal],
    closes: list[Decimal],
    min_bars: int = 10,
) -> PatternResult | None:
    """
    Falling Wedge — both highs and lows falling but converging. Bullish.

    Price declining but buyers are defending more aggressively (lows falling
    slower than highs). When it breaks up, can be explosive.
    """
    if len(highs) < min_bars:
        return None

    window_h = highs[-min_bars:]
    window_l = lows[-min_bars:]

    high_slope = _linear_slope(window_h)
    low_slope = _linear_slope(window_l)

    if high_slope >= Decimal("0") or low_slope >= Decimal("0"):
        return None
    if high_slope <= low_slope:  # highs falling faster = not converging
        return None

    resistance = max(window_h)
    return PatternResult(
        pattern="falling_wedge",
        signal="BULLISH",
        strength=2,
        breakout_level=resistance,
        description="Falling wedge — converging downtrend, bullish breakout expected",
    )


def bull_flag(
    highs: list[Decimal],
    lows: list[Decimal],
    closes: list[Decimal],
    pole_bars: int = 5,
    flag_bars: int = 10,
) -> PatternResult | None:
    """
    Bull Flag — sharp upward move (pole), then small pullback (flag).

    The pole must show strong upward momentum.
    The flag consolidates slightly downward or sideways.
    Breakout above the flag top continues the uptrend.

    Very reliable continuation pattern on crypto.
    """
    total = pole_bars + flag_bars
    if len(closes) < total:
        return None

    pole = closes[-total:-flag_bars]
    flag = closes[-flag_bars:]
    flag_highs = highs[-flag_bars:]

    # Pole: strong upward move
    pole_move = (pole[-1] - pole[0]) / pole[0] if pole[0] != Decimal("0") else Decimal("0")
    if pole_move < Decimal("0.04"):  # less than 4% move = not a flag pole
        return None

    # Flag: slight downward or sideways slope
    flag_slope = _linear_slope(flag)
    if flag_slope > Decimal("0"):  # rising = not a flag
        return None

    # Flag should be small relative to pole
    flag_range = max(flag_highs) - min(lows[-flag_bars:])
    pole_range = pole[-1] - pole[0]
    if flag_range > pole_range * Decimal("0.6"):
        return None

    breakout = max(flag_highs)
    return PatternResult(
        pattern="bull_flag",
        signal="BULLISH",
        strength=2,
        breakout_level=breakout,
        description=f"Pole +{float(pole_move)*100:.1f}%, flag consolidating, breakout at {breakout:.0f}",
    )


def bear_flag(
    highs: list[Decimal],
    lows: list[Decimal],
    closes: list[Decimal],
    pole_bars: int = 5,
    flag_bars: int = 10,
) -> PatternResult | None:
    """
    Bear Flag — sharp downward move (pole), then small bounce (flag). Bearish continuation.
    """
    total = pole_bars + flag_bars
    if len(closes) < total:
        return None

    pole = closes[-total:-flag_bars]
    flag = closes[-flag_bars:]
    flag_lows = lows[-flag_bars:]

    pole_move = (pole[0] - pole[-1]) / pole[0] if pole[0] != Decimal("0") else Decimal("0")
    if pole_move < Decimal("0.04"):
        return None

    flag_slope = _linear_slope(flag)
    if flag_slope < Decimal("0"):
        return None

    flag_range = max(highs[-flag_bars:]) - min(flag_lows)
    pole_range = pole[0] - pole[-1]
    if flag_range > pole_range * Decimal("0.6"):
        return None

    breakout = min(flag_lows)
    return PatternResult(
        pattern="bear_flag",
        signal="BEARISH",
        strength=2,
        breakout_level=breakout,
        description=f"Pole -{float(pole_move)*100:.1f}%, flag bouncing, breakdown at {breakout:.0f}",
    )


def rectangle(
    highs: list[Decimal],
    lows: list[Decimal],
    closes: list[Decimal],
    min_bars: int = 12,
    tolerance: Decimal = Decimal("0.015"),
) -> PatternResult | None:
    """
    Rectangle Channel — price bouncing between flat support and resistance.

    Both highs and lows are flat (in a range). Breakout in either direction
    signals a new trend. Signal direction = direction of the breakout
    (i.e. we wait for close near the top or bottom of the range).
    """
    if len(closes) < min_bars:
        return None

    window_h = highs[-min_bars:]
    window_l = lows[-min_bars:]

    high_slope = _linear_slope(window_h)
    low_slope = _linear_slope(window_l)

    avg_h = sum(window_h, Decimal("0")) / Decimal(len(window_h))
    avg_l = sum(window_l, Decimal("0")) / Decimal(len(window_l))
    if avg_h == Decimal("0") or avg_l == Decimal("0"):
        return None

    if abs(high_slope) / avg_h > Decimal("0.002"):
        return None
    if abs(low_slope) / avg_l > Decimal("0.002"):
        return None

    resistance = max(window_h)
    support = min(window_l)
    last_close = closes[-1]

    # Near the top = potential bullish breakout
    if last_close >= resistance * (Decimal("1") - tolerance):
        return PatternResult(
            pattern="rectangle",
            signal="BULLISH",
            strength=1,
            breakout_level=resistance,
            description=f"Range {support:.0f}–{resistance:.0f}, testing top",
        )
    # Near the bottom = potential bearish breakdown
    if last_close <= support * (Decimal("1") + tolerance):
        return PatternResult(
            pattern="rectangle",
            signal="BEARISH",
            strength=1,
            breakout_level=support,
            description=f"Range {support:.0f}–{resistance:.0f}, testing bottom",
        )
    return None


# ─── Full Scanner ─────────────────────────────────────────────────────────────

def scan_all(
    highs: list[Decimal],
    lows: list[Decimal],
    closes: list[Decimal],
    min_history: int = 20,
) -> list[PatternResult]:
    """
    Scan price history for all chart patterns. Returns a list of detected
    PatternResults, ordered by strength (strongest first).

    Usage:
        patterns = scan_all(highs, lows, closes)
        for p in patterns:
            print(f"{p.pattern} → {p.signal} (strength {p.strength})")
            if p.breakout_level:
                print(f"  Watch: {p.breakout_level:.0f}")
    """
    if len(closes) < min_history:
        return []

    detectors = [
        lambda: head_and_shoulders(highs, lows, closes),
        lambda: inverse_head_and_shoulders(highs, lows, closes),
        lambda: triple_top(highs, lows, closes),
        lambda: triple_bottom(highs, lows, closes),
        lambda: double_top(highs, lows, closes),
        lambda: double_bottom(highs, lows, closes),
        lambda: bull_flag(highs, lows, closes),
        lambda: bear_flag(highs, lows, closes),
        lambda: ascending_triangle(highs, lows, closes),
        lambda: descending_triangle(highs, lows, closes),
        lambda: symmetrical_triangle(highs, lows, closes),
        lambda: rising_wedge(highs, lows, closes),
        lambda: falling_wedge(highs, lows, closes),
        lambda: rectangle(highs, lows, closes),
    ]

    results = []
    for fn in detectors:
        try:
            r = fn()
            if r is not None:
                results.append(r)
        except Exception:
            pass

    return sorted(results, key=lambda r: r.strength, reverse=True)
