# QuantumTrade v1.6 — Safety Remediation Design v1

**Status:** PROPOSED — design only; not implemented
**Design baseline:** `import/v1.6-full-source` at `ff0b58798aaf1ff7e7c3acae075bcebeeb8b2ac9`
**Archive examined:** `QuantumTrade_v1_6_Final_Audit_Package.zip`
**Archive SHA-256:** `3bb8de6cd5479b7d6a7630859af37e777ed0dccefcd7ba299743f6c27492a461`
**Scope:** SAF-01…SAF-12 plus SUP-01 and SUP-02
**Change status:** No repository files, source code, Git refs, or worktrees were changed to produce this design.

## 1. Executive decision

The remediation should establish one fail-closed order authorization boundary in `TradingEngineService.submit_intent`, backed by durable state and typed broker outcomes. REST, the strategy loop, trailing stops, CLI runners, and any future order path must pass through that boundary. Route-level checks remain useful for request validation and authentication, but are not an execution authorization boundary.

The work is ordered around dependencies rather than the numerical order of the audit findings:

1. Repair the persistence projection and introduce durable safety/order records (SUP-01 foundation).
2. Add the service-level latched halt, serialized submission gate, and safe stop/restart semantics (SAF-01, SAF-04, SAF-09, SAF-12).
3. Replace ambiguous broker return values with typed outcomes and recovery/reconciliation (SAF-02, SAF-03).
4. Enforce symbol, side, sell-quantity, venue-rule, and mutation-order invariants (SAF-05, SAF-06).
5. Close mode mismatch, REST idempotency, startup reconciliation, snapshot freshness, and emergency-stop controls (SUP-02, SAF-07, SAF-08, SAF-10, SAF-11).

Do not start AI/ML, new strategies, another exchange, a dashboard, or other P3 capabilities before P0 and P1 acceptance criteria are independently met.

## 2. Verified source constraints and current contracts

The following constraints are taken from the checked v1.6 source and its `CLAUDE.md`:

- Preserve `core/**` unless the project explicitly approves unlocking it. Implement the initial remediation in `application/`, `api/`, `adapters/`, and `infra/`.
- Use `Decimal` for money and quantities. Do not introduce float-based monetary calculations.
- Do not add dependencies without an explicit decision. The prescribed test command is `python run_tests.py`; the root `pytest.py` is a shim.
- Keep one shared `BotSession` as the strategy-loop owner.
- Live execution remains disabled by default and requires a human arming step. No live exchange/testnet calls are part of this design or its tests.
- Do not turn UNKNOWN into PASS. An ambiguous exchange outcome must remain unresolved until authoritative reconciliation.

Relevant observed source contracts:

| Area | Current source behavior | Design consequence |
|---|---|---|
| Service order boundary | `application/trading_service.py::submit_intent` checks only service-running state before calling `OrderManager`; it does not enforce halt, symbol, snapshot age, or `LiveSafetyMonitor` checks | Put the shared gate here, before order approval and broker submission |
| Strategy path | `BotSession.tick` checks safety then calls `service.process_snapshot`; the service's `_execute_intent` calls `submit_intent` | Preserve one shared submit gate; do not duplicate stateful checks in the service and tick path |
| Halt | `BotSession._halt` sets only session-local `_halted_reason` and `_running=False`; it does not latch the service | A halt must become service-owned and persistent |
| Session lifecycle | `BotSession.start` clears `_halted_reason`; `handle_stop` rejects a non-running (halted) session; server shutdown only stops a session when `is_running` | Start must not clear a service halt; stop must be idempotent even after halt |
| Safety monitor | `LiveSafetyMonitor.is_safe_to_trade` updates `_last_price`; daily-loss rollover uses local `datetime.now()` and `current_equity or current_balance` | Separate once-per-snapshot observation from read-only submit validation; use injected UTC clock and explicit `is not None` checks |
| Broker contract | `BrokerAdapter.execute_order` returns `Optional[ExchangeOrder]`; live adapter converts submit exceptions and cancel failures into `None` | Replace `None` ambiguity with a typed result; preserve partial fills and unresolved remainder |
| REST order route | Route has an arm/config check, gets the last snapshot, then calls service; if broker returns `None`, it responds 201 with `SUBMITTED` | Route cannot authorize independently; response must derive from persisted typed outcome |
| Persistence | `StateStore` expects `balance_after` metadata and `Position` payload instances; wallet events emit payload dictionaries with `balance`, and position events emit dictionaries | Normalize the actual event contract or persist an aggregate snapshot after manager updates |
| API startup | `_build_service` constructs a default wallet and broker but does not load/reconcile StateStore state; injected service is also supported | Add a fail-closed bootstrap/reconciliation phase and validate injected dependencies |
| Mode | API mode is in `ApiConfig`; injected `service.mode` can disagree | Fail startup on config/service mode or symbol mismatch; service mode is authoritative at submission |
| Exchange adapter | Binance adapter derives `newClientOrderId` from system `order_id`; exchange-filter metadata is not implemented | Persist the system order/client ID before network submission; introduce validated cached symbol rules |

