# QuantumTrade v1.5.1 — Application Boundary & Capital Lifecycle Consolidation Plan

**Version:** 1.5.1 (target)
**Date:** 2026-08-17
**Predecessor:** v1.5.0 (architecture consolidation — partial)
**Status:** ✅ COMPLETE — all 14 steps done (2026-08-17), 788/788 tests passing

---

## 1. Why v1.5.1

The v1.5.0 release audit (2026-08-17) found that although 747/747 tests pass, the
**application boundary has never executed an order successfully** and the **wallet
capital-reservation lifecycle leaks funds for MARKET orders**. These are correctness
bugs in the seams where v1.6 (API/WebSocket) will be built — they must be closed before
any further capability work.

### Verified defects targeted by this release

| # | Severity | Location | Defect |
|---|---|---|---|
| 1 | CRITICAL | `application/trading_service.py:198` | `process_intent(current_price=...)` — signature is `current_market_price=` → TypeError on first intent |
| 2 | CRITICAL | `adapters/broker_facade.py:87-99` | `ExecutionEngine.execute()` returns `list[Order]`, treated as a single `Order`; `ExchangeOrder` field is `average_fill_price`, not `average_price` |
| 3 | HIGH | `core/wallet/wallet_manager.py` | MARKET BUY reserved capital never released on fill/cancel/fail → permanent available-balance leak |
| 4 | MEDIUM | `core/wallet/wallet_manager.py` | LIMIT partial-fill → final-fill double-debits cost and leaks remaining reserved |
| 5 | MEDIUM | `adapters/safety/live_safety_monitor.py` | `max_spread_pct` configured everywhere but never enforced |
| 6 | MEDIUM | adaptation seams | 3 divergent trading loops (paper session / live session / orphaned `LiveTradingEngine`) |
| 7 | LOW | `adapters/broker_facade.py:105` | `get_position()` passes invalid `entry_price=` kwarg |

---

## 2. Guiding Rules (unchanged from CLAUDE.md)

- All monetary values use `Decimal`
- Tests use custom `run_tests.py` only (no pytest, no unittest.TestCase)
- No new pip dependencies (stdlib + requests only)
- Never run `live_trade.py` automatically — human confirmation required
- Preserve the existing core trading engine; no rewrites, no deletions of working code
- Behavior parity is enforced by regression tests before/after refactors

---

## 3. Implementation Steps

### STEP 1 — Plan
This document. No architecture changes.
✅ DONE

### STEP 2 — Fix `TradingEngineService` intent path
- `trading_service.py:198`: `current_price=` → `current_market_price=`
- Add `trade_count` property and `reset_trade_count()` (needed by runners in STEP 6/7)
- Add trailing-close `_in_position` re-sync (preserve paper v1.4 behavior)
- **Test:** real strategy intent → `process_snapshot()` → order processed, fill recorded
✅ DONE

### STEP 3 — Fix `BrokerAdapter` execution result handling
- `PaperBrokerAdapter.execute_order`: consume `list[Order]` from `ExecutionEngine.execute`,
  build `ExchangeOrder` with correct `average_fill_price`; return `None` when not executable
- `PaperBrokerAdapter.get_position`: correct kwarg (`average_entry_price`)
- **Test:** paper BUY → execution → wallet debited → position opened → SELL → position closed
✅ DONE

### STEP 4 — Fix wallet MARKET reservation lifecycle
- Track reserved amount per order at submit (`_reserved_by_order`)
- Correct release semantics for: **submit / fill / cancel / reject / failure / partial fill / final fill**
- Fix LIMIT partial-fill double-debit (track `_debited_by_order`, `_credited_by_order`)
- Backward compatible with direct-event unit tests (implied-reservation fallback)
- **Test:** one test class per scenario above, including MARKET and LIMIT
✅ DONE

### STEP 5 — Run full suite (must stay green: existing 747 + new tests)
✅ DONE (788/788) — suite green at every step boundary

### STEP 6 — Unify PaperTradingSession onto TradingEngineService
- `paper_trade.py` session keeps: market-data polling, warmup, safety/daily-loss checks,
  regime switching, ATR sizing, logging/telegram
- Trading pipeline (trailing → strategy → risk → execution → wallet/position) moved to
  `service.process_snapshot()` — service becomes the authoritative execution path
- Session-level trailing-stop code and duplicated peak tracking removed (behavior pinned
  by `tests/core/risk/test_trailing_stop_regression.py`)
- **Verify:** offline tick simulation + short live-Binance smoke run (paper mode)
✅ DONE — `TestPaperSessionPipeline` (buy/sell/trailing ticks); daily-loss check is now equity-based

### STEP 7 — Unify LiveTradingSession onto TradingEngineService
- Implement real `LiveBrokerAdapter` (exchange + event_bus + clock): submit → poll LIMIT
  30 s → cancel on timeout → emit domain `OrderFilled` via `OrderLifecycle`
- `live_trade.py` session keeps: confirmation gate, key validation, balance reconciliation,
  safety monitor checks, daily reset + Telegram
- Service created with mode="live" configs (daily loss 5%, 10 trades/hour, spread 1%,
  price move 10%, max 5 trades/day, min notional $5.50) — identical to current values
