"""
Tests for MACDCrossoverStrategy.

Covers:
- Warmup period (no signals before enough data)
- Bullish crossover → BUY
- Bearish crossover → SELL  
- No double-buy (ignores BUY when position open)
- No double-sell (ignores SELL when no position)
- seed_prices() warms up correctly
- reset() clears all state
- Quantity calculation
- Parameter validation
- Strategy ID propagation
- repr
"""

import math
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from core.contracts.market_snapshot import MarketSnapshot
from core.position.position import Position
from modules.strategies.macd_crossover import MACDCrossoverStrategy


# ── Helpers ───────────────────────────────────────────────────────────────────

def make_snap(price: float, symbol: str = "BTCUSDT") -> MarketSnapshot:
    p = Decimal(str(max(1, price)))
    return MarketSnapshot(
        symbol=symbol,
        timestamp=datetime.now(timezone.utc),
        last_trade_price=p,
        open_price=p,
        high_price=p,
        low_price=p,
        close_price=p,
        volume_24h=Decimal("100"),
    )


def make_position(qty: str = "0.0001") -> Position:
    return Position(
        symbol="BTCUSDT",
        quantity=Decimal(qty),
        avg_price=Decimal("50000"),
    )


def oscillating_prices(n: int = 100, base: float = 50000.0) -> list:
    """Sinusoidal prices that generate real MACD crossovers."""
    return [base + 3000 * math.sin(i * 0.5) + 1500 * math.sin(i * 0.3)
            for i in range(n)]


def feed_all(strategy, prices, positions=None):
    """Feed all prices, return list of (side, qty) for all intents generated."""
    results = []
    for p in prices:
        result = strategy.evaluate(make_snap(p), positions)
        for intent in result.intents:
            results.append((intent.side, intent.quantity))
    return results


# ── Construction ──────────────────────────────────────────────────────────────

class TestMACDConstruction:
    def test_default_params(self):
        s = MACDCrossoverStrategy("BTCUSDT")
        assert s.fast_period == 12
        assert s.slow_period == 26
        assert s.signal_period == 9
        assert s.position_size_pct == Decimal("0.40")

    def test_custom_params(self):
        s = MACDCrossoverStrategy("BTCUSDT", fast_period=8, slow_period=21, signal_period=5)
        assert s.fast_period == 8
        assert s.slow_period == 21
        assert s.signal_period == 5

    def test_invalid_fast_ge_slow(self):
        with pytest.raises(ValueError, match="fast_period"):
            MACDCrossoverStrategy("BTCUSDT", fast_period=26, slow_period=12)

    def test_invalid_fast_eq_slow(self):
        with pytest.raises(ValueError):
            MACDCrossoverStrategy("BTCUSDT", fast_period=20, slow_period=20)

    def test_invalid_small_period(self):
        with pytest.raises(ValueError):
            MACDCrossoverStrategy("BTCUSDT", fast_period=1, slow_period=5)

    def test_repr(self):
        s = MACDCrossoverStrategy("BTCUSDT")
        r = repr(s)
        assert "MACD" in r
        assert "fast=12" in r

    def test_bars_needed(self):
        s = MACDCrossoverStrategy("BTCUSDT", fast_period=5, slow_period=10, signal_period=3)
        assert s.bars_needed == 13

    def test_strategy_id_default(self):
        s = MACDCrossoverStrategy()
        assert s.strategy_id == "macd_crossover"

    def test_strategy_id_custom(self):
        s = MACDCrossoverStrategy(strategy_id="my_macd")
        assert s.strategy_id == "my_macd"


# ── Warmup ────────────────────────────────────────────────────────────────────

class TestMACDWarmup:
    def test_no_signal_before_bars_needed(self):
        """No intents for the first bars_needed-1 bars."""
        s = MACDCrossoverStrategy("BTCUSDT", fast_period=5, slow_period=10, signal_period=3)
        required = s.bars_needed  # 13
        prices = [50000 + i * 10 for i in range(required - 1)]
        for i, p in enumerate(prices):
            result = s.evaluate(make_snap(p))
            assert result.intents == (), f"Got intent at bar {i} (before warmup complete)"

    def test_empty_intents_returned_as_tuple(self):
        """StrategyResult.intents is a tuple."""
        s = MACDCrossoverStrategy("BTCUSDT")
        result = s.evaluate(make_snap(50000))
        assert result.intents == ()


# ── Signal generation ─────────────────────────────────────────────────────────

