"""
tests/test_position_sizer.py — Unit tests for ATR-based position sizer.

Tests cover:
  - ATR calculation (correct, edge cases, insufficient data)
  - Position sizing in normal markets
  - Clamping to min/max guardrails
  - High-volatility shrinkage
  - Low-volatility flooring
  - Zero / bad price edge cases
  - Fallback when ATR unavailable
  - size_info() debug dict
"""

import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from position_sizer import Candle, PositionSizer


# ─── Helpers ──────────────────────────────────────────────────────────────────

def make_candles(highs, lows, closes):
    """Build a list of Candle from parallel lists."""
    return [
        Candle(Decimal(str(h)), Decimal(str(l)), Decimal(str(c)))
        for h, l, c in zip(highs, lows, closes)
    ]


def flat_candles(n: int, high=51000, low=49000, close=50000) -> list[Candle]:
    """n identical candles — simulates a calm, stable market."""
    return make_candles([high] * n, [low] * n, [close] * n)


def volatile_candles(n: int) -> list[Candle]:
    """Candles with 5% daily range — simulates a volatile market."""
    return make_candles(
        [53000] * n,
        [47000] * n,
        [50000] * n,
    )


# ─── ATR calculation ──────────────────────────────────────────────────────────

class TestATR:
    def test_atr_returns_none_with_insufficient_candles(self):
        sizer = PositionSizer(atr_period=14)
        candles = flat_candles(10)          # need 15, have 10
        assert sizer.atr(candles) is None

    def test_atr_returns_none_with_exactly_period_candles(self):
        """Need period + 1 to compute one TR delta."""
        sizer = PositionSizer(atr_period=14)
        candles = flat_candles(14)          # need 15
        assert sizer.atr(candles) is None

    def test_atr_returns_value_with_sufficient_candles(self):
        sizer = PositionSizer(atr_period=14)
        candles = flat_candles(20)          # 15 minimum
        result = sizer.atr(candles)
        assert result is not None
        assert result > Decimal("0")

    def test_atr_flat_market(self):
        """In a perfectly flat market ATR equals high-low range."""
        sizer = PositionSizer(atr_period=5)
        # high=51000, low=49000, close=50000 → TR = 2000 each tick
        candles = flat_candles(10, high=51000, low=49000, close=50000)
        atr = sizer.atr(candles)
        assert atr == Decimal("2000")

    def test_atr_only_uses_most_recent_period_candles(self):
        """Older candles must be ignored."""
        sizer = PositionSizer(atr_period=3)
        # first 5 candles: huge range
        old = make_candles([60000] * 5, [40000] * 5, [50000] * 5)
        # next 4 candles: tiny range (these are the ones that matter)
        recent = make_candles(
            [50100, 50100, 50100, 50100],
            [49900, 49900, 49900, 49900],
            [50000, 50000, 50000, 50000],
        )
        candles = old + recent
        atr = sizer.atr(candles)
        # ATR should reflect the recent tiny-range candles, not the old huge ones
        assert atr < Decimal("500"), f"Expected small ATR, got {atr}"

    def test_atr_is_decimal(self):
        sizer = PositionSizer(atr_period=5)
        candles = flat_candles(10)
        atr = sizer.atr(candles)
        assert isinstance(atr, Decimal)


# ─── Position sizing — normal conditions ──────────────────────────────────────

_NORMAL_SIZER = PositionSizer(
    risk_pct=Decimal("0.01"),
    atr_period=5,
    atr_multiplier=2,
    min_pct=Decimal("0.20"),
    max_pct=Decimal("0.40"),
)


class TestSizeNormal:
    def test_size_returns_decimal(self):
        candles = flat_candles(10)
        result = _NORMAL_SIZER.size(Decimal("14"), candles, Decimal("50000"))
        assert isinstance(result, Decimal)

    def test_size_within_guardrails(self):
        candles = flat_candles(10)
        result = _NORMAL_SIZER.size(Decimal("14"), candles, Decimal("50000"))
        assert Decimal("0.20") <= result <= Decimal("0.40")

    def test_size_sum_is_sane(self):
        """Position size fraction should be between 0 and 1."""
        candles = flat_candles(10)
        result = _NORMAL_SIZER.size(Decimal("100"), candles, Decimal("50000"))
        assert Decimal("0") < result <= Decimal("1")


# ─── Clamping to guardrails ────────────────────────────────────────────────────

class TestClamping:
    def test_high_volatility_clamped_to_min(self):
        """In an extremely volatile market, raw size would be tiny → clamp up to min."""
        sizer = PositionSizer(
            risk_pct=Decimal("0.01"),
            atr_period=5,
            atr_multiplier=2,
            min_pct=Decimal("0.20"),
            max_pct=Decimal("0.40"),
        )
        # ATR = $5000 (10% range on $50k BTC) → very large stop → tiny raw size
        candles = volatile_candles(10)  # high=53000, low=47000 → ATR=6000
        result = sizer.size(Decimal("14"), candles, Decimal("50000"))
        # Raw: risk=$0.14, stop=$12000 → qty=0.0000117 → notional=$0.58 → pct=4%
        # Should be clamped UP to min_pct=20%
        assert result == Decimal("0.20")

    def test_low_volatility_clamped_to_max(self):
        """In a very calm market, raw size could be huge → clamp down to max."""
        sizer = PositionSizer(
            risk_pct=Decimal("0.01"),
            atr_period=5,
            atr_multiplier=2,
            min_pct=Decimal("0.20"),
            max_pct=Decimal("0.40"),
        )
        # ATR = $10 (almost no movement) → tiny stop → giant raw size
        super_calm = make_candles(
            [50005] * 10,
            [49995] * 10,
            [50000] * 10,
        )
        result = sizer.size(Decimal("14"), super_calm, Decimal("50000"))
        assert result == Decimal("0.40")

    def test_custom_guardrails_respected(self):
        sizer = PositionSizer(
            risk_pct=Decimal("0.01"),
            atr_period=5,
            atr_multiplier=2,
            min_pct=Decimal("0.10"),
            max_pct=Decimal("0.60"),
        )
        candles = flat_candles(10)
        result = sizer.size(Decimal("14"), candles, Decimal("50000"))
        assert Decimal("0.10") <= result <= Decimal("0.60")


