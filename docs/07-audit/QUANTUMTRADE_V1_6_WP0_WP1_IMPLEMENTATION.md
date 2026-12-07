# QuantumTrade v1.6 — WP-0 / WP-1 Implementation Record

**Status:** WP-0 / WP-1 IMPLEMENTED · WINDOWS VALIDATION PASSED · WP-2 DEPENDENCY UNBLOCKED
**Intended baseline:** `import/v1.6-full-source` @ `ff0b58798aaf1ff7e7c3acae075bcebeeb8b2ac9`
**Source package:** `QuantumTrade_v1_6_Final_Audit_Package.zip`
**Source package SHA-256:** `3bb8de6cd5479b7d6a7630859af37e777ed0dccefcd7ba299743f6c27492a461`

This record documents WP-0/WP-1 changes committed on `feat/qt-wp0-wp1-persistence-v2`. Local Windows acceptance passed against code commit `9b4fc955bab8bab05e068dcd04f11cfc17b16919` (Python 3.14.0, Windows `win32`) on 2026-12-07. The original user-local working tree was preserved. WP-1's persistence foundation is accepted as the prerequisite for WP-2; this does not mean the order-submission safety controls are implemented or that the branch is merged.

## WP-0 — baseline and offline test harness

Implemented in the overlay:

- Added opt-in `python run_tests.py --offline` mode. It installs the guard before test-module imports.
- Added `tests/support/offline_network_guard.py` to block non-loopback DNS, TCP connect/connect_ex, and UDP sendto paths.
- Added `tests/support/fake_exchange.py` with deterministic accept-then-timeout, delayed lookup, partial-fill/cancel-failure, definitive rejection, and normal-accept scenarios.
- Added tests that prove external DNS/TCP/UDP calls are rejected before network access and that the fake-exchange scenarios preserve stable client IDs and known partial fills.
- All new database tests use temporary SQLite files; no user database or runtime archive database is used.

## WP-1 — persistence foundation

### SQLite schema v2

- Preserves v1 `state_meta`, `wallet`, `positions`, and `event_log` data.
- Adds a nullable unique `event_log.event_id` column/index for idempotent event recording.
- Adds `order_journal` for durable PREPARED/ACCEPTED/PARTIALLY_FILLED/FILLED/REJECTED/CANCELED/UNKNOWN order facts.
- Adds `halt_state` for persistent account- or symbol-scoped halt state.
- Migrates schema version 1 to 2 transactionally; rejects databases with a newer schema version.

### Event projection and aggregate snapshots

- Wallet event projection accepts actual `balance` / `reserved` payload keys and keeps the legacy `balance_after` fallback.
- Position event projection accepts dictionary payloads; a zero-quantity or no-average-price `PositionClosed` payload is persisted as a closed position.
- `TradingEngineService` supplies a snapshot provider to `StateStore.attach` after wallet and position managers are subscribed.
- The store commits wallet, all positions (including closed records), event-log row, and schema metadata in one SQLite transaction for aggregate snapshot events.
- Nested wallet/position event notifications are logged without saving an interim mixed aggregate when a snapshot provider is present.
- Duplicate event IDs are ignored.

### Durable order journal and halt APIs

- Journal creation is idempotent for the same non-empty idempotency key and request hash; empty keys are rejected, and reuse with a different request hash raises `IdempotencyConflictError`.
- Order transitions are checked; terminal states cannot be reopened, and cumulative fill quantity cannot decrease or exceed requested quantity.
- UNKNOWN orders remain queryable through `list_unresolved_order_records` and survive store close/reopen.
- Halt records survive restart. Clearing requires an explicit non-empty acknowledgement actor and is blocked while any PREPARED, ACCEPTED, PARTIALLY_FILLED, or UNKNOWN order remains unresolved.
- `StateStore.clear()` deliberately preserves order-journal and halt-state tables so a dashboard/state reset cannot erase unresolved exposure or a safety latch.

