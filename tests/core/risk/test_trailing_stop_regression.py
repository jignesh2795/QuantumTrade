"""
test_trailing_stop_regression.py — Regression tests for TrailingStopManager.

These tests encode the ORIGINAL trailing-stop behavior from paper_trade.py
(PaperTradingSession._check_trailing_stop, v1.4.x) to prove the extracted
core/risk/trailing_stop.py manager preserves it:

  1. No position -> peak cleared, no intent
  2. Flat first evaluation -> no peak commit, no intent (parity with original)
  3. Rising price updates the peak (ratchet)
  4. New peak -> later drawdown measured from the new peak
  5. Falling price below threshold -> no trigger
  6. Exact threshold crossing -> triggers (>= semantics, same as original)
  7. Triggered intent: SELL MARKET, full position quantity, "<strategy>_TRAIL" id
  8. Closed position -> peak reset; new BUY re-seeds
  9. Multiple symbols tracked independently
  10. Decimal precision preserved across repeated evaluations
"""

from decimal import Decimal
from datetime import datetime, timezone

from core.contracts.market_snapshot import MarketSnapshot
from core.position.position import Position
from core.risk.trailing_stop import TrailingStopManager


def _snap(price, symbol: str = "BTCUSDT") -> MarketSnapshot:
    return MarketSnapshot(
        symbol=symbol,
        timestamp=datetime.now(timezone.utc),
        last_trade_price=Decimal(str(price)),
        bid_price=Decimal(str(price)) - Decimal("0.1"),
        ask_price=Decimal(str(price)) + Decimal("0.1"),
    )


def _pos(qty=Decimal("1.0"), avg=Decimal("100.0")):
    return Position(symbol="BTCUSDT", quantity=qty, avg_price=avg)


class TestTrailingStopRegression:
    def test_no_position_clears_peak(self):
        mgr = TrailingStopManager(trailing_stop_pct=5.0)
        mgr.update_peak_on_buy("BTCUSDT", Decimal("100"))
        intent = mgr.check_trailing_stop(_snap(90), None)
        assert intent is None
        assert mgr.get_peak("BTCUSDT") is None

    def test_flat_first_evaluation_no_store_no_trigger(self):
        # Parity: the original paper_trade.py also does not commit a peak on a
        # flat first evaluation (get() default is never stored) — the peak is
        # committed at BUY time via update_peak_on_buy(), so a flat tick leaves
        # the peak unset and never triggers.
        mgr = TrailingStopManager(trailing_stop_pct=5.0)
        intent = mgr.check_trailing_stop(_snap(100), _pos())
        assert intent is None
        assert mgr.get_peak("BTCUSDT") is None

    def test_rising_price_updates_peak(self):
        mgr = TrailingStopManager(trailing_stop_pct=5.0)
        mgr.update_peak_on_buy("BTCUSDT", Decimal("100"))
        intent = mgr.check_trailing_stop(_snap(105), _pos())
        assert intent is None
        assert mgr.get_peak("BTCUSDT") == Decimal("105")

    def test_drawdown_measured_from_new_peak(self):
        mgr = TrailingStopManager(trailing_stop_pct=5.0)
        mgr.update_peak_on_buy("BTCUSDT", Decimal("100"))
        mgr.check_trailing_stop(_snap(110), _pos())
        assert mgr.get_peak("BTCUSDT") == Decimal("110")
        # 110 -> 105 is a 4.55% drop: no trigger
        assert mgr.check_trailing_stop(_snap(105), _pos()) is None
        # 110 -> 104 is a 5.45% drop: trigger
        assert mgr.check_trailing_stop(_snap(104), _pos()) is not None

    def test_falling_below_threshold_no_trigger(self):
        mgr = TrailingStopManager(trailing_stop_pct=5.0)
        mgr.update_peak_on_buy("BTCUSDT", Decimal("100"))
        assert mgr.check_trailing_stop(_snap(96), _pos()) is None
        assert mgr.check_trailing_stop(_snap(95.5), _pos()) is None

    def test_exact_threshold_triggers(self):
        mgr = TrailingStopManager(trailing_stop_pct=5.0)
        mgr.update_peak_on_buy("BTCUSDT", Decimal("100"))
        intent = mgr.check_trailing_stop(_snap(95), _pos())
        assert intent is not None  # exactly 5.00% drop == original >= semantics

    def test_triggered_intent_shape(self):
        mgr = TrailingStopManager(trailing_stop_pct=5.0)
        mgr.update_peak_on_buy("BTCUSDT", Decimal("100"))
        intent = mgr.check_trailing_stop(_snap(90), _pos(qty=Decimal("0.25")), strategy_id="vwap")
        assert intent is not None
        assert intent.side == "SELL"
        assert intent.order_type == "MARKET"
        assert intent.quantity == Decimal("0.25")
        assert intent.symbol == "BTCUSDT"
        assert intent.strategy_id == "vwap_TRAIL"

    def test_close_reset_clears_peak(self):
        mgr = TrailingStopManager(trailing_stop_pct=5.0)
        mgr.update_peak_on_buy("BTCUSDT", Decimal("100"))
        closed = _pos().close(Decimal("100"))
        assert mgr.check_trailing_stop(_snap(90), closed) is None
        assert mgr.get_peak("BTCUSDT") is None
        # A fresh BUY re-seeds the peak (as the service does on a new fill)
        mgr.update_peak_on_buy("BTCUSDT", Decimal("99"))
        assert mgr.get_peak("BTCUSDT") == Decimal("99")
        assert mgr.check_trailing_stop(_snap(95), _pos()) is None

    def test_multiple_symbols_independent_peaks(self):
        mgr = TrailingStopManager(trailing_stop_pct=5.0)
        mgr.update_peak_on_buy("BTCUSDT", Decimal("100"))
        mgr.update_peak_on_buy("ETHUSDT", Decimal("2000"))
        pos = Position(symbol="BTCUSDT", quantity=Decimal("1"), avg_price=Decimal("100"))
        assert mgr.check_trailing_stop(_snap(92), pos) is not None
        # The peak is only cleared once the position is seen closed
        # (parity with the original, which popped the peak after the SELL fill)
        assert mgr.get_peak("BTCUSDT") == Decimal("100")
        assert mgr.get_peak("ETHUSDT") == Decimal("2000")
        # ETHUSDT peak is unaffected by the BTCUSDT trigger
        eth = Position(symbol="ETHUSDT", quantity=Decimal("1"), avg_price=Decimal("2000"))
        assert mgr.check_trailing_stop(_snap(1990, "ETHUSDT"), eth) is None
        # Once the position is closed the peak is cleared for that symbol only
        closed = pos.close(Decimal("92"))
        assert mgr.check_trailing_stop(_snap(92), closed) is None
        assert mgr.get_peak("BTCUSDT") is None
        assert mgr.get_peak("ETHUSDT") == Decimal("2000")

    def test_decimal_precision_and_repeated_evaluation(self):
        mgr = TrailingStopManager(trailing_stop_pct=Decimal("0.01"))
        mgr.update_peak_on_buy("BTCUSDT", Decimal("100.00000001"))
        # 0.01% drop on a fractional peak: 100.00000001 -> 99.99000000
        assert mgr.check_trailing_stop(_snap("99.99000001"), _pos()) is None
        intent = mgr.check_trailing_stop(_snap("99.99000000"), _pos())
        assert intent is not None
        # Idempotent: another evaluation while position still open re-triggers
        intent2 = mgr.check_trailing_stop(_snap("99.99"), _pos())
        assert intent2 is not None
