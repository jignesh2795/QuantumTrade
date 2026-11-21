# QuantumTrade v1.6 — Execution-Safety Audit

**Audit date:** 2026-11-21 · **Baseline:** branch `v1.6`, HEAD `8fae47794f6770f9d45497759733dfd95fc326aa` (verified)
**Scope:** read-only source trace plus offline, deterministic, loopback-only paper-mode probes on an isolated *copy* of the tree.
**Not done:** no exchange or testnet contact, no order submitted to any venue, no application/trading/risk code modified.

## 0. Verdict

| ID | Finding | Status |
|---|---|---|
| **SAF-01** | A BotSession daily-loss halt does not stop the service; REST `POST /orders` still fills orders afterwards | **OPEN — DEMONSTRATED (paper, offline)** |
| **SAF-02** | REST returns `201 SUBMITTED` when the broker returned nothing (failed / unknown / cancelled / timed-out) | **OPEN — DEMONSTRATED (stub, offline)** |
| SAF-03 | Unknown exchange outcomes are swallowed; no reconciliation or trading latch | OPEN — source-verified, stub-demonstrated |
| SAF-04 | After a halt, `session/stop` returns 409, so the service is never stopped and the live arm is never reset | OPEN — DEMONSTRATED (paper) for stop/409; live arm consequence source-verified only |
| SAF-05 | A SELL with no open position is approved by RiskEngine; wallet is credited, then PositionManager raises; API returns 500 | OPEN — DEMONSTRATED (paper) |
| SAF-06 | Order symbol is not validated against the service symbol; wrong symbol yields HTTP 500 after an `OrderApproved` event | OPEN — DEMONSTRATED (paper) |
| SAF-07 | No request-level idempotency on REST | OPEN — DEMONSTRATED (paper) |
| SAF-08 | API live mode skips startup reconciliation; wallet is a fictional default balance. API "live" is hard-wired to Binance **testnet** | OPEN — source-verified |
| SAF-09 | Safety checks (circuit breaker, spread, hourly rate, daily loss) run only in `BotSession.tick`, never at order submission | OPEN — source-verified (root cause of SAF-01) |
| SAF-10 | No staleness check on the snapshot REST uses; no periodic balance/position reconciliation | OPEN — source-verified |
| SAF-11 | No emergency-stop control exists; `KillSwitch`/`CapitalManager` are not wired into the shipped path; `max_consecutive_losses` is declared but unenforced | OPEN — source-verified |
| SAF-12 | Halt leaves an open position unmanaged (no flatten, trailing stop no longer evaluated) | OPEN — source-verified; policy decision needed |

**The previously reported critical finding is confirmed.** It stays **OPEN** until independently demonstrated as fixed.
It is a paper-mode reproduction, not evidence of a live-exchange exploit; API "live" mode cannot currently reach mainnet (SAF-08).

## 1. Order-entry call graph (verified by `grep` over all non-test code)

Every non-test caller of an order primitive (`process_intent`, `submit_order`, `execute_order`, `execution_engine.execute`):

| Entry route | Path | Safety checks applied |
|---|---|---|
| Strategy loop (`paper_trade.py`, `live_trade.py`, API session) | `BotSession.tick` → `TradingEngineService.process_snapshot` → `_execute_intent` → `submit_intent` → `OrderManager.process_intent` → `RiskEngine.evaluate` → `broker.execute_order` | `is_safe_to_trade` (breaker, price move, spread, hourly rate), `check_daily_loss`, risk checks |
| **REST `POST /api/v1/orders`** | `handle_order_submit` → `service.submit_intent` → same as above | live arm gate, `service.is_running`, field validation, risk checks **only** |
| CLI | `paper_trade.py` / `live_trade.py` construct `BotSession` (lines 291–293, 171–172). `frontend/cli` contains no order primitive calls | via BotSession |
| WebSocket | `api/websocket/commands.py` handles only `ping/subscribe/unsubscribe/sync`. **No order or control op** | n/a |
| Backtest | `core/backtest/backtest_runner.py:164,176` simulated | n/a (offline) |
| **Legacy** `adapters/live/live_trading_engine.py:256,280` | Independent path with its own safety call; imported only by `examples/live_trading_example.py` and tests | Not reachable from shipped entry points |

`application/trading_service.py:206 submit_intent` is the only shared choke point, and it contains **no** safety-monitor, halt, breaker, snapshot-freshness, symbol, or position-existence check.
It checks `_is_running` (line 212) and then calls `OrderManager`/`RiskEngine`.

## 2. Evidence for SAF-01 (the critical finding)

**Source:**
- `application/bot_session.py:385-391 _halt()` sets `_halted_reason` and `_running = False`; it does **not** call `service.stop()` or set `_closed`.
- `application/bot_session.py:298 check_daily_loss(...)` is evaluated only inside `tick()`.
- `api/rest/routes/orders.py:155` gates on `service.is_running`, which is still `True` after a halt.
- `api/rest/routes/orders.py:167` takes `session.last_snapshot` without consulting `session.halted_reason`.
- `api/rest/routes/session_control.py:183` rejects `stop` with 409 when `not session.is_running`, which is exactly the post-halt state.

