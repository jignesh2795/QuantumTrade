"""
test_bot_session.py — BotSession shared tick orchestration (v1.6 Step 5, plan J).

Verifies the complete session pipeline:

    BotSession.tick -> TradingEngineService.process_snapshot ->
    TrailingStop -> Strategy -> OrderManager/RiskEngine -> Broker ->
    wallet/position/order events

in both paper and live (stub-exchange, no network) modes, plus the
session lifecycle (poll thread, start/stop, warmup, persistence,
duplicate-processing guard, day-rollover trade-count reset).
"""

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import tempfile
import time

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.strategy.strategy import Strategy
from adapters.broker_facade import LiveBrokerAdapter
from adapters.exchange.models import ExchangeBalance, ExchangeOrder, ExchangePosition
from application.bot_session import BotSession
from application.trading_service import TradingEngineService
from infra.persistence.state_store import StateStore

SYMBOL = "BTCUSDT"
DAY1 = datetime(2026, 8, 19, 12, 0, tzinfo=timezone.utc)
DAY2 = datetime(2026, 8, 20, 12, 0, tzinfo=timezone.utc)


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


def intent(side: str, qty: str, strategy_id="fixed"):
    return TradeIntent(
        symbol=SYMBOL, side=side, order_type="MARKET",
        quantity=Decimal(qty), strategy_id=strategy_id,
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


class SeedRecordingStrategy(FixedIntentStrategy):
    """Records seed_prices and exposes a mutable ATR-sized position pct."""

    def __init__(self, script, position_size_pct=Decimal("0.25")):
        super().__init__(script)
        self.position_size_pct = position_size_pct
        self.seeded_prices: list = []

    def seed_prices(self, prices: list) -> None:
        self.seeded_prices = list(prices)


class StubMarketAdapter:
    """Scripted market data source for the session poll loop."""

    def __init__(self, snapshots, fail_first=False):
        self._snapshots = list(snapshots)
        self._fail_first = fail_first
        self._calls = 0

    def get_market_snapshot(self, symbol):
        self._calls += 1
        if self._fail_first and self._calls == 1:
            raise ConnectionError("network down")
        if not self._snapshots:
            raise RuntimeError("feed exhausted")
        return self._snapshots.pop(0)


class RecordingExchangeAdapter:
    """Deterministic Binance-shaped stub: fills every MARKET order locally."""

    def __init__(self):
        self.submitted_orders = []
        self.price = Decimal("1000.0")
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
            symbol=symbol, quantity=Decimal("0"),
            average_entry_price=Decimal("0"), unrealized_pnl=Decimal("0"),
        )


class StubSizer:
    def __init__(self, pct="0.31"):
        self._pct = Decimal(pct)
        self.calls = []

    def size(self, wallet_balance, recent_candles, price) -> Decimal:
        self.calls.append((wallet_balance, len(recent_candles), price))
        return self._pct


class StubRegimeSwitcher:
    def __init__(self, strategy_a, strategy_b, switch_on_call=2):
        self._a = strategy_a
        self._b = strategy_b
        self._switch_on_call = switch_on_call
        self._calls = 0

    def feed(self, snapshot) -> bool:
        self._calls += 1
        return self._calls >= self._switch_on_call

    def current_strategy(self):
        return self._b if self._calls >= self._switch_on_call else self._a

    def current_regime_info(self) -> dict:
        return {"regime": "TRENDING", "confidence": 80.0, "strategy_label": "SMA"}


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


def make_session(strategy, mode="paper", trailing_stop_pct=None, adapter=None,
                 notifier=None, position_sizer=None, regime_switcher=None,
                 warmup_csv=None, exchange=None, db_path=None):
    if db_path is None:
        db_path = Path(tempfile.mkdtemp()) / "session_state.db"
    service = TradingEngineService(
        symbol=SYMBOL,
        initial_balance=Decimal("100.0"),
        mode=mode,
        db_path=str(db_path),
        trailing_stop_pct=trailing_stop_pct,
    )
    if exchange is not None:
        service.set_broker(LiveBrokerAdapter(exchange, service.event_bus, service.clock))
    session = BotSession(
        service=service,
        adapter=adapter or StubMarketAdapter([]),
        symbol=SYMBOL,
        strategy=strategy,
        poll_interval=0.01,
        warmup_csv=warmup_csv,
        position_sizer=position_sizer,
        regime_switcher=regime_switcher,
        notifier=notifier or RecordingNotifier(),
    )
    return session


