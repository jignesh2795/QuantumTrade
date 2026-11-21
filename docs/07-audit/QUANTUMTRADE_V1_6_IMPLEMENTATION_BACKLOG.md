# QuantumTrade v1.6 — Evidence-Based Implementation Backlog

**Status:** PROPOSED. Nothing here is implemented. Source of evidence: `QUANTUMTRADE_V1_6_SAFETY_AUDIT.md` (SAF-xx) and `QUANTUMTRADE_V1_6_SOURCE_RECONCILIATION.md` (INC-xx).
Constraint: `core/**` is locked by repository instructions, so P0/P1 fixes go in `application/` and `api/` unless an explicit decision unlocks `core/`.
Risk of implementation: L = low, M = medium, H = high.

## P0 — Critical safety / reliability

### P0-1 Service-level latched halt enforced at the order boundary (SAF-01, SAF-04, SAF-09, SAF-12)
- **Problem:** A daily-loss halt only sets `BotSession._halted_reason`; REST `POST /orders` still fills; `session/stop` returns 409 afterwards.
- **Evidence:** `application/bot_session.py:385-391`, `:298`; `application/trading_service.py:206-242`; `api/rest/routes/orders.py:155,167`; `api/rest/routes/session_control.py:183`; reproduction `docs/07-audit/evidence/proof_safety_paths_v2.py`.
- **Solution:** Add `HaltState` to `TradingEngineService` (`halt(reason)`, `resume()`, `is_halted`). `submit_intent` rejects when halted. `BotSession._halt` calls `service.halt`. Make `session/stop` idempotent in the halted state. Decide policy for risk-reducing SELLs and open-position handling during a halt, and document it.
- **Dependencies:** none. **Risk:** M (touches the single choke point).
- **Regression tests:** T1, T2, T6, T7, T16 in the safety audit matrix.
- **Acceptance:** after any halt, no route can open or increase exposure; stop works after halt; verified by an independent reviewer re-running the reproduction and seeing rejection.