## Windows teardown correction

Windows validation exposed SQLite file-handle lifecycle defects in constructor-failure and regression-test paths. `StateStore.__init__` now closes its SQLite connection whenever `_init_db()` raises. The affected tests assert connection closure and use `finally` cleanup so test failures cannot leave temporary database handles open. The final Windows run on commit `9b4fc955bab8bab05e068dcd04f11cfc17b16919` passed all three order-fill invariant tests without `PermissionError: [WinError 32]`.

## Explicitly not implemented

WP-1 does not yet wire the order journal or halt records into `TradingEngineService.submit_intent`, the REST API, broker adapter, or startup recovery. No service-level gate, typed broker outcome, REST idempotency, emergency-stop route, exchange filter validation, or order reconciliation logic is implemented by this package. Those depend on WP-2 through WP-5.

No changes were made under `core/**`. No dependencies were added. No exchange, testnet, broker, credential, or external service was used.

## Validation evidence in the isolated implementation environment

Runtime: Python 3.13.5 (the repository's recorded audit run used Python 3.12.3). Results below are from the isolated overlay, not from the user's local checkout.

| Command group | Result |
|---|---:|
| WP-0/WP-1 focused suite: StateStore v1 + v2, network guard and fake exchange | 29 passed, 0 failed |
| `tests/infra` | 28 passed, 0 failed |
| `tests/application/test_bot_session.py`, `tests/application/test_runner_adoption.py` | 42 passed, 0 failed |
| `tests/api/rest/test_orders.py` | 45 passed, 0 failed |
| `tests/api/rest/test_session_control.py` | 32 passed, 0 failed |
| `tests/api/test_e2e.py`, `tests/api/websocket/test_ws_server.py` | 31 passed, 0 failed |

A full `python run_tests.py --offline` run did not complete within the execution limit and produced no final runner summary. Treat the full-suite gate as **UNKNOWN**, not PASS or FAIL. The historical audit result of 1204 passed / 1 failed belongs to the unmodified v1.6 baseline and is not a result for this overlay.

## Final Windows acceptance evidence

**Validated code commit:** `9b4fc955bab8bab05e068dcd04f11cfc17b16919`  
**Parent:** `e966e5aab303820869ec2cf57282d16b9b7648bc`  
**Runtime:** Python 3.14.0 · Windows (`win32`)  
**Validation date:** 2026-12-07  
**Offline mode:** `--offline` enabled for every test command; report confirms no external connections.

| Command group | Passed | Failed | Result |
|---|---:|---:|---|
| A — primary WP-0/WP-1 | 32 | 0 | PASS |
| B — infrastructure | 31 | 0 | PASS |
| C — BotSession / runner | 42 | 0 | PASS |
| D — REST session control | 32 | 0 | PASS |
| E — REST orders | 45 | 0 | PASS |
| F — E2E / WebSocket | 31 | 0 | PASS |
| Full suite | 1,166 | 0 | PASS |

The six targeted group totals overlap by test discovery scope and are not additive. The full suite completed in 152.52 seconds with exit code 0. All three new order-fill invariant tests passed, including `test_partial_rejected_and_canceled_fill_invariants`; no Windows file-lock error remained. `py_compile` passed, `git diff --check` reported zero warnings, and no changed path was under `core/**`.

**Preservation evidence from the local report:** original dirty `v1.6` worktree remained at HEAD `8fae47794f6770f9d45497759733dfd95fc326aa`; all five reported worktrees remained intact; no local commits, pushes, merges, resets, stashes, or deletions occurred.

## Acceptance boundary

WP-0 and WP-1 are accepted as the offline test harness and durable persistence foundation. This acceptance does **not** close SAF-01 through SAF-12 or SUP-02. The order journal and halt records are not yet wired into `TradingEngineService.submit_intent`, REST authorization, broker outcome handling, or startup reconciliation. WP-2 is the next dependent work package; no merge to `main` is implied by this acceptance.