class TestBotSessionPipeline:

    def _buy_session(self, script=(intent("BUY", "0.05"),), trailing_stop_pct=None):
        session = make_session(FixedIntentStrategy(script), trailing_stop_pct=trailing_stop_pct)
        session.service.start()
        return session

    def test_buy_tick_fills_and_opens_position(self):
        session = self._buy_session()

        result = session.tick(make_snapshot("1000.0"))

        assert result["fills"] == 1
        assert result["orders_processed"] == 1
        assert session.service.trade_count == 1
        pos = session.service.get_positions().get(SYMBOL)
        assert pos is not None and pos.quantity == Decimal("0.05")
        assert session.service.get_wallet().balance == Decimal("49.95")
        assert session.tick_count == 1
        assert session.last_snapshot.last_trade_price == Decimal("1000.0")

    def test_sell_tick_closes_position_and_credits(self):
        session = self._buy_session((intent("BUY", "0.05"), intent("SELL", "0.05")))

        session.tick(make_snapshot("1000.0"))
        result = session.tick(make_snapshot("1010.0"))

        assert result["fills"] == 1
        assert session.service.trade_count == 2
        assert session.service.get_positions()[SYMBOL].quantity == Decimal("0")
        assert session.service.get_wallet().balance == Decimal("100.3995")

    def test_no_intent_tick_changes_nothing(self):
        session = self._buy_session((None,))

        result = session.tick(make_snapshot("1000.0"))

        assert result["intents_generated"] == 0
        assert result["orders_processed"] == 0
        assert result["fills"] == 0
        assert session.service.trade_count == 0
        assert session.service.get_wallet().balance == Decimal("100.0")

    def test_min_notional_rejection_does_not_fill(self):
        session = self._buy_session((intent("BUY", "0.004"),))  # $4.00 < $5.50
        rejected = []

        def on_rejected(event):
            rejected.append(event.metadata.get("reason", ""))

        session.service.event_bus.subscribe("OrderRejected", on_rejected)

        result = session.tick(make_snapshot("1000.0"))

        assert result["orders_processed"] == 1
        assert result["fills"] == 0
        assert session.service.trade_count == 0
        assert session.service.get_wallet().balance == Decimal("100.0")
        assert len(rejected) == 1
        assert "minimum" in rejected[0]

    def test_position_size_limit_rejection(self):
        session = self._buy_session((intent("BUY", "0.09"),))  # $90 -> 90% of equity
        rejected = []

        def on_rejected(event):
            rejected.append(event.metadata.get("reason", ""))

        session.service.event_bus.subscribe("OrderRejected", on_rejected)

        session.tick(make_snapshot("1000.0"))

        assert len(rejected) == 1
        assert "Position size" in rejected[0]
        assert session.service.trade_count == 0

    def test_trailing_stop_force_closes_without_strategy_signal(self):
        session = self._buy_session(
            (intent("BUY", "0.05"),), trailing_stop_pct=5.0
        )

        session.tick(make_snapshot("1000.0"))   # BUY @ 1000
        assert session.service.trade_count == 1

        session.tick(make_snapshot("1100.0"))   # peak 1100
        result = session.tick(make_snapshot("1000.0"))  # -9.09% -> force close

        assert result["trailing_stop_triggered"] is True
        assert session.service.trade_count == 2
        assert session.service.get_positions()[SYMBOL].quantity == Decimal("0")

    def test_equity_based_daily_loss_halts_session(self):
        session = self._buy_session((intent("BUY", "0.05"),))
        session.tick(make_snapshot("1000.0"))
        assert session.halted_reason is None

        for price in ("950.0", "900.0", "850.0", "820.0", "800.0"):
            session.tick(make_snapshot(price))

        assert session.halted_reason == "daily_loss"
        assert session.is_running is False  # poll loop stopped by the halt
        state = session.safety_state()
        assert state["halted"] is True
        assert state["halted_reason"] == "daily_loss"
        assert state["daily_loss_limit_exceeded"] is True
        # 0.05 BTC held, no further fills after the halt
        assert session.service.get_positions()[SYMBOL].quantity == Decimal("0.05")

    def test_daily_loss_halt_then_restart_resumes_after_recovery(self):
        # buy, 5 crash ticks, 5 recovery ticks (gradual — a jump trips the
        # circuit breaker), then the recovery SELL
        script = (intent("BUY", "0.05"),) + (None,) * 10 + (intent("SELL", "0.05"),)
        session = self._buy_session(script)
        session.tick(make_snapshot("1000.0"))
        for price in ("950.0", "900.0", "850.0", "820.0", "800.0"):
            session.tick(make_snapshot(price))
        assert session.halted_reason == "daily_loss"
        assert session.is_running is False

        session.start()          # restart after halt
        assert session.halted_reason is None
        assert session.is_running is True

        for price in ("850.0", "900.0", "950.0", "1000.0", "1050.0", "1150.0"):
            session.tick(make_snapshot(price))  # equity climbs back above start
        result = session.tick(make_snapshot("1200.0"))  # recovered -> SELL fills
        assert result is not None
        assert result["fills"] == 1
        assert session.service.trade_count == 2
        assert session.service.get_positions()[SYMBOL].quantity == Decimal("0")
        session.stop()

    def test_trade_counter_resets_on_new_utc_day(self):
        session = self._buy_session((intent("BUY", "0.05"), None))

        session.tick(make_snapshot("1000.0", DAY1))
        assert session.service.trade_count == 1

        session.tick(make_snapshot("1000.2", DAY2))

        assert session.service.trade_count == 0

    def test_circuit_breaker_blocks_ticks(self):
        session = self._buy_session((None, None))

        session.tick(make_snapshot("1000.0"))   # sets the reference price
        result = session.tick(make_snapshot("5000.0"))  # +400% -> breaker

        assert result is None
        assert session.safety_state()["circuit_breaker_active"] is True
        assert session.service.trade_count == 0
        # breaker stays latched even on a calm price
        assert session.tick(make_snapshot("5000.0")) is None

    def test_spread_violation_blocks_tick_without_breaker(self):
        session = self._buy_session((None, None))

        session.tick(make_snapshot("1000.0"))
        wide = MarketSnapshot(
            symbol=SYMBOL, timestamp=DAY1,
            last_trade_price=Decimal("1000.0"),
            bid_price=Decimal("985.0"), ask_price=Decimal("1015.0"),  # 3% spread
            open_price=Decimal("1000.0"), high_price=Decimal("1000.0"),
            low_price=Decimal("1000.0"), close_price=Decimal("1000.0"),
        )

        assert session.tick(wide) is None
        assert session.safety_state()["circuit_breaker_active"] is False
        assert session.service.trade_count == 0

    def test_duplicate_processing_after_stop_is_noop(self):
        session = self._buy_session((intent("BUY", "0.05"),))
        session.tick(make_snapshot("1000.0"))
        session.stop()
        ticks_before = session.tick_count

        assert session.tick(make_snapshot("1000.0")) is None

        assert session.tick_count == ticks_before
        assert session.service.trade_count == 1

    def test_state_persisted_on_stop(self):
        session = self._buy_session((intent("BUY", "0.05"),))
        session.tick(make_snapshot("1000.0"))

        session.stop()

        wallet, positions = StateStore(db_path=session.service.db_path).load()
        assert wallet.balance == Decimal("49.95")
        assert positions[SYMBOL].quantity == Decimal("0.05")

    def test_atr_sizing_updates_strategy_position_size(self):
        strategy = SeedRecordingStrategy((intent("BUY", "0.05"),))
        sizer = StubSizer("0.31")
        session = make_session(strategy, position_sizer=sizer)
        session.service.start()

        session.tick(make_snapshot("1000.0"))

        assert strategy.position_size_pct == Decimal("0.31")
        assert len(sizer.calls) == 1
        assert sizer.calls[0][1] == 1  # one candle in history

    def test_regime_switch_reattaches_strategy(self):
        strategy_a = SeedRecordingStrategy((intent("BUY", "0.05"), None))
        strategy_b = SeedRecordingStrategy((None,), position_size_pct=Decimal("0.5"))
        switcher = StubRegimeSwitcher(strategy_a, strategy_b, switch_on_call=2)
        session = make_session(strategy_a, regime_switcher=switcher)
        session.service.start()

        session.tick(make_snapshot("1000.0"))
        assert session.service.active_strategy is strategy_a

        session.tick(make_snapshot("1001.0"))
        assert session.service.active_strategy is strategy_b
        assert session.strategy is strategy_b

    def test_notifier_hooks_on_start_stop_and_halt(self):
        notifier = RecordingNotifier()
        session = make_session(
            FixedIntentStrategy((intent("BUY", "0.05"),)),
            adapter=StubMarketAdapter([]),  # no poll thread ticks -> no races
            notifier=notifier,
        )
        session.start()
        assert any(
            n == "startup" and kwargs["balance"] == session.service.get_wallet().balance
            for n, kwargs in notifier.calls
        )

        session.tick(make_snapshot("1000.0"))
        fill_calls = [c for c in notifier.calls if c[0] == "fill"]
        assert len(fill_calls) == 1
        assert fill_calls[0][1]["side"] == "BUY"

        session.stop()
        assert any(n == "shutdown" for n, _ in notifier.calls)
        assert notifier.stopped is True

    def test_safety_state_reports_trade_counts(self):
        session = self._buy_session((intent("BUY", "0.05"),))
        session.tick(make_snapshot("1000.0"))

        state = session.safety_state()

        assert state["daily_trades"] == 1
        assert state["hourly_trades"] == 1
        assert state["halted"] is False
        assert state["circuit_breaker_active"] is False
        assert state["daily_loss_limit_exceeded"] is False


