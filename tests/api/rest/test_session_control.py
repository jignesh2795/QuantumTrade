"""
test_session_control.py — v1.6 Step 7 session-control contract over real sockets.

Verifies the HTTP -> BotSession -> TradingEngineService path:

    - start: 201 + session id; repeated start 409; one BotSession built
    - stop: graceful, idempotence via 409 on repeat; persists final state
    - start -> stop -> start restart works on the same service
    - GET /session reflects actual BotSession state (running, counters, halt)
    - already-halted session: stop -> 409, status shows halted_reason
    - adapter failure: poll loop survives, session stays controllable
    - strategy: registry lookup, unknown -> 400, live attach mid-session
    - auth: control POSTs without token -> 401
    - live arm gate: unarmed actions 403, wrong phrase 403, correct phrase
      arms, stop resets the arm, paper mode arm -> 409
    - concurrency: simultaneous start/stop can never double-start the loop
    - server stop: stops a running session and disarms live mode
"""

import json
import os
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal

from api.config import ApiConfig
from api.server import ApiServer
from api.auth import LIVE_ARM_PHRASE
from application.trading_service import TradingEngineService
from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.strategy.strategy import Strategy
from adapters.broker_facade import LiveBrokerAdapter
from adapters.exchange.models import ExchangeBalance, ExchangeOrder, ExchangePosition

SYMBOL = "BTCUSDT"


def _snapshot(price="1000.0", ts=None):
    p = Decimal(price)
    return MarketSnapshot(
        symbol=SYMBOL,
        timestamp=ts or datetime.now(timezone.utc),
        last_trade_price=p,
        bid_price=p,
        ask_price=p,
        open_price=p,
        high_price=p,
        low_price=p,
        close_price=p,
    )


class RepeatingAdapter:
    """Market feed: returns a snapshot every call, optionally failing."""

    def __init__(self, price="1000.0", fail=False):
        self.price = Decimal(price)
        self.fail = fail
        self.calls = 0

    def get_market_snapshot(self, symbol):
        self.calls += 1
        if self.fail:
            raise ConnectionError("network down")
        return _snapshot(str(self.price))


class QueueAdapter:
    """Market feed: pops snapshots from a script; raises when exhausted."""

    def __init__(self, snapshots):
        self._snapshots = list(snapshots)

    def get_market_snapshot(self, symbol):
        if not self._snapshots:
            raise RuntimeError("feed exhausted")
        return self._snapshots.pop(0)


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


def intent(side: str, qty: str):
    return TradeIntent(
        symbol=SYMBOL, side=side, order_type="MARKET",
        quantity=Decimal(qty), strategy_id="fixed",
    )


def _paper_server(adapter=None, poll_interval=0.05, initial_balance=Decimal("14.0")):
    """Paper-mode server: temp DB, injected service + market adapter."""
    db_path = os.path.join(tempfile.mkdtemp(), "test_state.db")
    service = TradingEngineService(
        symbol=SYMBOL, mode="paper", db_path=db_path,
        initial_balance=initial_balance,
    )
    server = ApiServer(
        ApiConfig(
            port=0, token="test-token", mode="paper", symbol=SYMBOL,
            db_path=db_path, poll_interval_seconds=poll_interval,
            max_snapshot_age_seconds=Decimal("31536000"),
            max_future_clock_skew_seconds=Decimal("5"),
        ),
        service=service,
        market_adapter=adapter or RepeatingAdapter(),
    )
    server.start()
    return server


def _live_server():
    """Live-mode server: exchange-truth wallet via the reconciler, stub feed."""
    from infra.reconciler import BalanceReconciler
    from infra.persistence.state_store import StateStore
    from tests.application.test_runner_adoption import RecordingExchangeAdapter
    db_path = os.path.join(tempfile.mkdtemp(), "live_state.db")
    store = StateStore(db_path)
    adapter = RecordingExchangeAdapter()
    result = BalanceReconciler(adapter=adapter, store=store).reconcile(
        base_asset="USDT", symbol=SYMBOL,
    )
    assert result.ok, result.report
    service = TradingEngineService(
        symbol=SYMBOL, mode="live", db_path=db_path,
        initial_balance=result.corrected_wallet.balance,
        initial_wallet=result.corrected_wallet,
        initial_positions=result.corrected_positions or {},
    )
    service.set_broker(LiveBrokerAdapter(
        exchange_adapter=adapter, event_bus=service.event_bus, clock=service.clock,
    ))
    service.mark_reconciliation_ready(True)
    server = ApiServer(
        ApiConfig(
            port=0, token="test-token", mode="live", symbol=SYMBOL,
            db_path=db_path, poll_interval_seconds=0.05,
            max_snapshot_age_seconds=Decimal("31536000"),
            max_future_clock_skew_seconds=Decimal("5"),
        ),
        service=service,
        market_adapter=adapter,
    )
    server.start()
    return server