- `LiveExecutionAdapter` retained but deprecated (logic moves into `LiveBrokerAdapter`)
✅ DONE

### STEP 8 — Resolve/deprecate orphaned stack
- `adapters/live/live_trading_engine.py`, `market_data_feed.py`, `order_synchronizer.py`,
  `examples/live_trading_example.py`: mark `DEPRECATED` in docstrings; keep code and tests
  (no deletion); note in CHANGELOG
✅ DONE

### STEP 9 — Implement/enforce `max_spread_pct`
- `LiveSafetyMonitor._check_spread(snapshot)`: `(ask-bid)/mid` vs `max_spread_pct`;
  skipped when bid/ask missing; blocks trading without tripping the circuit breaker
- Tests for both over/under threshold and missing bid/ask
✅ DONE — `TestLiveSafetyMonitorSpread`

### STEP 10 — Close critical test gaps
- Binance adapter (mocked URL responses: signing, retry, circuit breaker, idempotency)
- `BalanceReconciler` (divergence correction, fetch-failure refusal)
- `StateStore` restart/resume (temp-file DB: save → reopen → restore)
- Fee handling (execution fee → `TradeFeeCharged` → wallet debit; partial-fill fees)
- `min_notional` ($5.50 floor) in RiskEngine
- All 17 strategies (smoke: seed → evaluate → valid intent invariants)
- All indicator modules (golden values + warm-up)
- Full service intent path (BUY fill, SELL close, rejection)
✅ DONE — 788/788: Binance adapter, reconciler, StateStore (incl. `:memory:` persistent-connection fix + `close()`), fee handling, min_notional, strategy smoke (29 variants / 17 families), service BUY/SELL/reject tests, paper-session pipeline tests

### STEP 11 — Initialize Git
- `git init`, `.gitignore` coverage of runtime artifacts (state DBs, reports, logs, test output)
- Initial commit with full v1.5.0+fixes state
✅ DONE — commit `4a24d5d` (258 files); `.gitignore` now excludes `*.db`/`*.sqlite*` runtime state

### STEP 12 — Canonical version source
- `_version.py` (`__version__ = "1.5.1"`) as single source of truth
- Wire: `pyproject.toml`, `frontend/cli/main_cli.py`, `report.py` footer,
  `binance_adapter.py` + `download_data.py` User-Agents
- No other version literals allowed thereafter
✅ DONE — `_version.py` + 5 wiring points

### STEP 13 — Final v1.5.1 release audit
- Full suite native run (count + exit code)
- Update `CHANGELOG.md` (v1.5.1 entry), `PROJECT_STATUS.md`, `README.md`,
  `DOCUMENTATION_INDEX.md`, `CLAUDE.md`, `.cursorrules`, `.windsurfrules`,
  `.github/copilot-instructions.md` (version + test count)
- Produce release summary
✅ DONE — final run 788/788; docs updated; release summary below

### STEP 14 — Stop at acceptance
- Do NOT begin v1.6 (API/WebSocket) in this release cycle
✅ DONE — no v1.6 work started

---

## 4. Files Affected

**Modified:** `application/trading_service.py`, `adapters/broker_facade.py`,
`core/wallet/wallet_manager.py`, `adapters/safety/live_safety_monitor.py`,
`paper_trade.py`, `live_trade.py`, `adapters/live/*.py` (docstrings only),
`examples/live_trading_example.py` (docstring only), `.gitignore`, `pyproject.toml`,
`frontend/cli/main_cli.py`, `report.py`, `adapters/exchange/binance_adapter.py`,
`download_data.py`, CHANGELOG + status docs

**New:** `_version.py`, `VERSION_1_5_1_PLAN.md`, tests:
`tests/adapters/exchange/test_binance_adapter.py`,
`tests/infra/test_state_store.py`, `tests/infra/test_reconciler.py`,
`tests/core/execution/test_fee_handling.py`, `tests/modules/strategies/test_strategy_smoke.py`,
`tests/modules/indicators/test_indicators.py`,
+ additions to `tests/application/test_trading_service.py`,
`tests/core/risk/test_risk_engine.py`, `tests/core/wallet/test_wallet_manager.py`

---

## 5. Acceptance Criteria

1. `python run_tests.py` → all tests pass, exit 0, count ≥ 747 — ✅ **788/788, exit 0**
2. `TradingEngineService.process_snapshot` executes a BUY and a SELL end-to-end in tests — ✅ `TestTradingService` BUY/SELL/reject
3. Wallet shows zero leaked `reserved` after MARKET buy/cancel/fail scenarios — ✅ `TestWalletManagerMarketOrderLifecycle` + partial-fill sequences
4. Paper and live sessions run the trading pipeline exclusively through the service — ✅ runner unification (STEP 6/7), `TestPaperSessionPipeline`
5. `max_spread_pct` enforced with tests — ✅ `TestLiveSafetyMonitorSpread`
6. Git repo initialized with canonical `_version.py` — ✅ commit `4a24d5d`, `__version__ = "1.5.1"`
7. No v1.6 work started — ✅