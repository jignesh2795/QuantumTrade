"""
test_paper_session.py — Offline tick simulation for PaperTradingSession.

Verifies that the paper session drives the trading pipeline exclusively
through TradingEngineService.process_snapshot (v1.5.1 consolidation):

    - BUY intent → fill → wallet debited → position opened
    - SELL intent → fill → proceeds credited → position closed
    - Trailing stop force-close without a strategy SELL signal

v1.6 Step 6: ticks are driven through session.tick(), which forwards to
the shared BotSession pipeline.
"""

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import tempfile

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.strategy.strategy import Strategy
import paper_trade


class FixedIntentStrategy(Strategy):
    """Strategy that emits a scripted intent on each tick, then silence."""

    def __init__(self, intents):
        self._intents = list(intents)
        self.intents_emitted = 0
        self.strategy_id = "fixed"

    def evaluate(self, snapshot, positions=None):
        idx = min(self.intents_emitted, len(self._intents) - 1)
        self.intents_emitted += 1
        if idx < len(self._intents) and self._intents[idx] is not None:
            return StrategyResult(intents=[self._intents[idx]])
        return StrategyResult(intents=[])

    def seed_prices(self, prices: list) -> None:
        pass


class TestPaperSessionPipeline:

    def _make_session(self, strategy, trailing_stop_pct=None):
        """Paper session with an isolated temp DB and no notifier/regime/ATR."""
        tmp = tempfile.mkdtemp()
        db_path = Path(tmp) / "paper_state.db"
        paper_trade.PAPER_DB_PATH = db_path
        session = paper_trade.PaperTradingSession(
            strategy=strategy,
            symbol="BTCUSDT",
            initial_balance=Decimal("100.0"),
            atr_sizing=False,
            trailing_stop_pct=trailing_stop_pct,
            max_snapshot_age_seconds=Decimal("31536000"),
            max_future_clock_skew_seconds=Decimal("5"),
        )
        session.service.start()
        return session

    def _snapshot(self, price: str, ts=None):
        return MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=ts or datetime.now(timezone.utc),
            last_trade_price=Decimal(price),
            bid_price=Decimal(price),
            ask_price=Decimal(price),
            open_price=Decimal(price),
            high_price=Decimal(price),
            low_price=Decimal(price),
            close_price=Decimal(price),
        )

    def test_buy_tick_fills_and_opens_position(self):
        """BUY intent through the session fills, debits wallet, opens position."""
        buy = TradeIntent(
            symbol="BTCUSDT", side="BUY", order_type="MARKET",
            quantity=Decimal("0.05"), strategy_id="fixed",
        )
        session = self._make_session(FixedIntentStrategy([buy]))

        session.tick(self._snapshot("1000.0"))

        assert session.service.trade_count == 1
        pos = session.position_manager.all_positions().get("BTCUSDT")
        assert pos is not None
        assert pos.quantity == Decimal("0.05")
        # 100 − 50 cost − 0.05 fee
        assert session.service.get_wallet().balance == Decimal("49.95")

    def test_sell_tick_closes_position_and_credits(self):
        """BUY then SELL through the session: position closed, proceeds credited."""
        buy = TradeIntent(
            symbol="BTCUSDT", side="BUY", order_type="MARKET",
            quantity=Decimal("0.05"), strategy_id="fixed",
        )
        sell = TradeIntent(
            symbol="BTCUSDT", side="SELL", order_type="MARKET",
            quantity=Decimal("0.05"), strategy_id="fixed",
        )
        session = self._make_session(FixedIntentStrategy([buy, sell]))

        session.tick(self._snapshot("1000.0"))
        session.tick(self._snapshot("1010.0"))

        assert session.service.trade_count == 2
        closed = session.position_manager.all_positions().get("BTCUSDT")
        assert closed.quantity == Decimal("0")
        # 100 − 50 − 0.05 (buy) + 50.5 − 0.0505 (sell)
        assert session.service.get_wallet().balance == Decimal("100.3995")

    def test_trailing_stop_force_closes_without_strategy_signal(self):
        """Price drop past threshold closes position even with silent strategy."""
        buy = TradeIntent(
            symbol="BTCUSDT", side="BUY", order_type="MARKET",
            quantity=Decimal("0.05"), strategy_id="fixed",
        )
        session = self._make_session(
            FixedIntentStrategy([buy]), trailing_stop_pct=5.0,
        )

        session.tick(self._snapshot("1000.0"))   # BUY @ 1000
        assert session.service.trade_count == 1

        session.tick(self._snapshot("1100.0"))   # peak 1100
        session.tick(self._snapshot("1000.0"))   # −9.09% → force close

        assert session.service.trade_count == 2
        closed = session.position_manager.all_positions().get("BTCUSDT")
        assert closed.quantity == Decimal("0")