## 3. Target invariants

These are acceptance-level invariants, not claims about current behavior.

### I-01 — Single order gate
Every executable order path calls `TradingEngineService.submit_intent` (or a narrowly defined internal method that applies the exact same gate). No REST route, strategy, CLI, or broker adapter can bypass it.

### I-02 — Fail-closed gate
A new order is denied unless all required state is known and valid. Missing safety state, stale/future market data, mode mismatch, symbol mismatch, missing venue filters in live mode, unresolved broker outcomes, or persistence failure must never result in submission.

### I-03 — Latched halt
A halt is owned by the service, persisted, visible to the API, and not cleared by `BotSession.start`, process restart, or a normal stop call. Clearing requires the reason-specific recovery conditions and explicit operator acknowledgement.

### I-04 — No success for ambiguity
A timeout, connection loss, unknown exchange response, or failed cancel is UNKNOWN until reconciled. It must not be represented as FILLED, REJECTED, or ordinary SUBMITTED merely because an adapter returned `None`.

### I-05 — No side effects before validation
Symbol, side, quantity, position availability, snapshot, mode, safety and venue constraints are checked before approval events, wallet reservations, wallet/position mutation, or broker submission.

### I-06 — Durable intent before network side effect
Before calling an exchange submit endpoint, persist a unique local order ID, deterministic client order ID, request fingerprint, order parameters and PREPARED state. If this write fails, do not call the exchange.

### I-07 — Idempotent request replay
The same idempotency key plus the same canonical request returns the original persisted order/result. The same key with different request content returns a conflict and never creates a second order.

### I-08 — Restart safety
Live mode starts with execution closed until persisted state is loaded, unresolved orders are reconciled, exchange balances/positions are reconciled, mode/symbol checks pass, and a fresh live-arm action is completed. A restart never restores the in-memory live arm.

### I-09 — Persistence projection correctness
After a fill lifecycle event, the persisted wallet and positions represent the same post-event state and are committed atomically. Decimal values remain decimal strings in SQLite.

### I-10 — No automatic liquidation on halt
A halt or emergency stop does not silently market-sell positions. It stops new exposure, disarms, attempts cancellation of known open orders, keeps unresolved outcomes visible, and leaves liquidation to a separately authorized, reconciled reduce-only workflow.

## 4. Target architecture

```text
REST / strategy loop / CLI / trailing-stop intent
                     |
                     v
       Request parsing + authentication
                     |
                     v
        TradingEngineService.submit_intent
                     |
       +-------------+-------------------------------+
       |                                             |
       v                                             v
  Idempotency lookup                         Service gate / lock
       |                                             |
       +----------------------+----------------------+
                              |
                              v
   Running -> no halt -> reconciled -> authorized mode/arm
                              |
                              v
   symbol + snapshot + freshness + safety + sell/position
                              |
                              v
          risk engine + cached venue filter validation
                              |
                              v
       StateStore: durable PREPARED order + client ID
                              |
                              v
                  Typed BrokerAdapter result
                              |
             +----------------+----------------+
             |                |                |
             v                v                v
          Confirmed         Rejected          UNKNOWN
         fill/open       (definitive)       (persist + latch)
             |                |                |
             v                v                v
    Event/state projection   terminal        Reconciler
    commit atomically        result          query by client ID
             |                                 |
             +----------------+----------------+
                              v
             Persisted result / audit response
```

`EventBus` remains synchronous for v1. The application service owns authorization and order state transitions; the broker adapter translates exchange outcomes; `StateStore` persists the application projection and order journal. No new dependency is required.