def _request(port, method, path, token=None, body=None):
    """Real HTTP round-trip. Returns (status, payload)."""
    headers = {}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        headers["Content-Type"] = "application/json"
        body = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", method=method, data=body, headers=headers,
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


def _wait_until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


class TestSessionStart:

    def test_start_returns_201_with_session_id(self):
        with _paper_server() as server:
            status, payload = _request(
                server.port, "POST", "/api/v1/session/start",
                token="test-token", body={"strategy": "sma"},
            )
            data = payload["data"]
        assert status == 201
        assert payload["ok"] is True
        assert data["is_running"] is True
        assert data["mode"] == "paper"
        assert data["symbol"] == "BTCUSDT"
        assert data["strategy"] == "SMA_10_30"
        # session id = ISO timestamp of session start
        datetime.fromisoformat(data["session_id"])

    def test_start_requires_strategy_field(self):
        with _paper_server() as server:
            status, payload = _request(
                server.port, "POST", "/api/v1/session/start", token="test-token", body={},
            )
        assert status == 400
        assert payload["error"]["code"] == "ERR_VALIDATION"

    def test_start_unknown_strategy_rejected(self):
        with _paper_server() as server:
            status, payload = _request(
                server.port, "POST", "/api/v1/session/start",
                token="test-token", body={"strategy": "nope"},
            )
        assert status == 400
        assert payload["error"]["code"] == "ERR_VALIDATION"
        assert "sma" in payload["error"]["message"]

    def test_repeated_start_conflict_and_single_session(self):
        with _paper_server() as server:
            status1, _ = _request(
                server.port, "POST", "/api/v1/session/start",
                token="test-token", body={"strategy": "vwap"},
            )
            session_ref = server.ctx.session
            status2, payload2 = _request(
                server.port, "POST", "/api/v1/session/start",
                token="test-token", body={"strategy": "rsi"},
            )
        assert status1 == 201
        assert status2 == 409
        assert payload2["error"]["code"] == "ERR_SESSION_STATE"
        assert server.ctx.session is session_ref  # no second session/thread

    def test_start_creates_poll_thread(self):
        with _paper_server() as server:
            status, _ = _request(
                server.port, "POST", "/api/v1/session/start",
                token="test-token", body={"strategy": "sma"},
            )
            thread = server.ctx.session._thread
            assert thread is not None and thread.is_alive()
        assert status == 201

    def test_clear_state_empties_event_log(self):
        server = _paper_server()
        try:
            server.service.state_store.log_event("OrderFilled", {"symbol": SYMBOL})
            status, _ = _request(
                server.port, "POST", "/api/v1/session/start",
                token="test-token",
                body={"strategy": "sma", "clear_state": True},
            )
            rows = server.service.state_store.get_event_log(100)
        finally:
            server.stop()
        assert status == 201
        assert {
            row["event_type"] for row in rows
        } <= {"DailyRiskBaselineSet", "SafetyPriceBaselineSet:BTCUSDT"}
        assert not any(row["event_type"] == "OrderFilled" for row in rows)


