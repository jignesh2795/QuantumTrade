"""
test_runner_adoption.py — v1.6 Step 6: runners delegate to BotSession.

Proves that paper_trade.py and live_trade.py no longer carry their own
tick/poll orchestration:

    - No runner-level _process_tick / _tick_count (single tick path = BotSession)
    - runner.tick() forwards to the shared session
    - run()/shutdown() delegate to session.start()/join()/stop()
    - Full paper pipeline (buy/sell/trailing stop/daily-loss halt) still works
      through the runner forwarders
    - Live runner (stub exchange, NO network, NO real orders) drives fills
      through the live safety profile and submits to the stub exchange only
    - Legacy LiveExecutionAdapter removed
"""

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import tempfile

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.strategy.strategy import Strategy
from adapters.exchange.models import ExchangeBalance, ExchangeOrder, ExchangePosition
import live_trade
import paper_trade

SYMBOL = "BTCUSDT"
DAY1 = datetime(2026, 8, 19, 12, 0, tzinfo=timezone.utc)


def make_snapshot(price: str, ts=DAY1):
    p = Decimal(price)
    return MarketSnapshot(
        symbol=SYMBOL,
        timestamp=ts,
        last_trade_price=p,
        bid_price=p,
        ask_price=p,
        open_price=p,
        high_price=p,
        low_price=p,
        close_price=p,
    )


def intent(side: str, qty: str):
    return TradeIntent(
        symbol=SYMBOL, side=side, order_type="MARKET",
        quantity=Decimal(qty), strategy_id="fixed",
    )


class FixedIntentStrategy(Strategy):
    """Scripted per-tick intent emissions: None = silent tick."""

    def __init__(self, script):
        self._script = list(script)
        self._tick = 0
        self.strategy_id = "fixed"

    def evaluate(self, snapshot, positions=None):
        idx = self._tick
        self._tick += 1
        if idx < len(self._script) and self._script[idx] is not None:
            return StrategyResult(intents=[self._script[idx]])
        return StrategyResult(intents=[])

    def seed_prices(self, prices: list) -> None:
        pass


class RecordingExchangeAdapter:
    """Deterministic Binance-shaped stub: fills every MARKET order locally."""

    def __init__(self):
        self.submitted_orders = []
        self.price = Decimal("1000.0")
        self.base_free = Decimal("0")
        self._connected = False

    def connect(self) -> bool:
        self._connected = True
        return True

    def disconnect(self) -> None:
        self._connected = False

    @property
    def is_connected(self) -> bool:
        return self._connected

    def get_market_snapshot(self, symbol: str) -> MarketSnapshot:
        return make_snapshot(str(self.price))

    def submit_order(self, order) -> ExchangeOrder:
        self.submitted_orders.append(order)
        if order.side == "BUY":
            self.base_free += order.quantity
        elif order.side == "SELL":
            self.base_free -= order.quantity
        return ExchangeOrder(
            exchange_order_id=f"STUB-{len(self.submitted_orders)}",
            symbol=order.symbol,
            side=order.side,
            order_type=order.order_type,
            quantity=order.quantity,
            price=self.price,
            status="FILLED",
            filled_quantity=order.quantity,
            average_fill_price=self.price,
        )

    def cancel_order(self, exchange_order_id: str, symbol: str) -> bool:
        return True

    def get_order_status(self, exchange_order_id: str, symbol: str) -> ExchangeOrder:
        raise AssertionError("MARKET orders fill synchronously — no status polling")

    def get_balance(self, asset: str) -> ExchangeBalance:
        return ExchangeBalance(asset=asset, free=self.price, locked=Decimal("0"))

    def get_position(self, symbol: str) -> ExchangePosition:
        return ExchangePosition(
            symbol=symbol, quantity=self.base_free,
            average_entry_price=self.price if self.base_free > 0 else Decimal("0"),
            unrealized_pnl=Decimal("0"),
            free_quantity=self.base_free,
        )


