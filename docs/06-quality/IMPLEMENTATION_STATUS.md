# Implementation Status and Evidence Register

**Baseline:** branch `v1.6`, commit `8fae47794f6770f9d45497759733dfd95fc326aa` (verified).
**Evidence type:** source inspection and a recorded offline test run on 2026-11-21 (details below). Classifications: VERIFIED · PARTIALLY VERIFIED · INCORRECT · OUTDATED · PROPOSED · UNKNOWN. A feature is "implemented" only with source and test evidence.

## Recorded validation run

| Item | Value |
|---|---|
| Command | `PYTHONPATH=<network-guard> python3 run_tests.py` in an isolated copy of the archive |
| Environment | Python 3.12.3, Linux, `click` installed, non-loopback sockets and DNS blocked by a guard outside the repo |
| Result | **Exit 1: 1204 passed, 1 failed**, 1205 total, 137.8 s. No skips or timeouts reported by the runner |
| Failure | `tests/test_cli.py::TestCLIIntegration::test_qt_analytics_balance` → `AttributeError: 'Position' has no attribute 'average_price'` (`frontend/cli/analytics_commands.py:137`); reproduced on a pristine extraction |
| Not run | real pytest, mypy, ruff, package build, any test with real exchange or testnet access |
| Log | `docs/07-audit/evidence/run_tests_full.log` |

The full suite did **not** pass. Do not report it as passing.

## Capability register

| Capability | Status | Evidence |
|---|---|---|
| 17 strategy modules | VERIFIED present; quality PARTIALLY VERIFIED | 2 dedicated test files, 15 smoke-tested; 2 experimental |
| Indicators | PARTIALLY VERIFIED | modules exist; no indicator unit tests |
| Binance Spot REST adapter | VERIFIED present; live behavior UNKNOWN | mocked-transport tests only; never run against an exchange in this audit |
| Exchange filters (lot/tick) | INCORRECT if claimed → absent | only hard-coded $5.50 min notional |
| Native exchange WebSocket | Absent | no client code |
| App WebSocket broadcast + REST session/order API | VERIFIED | `api/**`, tests pass; **safety-boundary defects open (SAF-01…12)** |
| BotSession shared loop | VERIFIED | used by both runners and API |
| SQLite persistence | VERIFIED | `infra/persistence/state_store.py` |
| PostgreSQL / Redis / Supabase / Kubernetes | Absent in code (Compose service only for Postgres) | grep and `docker-compose.yml` |
| Backtesting, walk-forward, Monte Carlo, optimizer | PARTIALLY VERIFIED | modules exist, tests pass; fidelity unvalidated; no slippage model |
| AI/ML (supervised, RL, LSTM, Transformer, multi-agent, training) | Absent | `ai/` four empty files |
| Rule-based regime switching and ATR sizing | VERIFIED | `regime_switcher.py`, `position_sizer.py` |
| React dashboard | Absent | `frontend/` is Python CLI |
| Multi-broker, derivatives | Absent | not in scope |
| Daily-loss halt enforced on all order paths | **INCORRECT: OPEN (SAF-01)** | reproduced in paper mode |
| Emergency stop | Absent (SAF-11) | none |
| Unknown-outcome reconciliation | Absent (SAF-03) | none |
| Request idempotency (REST) | Absent (SAF-07) | none |
| Startup reconciliation | PARTIALLY VERIFIED | `live_trade.py` only; not API (SAF-08) |
| API live mode reaching mainnet | Not possible as wired | `api/server.py:75` testnet=True |
| Documented dependencies | INCORRECT: "stdlib only" | `click` undeclared; `pydantic` unused |
| License / provenance clearance | UNKNOWN / blocker | no `LICENSE`, no remote |
| Test suite passing | **INCORRECT: 1 failure** | run above |

## Documented stale claims in legacy files (left in place)

`PROJECT_STATUS.md` ("1139/1139"), `DOCUMENTATION_INDEX.md` ("v1.5.0"), `.cursorrules`/`.windsurfrules`, `POST_V1_5_1_V1_6_IMPLEMENTATION_PLAN.md` ("PLANNING ONLY"). See `docs/DOCUMENTATION_CHANGE_REGISTER.md`.

Do not convert UNKNOWN into PASS. Update this table only with exact source paths, commands, exit codes and captured results.
