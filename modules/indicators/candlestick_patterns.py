"""
candlestick_patterns.py — Pure candlestick pattern detection functions.

All functions are stateless and deterministic.
Each function takes one or more Candle namedtuples and returns:
  - True/False for simple detectors
  - A signal string ("BULLISH", "BEARISH", None) for ambiguous patterns

A Candle is (open, high, low, close, volume).
All values are Decimal.

═══════════════════════════════════════════════════════════════════════
SINGLE-CANDLE PATTERNS
  doji              — Open ≈ Close (indecision)
  hammer            — Small body at top, long lower wick (bullish)
  inverted_hammer   — Small body at bottom, long upper wick (bullish)
  shooting_star     — Small body at bottom, long upper wick (bearish)
  hanging_man       — Small body at top, long lower wick (bearish)
  marubozu          — No wicks (pure momentum candle)
  spinning_top      — Small body, wicks on both sides (indecision)

TWO-CANDLE PATTERNS
  engulfing         — Current body fully engulfs previous (BULLISH/BEARISH)
  harami            — Current body inside previous (BULLISH/BEARISH)
  piercing_line     — Bull candle closes > midpoint of previous bear candle
  dark_cloud_cover  — Bear candle opens above prev high, closes < midpoint
  tweezer           — Two candles with same high (top) or same low (bottom)
  on_neck           — Bear candle closes near bottom of previous bear candle

THREE-CANDLE PATTERNS
  morning_star      — Bear, small doji/small body, Bull → bullish reversal
  evening_star      — Bull, small doji/small body, Bear → bearish reversal
  three_white_soldiers — Three consecutive bullish candles (strong uptrend)
  three_black_crows    — Three consecutive bearish candles (strong downtrend)
  three_inside_up   — Bearish harami then confirmed close above (bullish)
  three_inside_down — Bullish harami then confirmed close below (bearish)
═══════════════════════════════════════════════════════════════════════
"""

from decimal import Decimal
from typing import NamedTuple


class Candle(NamedTuple):
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal = Decimal("0")


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _body(c: Candle) -> Decimal:
    """Absolute size of the candle body."""
    return abs(c.close - c.open)


def _upper_wick(c: Candle) -> Decimal:
    """Length of the upper wick."""
    return c.high - max(c.open, c.close)


def _lower_wick(c: Candle) -> Decimal:
    """Length of the lower wick."""
    return min(c.open, c.close) - c.low


def _range(c: Candle) -> Decimal:
    """High - Low range."""
    return c.high - c.low


def _is_bullish(c: Candle) -> bool:
    return c.close > c.open


def _is_bearish(c: Candle) -> bool:
    return c.close < c.open


def _midpoint(c: Candle) -> Decimal:
    return (c.open + c.close) / Decimal("2")


# ─── Single-candle patterns ───────────────────────────────────────────────────

def doji(c: Candle, threshold: Decimal = Decimal("0.05")) -> bool:
    """
    Doji — body is very small relative to total range.

    Signals indecision. Powerful at the top or bottom of a trend.

    threshold: max ratio of body/range to qualify (default: 5%)
    """
    r = _range(c)
    if r == Decimal("0"):
        return True
    return _body(c) / r <= threshold


def gravestone_doji(c: Candle) -> bool:
    """
    Gravestone Doji — opens and closes at the low, long upper wick.
    Bearish reversal at the top of an uptrend.
    """
    r = _range(c)
    if r == Decimal("0"):
        return False
    return (
        doji(c)
        and _upper_wick(c) / r >= Decimal("0.60")
        and _lower_wick(c) / r <= Decimal("0.10")
    )


def dragonfly_doji(c: Candle) -> bool:
    """
    Dragonfly Doji — opens and closes at the high, long lower wick.
    Bullish reversal at the bottom of a downtrend.
    """
    r = _range(c)
    if r == Decimal("0"):
        return False
    return (
        doji(c)
        and _lower_wick(c) / r >= Decimal("0.60")
        and _upper_wick(c) / r <= Decimal("0.10")
    )


def hammer(c: Candle) -> bool:
    """
    Hammer — small body at top of range, lower wick >= 2× body.

    Bullish reversal signal after a downtrend.
    The long lower wick shows sellers pushed price down but buyers
    fought back to close near the open.
    """
    r = _range(c)
    if r == Decimal("0"):
        return False
    body = _body(c)
    lower = _lower_wick(c)
    upper = _upper_wick(c)
    if body == Decimal("0"):
        return False
    return (
        lower >= body * Decimal("2")           # lower wick ≥ 2× body
        and upper <= body * Decimal("0.5")     # tiny or no upper wick
        and body / r <= Decimal("0.35")        # small body relative to range
    )