class TestSessionStop:

    def test_stop_returns_200_and_stops(self):
        with _paper_server() as server:
            _request(
                server.port, "POST", "/api/v1/session/start",
                token="test-token", body={"strategy": "sma"},
            )
            status, payload = _request(
                server.port, "POST", "/api/v1/session/stop", token="test-token", body={},
            )
            data = payload["data"]
            assert not server.ctx.session.is_running
            assert not server.service.is_running
        assert status == 200
        assert data["is_running"] is False
        datetime.fromisoformat(data["stopped_at"])

    def test_repeated_stop_conflict(self):
        with _paper_server() as server:
            _request(
                server.port, "POST", "/api/v1/session/start",
                token="test-token", body={"strategy": "sma"},
            )
            status1, _ = _request(
                server.port, "POST", "/api/v1/session/stop", token="test-token", body={},
            )
            status2, payload2 = _request(
                server.port, "POST", "/api/v1/session/stop", token="test-token", body={},
            )
        assert status1 == 200
        assert status2 == 409
        assert payload2["error"]["code"] == "ERR_SESSION_STATE"

    def test_stop_without_session_conflict(self):
        with _paper_server() as server:
            status, payload = _request(
                server.port, "POST", "/api/v1/session/stop", token="test-token", body={},
            )
        assert status == 409
        assert payload["error"]["code"] == "ERR_SESSION_STATE"

    def test_start_stop_start_restart(self):
        """Restart works on the same service instance (state preserved)."""
        with _paper_server() as server:
            _request(server.port, "POST", "/api/v1/session/start",
                     token="test-token", body={"strategy": "sma"})
            _request(server.port, "POST", "/api/v1/session/stop",
                     token="test-token", body={})
            status, payload = _request(
                server.port, "POST", "/api/v1/session/start",
                token="test-token", body={"strategy": "sma"},
            )
            assert server.ctx.session.is_running
        assert status == 201
        assert payload["data"]["is_running"] is True

    def test_stop_persists_final_state(self):
        with _paper_server(adapter=QueueAdapter([]),
                           initial_balance=Decimal("100.0")) as server:
            _request(server.port, "POST", "/api/v1/session/start",
                     token="test-token", body={"strategy": "sma"})
            session = server.ctx.session
            session.attach_strategy(FixedIntentStrategy([intent("BUY", "0.05")]))
            session.tick(_snapshot("1000.0"))
            _request(server.port, "POST", "/api/v1/session/stop",
                     token="test-token", body={})
            wallet, positions = server.service.state_store.load()
        assert wallet is not None
        assert wallet.balance == Decimal("49.95")

    def test_halted_session_can_be_stopped_while_disarmed(self):
        """A safety halt must not block authenticated stop after disarming."""
        with _paper_server(adapter=QueueAdapter([]),
                           initial_balance=Decimal("100.0")) as server:
            _request(server.port, "POST", "/api/v1/session/start",
                     token="test-token", body={"strategy": "sma"})
            session = server.ctx.session
            session.attach_strategy(FixedIntentStrategy([intent("BUY", "0.05"), None]))
            session.tick(_snapshot("1000.0"))
            for price in ("950.0", "900.0", "850.0", "820.0", "800.0"):
                session.tick(_snapshot(price))
            assert session.halted_reason == "daily_loss"
            assert not session.is_running
            assert server.service.is_halted

            status, payload = _request(
                server.port, "POST", "/api/v1/session/stop", token="test-token", body={},
            )
            assert not server.service.is_running
            assert session.is_closed

        assert status == 200
        assert payload["data"]["is_running"] is False


class TestSessionView:

    def test_session_view_before_start(self):
        with _paper_server() as server:
            _, payload = _request(server.port, "GET", "/api/v1/session", token="test-token")
            data = payload["data"]
        assert data["session_active"] is False
        assert data["session_running"] is False
        assert data["poll_count"] == 0
        assert data["tick_count"] == 0
        assert data["last_snapshot"] is None
        assert data["halted_reason"] is None

    def test_session_view_reflects_polling(self):
        with _paper_server(poll_interval=0.05) as server:
            _request(server.port, "POST", "/api/v1/session/start",
                     token="test-token", body={"strategy": "sma"})
            ok = _wait_until(lambda: server.ctx.session.poll_count >= 1)
            _, payload = _request(server.port, "GET", "/api/v1/session", token="test-token")
            data = payload["data"]
        assert ok, "poll loop never fetched a snapshot"
        assert data["session_active"] is True
        assert data["session_running"] is True
        assert data["poll_count"] >= 1
        assert data["tick_count"] >= 1
        assert data["last_snapshot"] is not None
        assert data["last_snapshot"]["last_trade_price"] == "1000.0"
        assert data["safety"]["circuit_breaker_active"] is False

    def test_session_view_after_stop(self):
        with _paper_server() as server:
            _request(server.port, "POST", "/api/v1/session/start",
                     token="test-token", body={"strategy": "sma"})
            _request(server.port, "POST", "/api/v1/session/stop",
                     token="test-token", body={})
            _, payload = _request(server.port, "GET", "/api/v1/session", token="test-token")
            data = payload["data"]
        assert data["session_active"] is True
        assert data["session_running"] is False
        assert data["poll_count"] >= 1
        assert data["halted_reason"] is None

    def test_status_contract_still_valid(self):
        with _paper_server() as server:
            _, payload = _request(server.port, "GET", "/api/v1/status", token="test-token")
        data = payload["data"]
        assert data["mode"] == "paper"
        assert data["balance"] == "14.0"
        assert isinstance(data["balance"], str)