class TestMACDSignals:
    def test_buy_signal_generated_on_oscillating_prices(self):
        """Oscillating prices create real MACD crossovers → BUY signals."""
        s = MACDCrossoverStrategy("BTCUSDT")
        prices = oscillating_prices(100)
        signals = feed_all(s, prices)
        buys = [s for s, _ in signals if s == "BUY"]
        assert len(buys) >= 1, "Expected at least one BUY on oscillating prices"

    def test_sell_signal_generated_with_position(self):
        """With a position open, bearish crossovers generate SELL signals."""
        s = MACDCrossoverStrategy("BTCUSDT")
        pos = make_position("0.0001")
        prices = oscillating_prices(100)
        signals = []
        for p in prices:
            r = s.evaluate(make_snap(p), {"BTCUSDT": pos})
            for intent in r.intents:
                signals.append(intent.side)
        sells = [s for s in signals if s == "SELL"]
        assert len(sells) >= 1, "Expected at least one SELL on oscillating prices with position"

    def test_no_buy_when_already_in_position(self):
        """BUY intents are suppressed when position is already open."""
        s = MACDCrossoverStrategy("BTCUSDT")
        pos = make_position("0.0001")
        prices = oscillating_prices(100)
        signals = feed_all(s, prices, positions={"BTCUSDT": pos})
        buys = [side for side, _ in signals if side == "BUY"]
        assert len(buys) == 0, "Should not BUY when already in position"

    def test_no_sell_without_position(self):
        """SELL intents are suppressed when no position is open."""
        s = MACDCrossoverStrategy("BTCUSDT")
        prices = oscillating_prices(100)
        signals = feed_all(s, prices, positions={})
        sells = [side for side, _ in signals if side == "SELL"]
        assert len(sells) == 0, "Should not SELL without an open position"

    def test_buy_intent_correct_fields(self):
        """BUY intent has correct symbol, side, order_type, strategy_id."""
        s = MACDCrossoverStrategy("BTCUSDT", strategy_id="test_macd")
        prices = oscillating_prices(100)
        buy_intent = None
        for p in prices:
            result = s.evaluate(make_snap(p))
            buys = [i for i in result.intents if i.side == "BUY"]
            if buys:
                buy_intent = buys[0]
                break
        assert buy_intent is not None, "Expected at least one BUY intent"
        assert buy_intent.symbol == "BTCUSDT"
        assert buy_intent.side == "BUY"
        assert buy_intent.order_type == "MARKET"
        assert buy_intent.quantity > 0
        assert buy_intent.strategy_id == "test_macd"

    def test_market_orders_have_no_price(self):
        """MARKET orders must not carry a price field (TradeIntent validation)."""
        s = MACDCrossoverStrategy("BTCUSDT")
        prices = oscillating_prices(100)
        for p in prices:
            result = s.evaluate(make_snap(p))
            for intent in result.intents:
                assert intent.price is None, "MARKET orders must not have a price"


# ── Quantity calculation ──────────────────────────────────────────────────────

class TestMACDQuantity:
    def test_quantity_is_positive(self):
        s = MACDCrossoverStrategy("BTCUSDT", position_size_pct=Decimal("0.40"))
        qty = s._calculate_quantity(Decimal("50000"))
        assert qty is not None
        assert qty > 0

    def test_quantity_respects_position_size(self):
        s = MACDCrossoverStrategy("BTCUSDT", position_size_pct=Decimal("0.40"))
        price = Decimal("50000")
        qty = s._calculate_quantity(price)
        assert qty is not None
        trade_value = qty * price
        expected = Decimal("14") * Decimal("0.40")
        assert abs(trade_value - expected) < Decimal("0.01")

    def test_quantity_six_decimal_precision(self):
        s = MACDCrossoverStrategy()
        qty = s._calculate_quantity(Decimal("50000"))
        assert qty is not None
        qty_str = str(qty)
        if "." in qty_str:
            assert len(qty_str.split(".")[1]) <= 6


# ── seed_prices / reset ───────────────────────────────────────────────────────

class TestMACDSeedAndReset:
    def test_seed_prices_fills_buffer(self):
        s = MACDCrossoverStrategy("BTCUSDT")
        prices = [float(50000 + i * 10) for i in range(50)]
        s.seed_prices(prices)
        assert len(s._prices) > 0

    def test_seed_prices_limited_to_maxlen(self):
        s = MACDCrossoverStrategy("BTCUSDT")
        prices = [float(50000 + i) for i in range(200)]
        s.seed_prices(prices)
        assert len(s._prices) <= s._prices.maxlen

    def test_reset_clears_buffer(self):
        s = MACDCrossoverStrategy("BTCUSDT")
        s.seed_prices([float(50000 + i * 10) for i in range(50)])
        assert len(s._prices) > 0
        s.reset()
        assert len(s._prices) == 0

    def test_reset_clears_prev_diff(self):
        s = MACDCrossoverStrategy("BTCUSDT")
        s._prev_diff = Decimal("10")
        s.reset()
        assert s._prev_diff is None

    def test_no_signals_before_full_warmup_after_reset(self):
        s = MACDCrossoverStrategy("BTCUSDT", fast_period=5, slow_period=10, signal_period=3)
        s.seed_prices([float(50000 + i * 10) for i in range(50)])
        s.reset()
        required = s.bars_needed  # 13
        for i in range(required - 1):
            result = s.evaluate(make_snap(50000 + i * 10))
            assert result.intents == (), f"Got intent at bar {i} after reset"

    def test_seed_then_evaluate_sets_prev_diff(self):
        """After seeding, prev_diff should be set from historical data."""
        s = MACDCrossoverStrategy("BTCUSDT")
        prices = [float(50000 + i * 10) for i in range(60)]
        s.seed_prices(prices)
        assert s._prev_diff is not None

    def test_seed_prices_accepts_mixed_types(self):
        s = MACDCrossoverStrategy("BTCUSDT")
        prices = [50000.0, 50100, Decimal("50200"), 50300.5]
        s.seed_prices(prices)
        assert len(s._prices) == 4


# ── Determinism ───────────────────────────────────────────────────────────────

class TestMACDDeterminism:
    def test_same_prices_same_signals(self):
        prices = oscillating_prices(80)

        s1 = MACDCrossoverStrategy("BTCUSDT")
        s2 = MACDCrossoverStrategy("BTCUSDT")

        intents1 = feed_all(s1, prices)
        intents2 = feed_all(s2, prices)

        assert len(intents1) == len(intents2)
        for (side1, qty1), (side2, qty2) in zip(intents1, intents2):
            assert side1 == side2
            assert qty1 == qty2