## 5. Core application contracts to introduce

### 5.1 Service gate and halt state

Add application-level types (names are proposals):

- `HaltRecord`: `reason`, `scope` (`ACCOUNT` or `SYMBOL`), `source`, UTC `created_at`, `details`, `acknowledged_by`, `cleared_at`.
- `GateDecision`: `allowed`, stable machine-readable `code`, human-readable `reason`, and whether retry/reconciliation is appropriate.
- `SubmissionResult`: local order ID, status, confirmed exchange ID if any, requested/fill quantities, average fill price, rejection/unknown reason, and replay indicator.
- `ServiceReadiness`: lifecycle, halt state, reconciliation state, active unknown-order count and current gate readiness.

Keep lifecycle and the safety latch separate. A normal service STOPPED state is not the same as a safety HALTED state.

The execution gate is OPEN only when all are true:

1. Service lifecycle is RUNNING.
2. No account-level or matching symbol-level halt is latched.
3. No unresolved UNKNOWN order blocks the account/symbol scope.
4. Required startup reconciliation is successful and current.
5. API config and service mode/symbol are consistent.
6. Live mode's service-owned `ArmPolicy` is armed for this process/session.
7. The intent and snapshot symbols match the configured service symbol.
8. Snapshot timestamp is UTC-aware, not in the future beyond an explicit clock-skew tolerance, and no older than the configured maximum age.
9. Safety checks (breaker, spread, trade rate and daily loss) pass.
10. Spot SELL quantity is demonstrably reduce-only and does not exceed available managed/reconciled inventory.
11. Required cached venue filters exist and pass.
12. Existing deterministic RiskEngine checks approve.

The `max_snapshot_age` and permitted future-clock skew must be explicit configuration values. Do not silently invent or hard-code them. Live mode must fail closed when these values or the timestamp source are invalid.

### 5.2 Concurrency and halt linearization

REST uses its own `_ORDER_LOCK`, but the strategy thread does not acquire that lock. Replace that route-only serialization with a service-owned synchronization boundary used by both REST and strategy submission.

Recommended first implementation:

- A service-level re-entrant lock serializes gate evaluation, order preparation, and state transition for one trading service.
- A halt request sets a thread-safe `halt_requested` flag before waiting for the submission critical section. New submissions check it at entry and immediately before the broker boundary.
- A submission already in flight when the halt is requested is recorded as in-flight and must be reconciled; the halt must not pretend that the exchange side effect was rolled back.
- `process_snapshot` may call `submit_intent` while holding the same lock, so use an `RLock` or split the locked/unlocked internal methods to avoid self-deadlock.
- Do not hold a global lock around unrelated read-only status/market-data operations.

Acceptance semantics: after `halt()` returns, no new submission can enter the broker. Any submission that crossed the broker boundary before the halt request is an in-flight order and is tracked/cancelled/reconciled; it is never silently discarded.

### 5.3 Safety monitor: observation versus evaluation

The current `is_safe_to_trade(snapshot)` both mutates `_last_price` and evaluates multiple conditions. Calling it from both tick and REST would change price-breaker semantics.

Split the behavior:

- `observe_snapshot(snapshot, now_utc)`: called once for each accepted new market snapshot; updates price baseline and trips the circuit breaker when the observed move exceeds the configured maximum.
- `evaluate_submission(snapshot, equity, trade_count, now_utc)`: read-only; checks current breaker state, spread, hourly trade cap, daily loss and any relevant risk limits. It does not update `_last_price` or count a trade.
- `record_trade(now_utc)`: updates the UTC hour bucket only on confirmed fill quantities, not merely approved/submitted orders.
- `check_daily_loss(..., now_utc)`: use UTC day rollover and `current_equity if current_equity is not None else current_balance`; zero is a valid equity value.
- Persist the UTC daily-start equity/date so a process restart cannot reset the loss baseline to a favorable current value.

A daily-loss breach and circuit-breaker trip latch the service. Spread, stale data, and hourly rate limits deny the current order; whether repeated violations become a latched halt can be configured, but the initial design should not conflate transient spread with account-wide emergency halt.

### 5.4 Order validation and risk boundary

Before calling `OrderManager.process_intent`:

- Canonicalize symbol case and require `intent.symbol == service.symbol == snapshot.symbol`.
- Require side in `{BUY, SELL}`, supported order type, positive quantity, positive LIMIT price, and no MARKET price.
- Require valid finite Decimals (reject NaN/Infinity explicitly).
- For BUY, ensure available quote balance and risk sizing.
- For SELL, require an open positive spot position; reject quantity greater than the lesser of (a) app-managed position quantity and (b) reconciled free base-asset quantity. Do not allow the core RiskEngine's unconditional SELL approval to act as sufficient validation.
- Reject any SELL that could flip the position negative. Initial policy is long-only spot; no naked shorting.
- Ensure all these checks happen before `OrderApproved` or wallet/position mutation.

Venue rules should be represented by a validated `SymbolRules` object (base asset, quote asset, `step_size`, `min_qty`, `tick_size`, price bounds and applicable notional bounds). Load/cache these rules outside the order path. In live mode, missing, expired or invalid rules block orders. Use Decimal arithmetic for quantity/price alignment. Paper tests use fixed fixtures. The existing hard-coded `$5.50` floor is not a substitute for current venue filters.

### 5.5 Typed broker outcomes

Replace `Optional[ExchangeOrder]` with a non-optional result. Proposed states:

- `REJECTED`: exchange explicitly rejected the order and no execution occurred.
- `ACCEPTED`: exchange confirmed the order exists and is open/unfilled.
- `PARTIALLY_FILLED`: confirmed cumulative fill exists and the remainder is still open or unresolved.
- `FILLED`: confirmed terminal full fill.
- `CANCELED`: cancellation is confirmed; preserve any cumulative fill quantity.
- `UNKNOWN`: the request may have reached the exchange or the order's current status cannot be established.

`BrokerExecutionResult` should include local order ID, client order ID, exchange order ID (if known), status, requested quantity, cumulative filled quantity, average fill price, last known exchange status, error classification, and observed timestamp.

Classification rules:

- A transport timeout, lost connection, generic 5xx, missing response, status-query failure, or failed cancel is `UNKNOWN`, not `REJECTED`.
- A documented, definitive exchange rejection can be `REJECTED`.
- A duplicate-client-ID response triggers status query by that same client ID. It is not a new order and must never generate a new identifier.
- A partially filled LIMIT order whose remaining quantity cannot be cancelled/reconciled is recorded as known partial fill plus UNKNOWN remainder. Do not erase the known fill.
- `None` is not a legal broker result after migration.

For an UNKNOWN result, persist the order and latch new order submission (initial policy: account-wide, because quote/base balances are shared and the local wallet cannot safely estimate remaining available capital). Query by deterministic client order ID until a conclusive result is obtained. A single “not found” immediately after a timeout is not sufficient proof that the order was never accepted.

### 5.6 Durable order journal and REST idempotency

Add a schema migration to `StateStore`; do not delete/recreate existing v1 tables. The migration should be transactional, versioned, reversible where practical, and tested against both empty and populated v1 databases.

Proposed logical table `order_journal` fields:

- `local_order_id` primary key
- `idempotency_key` unique for API-originated requests (nullable only for internal strategy intents if an internal stable intent ID is used)
- `request_hash` over canonical symbol/side/type/quantity/price/strategy
- `client_order_id` unique, stable and persisted before exchange submission
- `exchange_order_id` nullable
- symbol, side, order type, requested quantity, limit price
- state, cumulative filled quantity, average fill price
- last error class/message, created/updated timestamps, last reconciliation timestamp

Idempotency semantics:

- Same key + same request hash: return the existing persisted result or `202` with the existing pending/unknown order reference.
- Same key + different request hash: HTTP `409 ERR_IDEMPOTENCY_CONFLICT`.
- Unknown existing outcome: never resubmit with a new client ID. Reconcile the original client ID.
- For live REST requests, require an `Idempotency-Key` before broker submission. Paper mode may initially allow generated keys for backward compatibility, but tests must cover both paths.
- Retain idempotency/order records for an explicit configured retention period; never delete pending or UNKNOWN rows through routine cleanup.

Write-ahead sequence:

1. Validate request and gate.
2. Create a system order through `OrderManager` after preflight validation.
3. Persist PREPARED journal row and request-key mapping in one transaction.
4. Only after commit, submit to broker using the persisted stable client order ID.
5. Persist the typed outcome and any fill facts.
6. If persistence after an external side effect fails, latch the service and mark recovery required; never report normal success until DB/exchange reconciliation is complete.

