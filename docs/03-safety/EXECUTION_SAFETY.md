# Execution Safety Policy

**Priority:** P0 / release blocker until the critical finding is closed.

## Known v1.6 findings (independently verified 2026-11-21)

**SAF-01 (OPEN, reproduced in paper mode, offline):** `BotSession._halt` (`application/bot_session.py:385`) sets only its own flag; the service stays running. `POST /api/v1/orders` (`api/rest/routes/orders.py:155`) checks `service.is_running` and the risk engine but no halt, breaker, spread, hourly-rate or daily-loss condition. Reproduction: after a daily-loss halt, a REST BUY returned `201 FILLED`, and `session/stop` returned 409. Not a live-exchange exploit: API "live" mode is hard-wired to testnet.

Additional open findings (details and evidence in `docs/07-audit/QUANTUMTRADE_V1_6_SAFETY_AUDIT.md`):

| ID | Summary |
|---|---|
| SAF-02 | REST reports `201 SUBMITTED` when the broker returned nothing |
| SAF-03 | Unknown exchange outcomes swallowed; no reconciliation or latch |
| SAF-04 | `session/stop` returns 409 after a halt; service and live arm never reset |
| SAF-05 | SELL without a position: wallet credited, then HTTP 500 (state divergence) |
| SAF-06 | Symbol not validated against the service symbol (HTTP 500) |
| SAF-07 | No request idempotency on REST |
| SAF-08 | API live mode skips startup reconciliation |
| SAF-09 | Safety checks run only in the tick path |
| SAF-10 | No snapshot staleness check; no periodic reconciliation |
| SAF-11 | No emergency stop; `KillSwitch` unwired; `max_consecutive_losses` unused |
| SAF-12 | A halt leaves an open position unmanaged |

No fix has been applied. Every finding remains OPEN until independently demonstrated as fixed. Order-entry routes verified: strategy loop (BotSession), REST `POST /orders`, CLI via BotSession; the WebSocket has no order or control operations; a legacy `LiveTradingEngine` path is reachable only from examples and tests.

## Required target behavior

Every order-entry route—strategy loop, REST API, CLI/manual operation, WebSocket control, scheduled task, and any future agent interface—must pass through the same authoritative authorization boundary.

The boundary must verify, at minimum:

- Trading mode is explicitly authorized.
- Global and session kill switches are clear.
- Daily loss and drawdown limits are not breached.
- Position, exposure, and order-size limits are satisfied.
- Instrument is enabled and supported.
- Venue precision, lot size, and minimum notional are satisfied.
- The request is not a duplicate.
- Required account and market state are sufficiently fresh.
- Operator authorization is valid for the current session.

## Halt semantics

A halt must prevent new order submissions regardless of the caller. A halt must not depend solely on a loop noticing a flag. Restart must remain fail-closed until an operator explicitly reauthorizes the intended mode.

## Unknown outcomes

If a request times out or the exchange response is ambiguous, do not blindly retry. Preserve the outcome as unknown, query/reconcile by the venue's client/order identifiers, and only then determine the next safe action.

## Required regression tests

The full proposed matrix (T1–T16) is in the safety audit §6; none of it exists in the test suite yet. The minimum set:

1. Trigger daily-loss halt, then attempt submission through every order-entry route.
2. Trigger emergency stop while a strategy is active.
3. Attempt submission after process restart without explicit reauthorization.
4. Simulate timeout after exchange acceptance but before local acknowledgement.
5. Submit duplicate client order identifiers.
6. Test stale balance, stale market data, and unavailable exchange status.
7. Verify paper/live mode separation.
8. Verify that risk rejection cannot be bypassed by direct REST calls.

## Release gate

No live-trading eligibility until all entry paths are covered by regression tests, the safety finding is closed, and independent review confirms that the halt is enforced at the actual order-submission boundary.