**Offline reproduction** (`docs/07-audit/evidence/proof_safety_paths_v2.py`, output in `proof_output_run2.json`):
paper server, initial balance 1000, scripted strategy buys 0.25 BTC at 1000, price walks 1000→590 in ≤15% steps.

```
halted_reason: daily_loss          session_is_running: false        service_is_running: true
POST /api/v1/orders BUY MARKET 0.01  ->  201 {"status":"FILLED", ...}   (position 0.25 -> 0.26)
POST /api/v1/session/stop            ->  409 ERR_SESSION_STATE          (service still running)
direct session.tick() after halt     ->  None (tick path correctly re-blocks)
```

So the same halted account is blocked on the tick path and **open** on the REST path.

**Methodology note (honest record).** My first reproduction (`proof_output_run1_inconclusive_P1.json`, key `P1_*`) was *inconclusive*:
the post-halt BUY was rejected (422) by the RiskEngine position-size cap because that scenario held a large position, not because of any halt check.
I redesigned the scenario so RiskEngine would approve the order; the result above is from that second run. Both outputs are preserved.

## 3. Requested investigation items

| # | Item | Result |
|---|---|---|
| 1 | Daily-loss halt propagation | Latched only in `BotSession._halted_reason`; not visible to `TradingEngineService`/REST (SAF-01). Check uses local `datetime.now()` for rollover in `live_safety_monitor.py:159` while trade-count reset uses snapshot UTC date (`application/bot_session.py:274-279`); a day change silently resets the baseline to current equity. `current_equity or current_balance` (`:161,:169`) falls back to balance when equity is Decimal 0. |
| 2 | Emergency stop | **None exists** (SAF-11). `LiveSafetyMonitor` docstring says "Can emergency stop everything" but no such method exists. |
| 3 | Session stop vs service stop | `BotSession.stop` → `service.stop` (`:131-146`), but unreachable after a halt via REST (SAF-04). `ApiServer.stop` (`api/server.py:110`) only stops a session that `is_running`, so a halted session leaves the service running at shutdown. |
| 4 | REST after halt | Accepted (SAF-01). |
| 5 | Restart / reauthorization | `LiveArm` is in-memory per process (`api/auth.py`), so a process restart is fail-closed for the live arm. Within a process, a halted session can be restarted with `session/start` (409 only when `is_running`), arm still set (reset only on a successful stop). API service does **not** restore persisted wallet/positions on start (no `state_store.load` outside CLI/status code) — see SAF-08. |
| 6 | Duplicates / idempotency | `BinanceAdapter.submit_order` derives `newClientOrderId` from the system order id and handles −2010 (`adapters/exchange/binance_adapter.py:210-232` (client id at 218; duplicate handling at 230-232)), so retries *within one submit call* are idempotent. REST has no idempotency key: two identical POSTs created two distinct orders with different ids (SAF-07). |
| 7 | Unknown outcomes | `LiveBrokerAdapter.execute_order` (`broker_facade.py:179-231`) returns `None` on submit exception (`:190`), swallows cancel failure on LIMIT timeout (`:222-224`), and `submit_intent` then returns `(True, None, None)` (`trading_service.py:242`). REST maps that to `201 SUBMITTED` (`orders.py:207`). The order stays APPROVED with no terminal event. Outcome is not recorded as unknown, not reconciled, trading is not latched (SAF-02/03). Retried signed POSTs reuse one signature/timestamp (`adapters/exchange/binance_adapter.py:319-323,336-346,356-407` (sign/body are built once before `_request` retries at 377-407)), so a stale-timestamp error on retry (−1021) would surface as a hard failure after possible first-attempt acceptance: **UNKNOWN, untested**. |
| 8 | Risk-validation consistency | Same `RiskEngine` for all routes, but: SELL is unconditionally approved (`risk_engine.py:221`) with no position check (SAF-05); position cap uses cash `wallet.balance`, not equity (`:238`); no exchange filters (no `exchangeInfo`/`LOT_SIZE`/`tickSize` anywhere in non-test code), only hard-coded $5.50 min notional; `max_consecutive_losses` unused (SAF-11). |
| 9 | Paper/live separation | One `TradingEngineService` with a `mode` flag; live broker injected via `set_broker`. REST arm gate reads `ctx.config.mode`, not `service.mode`; both derive from the same config in the default wiring, but an injected service (as tests do) can disagree. Separate default DB paths per mode (`api/config.py`). API live adapter is hard-coded `testnet=True` (`api/server.py:75`); `live_trade.py` requires `--testnet` or the typed phrase (`:331-338`). |
| 10 | Stale data / balance | REST uses `session.last_snapshot` with no age check (`orders.py:167`). `position_check_interval_seconds` is declared (`live_safety_monitor.py:50`) but unused: no periodic reconciliation. Startup-only reconciliation exists in `live_trade.py:136` but not in the API path (SAF-08). |

## 4. Existing tests relevant to safety (inspected, then run)