class TestBotSessionLifecycle:

    def test_start_spawns_poll_thread_and_stop_joins(self):
        snapshots = [make_snapshot(p) for p in ("1000.0", "1001.0", "1002.0")]
        session = make_session(FixedIntentStrategy((None,)), adapter=StubMarketAdapter(snapshots))

        session.start()

        assert session.is_running is True
        assert session.started_at is not None
        assert session._thread is not None and session._thread.is_alive()
        for _ in range(500):
            if session.poll_count >= 3:
                break
            time.sleep(0.01)
        assert session.poll_count == 3
        assert session.tick_count == 3

        session.stop()
        assert session._thread is not None and not session._thread.is_alive()
        assert session.is_running is False

    def test_start_is_idempotent(self):
        session = make_session(FixedIntentStrategy((None,)), adapter=StubMarketAdapter([]))
        session.start()
        first_thread = session._thread

        session.start()

        assert session._thread is first_thread
        session.stop()

    def test_stop_is_idempotent(self):
        session = make_session(FixedIntentStrategy((None,)), adapter=StubMarketAdapter([]))
        session.start()
        session.stop()

        session.stop()  # no-op, must not raise

        assert session.is_running is False

    def test_poll_loop_survives_adapter_errors(self):
        snapshots = [make_snapshot(p) for p in ("1000.0", "1001.0")]
        session = make_session(
            FixedIntentStrategy((None,)),
            adapter=StubMarketAdapter(snapshots, fail_first=True),
        )

        session.start()
        for _ in range(500):
            if session.poll_count >= 2:
                break
            time.sleep(0.01)

        assert session.poll_count == 2  # survived the initial failure
        session.stop()

    def test_warmup_seeds_strategy_indicators(self):
        strategy = SeedRecordingStrategy((None,))
        tmp = Path(tempfile.mkdtemp()) / "warmup.csv"
        tmp.write_text(
            "timestamp,open,high,low,close,volume\n"
            + "".join(
                f"2026-01-0{i}T00:00:00Z,1000,1010,990,{1000 + i},100\n"
                for i in range(1, 10)
            ),
            encoding="utf-8",
        )
        session = make_session(strategy, warmup_csv=str(tmp))

        session.start()

        assert len(strategy.seeded_prices) == 9
        session.stop()


