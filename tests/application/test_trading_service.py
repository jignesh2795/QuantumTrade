"""
test_trading_service.py — Unit tests for TradingEngineService and TrailingStopManager.
"""

from decimal import Decimal
from datetime import datetime, timedelta, timezone
import json
import tempfile
import threading
from pathlib import Path

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.position.position import Position
from core.strategy.strategy import Strategy
from core.time.clock import SimulatedClock
from core.risk.trailing_stop import TrailingStopManager
from adapters.broker_facade import LiveBrokerAdapter, PaperBrokerAdapter
from adapters.exchange.models import ExchangeOrder, ExchangePosition
from application.trading_service import TradingEngineService


class NoNetworkLiveAdapter:
    """Deterministic no-network live exchange adapter for service gate tests."""

    def __init__(self):
        self.price = Decimal("50000")
        self.base_free = Decimal("0")

    def connect(self):
        return True

    def disconnect(self):
        return None

    def submit_order(self, order):
        if order.side == "BUY":
            self.base_free += order.quantity
        else:
            self.base_free -= order.quantity
        return ExchangeOrder(
            exchange_order_id=f"NO-NET-{len(str(order.order_id))}-{order.side}",
            symbol=order.symbol,
            side=order.side,
            order_type=order.order_type,
            quantity=order.quantity,
            price=self.price,
            status="FILLED",
            filled_quantity=order.quantity,
            average_fill_price=self.price,
        )

    def get_position(self, symbol):
        return ExchangePosition(
            symbol=symbol,
            quantity=self.base_free,
            average_entry_price=self.price if self.base_free > 0 else Decimal("0"),
            unrealized_pnl=Decimal("0"),
            free_quantity=self.base_free,
        )


class MockStrategy(Strategy):
    """Mock strategy generating controllable signals."""

    def __init__(self, strategy_id: str = "mock_strategy", intent: TradeIntent | None = None):
        self.strategy_id = strategy_id
        self.intent = intent

    def evaluate(self, snapshot: MarketSnapshot, positions=None) -> StrategyResult:
        if self.intent:
            return StrategyResult(intents=[self.intent])
        return StrategyResult(intents=[])

    def seed_prices(self, prices: list) -> None:
        pass


class TestTrailingStopManager:
    """Test TrailingStopManager functionality."""

    def test_trailing_stop_disabled_by_default(self):
        mgr = TrailingStopManager(trailing_stop_pct=None)
        assert not mgr.is_enabled

    def test_peak_update_on_buy(self):
        mgr = TrailingStopManager(trailing_stop_pct=5.0)
        assert mgr.is_enabled
        mgr.update_peak_on_buy("BTCUSDT", Decimal("100.0"))
        assert mgr.get_peak("BTCUSDT") == Decimal("100.0")

    def test_peak_update_on_higher_price(self):
        mgr = TrailingStopManager(trailing_stop_pct=5.0)
        mgr.update_peak_on_buy("BTCUSDT", Decimal("100.0"))
        
        pos = Position(symbol="BTCUSDT", quantity=Decimal("1.0"), avg_price=Decimal("100.0"))
        snap1 = MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=datetime.now(timezone.utc),
            last_trade_price=Decimal("110.0"),
            bid_price=Decimal("109.9"),
            ask_price=Decimal("110.1"),
        )
        intent = mgr.check_trailing_stop(snap1, pos)
        assert intent is None
        assert mgr.get_peak("BTCUSDT") == Decimal("110.0")

    def test_trailing_stop_triggers_on_drawdown(self):
        mgr = TrailingStopManager(trailing_stop_pct=5.0)
        mgr.update_peak_on_buy("BTCUSDT", Decimal("100.0"))

        pos = Position(symbol="BTCUSDT", quantity=Decimal("1.0"), avg_price=Decimal("100.0"))
        # Price drops 6% to 94.0
        snap = MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=datetime.now(timezone.utc),
            last_trade_price=Decimal("94.0"),
            bid_price=Decimal("93.9"),
            ask_price=Decimal("94.1"),
        )
        intent = mgr.check_trailing_stop(snap, pos, strategy_id="rsi")
        assert intent is not None
        assert intent.side == "SELL"
        assert intent.quantity == Decimal("1.0")
        assert intent.strategy_id == "rsi_TRAIL"