def inverted_hammer(c: Candle) -> bool:
    """
    Inverted Hammer — small body at bottom, long upper wick.

    Bullish reversal after downtrend. Buyers tried to push up;
    sellers pushed back but couldn't break the low.
    """
    r = _range(c)
    if r == Decimal("0"):
        return False
    body = _body(c)
    upper = _upper_wick(c)
    lower = _lower_wick(c)
    if body == Decimal("0"):
        return False
    return (
        upper >= body * Decimal("2")
        and lower <= body * Decimal("0.5")
        and body / r <= Decimal("0.35")
    )


def shooting_star(c: Candle) -> bool:
    """
    Shooting Star — small body at bottom, long upper wick, bearish.

    Bearish reversal after uptrend. Identical shape to inverted hammer
    but occurs at the top of a move (context is key).
    """
    return inverted_hammer(c) and _is_bearish(c)


def hanging_man(c: Candle) -> bool:
    """
    Hanging Man — small body at top, long lower wick, bearish.

    Bearish reversal at top of uptrend. Same shape as hammer
    but context matters: after a rally it warns of reversal.
    """
    return hammer(c) and _is_bearish(c)


def marubozu(c: Candle, threshold: Decimal = Decimal("0.05")) -> str | None:
    """
    Marubozu — candle with no (or tiny) wicks. Pure momentum.

    Returns "BULLISH" or "BEARISH" or None.

    threshold: max ratio of wick to range (default: 5%)
    """
    r = _range(c)
    if r == Decimal("0"):
        return None
    if _upper_wick(c) / r <= threshold and _lower_wick(c) / r <= threshold:
        return "BULLISH" if _is_bullish(c) else "BEARISH"
    return None


def spinning_top(c: Candle) -> bool:
    """
    Spinning Top — small body with wicks on both sides.

    Signals indecision / potential reversal. Weaker than doji.
    """
    r = _range(c)
    if r == Decimal("0"):
        return False
    body = _body(c)
    upper = _upper_wick(c)
    lower = _lower_wick(c)
    return (
        body / r <= Decimal("0.30")
        and upper >= body * Decimal("0.5")
        and lower >= body * Decimal("0.5")
    )


# ─── Two-candle patterns ──────────────────────────────────────────────────────

def engulfing(prev: Candle, curr: Candle) -> str | None:
    """
    Engulfing Pattern — current body completely engulfs previous body.

    BULLISH Engulfing: prev is bearish, curr is bullish and larger.
        Strong reversal signal after a downtrend.
    BEARISH Engulfing: prev is bullish, curr is bearish and larger.
        Strong reversal signal after an uptrend.

    Returns "BULLISH", "BEARISH", or None.
    """
    if _is_bearish(prev) and _is_bullish(curr):
        if curr.close > prev.open and curr.open < prev.close:
            return "BULLISH"
    elif _is_bullish(prev) and _is_bearish(curr):
        if curr.close < prev.open and curr.open > prev.close:
            return "BEARISH"
    return None


def harami(prev: Candle, curr: Candle) -> str | None:
    """
    Harami — current body is contained inside the previous body.

    Opposite of engulfing. Signals potential slowdown/reversal.

    BULLISH Harami: after downtrend, small bull candle inside big bear.
    BEARISH Harami: after uptrend, small bear candle inside big bull.

    Returns "BULLISH", "BEARISH", or None.
    """
    p_top = max(prev.open, prev.close)
    p_bot = min(prev.open, prev.close)
    c_top = max(curr.open, curr.close)
    c_bot = min(curr.open, curr.close)
    if c_top < p_top and c_bot > p_bot:
        if _is_bearish(prev) and _is_bullish(curr):
            return "BULLISH"
        elif _is_bullish(prev) and _is_bearish(curr):
            return "BEARISH"
    return None


def piercing_line(prev: Candle, curr: Candle) -> bool:
    """
    Piercing Line — bullish reversal (two-candle).

    Conditions:
    1. First candle is bearish
    2. Second candle opens below prev low
    3. Second candle closes above 50% of prev body (but not above prev open)

    Signals buyers are taking control after a sell-off.
    """
    return (
        _is_bearish(prev)
        and _is_bullish(curr)
        and curr.open < prev.low
        and curr.close > _midpoint(prev)
        and curr.close < prev.open
    )