The current Binance adapter derives `newClientOrderId` from the system order UUID. Retain this deterministic behavior initially, but make the exact client ID explicit in the broker request contract and journal so future adapter changes cannot silently change it.

### 5.7 StateStore event projection (SUP-01)

The current handlers read incompatible shapes: wallet event factories put `balance`/`reserved` in payload dictionaries and metadata, but `StateStore._on_wallet_change` only reads metadata `balance_after`; position event factories put dictionaries in `payload`, but `_on_position_change` only persists a `Position` instance.

Recommended fix without changing locked `core/**`:

- Inject a `snapshot_provider` into `StateStore.attach`, returning the current Wallet and all Positions from `WalletManager` and `PositionManager`.
- Subscribe to canonical order lifecycle events only after the managers have registered their handlers. After `OrderSubmitted`, `OrderPartiallyFilled`, `OrderFilled`, `OrderCancelled`, `OrderFailed` and fee events have been applied by the managers, capture the complete aggregate state.
- Write wallet snapshot, all current positions (including explicit closed state), event log entry and order-journal projection in one SQLite transaction.
- For compatibility and diagnostics, normalize the current dictionary payloads using `Decimal(str(value))`; do not require `isinstance(payload, Position)`.
- For `PositionClosed`, persist a valid zero-quantity closed representation (`Position.closed(symbol, realized_pnl)` or equivalent DB row); do not try to instantiate a nonzero Position with `avg_price=None`.
- For wallet events, use the actual payload `balance` and `reserved` keys; optionally accept legacy `balance_after` to remain backward compatible.
- Treat any projection/DB error as a safety incident. It must be surfaced to the service, latch new submissions, and require state reconciliation; EventBus's “run all handlers then re-raise first error” behavior means in-memory components may already have advanced.

This aggregate-snapshot projection is preferable to separate non-atomic wallet and position writes because a crash between two independent writes could otherwise persist a wallet from one fill and positions from another.

### 5.8 Bootstrap and recovery

At service construction/bootstrap:

- Open and migrate the StateStore before constructing managers.
- For paper mode, restore persisted wallet and positions if present; do not overwrite existing state with the default initial balance.
- For live mode, start with the service gate closed. Load local state, connect only when the operator starts live mode, reconcile pending order journal entries by client order ID, then reconcile exchange wallet/position truth. Refuse execution on fetch failure, mismatch or incomplete reconciliation.
- Injected `TradingEngineService` must be checked against `ApiConfig`; do not skip bootstrap invariants just because the service was injected.
- Live arm is process-local and must remain disarmed after restart. Re-arming occurs only after successful reconciliation and a human confirmation phrase.
- A missing local state row on a first-ever live run needs an explicit first-run reconciliation path; it must not compare an uninitialized default wallet with exchange values and silently auto-correct without a policy decision.
- Persist daily-start equity/date, halt record and pending orders. A restart cannot clear any of them merely by reconstructing Python objects.

The current API live adapter is testnet-wired. Keep that limitation explicit; this design does not authorize changing the venue target or reaching mainnet.

### 5.9 Stop, halt and emergency-stop semantics

Three operations must be distinct:

**Safety halt**
- Immediately close the submission gate and persist the reason.
- Stop strategy evaluation and any order-producing tick work.
- Keep an optional read-only monitoring/alert loop alive while the operator has not fully stopped the session, so open positions are not silently forgotten.
- Do not liquidate automatically.

**Graceful stop**
- Work from RUNNING or HALTED state and be idempotent.
- Close the submission gate first, join strategy execution, persist final aggregate state, stop/disconnect service resources, disarm live mode and close StateStore safely.
- A second stop request returns an idempotent “already stopped” result, not 409 solely because the session was halted.

**Emergency stop**
- Authenticated control operation available when armed, unarmed, running, halted or already stopped. It must not require the live arm to be set; it must still require the API's normal authentication and local-bind policy.
- Persist halt first, disarm, stop order-producing activity, attempt cancellation of all known active application orders, persist confirmed cancellations and UNKNOWN cancel outcomes, then stop the execution service.
- Add the adapter capability needed to enumerate/cancel relevant open orders if the existing journal cannot establish the full open-order set. Do not report “all cancelled” unless the set was enumerated and every cancellation was confirmed.
- Return a structured report: gate closed, arm reset, orders cancelled, orders unresolved, open positions remaining, reconciliation required.
- Do not automatically send a SELL or flatten a position. An explicit reduce-only close workflow is a separate policy-controlled feature.