class TestTradingEngineService:
    """Test TradingEngineService application boundary."""

    def test_service_initialization(self):
        service = TradingEngineService(
            symbol="BTCUSDT",
            initial_balance=Decimal("100.0"),
            mode="paper",
            db_path=":memory:",
            max_snapshot_age_seconds=Decimal("31536000"),
            max_future_clock_skew_seconds=Decimal("5"),
        )
        assert service.symbol == "BTCUSDT"
        assert service.get_wallet().balance == Decimal("100.0")
        assert not service.is_running

    def test_service_start_stop(self):
        service = TradingEngineService(
            symbol="BTCUSDT",
            initial_balance=Decimal("100.0"),
            mode="paper",
            db_path=":memory:",
            max_snapshot_age_seconds=Decimal("31536000"),
            max_future_clock_skew_seconds=Decimal("5"),
        )
        service.start()
        assert service.is_running
        service.stop()
        assert not service.is_running

    def test_service_submission_lock_is_reentrant(self):
        service = TradingEngineService(
            symbol="BTCUSDT", initial_balance=Decimal("100.0"),
            mode="paper", db_path=":memory:",
            max_snapshot_age_seconds=Decimal("31536000"),
            max_future_clock_skew_seconds=Decimal("5"),
        )
        assert service._submission_lock.acquire(blocking=False)
        try:
            assert service._submission_lock.acquire(blocking=False)
            service._submission_lock.release()
        finally:
            service._submission_lock.release()

    def test_circuit_breaker_price_baseline_survives_process_restart(self):
        clock = SimulatedClock(datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc))
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "price-baseline.db")
            first = TradingEngineService(
                symbol="BTCUSDT", initial_balance=Decimal("100"),
                mode="paper", db_path=db_path, clock=clock,
                max_snapshot_age_seconds=Decimal("31536000"),
                max_future_clock_skew_seconds=Decimal("5"),
            )
            first.start()
            first_snapshot = MarketSnapshot(
                symbol="BTCUSDT", timestamp=clock.now(),
                last_trade_price=Decimal("50000"),
            )
            decision = first.evaluate_snapshot_gate(first_snapshot)
            assert decision.allowed is True
            first.stop()
            first.state_store.close()

            restarted = TradingEngineService(
                symbol="BTCUSDT", initial_balance=Decimal("100"),
                mode="paper", db_path=db_path, clock=clock,
                max_snapshot_age_seconds=Decimal("31536000"),
                max_future_clock_skew_seconds=Decimal("5"),
            )
            assert restarted.safety_monitor._last_price == Decimal("50000")
            restarted.start()
            moved_snapshot = MarketSnapshot(
                symbol="BTCUSDT", timestamp=clock.now(),
                last_trade_price=Decimal("60000"),
            )

            moved = restarted.evaluate_snapshot_gate(moved_snapshot)

            assert moved.allowed is False
            assert moved.code == "ERR_CIRCUIT_BREAKER"
            assert restarted.is_halted is True
            restarted.stop()
            restarted.state_store.close()

    def test_daily_risk_baseline_survives_utc_rollover_and_process_restart(self):
        start = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
        clock = SimulatedClock(start)
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "daily-baseline.db")
            first = TradingEngineService(
                symbol="BTCUSDT", initial_balance=Decimal("100"),
                mode="paper", db_path=db_path, clock=clock,
                max_snapshot_age_seconds=Decimal("31536000"),
                max_future_clock_skew_seconds=Decimal("5"),
            )
            first.start()
            day_one_snapshot = MarketSnapshot(
                symbol="BTCUSDT", timestamp=clock.now(),
                last_trade_price=Decimal("50000"),
            )
            first_gate = first.evaluate_snapshot_gate(day_one_snapshot)
            assert first_gate.allowed is True
            assert first.safety_monitor.daily_starting_balance == Decimal("100")

            clock.advance(timedelta(days=1))
            day_two_snapshot = MarketSnapshot(
                symbol="BTCUSDT", timestamp=clock.now(),
                last_trade_price=Decimal("50000"),
            )
            rollover_gate = first.evaluate_snapshot_gate(day_two_snapshot)
            assert rollover_gate.allowed is True
            latest = first.state_store.get_latest_event_by_type("DailyRiskBaselineSet")
            assert latest is not None
            baseline = json.loads(latest["metadata"])
            assert baseline["utc_date"] == "2026-12-08"
            assert baseline["equity"] == "100"
            first.stop()
            first.state_store.close()

            # Simulate a restart where the constructor's supplied balance is
            # lower than the persisted daily start. It must not reset the loss
            # reference to this new constructor value.
            restarted = TradingEngineService(
                symbol="BTCUSDT", initial_balance=Decimal("50"),
                mode="paper", db_path=db_path, clock=clock,
                max_snapshot_age_seconds=Decimal("31536000"),
                max_future_clock_skew_seconds=Decimal("5"),
            )
            assert restarted.safety_monitor.daily_starting_balance == Decimal("100")
            restarted.start()
            after_restart_snapshot = MarketSnapshot(
                symbol="BTCUSDT", timestamp=clock.now(),
                last_trade_price=Decimal("50000"),
            )
            gate = restarted.evaluate_snapshot_gate(after_restart_snapshot)
            assert gate.allowed is False
            assert gate.code == "ERR_DAILY_LOSS_LIMIT"
            assert restarted.is_halted is True
            restarted.stop()
            restarted.state_store.close()

    def test_persisted_halt_blocks_submit_and_restart_until_acknowledged(self):
        service = TradingEngineService(
            symbol="BTCUSDT", initial_balance=Decimal("100.0"),
            mode="paper", db_path=":memory:",
            max_snapshot_age_seconds=Decimal("31536000"),
            max_future_clock_skew_seconds=Decimal("5"),
        )
        service.start()
        service.latch_halt("test_halt", source="unit_test")
        assert service.is_halted
        assert service.evaluate_lifecycle_gate().code == "ERR_SAFETY_HALTED"
        try:
            service.start()
            raise AssertionError("expected persisted halt to block service restart")
        except RuntimeError as exc:
            assert "safety halt" in str(exc).lower()

        cleared = service.acknowledge_and_clear_halt(acknowledged_by="operator")
        assert cleared.cleared_at is not None
        assert service.is_halted is False
        service.start()
        assert service.is_running

    @staticmethod
    def _market_snapshot(timestamp=None, symbol="BTCUSDT"):
        price = Decimal("50000")
        return MarketSnapshot(
            symbol=symbol,
            timestamp=timestamp or datetime.now(timezone.utc),
            last_trade_price=price,
            bid_price=price - Decimal("1"),
            ask_price=price + Decimal("1"),
        )

    def test_halt_request_blocks_submission_at_broker_boundary(self):
        service = TradingEngineService(
            symbol="BTCUSDT", initial_balance=Decimal("100.0"),
            mode="paper", db_path=":memory:",
            max_snapshot_age_seconds=Decimal("31536000"),
            max_future_clock_skew_seconds=Decimal("5"),
        )
        service.start()
        process_entered = threading.Event()
        release_process = threading.Event()
        broker_calls = []
        submit_results = []
        original_process = service.order_manager.process_intent

        def blocking_process(*args, **kwargs):
            order = original_process(*args, **kwargs)
            process_entered.set()
            assert release_process.wait(timeout=5)
            return order

        service.order_manager.process_intent = blocking_process
        service.broker.execute_order = lambda order, snapshot: broker_calls.append(order)
        intent = TradeIntent(
            symbol="BTCUSDT", side="BUY", order_type="MARKET",
            quantity=Decimal("0.001"), strategy_id="halt-race",
        )
        snapshot = self._market_snapshot()

        submit_thread = threading.Thread(
            target=lambda: submit_results.append(service.submit_intent(intent, snapshot))
        )
        submit_thread.start()
        assert process_entered.wait(timeout=5)

        halt_thread = threading.Thread(
            target=lambda: service.latch_halt("race_halt", source="concurrency_test")
        )
        halt_thread.start()
        assert service._halt_requested.wait(timeout=5)
        release_process.set()
        submit_thread.join(timeout=5)
        halt_thread.join(timeout=5)

        assert not submit_thread.is_alive()
        assert not halt_thread.is_alive()
        assert len(submit_results) == 1
        assert submit_results[0][0] is False
        assert "ERR_SAFETY_HALTED" in (submit_results[0][2] or "")
        assert broker_calls == []
        assert service.is_halted is True
        assert service.is_running is False

    def test_missing_snapshot_policy_fails_closed_before_order_mutation(self):
        service = TradingEngineService(
            symbol="BTCUSDT", initial_balance=Decimal("100.0"),
            mode="paper", db_path=":memory:",
        )
        service.start()
        broker_calls = []
        approved_events = []
        service.broker.execute_order = lambda order, snapshot: broker_calls.append(order)
        service.event_bus.subscribe("OrderApproved", lambda event: approved_events.append(event))
        wallet_before = service.get_wallet()
        intent = TradeIntent(
            symbol="BTCUSDT", side="BUY", order_type="MARKET",
            quantity=Decimal("0.001"), strategy_id="gate-test",
        )

        ok, exchange_order, reason = service.submit_intent(
            intent, self._market_snapshot()
        )

        assert ok is False
        assert exchange_order is None
        assert reason is not None and "ERR_SNAPSHOT_POLICY_MISSING" in reason
        assert broker_calls == []
        assert approved_events == []
        assert service.get_wallet() == wallet_before
        assert service.get_positions() == {}
        service.stop()

    def test_stale_and_future_snapshots_fail_closed(self):
        service = TradingEngineService(
            symbol="BTCUSDT", initial_balance=Decimal("100.0"),
            mode="paper", db_path=":memory:",
            max_snapshot_age_seconds=Decimal("5"),
            max_future_clock_skew_seconds=Decimal("2"),
        )
        service.start()
        intent = TradeIntent(
            symbol="BTCUSDT", side="BUY", order_type="MARKET",
            quantity=Decimal("0.001"), strategy_id="gate-test",
        )
        now = datetime.now(timezone.utc)
        for stamp, expected in (
            (now - timedelta(seconds=20), "ERR_SNAPSHOT_STALE"),
            (now + timedelta(seconds=5), "ERR_SNAPSHOT_FUTURE"),
        ):
            ok, exchange_order, reason = service.submit_intent(
                intent, self._market_snapshot(stamp)
            )
            assert ok is False
            assert exchange_order is None
            assert reason is not None and expected in reason
        assert service.get_wallet().balance == Decimal("100.0")
        assert service.get_positions() == {}
        service.stop()

    def test_symbol_mismatch_and_naked_sell_are_rejected(self):
        service = TradingEngineService(
            symbol="BTCUSDT", initial_balance=Decimal("100.0"),
            mode="paper", db_path=":memory:",
            max_snapshot_age_seconds=Decimal("31536000"),
            max_future_clock_skew_seconds=Decimal("5"),
        )
        service.start()
        mismatched = TradeIntent(
            symbol="ETHUSDT", side="BUY", order_type="MARKET",
            quantity=Decimal("0.001"), strategy_id="gate-test",
        )
        ok, _, reason = service.submit_intent(mismatched, self._market_snapshot())
        assert not ok
        assert reason is not None and "ERR_SYMBOL_MISMATCH" in reason

        naked_sell = TradeIntent(
            symbol="BTCUSDT", side="SELL", order_type="MARKET",
            quantity=Decimal("0.001"), strategy_id="gate-test",
        )
        ok, _, reason = service.submit_intent(naked_sell, self._market_snapshot())
        assert not ok
        assert reason is not None and "ERR_SELL_NO_INVENTORY" in reason
        assert service.get_wallet().balance == Decimal("100.0")
        assert service.get_positions() == {}
        service.stop()

    def test_live_buy_refreshes_free_base_before_reduce_only_sell(self):
        adapter = NoNetworkLiveAdapter()
        service = TradingEngineService(
            symbol="BTCUSDT", initial_balance=Decimal("1000"),
            mode="live", db_path=":memory:",
            max_snapshot_age_seconds=Decimal("31536000"),
            max_future_clock_skew_seconds=Decimal("5"),
        )
        service.set_broker(LiveBrokerAdapter(adapter, service.event_bus, service.clock))
        service.mark_reconciliation_ready(True)
        service.arm_live()
        service.set_reconciled_free_base_quantity("BTCUSDT", Decimal("0"))
        service.start()
        snapshot = self._market_snapshot()
        buy = TradeIntent(
            symbol="BTCUSDT", side="BUY", order_type="MARKET",
            quantity=Decimal("0.001"), strategy_id="live-refresh",
        )

        buy_ok, buy_order, buy_reason = service.submit_intent(buy, snapshot)

        assert buy_ok is True
        assert buy_order is not None
        assert buy_reason is None
        assert service._reconciled_free_base_quantity["BTCUSDT"] == Decimal("0.001")

        sell = TradeIntent(
            symbol="BTCUSDT", side="SELL", order_type="MARKET",
            quantity=Decimal("0.001"), strategy_id="live-refresh",
        )
        sell_ok, sell_order, sell_reason = service.submit_intent(sell, snapshot)

        assert sell_ok is True
        assert sell_order is not None
        assert sell_reason is None
        assert service._reconciled_free_base_quantity["BTCUSDT"] == Decimal("0")
        assert service.get_positions()["BTCUSDT"].quantity == Decimal("0")
        service.stop()

    def test_live_sell_cannot_exceed_reconciled_free_base(self):
        managed_position = Position(
            symbol="BTCUSDT", quantity=Decimal("0.010"), avg_price=Decimal("50000")
        )
        service = TradingEngineService(
            symbol="BTCUSDT", initial_balance=Decimal("1000.0"),
            mode="live", db_path=":memory:",
            initial_positions={"BTCUSDT": managed_position},
            max_snapshot_age_seconds=Decimal("31536000"),
            max_future_clock_skew_seconds=Decimal("5"),
        )
        service.set_broker(
            LiveBrokerAdapter(NoNetworkLiveAdapter(), service.event_bus, service.clock)
        )
        service.mark_reconciliation_ready(True)
        service.arm_live()
        service.start()
        service.set_reconciled_free_base_quantity("BTCUSDT", Decimal("0.003"))
        intent = TradeIntent(
            symbol="BTCUSDT", side="SELL", order_type="MARKET",
            quantity=Decimal("0.005"), strategy_id="free-base-test",
        )

        decision = service.evaluate_order_gate(intent, self._market_snapshot())

        assert decision.allowed is False
        assert decision.code == "ERR_SELL_EXCEEDS_FREE_BASE"
        service.stop()

    def test_live_sell_fails_closed_when_free_base_is_unknown_after_restart(self):
        managed_position = Position(
            symbol="BTCUSDT", quantity=Decimal("0.010"), avg_price=Decimal("50000")
        )
        service = TradingEngineService(
            symbol="BTCUSDT", initial_balance=Decimal("1000.0"),
            mode="live", db_path=":memory:",
            initial_positions={"BTCUSDT": managed_position},
            max_snapshot_age_seconds=Decimal("31536000"),
            max_future_clock_skew_seconds=Decimal("5"),
        )
        service.set_broker(
            LiveBrokerAdapter(NoNetworkLiveAdapter(), service.event_bus, service.clock)
        )
        service.mark_reconciliation_ready(True)
        service.arm_live()
        service.start()
        intent = TradeIntent(
            symbol="BTCUSDT", side="SELL", order_type="MARKET",
            quantity=Decimal("0.005"), strategy_id="unknown-free-base-test",
        )

        decision = service.evaluate_order_gate(intent, self._market_snapshot())

        assert decision.allowed is False
        assert decision.code == "ERR_RECONCILIATION_REQUIRED"
        service.stop()

    def test_sell_cannot_exceed_managed_position(self):
        service = TradingEngineService(
            symbol="BTCUSDT", initial_balance=Decimal("100.0"),
            mode="paper", db_path=":memory:",
            max_snapshot_age_seconds=Decimal("31536000"),
            max_future_clock_skew_seconds=Decimal("5"),
        )
        service.start()
        snapshot = self._market_snapshot()
        buy = TradeIntent(
            symbol="BTCUSDT", side="BUY", order_type="MARKET",
            quantity=Decimal("0.001"), strategy_id="gate-test",
        )
        ok, exchange_order, reason = service.submit_intent(buy, snapshot)
        assert ok and exchange_order is not None and reason is None
        balance_after_buy = service.get_wallet().balance
        oversized_sell = TradeIntent(
            symbol="BTCUSDT", side="SELL", order_type="MARKET",
            quantity=Decimal("0.002"), strategy_id="gate-test",
        )
        ok, exchange_order, reason = service.submit_intent(oversized_sell, snapshot)
        assert not ok
        assert exchange_order is None
        assert reason is not None and "ERR_SELL_EXCEEDS_POSITION" in reason
        assert service.get_wallet().balance == balance_after_buy
        assert service.get_positions()["BTCUSDT"].quantity == Decimal("0.001")
        service.stop()

    def test_process_snapshot_no_intent(self):
        service = TradingEngineService(
            symbol="BTCUSDT",
            initial_balance=Decimal("100.0"),
            mode="paper",
            db_path=":memory:",
            max_snapshot_age_seconds=Decimal("31536000"),
            max_future_clock_skew_seconds=Decimal("5"),
        )
        service.attach_strategy(MockStrategy())
        service.start()

        snap = MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=datetime.now(timezone.utc),
            last_trade_price=Decimal("50000.0"),
            bid_price=Decimal("49999.0"),
            ask_price=Decimal("50001.0"),
        )
        res = service.process_snapshot(snap)
        assert res["symbol"] == "BTCUSDT"
        assert res["intents_generated"] == 0
        assert res["orders_processed"] == 0
        assert res["fills"] == 0

    def test_get_status_returns_valid_dict(self):
        service = TradingEngineService(
            symbol="BTCUSDT",
            initial_balance=Decimal("50.0"),
            mode="paper",
            db_path=":memory:",
            max_snapshot_age_seconds=Decimal("31536000"),
            max_future_clock_skew_seconds=Decimal("5"),
        )
        status = service.get_status()
        assert status["symbol"] == "BTCUSDT"
        assert status["balance"] == 50.0
        assert status["mode"] == "paper"

    def test_process_snapshot_with_buy_intent(self):
        """Intent → order → fill end-to-end (v1.5.1 broker facade + kwarg fixes)."""
        service = TradingEngineService(
            symbol="BTCUSDT",
            initial_balance=Decimal("100.0"),
            mode="paper",
            db_path=":memory:",
            max_snapshot_age_seconds=Decimal("31536000"),
            max_future_clock_skew_seconds=Decimal("5"),
        )
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("0.001"),
            strategy_id="mock",
        )
        service.attach_strategy(MockStrategy(intent=intent))
        service.start()

        snap = MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=datetime.now(timezone.utc),
            last_trade_price=Decimal("50000.0"),
            bid_price=Decimal("49999.0"),
            ask_price=Decimal("50001.0"),
        )
        res = service.process_snapshot(snap)
        assert res["intents_generated"] == 1
        assert res["orders_processed"] == 1
        assert res["fills"] == 1
        assert service.trade_count == 1
        # 100 − 50 cost − 0.05 fee (0.1%)
        assert service.get_wallet().balance == Decimal("49.95")
        assert service.get_wallet().reserved == Decimal("0")

        pos = service.position_manager.all_positions().get("BTCUSDT")
        assert pos is not None
        assert pos.quantity == Decimal("0.001")

    def test_process_snapshot_with_sell_intent_credits_proceeds(self):
        """SELL intent credits proceeds and closes the position."""
        service = TradingEngineService(
            symbol="BTCUSDT",
            initial_balance=Decimal("100.0"),
            mode="paper",
            db_path=":memory:",
            max_snapshot_age_seconds=Decimal("31536000"),
            max_future_clock_skew_seconds=Decimal("5"),
        )
        buy_intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("0.001"),
            strategy_id="mock",
        )
        service.attach_strategy(MockStrategy(intent=buy_intent))
        service.start()

        snap = MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=datetime.now(timezone.utc),
            last_trade_price=Decimal("50000.0"),
            bid_price=Decimal("49999.0"),
            ask_price=Decimal("50001.0"),
        )
        service.process_snapshot(snap)

        sell_intent = TradeIntent(
            symbol="BTCUSDT",
            side="SELL",
            order_type="MARKET",
            quantity=Decimal("0.001"),
            strategy_id="mock",
        )
        service.attach_strategy(MockStrategy(intent=sell_intent))
        res = service.process_snapshot(snap)
        assert res["fills"] == 1
        assert res["orders_processed"] == 1
        # 100 − 50 − 0.05 (buy) + 50 − 0.05 (sell fee)
        assert service.get_wallet().balance == Decimal("99.90")
        closed = service.position_manager.all_positions().get("BTCUSDT")
        assert closed is not None
        assert closed.quantity == Decimal("0")