### P0-2 Pre-trade safety checks at submission, not only per tick (SAF-09)
- **Problem:** Circuit breaker, spread, hourly rate and daily loss are evaluated only in `BotSession.tick`.
- **Evidence:** `application/bot_session.py:283,298`; `adapters/safety/live_safety_monitor.py:84-135`.
- **Solution:** A single `pre_trade_check(intent, snapshot)` in the service that runs the monitor checks and a submit-time daily-loss recomputation; both tick and REST call it. Retain the tick check as a halt trigger.
- **Dependencies:** P0-1. **Risk:** M (the monitor's `is_safe_to_trade` mutates `_last_price`; calling it twice per tick changes breaker semantics, so split a read-only check from the price-tracking update).
- **Tests:** T3, T4, T5. **Acceptance:** REST BUY is blocked under each condition.

### P0-3 Typed order outcomes; never report success for an unknown result (SAF-02, SAF-03)
- **Problem:** Broker returns `None` on failure/timeout; service returns `(True, None, None)`; REST answers `201 SUBMITTED`. Cancel failures are swallowed.
- **Evidence:** `adapters/broker_facade.py:190,222-224`; `trading_service.py:242`; `orders.py:207`; probe P2.
- **Solution:** `SubmitOutcome` ∈ {FILLED, PARTIAL, REJECTED, UNKNOWN}; UNKNOWN persists a pending record, latches new submissions for the symbol, and triggers query-by-`clientOrderId` reconciliation. REST maps UNKNOWN to `202` with `outcome: UNKNOWN`.
- **Dependencies:** P0-1 (latch mechanism). **Risk:** H (changes the broker contract; live behavior).
- **Tests:** T9, T10 using mock exchange adapters only. **Acceptance:** no code path converts an unconfirmed submission into a success response.

### P0-4 Naked-SELL and wrong-symbol protection with consistent state (SAF-05, SAF-06)
- **Problem:** SELL with no position is approved; the wallet is credited before `PositionManager` raises; symbol mismatch yields HTTP 500 after `OrderApproved`.
- **Evidence:** `core/risk/risk_engine.py:221`; `core/position/position_manager.py:201`; probes P4/P5.
- **Solution:** In the service gate (not `core/`): require symbol == service symbol; require SELL quantity ≤ open position; map residual `ValueError` to 4xx. Verify whether the divergent wallet was persisted by `StateStore` (not verified in this audit) and add a recovery check.
- **Dependencies:** none. **Risk:** L–M. **Tests:** T12, T13. **Acceptance:** wallet and positions unchanged after any rejected request.

## P1 — Correctness and architecture

### P1-1 Emergency stop (SAF-11)
No kill switch exists in the shipped path. Add `POST /api/v1/session/emergency-stop` (halt, cancel open orders via adapter, disarm; works in any state) and a CLI equivalent. **Evidence:** no implementation despite `live_safety_monitor.py:14` docstring; `core/capital/kill_switch.py` unwired. **Deps:** P0-1. **Risk:** M. **Tests:** T6. **Accept:** callable while halted, running or stopped.

### P1-2 REST idempotency (SAF-07)
`Idempotency-Key`/`client_request_id` persisted in StateStore; replay returns the stored outcome; derive venue `clientOrderId` from it. **Evidence:** probe P3 (two identical POSTs, two order ids). **Deps:** P0-3. **Risk:** M. **Tests:** T11.

### P1-3 API live-mode startup reconciliation (SAF-08)
Run `BalanceReconciler` (as `live_trade.py:136`) in `ApiServer._build_service` for live mode, restore persisted state, or refuse to start. Decide and document whether API live is intentionally testnet-only (`api/server.py:75`). **Risk:** M. **Tests:** live-profile server with mock adapter: mismatch → refuses start. **Accept:** wallet equals exchange-truth at session start.

### P1-4 Snapshot freshness and periodic reconciliation (SAF-10)
Enforce `max_snapshot_age` at submission; implement the declared-but-unused `position_check_interval_seconds`. **Tests:** T14 plus timed reconciliation with a fake clock. **Risk:** M.

### P1-5 Exchange filter validation
Fetch/cache `exchangeInfo` (LOT_SIZE, PRICE_FILTER, MIN_NOTIONAL) in the adapter contract and validate before submission; remove reliance on a hard-coded $5.50. **Evidence:** no filter code in non-test sources. **Risk:** M (network only in adapter; test with fixtures).

### P1-6 Risk model gaps (SAF-11)
Enforce or remove `max_consecutive_losses` (`risk_engine.py:67`); base position cap on equity, not cash (`:238`); unify day-rollover on UTC (`live_safety_monitor.py:159` uses local time); fix `current_equity or current_balance` zero fallback (`:161,:169`). **Risk:** M (changes risk behavior: requires an explicit owner decision because `core/` is locked). **Tests:** unit tests for each.

### P1-7 Mode consistency
Read mode from `service.mode` (or assert equality with `config.mode`) in the REST arm gate (`api/rest/routes/orders.py:146`). **Test:** T15. **Risk:** L.

### P1-8 CLI defect INC-01
Replace `average_price` with `avg_price` in `frontend/cli/analytics_commands.py:137` and `bot_commands.py:178`; the failing test `test_qt_analytics_balance` is the regression test. **Risk:** L. **Accept:** full suite 1205/1205.

### P1-9 Dependency metadata
Declare `click` (extra `cli`), drop unused `pydantic` or use it, fix the "RL-based" description, resolve Python 3.11/3.12/3.14 target. **Risk:** L.

## P2 — Research, testing and backtesting quality

- **P2-1 Indicator unit tests:** none exist. Add known-value tests per indicator (`modules/indicators/*`). Accept: each indicator has fixture-based tests.
- **P2-2 Dedicated strategy tests:** 15 of 17 have smoke coverage only. Prioritize signal-logic tests for `candlestick_strategy` and `chart_pattern_strategy` (experimental). Accept: entry/exit conditions asserted.
- **P2-3 OHLC warm-up:** `warmup_from_csv` seeds closes only; seed OHLC for OHLC-based strategies and test equivalence with a full run. Risk M.
- **P2-4 Slippage and fee fidelity:** paper/backtest have fees (0.1%) but no slippage; live fills record fee `"0"` (`broker_facade.py:246`). Add configurable slippage and real fee capture. Accept: reported in every backtest result.
- **P2-5 Backtest provenance:** dataset identity/hash, parameters, revision in every report (see `docs/04-trading/RESEARCH_AND_BACKTESTING.md`).
- **P2-6 Test hygiene:** root `pytest.py` shim shadows real pytest (INC-04); tracked `err.txt`/`out.txt`/`test_output_full.txt` (INC-05); add an offline-network guard to the runner; refresh `.cursorrules`/`.windsurfrules` (INC-03).

## P3 — Future capabilities (do not start before P0/P1 close)

- Native exchange market-data WebSocket (currently absent) with sequence/staleness handling.
- Real AI/ML research tooling (currently empty `ai/`), advisory only per `docs/05-ai-ml/AI_ML_POLICY.md`.
- Second venue after a stable adapter contract; any PostgreSQL use (currently Compose-only); dashboard.
- License/provenance review before any publication (no `LICENSE`, no remote).