Initial halt policy decision: all ordinary `TradeIntent` submissions, including SELL generated by a strategy or generic REST order, are blocked while halted. A separate explicitly named close-only operation may be designed later, but it must prove exchange-reconciled inventory, use current filters, and cannot increase or reverse exposure. This avoids accidentally allowing a naked SELL merely because it is labelled “risk reducing”.

### 5.10 Mode/symbol consistency (SUP-02)

At `ApiServer` construction/bootstrap:

- Require `config.mode == service.mode` and `config.symbol == service.symbol` (canonicalized).
- If either differs, refuse to start control routes and keep the service gate closed.
- Use `service.mode` as the execution authority at the order gate; `ApiConfig` is configuration input, not an independent bypass.
- Inject a service-owned `ArmPolicy` for live mode. API route checks may return friendly 403 responses, but they do not replace the service gate.
- Apply the same gate to CLI/runner entry points; the existing typed phrase and human confirmation remain mandatory for live mode.

## 6. HTTP response contract proposal

The response must reflect a persisted `SubmissionResult`, not the presence/absence of an optional object.

| Result | HTTP proposal | Required semantics |
|---|---:|---|
| Malformed/missing/invalid request | 400/422 | No OrderApproved event, no reservation, no broker call |
| Mode mismatch / service unavailable / stale snapshot | 409 | No broker call |
| Halted or unresolved account | 423 (or 409 if existing client compatibility requires it) | Stable code, no broker call |
| Live not armed | 403 | No broker call |
| Idempotency key reused with different request | 409 | No additional order |
| Definitive risk/venue rejection | 422 | Persisted terminal rejection, no state mutation |
| Exchange confirms order resource accepted/open | 202 | Exchange/client ID persisted; state ACCEPTED/OPEN |
| Confirmed fill or partial fill | 200/201 | Only confirmed cumulative fill details; no false success |
| Outcome unknown | 202 | `outcome: UNKNOWN`, order ID/client ID, account halted, retry is reconciliation only |

Do not use HTTP 201 + `status: SUBMITTED` when the broker returned no result. Preserve a stable JSON schema and update API tests and user-facing documentation together.

## 7. Implementation work packages and dependencies

| Package | Scope | Main findings | Required output |
|---|---|---|---|
| WP-0 — Baseline and test harness | Capture exact HEAD/status; isolate test DBs; reusable fake exchange with accept-then-timeout, delayed lookup, partial fill and cancel failure scenarios | all | Baseline record, deterministic fixtures, no network guard bypass |
| WP-1 — Persistence foundation | StateStore v1→v2 migration; normalize events; aggregate snapshot provider; add halt and order journal tables | SUP-01, SAF-02/03/07/08 | Atomic snapshots and durable order/control state, migration tests |
| WP-2 — Shared service gate | Service-owned halt/readiness; mode/arm policy; service lock; snapshot/symbol/safety/SELL checks; BotSession propagation and start/stop changes | SAF-01/04/05/06/09/10/12, SUP-02 | All entry paths blocked consistently; no event/state mutation on preflight rejection |
| WP-3 — Typed broker outcomes | Broker result DTO; classify definitive rejection vs UNKNOWN; preserve partial fill; stable client order ID; reconciler and account latch | SAF-02/03 | No Optional/None ambiguity; crash recovery tests |
| WP-4 — Emergency and recovery controls | Idempotent stop, authenticated emergency-stop, disarm, cancel known open orders, status/readiness endpoint | SAF-04/08/11/12 | Control works from every lifecycle state; unresolved cancellations remain visible |
| WP-5 — Venue constraints and risk completeness | Symbol metadata provider and fixtures; filters; daily/hourly UTC consistency; equity and consecutive-loss policy review | SAF-09/10/11 and exchange-filter backlog | Fail-closed filter checks; risk-policy decisions recorded |
| WP-6 — Non-safety quality | CLI `average_price` defect, undeclared `click`, unused `pydantic`, inaccurate RL package description, Python target alignment | INC-01/02 and P1-9 | Known suite failure fixed only with its regression test; metadata reconciled |