class RecordingNotifier:
    """Duck-typed TelegramNotifier: records every hook invocation."""

    def __init__(self):
        self.calls = []
        self.stopped = False

    def _rec(self, name, **kwargs):
        self.calls.append((name, kwargs))

    def start(self): self._rec("start")
    def stop(self):
        self.stopped = True
        self._rec("stop")
    def send_startup(self, strategy_id, symbol, balance):
        self._rec("startup", strategy_id=strategy_id, symbol=symbol, balance=balance)
    def send_shutdown(self, reason, balance, pnl):
        self._rec("shutdown", reason=reason, balance=balance, pnl=pnl)
    def send_fill(self, side, qty, price, balance, symbol):
        self._rec("fill", side=side, qty=qty, price=price, balance=balance, symbol=symbol)
    def send_error(self, error, source):
        self._rec("error", error=error, source=source)
    def send_daily_summary(self, **kwargs): self._rec("daily_summary", **kwargs)
    def send_circuit_breaker(self, reason, price):
        self._rec("circuit_breaker", reason=reason, price=price)
    def send_daily_loss_limit(self, balance, limit_pct):
        self._rec("daily_loss_limit", balance=balance, limit_pct=limit_pct)
    def send_raw(self, text): self._rec("raw", text=text)


class TestPaperRunnerAdoption:

    def _make_session(self, strategy, trailing_stop_pct=None):
        """Paper session with an isolated temp DB and no notifier/regime/ATR."""
        tmp = tempfile.mkdtemp()
        db_path = Path(tmp) / "paper_state.db"
        paper_trade.PAPER_DB_PATH = db_path
        session = paper_trade.PaperTradingSession(
            strategy=strategy,
            symbol=SYMBOL,
            initial_balance=Decimal("100.0"),
            atr_sizing=False,
            trailing_stop_pct=trailing_stop_pct,
            max_snapshot_age_seconds=Decimal("31536000"),
            max_future_clock_skew_seconds=Decimal("5"),
        )
        session.service.start()
        return session

    def test_no_duplicate_tick_path(self):
        """The runner has no private tick loop — BotSession is the single path."""
        session = self._make_session(FixedIntentStrategy([]))
        assert not hasattr(session, "_process_tick")
        assert not hasattr(session, "_tick_count")
        assert hasattr(session, "_session")
        assert hasattr(session, "tick")

    def test_tick_forwards_to_bot_session(self):
        session = self._make_session(FixedIntentStrategy([]))
        received = []
        session._session.tick = lambda snap: received.append(snap)
        session.tick("fake-snapshot")
        assert received == ["fake-snapshot"]

    def test_attach_adapter_wires_bot_session(self):
        session = self._make_session(FixedIntentStrategy([]))
        adapter = object()
        session.attach_adapter(adapter)
        assert session._session._adapter is adapter

    def test_warmup_forwards_to_bot_session(self):
        session = self._make_session(FixedIntentStrategy([]))
        received = []
        session._session.warmup_from_csv = lambda p: received.append(p)
        session.warmup_from_csv("data/BTCUSDT_1h.csv")
        assert received == ["data/BTCUSDT_1h.csv"]

    def test_run_delegates_start_and_join(self):
        session = self._make_session(FixedIntentStrategy([]))
        started, joined = [], []
        session._session.start = lambda: started.append(1)
        session._session.join = lambda: joined.append(1)
        session.run()
        assert started and joined

    def test_shutdown_delegates_stop_and_is_idempotent(self):
        session = self._make_session(FixedIntentStrategy([]))
        stops = []
        session._session.stop = lambda reason=None: stops.append(reason)
        session.shutdown()
        session.shutdown()
        assert stops == ["User requested"]

    def test_e2e_buy_sell_via_runner_tick(self):
        """Full paper pipeline still works through the runner forwarder."""
        session = self._make_session(
            FixedIntentStrategy([intent("BUY", "0.05"), intent("SELL", "0.05")])
        )
        session.tick(make_snapshot("1000.0"))
        session.tick(make_snapshot("1010.0"))
        assert session.service.trade_count == 2
        assert session.service.get_wallet().balance == Decimal("100.3995")

    def test_trailing_stop_via_runner_tick(self):
        """Trailing-stop force close works through the runner forwarder."""
        session = self._make_session(
            FixedIntentStrategy([intent("BUY", "0.05")]), trailing_stop_pct=5.0,
        )
        session.tick(make_snapshot("1000.0"))
        assert session.service.trade_count == 1
        session.tick(make_snapshot("1100.0"))
        session.tick(make_snapshot("1000.0"))
        assert session.service.trade_count == 2
        closed = session.service.get_positions().get(SYMBOL)
        assert closed.quantity == Decimal("0")

    def test_daily_loss_halt_via_runner_tick(self):
        """Equity daily-loss halt propagates from BotSession to the runner."""
        session = self._make_session(FixedIntentStrategy([intent("BUY", "0.05"), None]))
        session.tick(make_snapshot("1000.0"))
        assert session.service.trade_count == 1
        # Gradual descent (each step ≤5%) so the 15% circuit breaker stays off
        for price in ("950.0", "900.0", "850.0", "820.0", "800.0"):
            session.tick(make_snapshot(price))
        assert session._session.halted_reason == "daily_loss"
        assert not session._session.is_running

    def test_shutdown_persists_state_through_bot_session(self):
        """Runner shutdown saves state via the shared session stop()."""
        session = self._make_session(FixedIntentStrategy([intent("BUY", "0.05")]))
        session.tick(make_snapshot("1000.0"))
        session.shutdown()
        from infra.persistence.state_store import StateStore
        store = StateStore(paper_trade.PAPER_DB_PATH)
        wallet, positions = store.load()
        assert wallet is not None
        assert wallet.balance == Decimal("49.95")