class TestBotSessionLiveMode:

    def test_live_safety_profile_is_stricter_than_paper(self):
        paper = make_session(FixedIntentStrategy((None,)), mode="paper")
        live = make_session(FixedIntentStrategy((None,)), mode="live")

        assert paper.service.safety_config.max_loss_per_day_pct == Decimal("10")
        assert paper.service.safety_config.max_trades_per_hour == 20
        assert paper.service.safety_config.max_spread_pct == Decimal("2")
        assert paper.service.safety_config.max_price_move_pct == Decimal("15")

        assert live.service.safety_config.max_loss_per_day_pct == Decimal("5")
        assert live.service.safety_config.max_trades_per_hour == 10
        assert live.service.safety_config.max_spread_pct == Decimal("1")
        assert live.service.safety_config.max_price_move_pct == Decimal("10")

    def test_live_tick_submits_to_stub_exchange_without_network(self):
        exchange = RecordingExchangeAdapter()
        session = make_session(
            FixedIntentStrategy((intent("BUY", "0.05"),)),
            mode="live",
            exchange=exchange,
            adapter=exchange,
        )
        session.service.start()

        result = session.tick(make_snapshot("1000.0"))

        assert result["fills"] == 1
        assert len(exchange.submitted_orders) == 1
        assert exchange.submitted_orders[0].side == "BUY"
        assert session.service.trade_count == 1
        assert session.service.get_positions()[SYMBOL].quantity == Decimal("0.05")
        # Binance includes the fee in the fill; live wallet keeps the full cost
        assert session.service.get_wallet().balance == Decimal("50.0")

    def test_live_sell_closes_position(self):
        exchange = RecordingExchangeAdapter()
        session = make_session(
            FixedIntentStrategy((intent("BUY", "0.05"), intent("SELL", "0.05"))),
            mode="live",
            exchange=exchange,
            adapter=exchange,
        )
        session.service.start()

        session.tick(make_snapshot("1000.0"))
        exchange.price = Decimal("1010.0")
        result = session.tick(make_snapshot("1010.0"))

        assert result["fills"] == 1
        assert len(exchange.submitted_orders) == 2
        assert session.service.get_positions()[SYMBOL].quantity == Decimal("0")
        assert session.service.get_wallet().balance == Decimal("100.5")

    def test_live_daily_loss_halts_where_paper_continues(self):
        exchange = RecordingExchangeAdapter()
        live = make_session(
            FixedIntentStrategy((intent("BUY", "0.05"),)),
            mode="live",
            exchange=exchange,
            adapter=exchange,
        )
        paper = make_session(FixedIntentStrategy((intent("BUY", "0.05"),)), mode="paper")
        live.service.start()
        paper.service.start()

        live.tick(make_snapshot("1000.0"))
        paper.tick(make_snapshot("1000.0"))
        for price in ("950.0", "900.0", "890.0"):
            live.tick(make_snapshot(price))
            paper.tick(make_snapshot(price))

        # equity loss 5.5% -> live halts (5% limit), paper continues (10% limit)
        assert live.halted_reason == "daily_loss"
        assert live.safety_state()["halted"] is True
        assert paper.halted_reason is None
        assert paper.safety_state()["halted"] is False

        # paper halts deeper into the drawdown
        paper.tick(make_snapshot("800.0"))
        assert paper.halted_reason == "daily_loss"