Do not start WP-2 or WP-3 without WP-1's durable control/order records. WP-2 should land before any broker-outcome change is wired into REST. WP-3 and WP-4 can then proceed in small commits. WP-5 risk-model changes that affect position sizing require a separate documented review. WP-6 is lower priority and must not be used to distract from open P0 safety work.

## 8. Regression and acceptance matrix

All tests below must use fake adapters, in-memory or temporary SQLite databases, deterministic clocks and the prescribed `python run_tests.py` runner. A network guard must reject every non-loopback socket/DNS request. No Binance testnet/mainnet, credentials, or real orders.

### Gate and halt

| ID | Scenario | Expected |
|---|---|---|
| G-01 | Daily-loss threshold crossed, then REST BUY | 423/409; no OrderApproved, broker call or wallet change |
| G-02 | Daily-loss threshold crossed, then strategy tick | No new order; service halt persisted |
| G-03 | Halt, then direct `service.submit_intent` | Rejected by same service gate |
| G-04 | Halt, then `BotSession.start` | Halt remains; start cannot clear it |
| G-05 | Halt, then REST `/session/stop` | Idempotent success; service stopped and live arm reset |
| G-06 | Halt request races with REST and strategy submissions | No new broker submission begins after halt latch; in-flight operation is recorded/reconciled |
| G-07 | Circuit breaker latched, then REST BUY | Rejected; no broker call |
| G-08 | Spread above configured maximum | Current order rejected; no unintended circuit-breaker reset |
| G-09 | Hourly cap reached | Rejected based on injected UTC clock |
| G-10 | Daily UTC rollover with zero equity | Zero is not replaced by balance; day baseline updates only under documented reset policy |
| G-11 | Old, future, naive or wrong-symbol snapshot | Fail closed; stable error code |
| G-12 | Live restart with persisted halt | Gate remains closed; arm false |

### Intent, symbol, SELL and venue validation

| ID | Scenario | Expected |
|---|---|---|
| V-01 | Intent symbol differs from service symbol | 422; no OrderApproved, wallet event or broker call |
| V-02 | Snapshot symbol differs from intent/service | 409/422; no broker call |
| V-03 | Naked SELL with no app-managed position | 422; wallet/position unchanged |
| V-04 | SELL larger than app-managed/reconciled free quantity | 422; no wallet credit or position mutation |
| V-05 | Valid SELL exactly equal to open position | Allowed only when service is not halted and reconciliation/filter checks pass |
| V-06 | Quantity violates stepSize/minQty | 422; no broker call |
| V-07 | LIMIT price violates tickSize/price bounds | 422; no broker call |
| V-08 | Notional below current symbol rule | 422; no broker call |
| V-09 | Live symbol rules missing/expired | 409/423 fail closed |
| V-10 | Non-finite Decimal quantity or price | 422; no state mutation |

### Broker outcomes and idempotency

| ID | Scenario | Expected |
|---|---|---|
| B-01 | Exchange explicitly rejects before acceptance | REJECTED; terminal record; no false fill |
| B-02 | Exchange accepts, client times out, query finds order | Recover existing order by same client ID; never create second order |
| B-03 | Submit times out, status query times out | UNKNOWN persisted; account gate latched |
| B-04 | Submit response lost, immediate status query says not found | Remain UNKNOWN until defined reconciliation evidence; no new client ID |
| B-05 | LIMIT cancel confirmed | CANCELED with known cumulative fill preserved |
| B-06 | LIMIT cancel fails or status unavailable | UNKNOWN remainder; new submissions blocked |
| B-07 | Partial fill followed by unknown remainder | Persist filled quantity and unknown remainder separately |
| B-08 | Same Idempotency-Key + same payload | Existing order/result returned; exactly one broker submit |
| B-09 | Same key + different payload | 409 conflict; no second order |
| B-10 | Crash after PREPARED write but before broker call | Recovery queries deterministic client ID; safe resume without duplicate |
| B-11 | Crash after exchange accepted but before outcome DB commit | Recovery finds same exchange order via client ID; no duplicate |
| B-12 | DB persistence fails before broker call | Broker not called; submission denied |
| B-13 | DB persistence fails after external side effect | Service latched/reconciliation-required; no normal success response |

### Persistence, mode, startup and emergency controls

