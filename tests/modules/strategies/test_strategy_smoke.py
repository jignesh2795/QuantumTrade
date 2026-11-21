"""
test_strategy_smoke.py — Smoke test for all 17 strategy classes (v1.5.1 gap).

For every distinct strategy variant from compare_strategies.build_strategies:
    - seed_prices() accepts a price history without raising
    - evaluate() returns a StrategyResult
    - Every generated intent satisfies TradeIntent invariants
      (positive quantity, matching symbol, price/order_type consistency)
"""

from datetime import datetime, timezone
from decimal import Decimal

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from compare_strategies import build_strategies

PRICE_HISTORY = [100.0 + (i % 40) * 0.5 for i in range(300)]


def _snapshot(price: str = "120.0"):
    p = Decimal(price)
    return MarketSnapshot(
        symbol="BTCUSDT",
        timestamp=datetime.now(timezone.utc),
        last_trade_price=p,
        bid_price=p - Decimal("0.1"),
        ask_price=p + Decimal("0.1"),
        open_price=p,
        high_price=p + Decimal("1.0"),
        low_price=p - Decimal("1.0"),
        close_price=p,
    )


def _all_strategies():
    """Every strategy variant: compare_strategies set + DCA + MicroGrid."""
    bots = list(build_strategies("BTCUSDT"))
    from modules.strategies.dca_strategy import DCAStrategy
    from modules.strategies.grid_strategy import MicroGridStrategy
    bots.append(DCAStrategy(
        symbol="BTCUSDT", buy_interval=24, profit_pct=Decimal("2.0"),
        position_size_pct=Decimal("0.50"), strategy_id="DCA_24_2.0",
    ))
    bots.append(MicroGridStrategy(
        symbol="BTCUSDT", grid_pct=Decimal("1.0"),
        position_size_pct=Decimal("0.50"), strategy_id="GRID_1.0",
    ))
    return bots


class TestStrategySmoke:
    """Every strategy variant evaluates cleanly and yields valid intents."""

    def test_all_strategy_variants_seed_and_evaluate(self) -> None:
        bots = _all_strategies()
        assert len(bots) >= 27, f"expected 29 variants, got {len(bots)}"

        for strategy in bots:
            if hasattr(strategy, "seed_prices"):  # NoTradeStrategy is stateless
                strategy.seed_prices(PRICE_HISTORY)
            result = strategy.evaluate(_snapshot())
            assert isinstance(result, StrategyResult), type(result).__name__
            for intent in result.intents:
                assert isinstance(intent, TradeIntent)
                assert intent.symbol == "BTCUSDT"
                assert intent.quantity > 0
                assert intent.strategy_id  # non-empty
                if intent.order_type == "LIMIT":
                    assert intent.price is not None and intent.price > 0
                else:
                    assert intent.price is None

    def test_each_distinct_strategy_class_represented(self) -> None:
        """All 17 strategy families (incl. no_trade, DCA, MicroGrid)."""
        classes = {type(b).__name__ for b in _all_strategies()}
        expected_families = {
            "SMACrossoverStrategy", "EMACrossoverStrategy", "HMACrossoverStrategy",
            "MACDCrossoverStrategy", "RSIReversionStrategy",
            "BollingerReversionStrategy", "SupertrendStrategy",
            "VWAPReversionStrategy", "ZScoreMeanReversionStrategy",
            "StochasticStrategy", "CCIStrategy", "DonchianBreakoutStrategy",
            "CandlestickPatternStrategy", "ChartPatternStrategy",
            "DCAStrategy", "MicroGridStrategy", "NoTradeStrategy",
        }
        missing = expected_families - classes
        assert not missing, f"missing strategy families: {missing}"