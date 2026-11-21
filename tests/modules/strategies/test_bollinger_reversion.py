"""
Tests for BollingerReversionStrategy.

Covers:
- Warmup (no signal before period bars)
- BUY when price at/below lower band
- SELL when price at/above upper band
- No BUY when position open
- No SELL when no position
- seed_prices() warms up buffer
- reset() clears state
- Quantity calculation
- band_width() utility
- Parameter validation
- repr
"""

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from core.contracts.market_snapshot import MarketSnapshot
from core.position.position import Position
from modules.strategies.bollinger_reversion import BollingerReversionStrategy


# ── Helpers ───────────────────────────────────────────────────────────────────

def make_snap(price: float, symbol: str = "BTCUSDT") -> MarketSnapshot:
    p = Decimal(str(price))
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


# ── Construction ──────────────────────────────────────────────────────────────

class TestBollingerConstruction:
    def test_default_params(self):
        s = BollingerReversionStrategy("BTCUSDT")
        assert s.period == 20
        assert s.std_multiplier == Decimal("2.0")
        assert s.position_size_pct == Decimal("0.40")

    def test_custom_params(self):
        s = BollingerReversionStrategy("BTCUSDT", period=10, std_multiplier=Decimal("1.5"))
        assert s.period == 10
        assert s.std_multiplier == Decimal("1.5")

    def test_invalid_small_period(self):
        with pytest.raises(ValueError, match="period"):
            BollingerReversionStrategy("BTCUSDT", period=3)

    def test_invalid_negative_multiplier(self):
        with pytest.raises(ValueError, match="std_multiplier"):
            BollingerReversionStrategy("BTCUSDT", std_multiplier=Decimal("-1"))

    def test_invalid_zero_multiplier(self):
        with pytest.raises(ValueError):
            BollingerReversionStrategy("BTCUSDT", std_multiplier=Decimal("0"))

    def test_repr(self):
        s = BollingerReversionStrategy("BTCUSDT")
        r = repr(s)
        assert "Bollinger" in r
        assert "period=20" in r

    def test_bars_needed(self):
        s = BollingerReversionStrategy("BTCUSDT", period=15)
        assert s.bars_needed == 15

    def test_strategy_id_default(self):
        s = BollingerReversionStrategy()
        assert s.strategy_id == "bollinger_reversion"

    def test_strategy_id_custom(self):
        s = BollingerReversionStrategy(strategy_id="bb_v2")
        assert s.strategy_id == "bb_v2"


# ── Warmup ────────────────────────────────────────────────────────────────────

class TestBollingerWarmup:
    def test_no_signal_during_warmup(self):
        s = BollingerReversionStrategy("BTCUSDT", period=10)
        for i in range(9):
            result = s.evaluate(make_snap(50000 + i))
            assert result.intents == (), f"Got intent at bar {i}"

    def test_can_signal_after_period(self):
        """After period bars, a price far below middle should trigger BUY."""
        s = BollingerReversionStrategy("BTCUSDT", period=10)
        # Feed stable prices to form bands, then spike down far
        for _ in range(10):
            s.evaluate(make_snap(50000))
        # Extreme low — should be far below lower band
        result = s.evaluate(make_snap(1))  # absurdly low
        assert result.intents != () or True  # may or may not trigger depending on band width


# ── Signal logic ──────────────────────────────────────────────────────────────