def dark_cloud_cover(prev: Candle, curr: Candle) -> bool:
    """
    Dark Cloud Cover — bearish reversal (two-candle).

    Mirror of piercing line. After a bullish candle,
    a bearish candle opens above the prior high and
    closes below the midpoint of the prior body.
    """
    return (
        _is_bullish(prev)
        and _is_bearish(curr)
        and curr.open > prev.high
        and curr.close < _midpoint(prev)
        and curr.close > prev.open
    )


def tweezer(prev: Candle, curr: Candle,
            tolerance: Decimal = Decimal("0.001")) -> str | None:
    """
    Tweezer Top/Bottom — two candles with matching high or low.

    TWEEZER TOP (bearish): two candles reach the same high → resistance.
    TWEEZER BOTTOM (bullish): two candles reach the same low → support.

    tolerance: how close the extremes must be (default: 0.1% of price)
    """
    tol = prev.high * tolerance
    if abs(prev.high - curr.high) <= tol and _is_bullish(prev) and _is_bearish(curr):
        return "BEARISH"  # tweezer top
    if abs(prev.low - curr.low) <= tol and _is_bearish(prev) and _is_bullish(curr):
        return "BULLISH"  # tweezer bottom
    return None


# ─── Three-candle patterns ────────────────────────────────────────────────────

def morning_star(c1: Candle, c2: Candle, c3: Candle) -> bool:
    """
    Morning Star — bullish three-candle reversal.

    1. Long bearish candle (c1)
    2. Small body gapping down (c2) — star candle
    3. Long bullish candle closing above midpoint of c1 (c3)

    One of the most reliable bullish reversal patterns.
    """
    return (
        _is_bearish(c1)
        and _body(c1) > _body(c2) * Decimal("2")   # c1 has large body
        and _body(c2) < _range(c2) * Decimal("0.4")  # c2 is small
        and _is_bullish(c3)
        and c3.close > _midpoint(c1)               # c3 closes into c1 body
    )


def evening_star(c1: Candle, c2: Candle, c3: Candle) -> bool:
    """
    Evening Star — bearish three-candle reversal.

    Mirror of morning star:
    1. Long bullish candle (c1)
    2. Small body gapping up (c2) — star candle
    3. Long bearish candle closing below midpoint of c1 (c3)
    """
    return (
        _is_bullish(c1)
        and _body(c1) > _body(c2) * Decimal("2")
        and _body(c2) < _range(c2) * Decimal("0.4")
        and _is_bearish(c3)
        and c3.close < _midpoint(c1)
    )


def three_white_soldiers(c1: Candle, c2: Candle, c3: Candle) -> bool:
    """
    Three White Soldiers — three consecutive bullish candles.

    Each opens within the previous body and closes higher.
    Very strong bullish signal; indicates sustained buying pressure.
    """
    return (
        _is_bullish(c1) and _is_bullish(c2) and _is_bullish(c3)
        and c2.open > c1.open and c2.open < c1.close     # c2 opens inside c1
        and c3.open > c2.open and c3.open < c2.close     # c3 opens inside c2
        and c2.close > c1.close                           # each closes higher
        and c3.close > c2.close
        and _upper_wick(c1) <= _body(c1) * Decimal("0.3")  # small upper wicks
        and _upper_wick(c2) <= _body(c2) * Decimal("0.3")
        and _upper_wick(c3) <= _body(c3) * Decimal("0.3")
    )


def three_black_crows(c1: Candle, c2: Candle, c3: Candle) -> bool:
    """
    Three Black Crows — three consecutive bearish candles.

    Mirror of three white soldiers. Strong bearish reversal signal.
    """
    return (
        _is_bearish(c1) and _is_bearish(c2) and _is_bearish(c3)
        and c2.open < c1.open and c2.open > c1.close
        and c3.open < c2.open and c3.open > c2.close
        and c2.close < c1.close
        and c3.close < c2.close
        and _lower_wick(c1) <= _body(c1) * Decimal("0.3")
        and _lower_wick(c2) <= _body(c2) * Decimal("0.3")
        and _lower_wick(c3) <= _body(c3) * Decimal("0.3")
    )