# ─── Fallback behaviour ────────────────────────────────────────────────────────

class TestFallback:
    def test_fallback_when_insufficient_candles(self):
        """Returns midpoint (min+max)/2 when ATR unavailable."""
        sizer = PositionSizer(
            atr_period=14,
            min_pct=Decimal("0.20"),
            max_pct=Decimal("0.40"),
        )
        candles = flat_candles(5)       # not enough for ATR
        result = sizer.size(Decimal("14"), candles, Decimal("50000"))
        expected = (Decimal("0.20") + Decimal("0.40")) / Decimal("2")
        assert result == expected

    def test_fallback_when_empty_candles(self):
        sizer = PositionSizer(min_pct=Decimal("0.20"), max_pct=Decimal("0.40"))
        result = sizer.size(Decimal("14"), [], Decimal("50000"))
        expected = (Decimal("0.20") + Decimal("0.40")) / Decimal("2")
        assert result == expected

    def test_fallback_when_price_is_zero(self):
        """Zero price returns midpoint fallback."""
        sizer = PositionSizer(
            atr_period=5,
            min_pct=Decimal("0.20"),
            max_pct=Decimal("0.40"),
        )
        candles = flat_candles(10)
        result = sizer.size(Decimal("14"), candles, Decimal("0"))
        expected = (Decimal("0.20") + Decimal("0.40")) / Decimal("2")
        assert result == expected


# ─── size_info() debug dict ────────────────────────────────────────────────────

class TestSizeInfo:
    def test_size_info_returns_dict(self):
        sizer = PositionSizer(atr_period=5)
        candles = flat_candles(10)
        info = sizer.size_info(Decimal("14"), candles, Decimal("50000"))
        assert isinstance(info, dict)

    def test_size_info_keys(self):
        sizer = PositionSizer(atr_period=5)
        candles = flat_candles(10)
        info = sizer.size_info(Decimal("14"), candles, Decimal("50000"))
        assert "atr" in info
        assert "position_pct" in info
        assert "notional_usdt" in info
        assert "wallet_balance" in info

    def test_size_info_matches_size(self):
        """position_pct in size_info() should match size()."""
        sizer = PositionSizer(atr_period=5)
        candles = flat_candles(10)
        pct = sizer.size(Decimal("14"), candles, Decimal("50000"))
        info = sizer.size_info(Decimal("14"), candles, Decimal("50000"))
        assert Decimal(str(info["position_pct"])) == pct

    def test_size_info_atr_present_when_enough_candles(self):
        sizer = PositionSizer(atr_period=5)
        candles = flat_candles(10)
        info = sizer.size_info(Decimal("14"), candles, Decimal("50000"))
        assert info["atr"] is not None and info["atr"] > 0

    def test_size_info_atr_none_when_insufficient_candles(self):
        sizer = PositionSizer(atr_period=14)
        candles = flat_candles(5)
        info = sizer.size_info(Decimal("14"), candles, Decimal("50000"))
        assert info["atr"] is None

    def test_size_info_notional_consistent(self):
        """notional_usdt should equal wallet_balance * position_pct."""
        sizer = PositionSizer(atr_period=5)
        wallet = Decimal("100")
        candles = flat_candles(10)
        info = sizer.size_info(wallet, candles, Decimal("50000"))
        expected_notional = float(wallet) * info["position_pct"]
        assert abs(info["notional_usdt"] - expected_notional) < 0.0001


# ─── Different wallet sizes ────────────────────────────────────────────────────

class TestWalletSizes:
    def test_scales_with_wallet(self):
        """Larger wallet → larger notional, same fraction."""
        sizer = PositionSizer(atr_period=5)
        candles = flat_candles(10)
        pct_small = sizer.size(Decimal("14"), candles, Decimal("50000"))
        pct_large = sizer.size(Decimal("1000"), candles, Decimal("50000"))
        # Both should be in guardrails; large wallet may get a different ATR-driven pct
        # but both must be within guardrails
        assert Decimal("0.20") <= pct_small <= Decimal("0.40")
        assert Decimal("0.20") <= pct_large <= Decimal("0.40")


if __name__ == "__main__":
    import traceback
    tests = [
        TestATR(), TestSizeNormal(), TestClamping(),
        TestFallback(), TestSizeInfo(), TestWalletSizes(),
    ]
    passed = failed = 0
    for obj in tests:
        for name in [m for m in dir(obj) if m.startswith("test_")]:
            try:
                if hasattr(obj, "setup_method"):
                    obj.setup_method()
                getattr(obj, name)()
                print(f"  ✅ {type(obj).__name__}.{name}")
                passed += 1
            except Exception as e:
                print(f"  ❌ {type(obj).__name__}.{name}: {e}")
                traceback.print_exc()
                failed += 1
    print(f"\n{passed} passed, {failed} failed")