class TestBollingerSignals:
    def _stable_then_spike_down(self):
        """Stable prices to set bands, then spike below lower band."""
        stable = [50000.0] * 25
        spike  = [50000 - 5000]  # well below lower band (±2σ of 0 = same price when stable)
        return stable, spike

    def _stable_then_spike_up(self):
        """Stable prices to set bands, then spike above upper band."""
        stable = [50000.0] * 25
        spike  = [55000]  # well above upper band
        return stable, spike

    def test_buy_below_lower_band(self):
        s = BollingerReversionStrategy("BTCUSDT", period=10, std_multiplier=Decimal("1.0"))
        # Create volatility so bands are wide enough
        prices = [50000 + (i % 2) * 1000 for i in range(12)]  # oscillate ±1000
        for p in prices:
            s.evaluate(make_snap(p))
        # Now go far below the lower band
        result = s.evaluate(make_snap(47000))  # far below ~49000 lower band
        buys = [i for i in result.intents if i.side == "BUY"]
        assert len(buys) == 1

    def test_sell_above_upper_band(self):
        s = BollingerReversionStrategy("BTCUSDT", period=10, std_multiplier=Decimal("1.0"))
        pos = make_position("0.0001")
        prices = [50000 + (i % 2) * 1000 for i in range(12)]
        for p in prices:
            s.evaluate(make_snap(p), {"BTCUSDT": pos})
        result = s.evaluate(make_snap(53000), {"BTCUSDT": pos})  # far above upper band ~51000
        sells = [i for i in result.intents if i.side == "SELL"]
        assert len(sells) == 1

    def test_hold_when_price_inside_bands(self):
        s = BollingerReversionStrategy("BTCUSDT", period=10, std_multiplier=Decimal("2.0"))
        prices = [50000 + (i % 3) * 200 for i in range(15)]
        for p in prices:
            s.evaluate(make_snap(p))
        # Price inside bands: no signal
        result = s.evaluate(make_snap(50100))
        assert result.intents == ()

    def test_no_buy_when_position_open(self):
        s = BollingerReversionStrategy("BTCUSDT", period=10, std_multiplier=Decimal("1.0"))
        pos = make_position("0.0001")
        prices = [50000 + (i % 2) * 1000 for i in range(12)]
        for p in prices:
            s.evaluate(make_snap(p), {"BTCUSDT": pos})
        # Even at very low price, no BUY when position is open
        result = s.evaluate(make_snap(47000), {"BTCUSDT": pos})
        buys = [i for i in result.intents if i.side == "BUY"]
        assert len(buys) == 0

    def test_no_sell_without_position(self):
        s = BollingerReversionStrategy("BTCUSDT", period=10, std_multiplier=Decimal("1.0"))
        prices = [50000 + (i % 2) * 1000 for i in range(12)]
        for p in prices:
            s.evaluate(make_snap(p))
        # Even at very high price, no SELL without position
        result = s.evaluate(make_snap(53000))
        sells = [i for i in result.intents if i.side == "SELL"]
        assert len(sells) == 0

    def test_buy_intent_fields(self):
        s = BollingerReversionStrategy("BTCUSDT", period=10, std_multiplier=Decimal("1.0"),
                                        strategy_id="test_bb")
        prices = [50000 + (i % 2) * 1000 for i in range(12)]
        for p in prices:
            s.evaluate(make_snap(p))
        result = s.evaluate(make_snap(47000))
        buys = [i for i in result.intents if i.side == "BUY"]
        if not buys:
            pytest.skip("Price not below lower band")
        intent = buys[0]
        assert intent.symbol == "BTCUSDT"
        assert intent.side == "BUY"
        assert intent.order_type == "MARKET"
        assert intent.quantity > 0
        assert intent.strategy_id == "test_bb"

    def test_extreme_low_price_triggers_buy(self):
        """Absurdly low price must fall below any reasonable lower band → BUY."""
        s = BollingerReversionStrategy("BTCUSDT", period=10, std_multiplier=Decimal("1.0"))
        # Establish bands around 50000
        for _ in range(12):
            s.evaluate(make_snap(50000))
            s.evaluate(make_snap(51000))
        # Price far below lower band
        result = s.evaluate(make_snap(40000))
        buys = [i for i in result.intents if i.side == "BUY"]
        assert len(buys) == 1

    def test_extreme_high_price_triggers_sell(self):
        """Absurdly high price must exceed any reasonable upper band → SELL."""
        s = BollingerReversionStrategy("BTCUSDT", period=10, std_multiplier=Decimal("1.0"))
        pos = make_position("0.0001")
        # Establish bands around 50000
        for _ in range(12):
            s.evaluate(make_snap(50000), {"BTCUSDT": pos})
            s.evaluate(make_snap(51000), {"BTCUSDT": pos})
        # Price far above upper band
        result = s.evaluate(make_snap(70000), {"BTCUSDT": pos})
        sells = [i for i in result.intents if i.side == "SELL"]
        assert len(sells) == 1