| ID | Scenario | Expected |
|---|---|---|
| P-01 | PositionOpened dictionary payload | Valid position persisted with exact Decimal strings |
| P-02 | PositionReduced/Closed dictionary payload | Correct quantity, avg price/closed state and realized PnL persisted |
| P-03 | Wallet event payload uses `balance`/`reserved` | Wallet persisted correctly; no silent ignored event |
| P-04 | One fill updates wallet and position | Both snapshots commit atomically in one transaction |
| P-05 | Existing v1 DB migration | Rows preserved; schema version upgraded; rollback on migration failure |
| P-06 | API config mode differs from injected service | API startup fails closed before accepting control traffic |
| P-07 | API config symbol differs from service | Startup fails closed |
| P-08 | Paper restart | Persisted wallet/positions restored; initial balance does not overwrite |
| P-09 | Live startup reconciliation fetch error or mismatch | Service cannot open order gate |
| P-10 | Live process restart | Arm remains false; fresh human arm required after reconciliation |
| P-11 | Emergency stop while disarmed/running | Gate latched first; strategy stopped; arm reset; open orders cancellation outcomes reported |
| P-12 | Emergency stop after existing halt or after stop | Idempotent response; no 409 solely due lifecycle state |
| P-13 | Emergency stop with cancel failure | Remains halted; order UNKNOWN; 202/status report says unresolved |
| P-14 | Halt with open position | No automatic market sell; position remains persisted and visible; monitor-only alerts continue until explicit stop |

### Regression compatibility

- Existing `tests/api/rest/test_orders.py`, session-control tests, BotSession tests, broker adapter tests, persistence tests and runner adoption tests must be updated intentionally for the new response/result contracts.
- Add a specific regression for `tests/test_cli.py::TestCLIIntegration::test_qt_analytics_balance` and the matching bot-status path when WP-6 is reached.
- Run targeted suites after each work package, then the full `python run_tests.py` suite. Capture exact command, exit code, pass/fail counts, runtime, skipped/timeouts and network guard status.
- A green unit suite is not live-readiness certification.

## 9. Open policy decisions and recommended defaults

These should be recorded before implementation reaches the corresponding code:

1. **SELL during halt:** recommended initial default is deny all ordinary intents, including SELL. A separate reduce-only close workflow must prove reconciled free inventory and cannot increase or reverse exposure.
2. **Position treatment on emergency stop:** recommended default is cancel known open orders, disarm, stop strategy execution, retain positions and show them clearly; no automatic liquidation.
3. **Daily-loss reset:** recommended default is no automatic same-day resume. After UTC day rollover, require fresh equity/balance, no unresolved orders, and explicit operator acknowledgement.
4. **Circuit-breaker reset:** require stable fresh observations and explicit operator acknowledgement; a new BotSession instance must not reset the price baseline silently.
5. **Snapshot age/skew:** choose and configure maximum age and future-clock tolerance based on the polling interval and intended operating mode. No value is assumed in this design.
6. **Unknown-outcome latch scope:** initial recommendation is ACCOUNT-wide, not symbol-only, because spot account balances are shared and wallet state may be wrong until reconciliation.
7. **Venue-filter refresh policy:** define cache TTL and fail-closed behavior; missing or expired metadata blocks live execution.
8. **Live API/testnet boundary:** retain the current testnet-only wiring unless a separate, explicit architecture and safety review authorizes any change. This document does not authorize live/mainnet execution.

## 10. Explicit non-goals

- No trading code changes are made by this design document.
- No `core/**` modification is proposed for the initial implementation.
- No live exchange or testnet testing, credentials, orders, deployment or publication.
- No automatic position liquidation on halt.
- No strategy optimization, AI/ML, derivatives, additional brokers, dashboard, PostgreSQL integration or new paid services.
- No change to Git branches, remote refs, push/merge policy or repository visibility.

## 11. Definition of design completion

The design is ready to hand to implementation only when:

- WP-1 through WP-4 dependencies are accepted in sequence.
- Every new API/broker/persistence contract has its state machine and error mapping documented.
- The regression matrix above has an owner/test mapping.
- The eight policy decisions in §9 are recorded (the recommended defaults can be adopted, but must be explicit).
- Independent review confirms that no normal order entry path bypasses the service gate and no ambiguous outcome is classified as terminal.

**Final status:** design prepared; implementation not started; source baseline remains unchanged.