def three_inside_up(c1: Candle, c2: Candle, c3: Candle) -> bool:
    """
    Three Inside Up — bullish reversal.

    1. Bearish candle
    2. Bullish harami inside c1
    3. Bullish close above c1's open
    """
    return (
        harami(c1, c2) == "BULLISH"
        and _is_bullish(c3)
        and c3.close > c1.open
    )


def three_inside_down(c1: Candle, c2: Candle, c3: Candle) -> bool:
    """
    Three Inside Down — bearish reversal.

    1. Bullish candle
    2. Bearish harami inside c1
    3. Bearish close below c1's open
    """
    return (
        harami(c1, c2) == "BEARISH"
        and _is_bearish(c3)
        and c3.close < c1.open
    )


# ─── Pattern Scanner ──────────────────────────────────────────────────────────

def scan(candles: list[Candle]) -> list[dict]:
    """
    Scan a candle series for all patterns. Returns a list of detected events.

    Each event is a dict:
        {
            "pattern": str,        # pattern name
            "signal": str,         # "BULLISH" or "BEARISH"
            "candle_idx": int,     # index of the last candle in the pattern
            "strength": int,       # 1 (weak) to 3 (strong)
        }

    Useful for logging or multi-signal confirmation strategies.
    """
    events = []
    n = len(candles)

    for i in range(n):
        c = candles[i]

        # Single-candle
        if doji(c):
            sig = "BEARISH" if i > 0 and _is_bullish(candles[i-1]) else "BULLISH"
            events.append({"pattern": "doji", "signal": sig, "candle_idx": i, "strength": 1})
        if gravestone_doji(c):
            events.append({"pattern": "gravestone_doji", "signal": "BEARISH", "candle_idx": i, "strength": 2})
        if dragonfly_doji(c):
            events.append({"pattern": "dragonfly_doji", "signal": "BULLISH", "candle_idx": i, "strength": 2})
        if hammer(c):
            events.append({"pattern": "hammer", "signal": "BULLISH", "candle_idx": i, "strength": 2})
        if shooting_star(c):
            events.append({"pattern": "shooting_star", "signal": "BEARISH", "candle_idx": i, "strength": 2})
        if hanging_man(c):
            events.append({"pattern": "hanging_man", "signal": "BEARISH", "candle_idx": i, "strength": 2})
        m = marubozu(c)
        if m:
            events.append({"pattern": "marubozu", "signal": m, "candle_idx": i, "strength": 2})

        # Two-candle
        if i >= 1:
            prev = candles[i-1]
            eng = engulfing(prev, c)
            if eng:
                events.append({"pattern": "engulfing", "signal": eng, "candle_idx": i, "strength": 3})
            har = harami(prev, c)
            if har:
                events.append({"pattern": "harami", "signal": har, "candle_idx": i, "strength": 2})
            if piercing_line(prev, c):
                events.append({"pattern": "piercing_line", "signal": "BULLISH", "candle_idx": i, "strength": 3})
            if dark_cloud_cover(prev, c):
                events.append({"pattern": "dark_cloud_cover", "signal": "BEARISH", "candle_idx": i, "strength": 3})
            tw = tweezer(prev, c)
            if tw:
                events.append({"pattern": "tweezer", "signal": tw, "candle_idx": i, "strength": 2})

        # Three-candle
        if i >= 2:
            c1, c2, c3 = candles[i-2], candles[i-1], candles[i]
            if morning_star(c1, c2, c3):
                events.append({"pattern": "morning_star", "signal": "BULLISH", "candle_idx": i, "strength": 3})
            if evening_star(c1, c2, c3):
                events.append({"pattern": "evening_star", "signal": "BEARISH", "candle_idx": i, "strength": 3})
            if three_white_soldiers(c1, c2, c3):
                events.append({"pattern": "three_white_soldiers", "signal": "BULLISH", "candle_idx": i, "strength": 3})
            if three_black_crows(c1, c2, c3):
                events.append({"pattern": "three_black_crows", "signal": "BEARISH", "candle_idx": i, "strength": 3})
            if three_inside_up(c1, c2, c3):
                events.append({"pattern": "three_inside_up", "signal": "BULLISH", "candle_idx": i, "strength": 3})
            if three_inside_down(c1, c2, c3):
                events.append({"pattern": "three_inside_down", "signal": "BEARISH", "candle_idx": i, "strength": 3})

    return events