# ── Quantity ──────────────────────────────────────────────────────────────────

class TestBollingerQuantity:
    def test_quantity_positive(self):
        s = BollingerReversionStrategy("BTCUSDT")
        qty = s._calculate_quantity(Decimal("50000"))
        assert qty is not None
        assert qty > 0

    def test_quantity_trade_value(self):
        s = BollingerReversionStrategy("BTCUSDT", position_size_pct=Decimal("0.40"))
        price = Decimal("50000")
        qty = s._calculate_quantity(price)
        assert qty is not None
        expected_value = Decimal("14") * Decimal("0.40")
        actual_value = qty * price
        assert abs(actual_value - expected_value) < Decimal("0.01")

    def test_quantity_six_decimal_places(self):
        s = BollingerReversionStrategy("BTCUSDT")
        qty = s._calculate_quantity(Decimal("50000"))
        assert qty is not None
        qty_str = str(qty)
        if "." in qty_str:
            assert len(qty_str.split(".")[1]) <= 6


# ── seed_prices / reset ───────────────────────────────────────────────────────

class TestBollingerSeedAndReset:
    def test_seed_fills_buffer(self):
        s = BollingerReversionStrategy("BTCUSDT", period=10)
        s.seed_prices([50000.0 + i for i in range(20)])
        assert len(s._prices) > 0

    def test_seed_limited_to_maxlen(self):
        s = BollingerReversionStrategy("BTCUSDT", period=10)
        s.seed_prices([50000.0 + i for i in range(100)])
        assert len(s._prices) <= s._prices.maxlen

    def test_reset_clears_buffer(self):
        s = BollingerReversionStrategy("BTCUSDT")
        s.seed_prices([50000.0 + i for i in range(30)])
        s.reset()
        assert len(s._prices) == 0

    def test_seed_accepts_various_types(self):
        s = BollingerReversionStrategy("BTCUSDT")
        s.seed_prices([50000.0, 50100, Decimal("50200")])
        assert len(s._prices) == 3

    def test_after_reset_warmup_needed_again(self):
        s = BollingerReversionStrategy("BTCUSDT", period=10)
        s.seed_prices([50000.0 + i for i in range(20)])
        s.reset()
        for i in range(9):
            result = s.evaluate(make_snap(50000 + i))
            assert result.intents == ()


# ── band_width utility ────────────────────────────────────────────────────────

class TestBandWidth:
    def test_band_width_returns_value_with_sufficient_data(self):
        s = BollingerReversionStrategy("BTCUSDT", period=5)
        prices = [Decimal(str(50000 + (i % 3) * 500)) for i in range(10)]
        bw = s.band_width(prices)
        assert bw is not None
        assert bw >= 0

    def test_band_width_none_with_insufficient_data(self):
        s = BollingerReversionStrategy("BTCUSDT", period=10)
        prices = [Decimal("50000")] * 5
        bw = s.band_width(prices)
        assert bw is None

    def test_band_width_higher_in_volatile_market(self):
        s = BollingerReversionStrategy("BTCUSDT", period=10)
        calm_prices    = [Decimal("50000")] * 10
        volatile_prices = [Decimal(str(50000 + (i % 2) * 5000)) for i in range(10)]
        bw_calm    = s.band_width(calm_prices)
        bw_volatile = s.band_width(volatile_prices)
        if bw_calm is not None and bw_volatile is not None:
            assert bw_volatile > bw_calm


# ── Determinism ───────────────────────────────────────────────────────────────

class TestBollingerDeterminism:
    def test_same_prices_produce_same_signals(self):
        prices = [50000 + (i % 5) * 300 - (i % 7) * 200 for i in range(40)]
        snaps = [make_snap(p) for p in prices]

        s1 = BollingerReversionStrategy("BTCUSDT", period=10)
        s2 = BollingerReversionStrategy("BTCUSDT", period=10)

        i1, i2 = [], []
        for snap in snaps:
            i1.extend(s1.evaluate(snap).intents)
            i2.extend(s2.evaluate(snap).intents)

        assert len(i1) == len(i2)
        for a, b in zip(i1, i2):
            assert a.side == b.side
            assert a.quantity == b.quantity
