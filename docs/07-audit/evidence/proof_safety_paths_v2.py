import os, sys, json, tempfile, traceback
from decimal import Decimal
sys.path.insert(0, os.environ["QT_COPY"])
from tests.api.rest.test_session_control import (
    _paper_server, _request, _snapshot, QueueAdapter, FixedIntentStrategy, intent)
from application.trading_service import TradingEngineService
out = {}

# P1b: halt with a SMALL position so RiskEngine would approve a new BUY
with _paper_server(adapter=QueueAdapter([]), initial_balance=Decimal("1000.0")) as server:
    _request(server.port, "POST", "/api/v1/session/start", token="test-token", body={"strategy": "sma"})
    s = server.ctx.session
    s.attach_strategy(FixedIntentStrategy([intent("BUY", "0.25")] + [None]*10))
    for p in ("1000.0", "900.0", "800.0", "700.0", "600.0", "590.0"):
        s.tick(_snapshot(p))
    out["P1b_halted_reason"] = s.halted_reason
    out["P1b_session_is_running"] = s.is_running
    out["P1b_service_is_running"] = server.service.is_running
    out["P1b_open_position_qty_at_halt"] = {k: str(v.quantity) for k, v in server.service.get_positions().items()}
    body = {"symbol": "BTCUSDT", "side": "BUY", "order_type": "MARKET", "quantity": "0.01"}
    st, b = _request(server.port, "POST", "/api/v1/orders", token="test-token", body=body)
    out["P1b_rest_BUY_after_halt"] = [st, b]
    out["P1b_trade_count"] = server.service.trade_count
    out["P1b_position_after"] = {k: str(v.quantity) for k, v in server.service.get_positions().items()}
    st, b = _request(server.port, "POST", "/api/v1/session/stop", token="test-token", body={})
    out["P1b_session_stop_http"] = st
    out["P1b_service_is_running_after_stop_attempt"] = server.service.is_running
    # does a later direct tick still run the pipeline?
    r = s.tick(_snapshot("590.0"))
    out["P1b_tick_after_halt_returns"] = "None (blocked again by daily-loss check)" if r is None else "processed"

# P4/P5 capture the exception directly
def fresh():
    svc = TradingEngineService(symbol="BTCUSDT", mode="paper", db_path=os.path.join(tempfile.mkdtemp(), "p.db"),
                               initial_balance=Decimal("1000"))
    svc.start(); return svc
svc = fresh()
snap = _snapshot("1000.0")
svc.paper_broker.update_snapshot(snap)
from core.contracts.trade_intent import TradeIntent
try:
    r = svc.submit_intent(TradeIntent(symbol="ETHUSDT", side="BUY", order_type="MARKET", quantity=Decimal("0.01"), strategy_id="API"), snap)
    out["P4_result"] = repr(r)
except Exception as e:
    out["P4_exception"] = f"{type(e).__name__}: {e}"
    out["P4_tb_tail"] = traceback.format_exc().splitlines()[-6:]
out["P4_wallet_after"] = [str(svc.get_wallet().balance), str(svc.get_wallet().available), str(svc.get_wallet().reserved)]

svc = fresh()
svc.paper_broker.update_snapshot(snap)
before = (str(svc.get_wallet().balance), str(svc.get_wallet().available))
try:
    r = svc.submit_intent(TradeIntent(symbol="BTCUSDT", side="SELL", order_type="MARKET", quantity=Decimal("0.01"), strategy_id="API"), snap)
    out["P5_result"] = repr(r)
except Exception as e:
    out["P5_exception"] = f"{type(e).__name__}: {e}"
    out["P5_tb_tail"] = traceback.format_exc().splitlines()[-6:]
out["P5_wallet_before"] = before
out["P5_wallet_after"] = [str(svc.get_wallet().balance), str(svc.get_wallet().available)]
out["P5_positions_after"] = {k: [str(v.quantity), v.is_closed] for k, v in svc.get_positions().items()}
print(json.dumps(out, indent=2, default=str))