class TestStrategyRoute:

    def test_strategy_replace_while_running(self):
        with _paper_server() as server:
            _request(server.port, "POST", "/api/v1/session/start",
                     token="test-token", body={"strategy": "sma"})
            status, payload = _request(
                server.port, "POST", "/api/v1/session/strategy",
                token="test-token", body={"strategy": "zscore"},
            )
            assert server.service.active_strategy.strategy_id == "ZSCORE_20"
        assert status == 200
        assert payload["data"]["active_strategy"] == "ZSCORE_20"

    def test_strategy_unknown_rejected(self):
        with _paper_server() as server:
            status, payload = _request(
                server.port, "POST", "/api/v1/session/strategy",
                token="test-token", body={"strategy": "nope"},
            )
        assert status == 400
        assert payload["error"]["code"] == "ERR_VALIDATION"


class TestAdapterFailure:

    def test_poll_survives_adapter_failure(self):
        with _paper_server(adapter=RepeatingAdapter(fail=True), poll_interval=0.05) as server:
            _request(server.port, "POST", "/api/v1/session/start",
                     token="test-token", body={"strategy": "sma"})
            time.sleep(0.2)
            status, payload = _request(
                server.port, "GET", "/api/v1/session", token="test-token",
            )
            data = payload["data"]
            assert data["session_running"] is True
            assert data["tick_count"] == 0  # failed fetches never tick
            # session still controllable
            stop_status, _ = _request(
                server.port, "POST", "/api/v1/session/stop", token="test-token", body={},
            )
        assert status == 200
        assert stop_status == 200


class TestAuthBoundary:

    def test_control_posts_require_token(self):
        with _paper_server() as server:
            status, payload = _request(
                server.port, "POST", "/api/v1/session/start", body={"strategy": "sma"},
            )
        assert status == 401
        assert payload["error"]["code"] == "ERR_UNAUTHORIZED"

    def test_wrong_token_rejected(self):
        with _paper_server() as server:
            status, _ = _request(
                server.port, "POST", "/api/v1/session/stop", token="wrong", body={},
            )
        assert status == 401

    def test_arm_and_control_need_auth_in_live(self):
        with _live_server() as server:
            status, _ = _request(
                server.port, "POST", "/api/v1/mode/live/arm",
                body={"phrase": LIVE_ARM_PHRASE},
            )
        assert status == 401