class TestLiveRunnerAdoption:

    def _make_session(self, strategy, exchange=None, notifier=None):
        """Live session with a stub exchange, isolated DB, NO network."""
        tmp = tempfile.mkdtemp()
        live_trade.LIVE_DB_PATH = Path(tmp) / "live_state.db"
        exchange = exchange or RecordingExchangeAdapter()
        session = live_trade.LiveTradingSession(
            strategy=strategy,
            symbol=SYMBOL,
            adapter=exchange,
            notifier=notifier or RecordingNotifier(),
            max_snapshot_age_seconds=Decimal("31536000"),
            max_future_clock_skew_seconds=Decimal("5"),
        )
        session._service.start()
        return session

    def test_legacy_execution_adapter_removed(self):
        """LiveExecutionAdapter is gone — live fills go through BotSession."""
        assert not hasattr(live_trade, "LiveExecutionAdapter")

    def test_no_duplicate_tick_path(self):
        session = self._make_session(FixedIntentStrategy([]))
        assert not hasattr(session, "_process_tick")
        assert not hasattr(session, "_tick_count")
        assert hasattr(session, "_session")
        assert session._session._adapter is not None

    def test_constructor_reconciles_with_stub_exchange(self):
        """Exchange-truth balance is adopted at startup (reconciler)."""
        ex = RecordingExchangeAdapter()
        ex.price = Decimal("1000.0")
        session = self._make_session(FixedIntentStrategy([]), exchange=ex)
        assert session._service.get_wallet().balance == Decimal("1000.0")
        assert session._session._adapter is ex
        # live safety profile (5% daily loss) is preserved
        config = session._service.safety_monitor.config
        assert config.max_loss_per_day_pct == Decimal("5")
        assert config.max_spread_pct == Decimal("1")

    def test_live_buy_via_runner_tick_submits_to_exchange(self):
        """Live buy tick submits to the exchange and updates wallet/position."""
        ex = RecordingExchangeAdapter()
        ex.price = Decimal("1000.0")
        session = self._make_session(FixedIntentStrategy([intent("BUY", "0.05")]), exchange=ex)
        session.tick(make_snapshot("1000.0"))
        assert len(ex.submitted_orders) == 1
        assert ex.submitted_orders[0].side == "BUY"
        assert session._service.trade_count == 1
        pos = session._service.get_positions().get(SYMBOL)
        assert pos.quantity == Decimal("0.05")
        # live fills carry no simulated fee: 1000 − 50 = 950
        assert session._service.get_wallet().balance == Decimal("950.0")

    def test_live_daily_loss_halt_via_runner_tick(self):
        """Live 5% equity daily-loss halt works through the runner."""
        ex = RecordingExchangeAdapter()
        ex.price = Decimal("1000.0")
        session = self._make_session(
            FixedIntentStrategy([intent("BUY", "0.48"), None]), exchange=ex,
        )
        session.tick(make_snapshot("1000.0"))
        assert session._service.trade_count == 1
        # Gradual descent (each step ≤5.3%) so the 10% circuit breaker stays off
        for price in ("950.0", "900.0", "890.0"):
            session.tick(make_snapshot(price))
        # equity at 890 = 520 + 0.48*890 = 947.2 → 5.28% loss > 5% → halt
        assert session._session.halted_reason == "daily_loss"
        assert not session._session.is_running
        assert len(ex.submitted_orders) == 1

    def test_live_run_and_shutdown_delegate(self):
        session = self._make_session(FixedIntentStrategy([]))
        started, joined, stops = [], [], []
        session._session.start = lambda: started.append(1)
        session._session.join = lambda: joined.append(1)
        session._session.stop = lambda reason=None: stops.append(reason)
        session.run()
        session.shutdown(reason="normal exit")
        session.shutdown(reason="again")
        assert started and joined
        assert stops == ["normal exit"]