- `tests/api/rest/test_session_control.py::test_halted_session_stop_conflicts` (`:340`) asserts stop → 409 after halt. It does **not** submit an order and thereby documents, without testing, the stuck state.
- `tests/api/rest/test_orders.py` (≈45 tests) covers validation, arm gate, risk rejection, concurrency, pipeline integrity. **No test submits after a halt, circuit-breaker trip, spread breach or hourly-rate limit.**
- `tests/application/test_bot_session.py`, `test_runner_adoption.py` cover halt on the tick path (paper and live profile).
- **Missing:** REST-after-halt; unknown-outcome; duplicate request; naked SELL; wrong symbol; stale snapshot; restart-without-reauthorization; emergency stop.

Full-suite result on the isolated copy: **1204 passed, 1 failed** (`docs/07-audit/evidence/run_tests_full.log`). The failure is unrelated to order safety (see Reconciliation §4). None of the 1204 passing tests contradicts SAF-01…SAF-12.

## 5. Proposed remediation architecture (PROPOSED — not implemented)

Constraint: `core/**` is locked by repository instructions, so implement in `application/` and `api/`.

1. **Single order gate inside `TradingEngineService.submit_intent`.** Pre-trade checks, in order: service running → **service-level `HaltState`** (latched, reason, timestamp) → mode armed (inject an `ArmPolicy`; live default deny) → symbol allow-list equals service symbol → snapshot age ≤ `max_snapshot_age` → `LiveSafetyMonitor` breaker/spread/hourly rate → daily-loss recomputed at submit time from current equity → SELL ≤ open position quantity (no naked SELL) → RiskEngine → venue filters (min notional, lot size, tick size).
2. **Latched halt.** `BotSession._halt` and any safety trip call `service.halt(reason)`. Only an explicit operator `resume` (live: re-arm with the phrase) clears it. Restart starts HALTED for live.
3. **Typed outcomes.** Replace `Optional[ExchangeOrder]` with `SubmitOutcome ∈ {FILLED, PARTIAL, REJECTED, UNKNOWN}`. REST maps UNKNOWN to `202 Accepted` with `outcome: "UNKNOWN"`, never `201 SUBMITTED`.
4. **Unknown-outcome protocol.** On UNKNOWN: latch new submissions for that symbol, query by `clientOrderId`, and reconcile wallet/position from the exchange before clearing. Persist the pending record so it survives restart.
5. **Request idempotency.** Optional `Idempotency-Key` header or `client_request_id` field, persisted in the StateStore, mapping to the first outcome; replays return the stored result. Derive the venue `clientOrderId` from it.
6. **Emergency stop.** `POST /api/v1/session/emergency-stop`: halt + cancel open orders + disarm, callable in any state (including after a halt). Fix SAF-04 by making stop idempotent in the halted state.
7. **Error mapping.** Convert `ValueError`s from the execution/position layers to 4xx/409 with state-consistent rollback (SAF-05/06): validate before the `OrderApproved` event.
8. **API live startup** must run `BalanceReconciler` like `live_trade.py`, or refuse to start.

## 6. Regression test matrix (PROPOSED; all offline, mock/fixture based)

| # | Scenario | Expected |
|---|---|---|
| T1 | Halt via daily loss → REST BUY | 423/409, no order event, wallet unchanged |
| T2 | Halt → REST SELL (risk-reducing) | Policy decision; document and test the chosen behavior |
| T3 | Circuit breaker active → REST BUY | blocked |
| T4 | Spread above limit → REST BUY | blocked |
| T5 | Hourly trade cap reached → REST BUY | blocked |
| T6 | Emergency stop during active strategy → any route | all blocked; open orders cancelled (mock) |
| T7 | Halted → `session/stop` | 200, idempotent, service stopped, arm reset |
| T8 | Process restart (live profile) → order without re-arm | 403 |
| T9 | Exchange stub raises after acceptance → REST | 202 UNKNOWN; trading latched; reconcile clears |
| T10 | Cancel fails on LIMIT timeout | outcome UNKNOWN, not dropped |
| T11 | Same `Idempotency-Key` twice | one order, same response |
| T12 | SELL with no position / qty > position | 422, wallet and positions unchanged |
| T13 | Symbol ≠ service symbol | 422, no `OrderApproved` event |
| T14 | Snapshot older than limit | 409 ERR_STALE_MARKET_DATA |
| T15 | Armed live config but service in paper (and inverse) | 409 mode mismatch |
| T16 | Parallel REST + tick submissions after halt | none execute |

## 7. Reproducing this audit

All commands used an isolated copy, with a non-loopback socket/DNS guard on `PYTHONPATH` (outside the repo):
```
PYTHONPATH=/home/claude/audit/guard python3 run_tests.py                       # full suite
PYTHONPATH=/home/claude/audit/guard:<copy> QT_COPY=<copy> python3 docs/07-audit/evidence/proof_safety_paths_v2.py
```
The guard source is reproduced in the Changelog appendix. The probes use only paper mode, in-memory stubs, and `127.0.0.1`.

**Status of this document: SAF-01 and SAF-02 remain OPEN. No fix has been applied or verified.**