class TestLiveArmGate:

    def test_live_actions_unarmed_403(self):
        with _live_server() as server:
            for path, body in (
                ("/api/v1/session/start", {"strategy": "sma"}),
                ("/api/v1/session/stop", {}),
                ("/api/v1/session/strategy", {"strategy": "sma"}),
            ):
                status, payload = _request(
                    server.port, "POST", path, token="test-token", body=body,
                )
                assert status == 403, path
                assert payload["error"]["code"] == "ERR_LIVE_NOT_ARMED", path
            # and no session was created
            assert server.ctx.session is None

    def test_arm_wrong_phrase_403(self):
        with _live_server() as server:
            status, payload = _request(
                server.port, "POST", "/api/v1/mode/live/arm",
                token="test-token", body={"phrase": "nope"},
            )
            assert not server.arm.is_armed
        assert status == 403
        assert payload["error"]["code"] == "ERR_LIVE_NOT_ARMED"

    def test_arm_missing_phrase_400(self):
        with _live_server() as server:
            status, payload = _request(
                server.port, "POST", "/api/v1/mode/live/arm", token="test-token", body={},
            )
        assert status == 400
        assert payload["error"]["code"] == "ERR_VALIDATION"

    def test_arm_paper_mode_409(self):
        with _paper_server() as server:
            status, payload = _request(
                server.port, "POST", "/api/v1/mode/live/arm",
                token="test-token", body={"phrase": LIVE_ARM_PHRASE},
            )
        assert status == 409
        assert payload["error"]["code"] == "ERR_SESSION_STATE"

    def test_armed_live_start_stop_and_reset(self):
        """Arm -> start -> stop resets the gate: next start needs a new arm."""
        with _live_server() as server:
            status, payload = _request(
                server.port, "POST", "/api/v1/mode/live/arm",
                token="test-token", body={"phrase": LIVE_ARM_PHRASE},
            )
            assert status == 200
            assert payload["data"]["armed"] is True
            start_status, _ = _request(
                server.port, "POST", "/api/v1/session/start",
                token="test-token", body={"strategy": "sma"},
            )
            assert start_status == 201
            assert server.ctx.session is not None
            stop_status, _ = _request(
                server.port, "POST", "/api/v1/session/stop",
                token="test-token", body={},
            )
            assert stop_status == 200
            assert not server.arm.is_armed  # arm resets on session stop
            status2, payload2 = _request(
                server.port, "POST", "/api/v1/session/start",
                token="test-token", body={"strategy": "sma"},
            )
        assert status2 == 403
        assert payload2["error"]["code"] == "ERR_LIVE_NOT_ARMED"

    def test_live_session_runs_through_shared_pipeline(self):
        """Armed live session ticks the real pipeline (stub exchange)."""
        with _live_server() as server:
            _request(server.port, "POST", "/api/v1/mode/live/arm",
                     token="test-token", body={"phrase": LIVE_ARM_PHRASE})
            _request(server.port, "POST", "/api/v1/session/start",
                     token="test-token", body={"strategy": "sma"})
            session = server.ctx.session
            session.attach_strategy(FixedIntentStrategy([intent("BUY", "0.05")]))
            session.tick(_snapshot("1000.0"))
            assert server.service.trade_count == 1
            _, payload = _request(server.port, "GET", "/api/v1/status", token="test-token")
            assert payload["data"]["is_running"] is True


class TestServerShutdown:

    def test_server_stop_stops_running_session(self):
        server = _paper_server()
        _request(server.port, "POST", "/api/v1/session/start",
                 token="test-token", body={"strategy": "sma"})
        assert server.ctx.session.is_running
        server.stop()
        assert not server.ctx.session.is_running
        assert not server.service.is_running

    def test_server_stop_disarms_live(self):
        server = _live_server()
        _request(server.port, "POST", "/api/v1/mode/live/arm",
                 token="test-token", body={"phrase": LIVE_ARM_PHRASE})
        assert server.arm.is_armed
        server.stop()
        assert not server.arm.is_armed


class TestConcurrency:

    def test_parallel_starts_single_session(self):
        with _paper_server() as server:
            results = []
            errors = []

            def fire():
                try:
                    status, _ = _request(
                        server.port, "POST", "/api/v1/session/start",
                        token="test-token", body={"strategy": "sma"},
                    )
                    results.append(status)
                except Exception as exc:  # noqa: BLE001
                    errors.append(exc)

            threads = [threading.Thread(target=fire) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10)
            assert not errors
        assert sorted(results) == [201, 409, 409, 409]
        assert server.ctx.session is not None
        assert server.ctx.session._thread is not None
        assert server.ctx.session._thread.is_alive() or not server.ctx.session.is_running

    def test_parallel_stop_no_race(self):
        with _paper_server() as server:
            _request(server.port, "POST", "/api/v1/session/start",
                     token="test-token", body={"strategy": "sma"})
            results = []

            def fire():
                status, _ = _request(
                    server.port, "POST", "/api/v1/session/stop",
                    token="test-token", body={},
                )
                results.append(status)

            threads = [threading.Thread(target=fire) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10)
        assert sorted(results) == [200, 409, 409, 409]
        assert not server.ctx.session.is_running
