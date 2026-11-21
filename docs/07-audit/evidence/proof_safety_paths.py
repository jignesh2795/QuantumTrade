"""Offline, loopback-only demonstration scripts (run against an isolated COPY of v1.6).
No exchange contact. Paper mode + in-memory stubs only. Does not modify repo files."""
import os, sys, tempfile, json
from decimal import Decimal
sys.path.insert(0, os.environ["QT_COPY"])
from tests.api.rest.test_session_control import (
    _paper_server, _request, _snapshot, QueueAdapter, FixedIntentStrategy, intent)

out = {}

# ---- P1: REST order submission after a daily-loss halt (paper mode) ----
with _paper_server(adapter=QueueAdapter([]), initial_balance=Decimal("100.0")) as server:
    _request(server.port, "POST", "/api/v1/session/start", token="test-token", body={"strategy": "sma"})
    s = server.ctx.session
    s.attach_strategy(FixedIntentStrategy([intent("BUY", "0.05"), None]))
    s.tick(_snapshot("1000.0"))
    for p in ("950.0", "900.0", "850.0", "820.0", "800.0"):
        s.tick(_snapshot(p))
    out["P1_session_halted_reason"] = s.halted_reason
    out["P1_session_is_running"] = s.is_running
    out["P1_service_is_running"] = server.service.is_running
    out["P1_safety_check_daily_loss_still_true"] = server.service.safety_monitor.check_daily_loss(
        server.service.get_wallet().balance, current_equity=s._equity(s.last_snapshot))
    st, body = _request(server.port, "POST", "/api/v1/orders", token="test-token",
                        body={"symbol": "BTCUSDT", "side": "BUY", "order_type": "MARKET", "quantity": "0.01"})
    out["P1_rest_buy_after_halt_http_status"] = st
    out["P1_rest_buy_after_halt_body"] = body
    st2, b2 = _request(server.port, "POST", "/api/v1/session/stop", token="test-token", body={})
    out["P1_session_stop_after_halt_http_status"] = st2
    out["P1_service_is_running_after_stop_attempt"] = server.service.is_running
    st3, b3 = _request(server.port, "POST", "/api/v1/orders", token="test-token",
                       body={"symbol": "BTCUSDT", "side": "BUY", "order_type": "MARKET", "quantity": "0.01"})
    out["P1_second_buy_http_status"] = st3

# ---- P2: unknown/failed live submission reported as 201 SUBMITTED ----
from application.trading_service import TradingEngineService
from adapters.broker_facade import LiveBrokerAdapter
from adapters.exchange.exchange_adapter import ExchangeAdapter
class BoomExchange:
    is_connected = True
    def connect(self): return True
    def disconnect(self): pass
    def submit_order(self, order): raise RuntimeError("Network error: timed out (simulated; outcome unknown)")
svc = TradingEngineService(symbol="BTCUSDT", mode="live", db_path=os.path.join(tempfile.mkdtemp(), "x.db"),
                           initial_balance=Decimal("100"))
svc.set_broker(LiveBrokerAdapter(BoomExchange(), svc.event_bus, svc.clock))
svc.start()
ok, exo, reason = svc.submit_intent(intent("BUY", "0.006"), _snapshot("1000.0"))
out["P2_submit_intent_return"] = [ok, repr(exo), reason]
out["P2_trade_count_after"] = svc.trade_count
out["P2_wallet_reserved_after"] = str(getattr(svc.get_wallet(), "reserved", "n/a"))
# handler-level mapping
from api.rest.context import ApiContext
from api.config import ApiConfig
from api.auth import LiveArm
from api.rest.routes.orders import handle_order_submit
arm = LiveArm(); arm.arm("I understand this uses real money")
svc.broker.exchange_adapter = BoomExchange()
ctx = ApiContext(config=ApiConfig(port=1, token="t", mode="live"), service=svc, arm=arm)
class _Sess:  # minimal session stub providing last_snapshot only
    last_snapshot = _snapshot("1000.0")
ctx.session = _Sess()
code, body = handle_order_submit(ctx, {"symbol": "BTCUSDT", "side": "BUY", "order_type": "MARKET", "quantity": "0.006"})
out["P2_rest_handler_result"] = [code, body]

# ---- P3: no idempotency on REST: identical bodies create distinct orders ----
with _paper_server(adapter=QueueAdapter([]), initial_balance=Decimal("1000.0")) as server:
    _request(server.port, "POST", "/api/v1/session/start", token="test-token", body={"strategy": "sma"})
    server.ctx.session.tick(_snapshot("1000.0"))
    ids = []
    for _ in range(2):
        st, b = _request(server.port, "POST", "/api/v1/orders", token="test-token",
                         body={"symbol": "BTCUSDT", "side": "BUY", "order_type": "MARKET", "quantity": "0.01"})
        ids.append([st, b.get("data", b).get("exchange_order_id")])
    out["P3_two_identical_posts"] = ids

# ---- P4: symbol not validated against service symbol ----
with _paper_server(adapter=QueueAdapter([]), initial_balance=Decimal("1000.0")) as server:
    _request(server.port, "POST", "/api/v1/session/start", token="test-token", body={"strategy": "sma"})
    server.ctx.session.tick(_snapshot("1000.0"))
    st, b = _request(server.port, "POST", "/api/v1/orders", token="test-token",
                     body={"symbol": "ETHUSDT", "side": "BUY", "order_type": "MARKET", "quantity": "0.01"})
    out["P4_other_symbol_http_status"] = st
    out["P4_other_symbol_body"] = b
    out["P4_positions"] = {k: str(v.quantity) for k, v in server.service.get_positions().items()}

# ---- P5: SELL with no position (spot short) ----
with _paper_server(adapter=QueueAdapter([]), initial_balance=Decimal("1000.0")) as server:
    _request(server.port, "POST", "/api/v1/session/start", token="test-token", body={"strategy": "sma"})
    server.ctx.session.tick(_snapshot("1000.0"))
    st, b = _request(server.port, "POST", "/api/v1/orders", token="test-token",
                     body={"symbol": "BTCUSDT", "side": "SELL", "order_type": "MARKET", "quantity": "0.01"})
    out["P5_naked_sell_http_status"] = st
    out["P5_naked_sell_body"] = b
    out["P5_wallet_balance"] = str(server.service.get_wallet().balance)
    out["P5_positions"] = {k: [str(v.quantity), v.is_closed] for k, v in server.service.get_positions().items()}

print(json.dumps(out, indent=2, default=str))
