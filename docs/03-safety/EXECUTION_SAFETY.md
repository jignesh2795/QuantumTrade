# Execution Safety Policy

**Priority:** P0 / release blocker until the critical finding is closed.

## Known v1.6 finding

A prior static audit found that REST order submission checks service state and RiskEngine, but does not enforce the complete BotSession halt and its session-level safety checks. A separate later audit summary reports a paper-mode reproduction in which the daily-loss halt stops the session loop but a subsequent REST order is still accepted.

Treat this as a critical execution-boundary inconsistency. It is not a claim of a reproduced live-exchange exploit. No live trading should be enabled on the basis of the current evidence.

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
