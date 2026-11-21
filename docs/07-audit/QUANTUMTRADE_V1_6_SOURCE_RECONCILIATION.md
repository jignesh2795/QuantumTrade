# QuantumTrade v1.6 — Documentation-to-Source Reconciliation

**Audit date:** 2026-11-21 · Classifications: VERIFIED · PARTIALLY VERIFIED · INCORRECT · OUTDATED · PROPOSED · UNKNOWN.
A claim is VERIFIED only when source evidence exists; test evidence is cited where it exists. Source line references in this report are exact for the archived v1.6 tree.

## 1. Stage A — archive verification

| Check | Result |
|---|---|
| Audit package received for final review | `QuantumTrade_v1_6_Audited.zip`, 3,453,002 bytes, SHA-256 `065fa47818a521d21124dd8fb971a8e4b7957d6afb2394ef8d3dc358ec0e1578` |
| Underlying documentation-overlay source | `QuantumTrade_v1.6_Updated.zip`, 3,384,788 bytes, SHA-256 `2627fd3458ba1862267565ec50f24819830842df4685e94ba57fde37ee016661` |
| Integrity | `unzip -t`: no errors; 1,454 entries (1,059 file entries and 395 directory entries); extracted to an isolated directory |
| Git branch / HEAD | `v1.6` / `8fae47794f6770f9d45497759733dfd95fc326aa` — **matches expected identity** |
| Other refs | branches `main`, `v1.6`; tag `v1.5.1`; 12 commits; no remote; no stash; `git fsck --no-dangling` reported nothing |
| Commit subject | `v1.6 step 10: release audit, version 1.6.0 bump, doc sweep, CLI fixes + 3 tests` |
| `git status` | 13 entries: 10 modified, 1 deleted (`.github/copilot-instructions.md`), 2 untracked (`docs/`, `history/`) |
| Pre-existing code diffs | **8 of the 10 modified tracked files differ from HEAD only by CRLF line endings** (`VERSION_1_5_1_PLAN.md`, `api/websocket/__init__.py`, `api/websocket/bridge.py`, `bin/qt_server.py`, `data/BTCUSDT_1h.csv`, `tests/api/test_e2e.py`, `tests/api/websocket/test_bridge.py`, `tests/test_version.py`). With `git diff --ignore-cr-at-eol`, only `README.md`, `CLAUDE.md` and the `.github` deletion remain. **No logic change** exists in the pre-existing working-tree differences. |
| Ignored files | `__pycache__/` trees (CPython **3.14** bytecode), `data/paper_trading_state.db`, `logs/` (paper-session logs from 2026-02 and 2026-08) |
| Original vs updated docs | Backup `history/original-v1.6-root-docs/README.md` is **byte-identical to HEAD**; backup `CLAUDE.md` equals HEAD **modulo CRLF**. Updated `README.md`/`CLAUDE.md` are the modernization replacements. |
| New documentation | 13 files under `docs/` (incl. manifest JSON), `history/README.md`, 2 backups (16 total, all untracked) |
| Missing / unexpected | The RAR and the source ZIP referenced by `SOURCE_PROVENANCE.md` are not in this archive (UNKNOWN comparison). No unexpected source files. No root `LICENSE`. |
| Source unchanged | The recorded pre-task snapshot comparison is in Changelog §5. Independent package comparison also found no application/source/test/adapter/trading-logic changes between the underlying Updated ZIP and this audit package; changes are confined to root documentation and `docs/`/`history/`. |

The path/classification/SHA-256 manifest is `docs/07-audit/QUANTUMTRADE_V1_6_ARCHIVE_MANIFEST.csv`. It contains 595 unique records: every non-`.git` project file except the CSV itself. The separate `.git` payload (463 file entries) is intentionally out of the project-file manifest. All 595 recorded SHA-256 values were checked against the received audit package; all matched.

## 2. Stage B.A — version and metadata

| Claim | Source | Test | Class | Correction |
|---|---|---|---|---|
| README version 1.6.0 | `_version.py` = `1.6.0`; `pyproject.toml` version `1.6.0` | `tests/test_version.py` passes | VERIFIED | none |
| "old statistics report 1.5.0" | No `1.5.0` literal in executable code. Remaining 1.5.0 text is in `DOCUMENTATION_INDEX.md:96` ("Up-to-date (v1.5.0)") and historical `CHANGELOG.md` entries | — | PARTIALLY VERIFIED: stale text is in legacy docs, not computed stats | Legacy docs left in place and registered as stale |
| `PROJECT_STATUS.md` "Tests: 1139/1139 ✅" | Suite actually has 1,205 test functions (1139 + 66 CLI) | Run: 1204 pass, 1 fail | **OUTDATED/INCORRECT** | Registered; legacy file untouched |
| Python version | `pyproject.toml requires-python >=3.11`, `ruff.toml`/`mypy.ini` target 3.11; original CLAUDE.md says 3.12; archived bytecode artifacts are CPython 3.14; audit ran on 3.12.3 | Pass on 3.12.3 | PARTIALLY VERIFIED: 3.11+ declared, 3.12 documented, CPython 3.14 bytecode artifacts present in the archive | CLAUDE.md now states all three |
| "Standard-library-only" | `frontend/cli/*.py` import **`click`** (6 files) and `click` is **not declared** in `pyproject.toml`; the only declared runtime dep is `pydantic>=2.0.0`, which is **imported nowhere** in non-test code; build backend `hatchling` declared | CLI tests use click | **INCORRECT** | README/CLAUDE.md corrected: core/engine is stdlib-only; CLI needs undeclared `click`; `pydantic` declared but unused |
| `pyproject` description "RL-based crypto trading system" | `ai/` is empty; no RL code | — | **INCORRECT** | Noted in backlog (not a doc file; no code/metadata edit made) |
| `POST_V1_5_1_V1_6_IMPLEMENTATION_PLAN.md` "PLANNING ONLY — no source files modified" (line 7) | Describes endpoints that now exist (`api/rest/routes/*`, `bin/qt_server.py`) | tests/api pass | **OUTDATED** | Legacy doc retained; registered as historical |
| Hatchling build | no `[tool.hatch]` package config; build not attempted | — | UNKNOWN | — |

## 3. Stage B.B — strategy inventory (17 modules, none changed)

Non-`__init__` modules in `modules/strategies/`: **17** (VERIFIED). 16 are registered for the API/CLI in `api/rest/routes/session_control.py:_registry`; `no_trade` is a null control strategy not in that registry.
All implement `evaluate(snapshot, positions)` and `seed_prices(prices)` (except `no_trade`). Strategies are timeframe-agnostic (they consume snapshots); supported market in practice is spot, default symbol BTCUSDT, 1h CSV for warm-up. **No supported-timeframe declaration exists in code.**

| Module (class) | Registry params (default) | Indicators | Dedicated tests | Status |
|---|---|---|---|---|
| `sma_crossover` (SMACrossoverStrategy) | fast 10, slow 30 | sma | smoke only | usable (smoke-tested) |
| `ema_crossover` (EMACrossoverStrategy) | 10, 30 | ema | smoke only | usable (smoke-tested) |
| `hma_crossover` (HMACrossoverStrategy) | 10, 30 | hma | smoke only | usable (smoke-tested) |
| `macd_crossover` (MACDCrossoverStrategy) | 12, 26, 9 | macd | `test_macd_crossover.py` (28) | usable |
| `bollinger_reversion` (BollingerReversionStrategy) | period 20, σ 2.0 | bollinger | `test_bollinger_reversion.py` (31) | usable |
| `rsi_reversion` (RSIReversionStrategy) | 14, 30/70 | rsi | smoke only | usable (smoke-tested) |
| `stochastic_strategy` (StochasticStrategy) | k14 d3, 20/80 | stochastic (OHLC) | smoke only | usable; OHLC warm-up caveat |
| `cci_strategy` (CCIStrategy) | 20, ±100, momentum | cci (OHLC) | smoke only | usable; OHLC warm-up caveat |
| `supertrend_strategy` (SupertrendStrategy) | 10, ×3 | supertrend (OHLC) | smoke only | usable; OHLC warm-up caveat |
| `donchian_breakout` (DonchianBreakoutStrategy) | 30/10 | donchian (OHLC) | smoke only | usable; OHLC warm-up caveat |
| `zscore_reversion` (ZScoreMeanReversionStrategy) | 20 | zscore | smoke only | usable (smoke-tested) |
| `vwap_reversion` (VWAPReversionStrategy) | band 1.5% | vwap (OHLC) | smoke only | usable; OHLC warm-up caveat |
| `candlestick_strategy` (CandlestickPatternStrategy) | lookback 5, buy ≥4 | candlestick patterns (OHLC) | smoke only | **experimental** (pattern logic untested) |
| `chart_pattern_strategy` (ChartPatternStrategy) | 50 bars, strength ≥2 | chart patterns (OHLC) | smoke only | **experimental** (pattern logic untested; best backtest in old docs came from 1 trade) |
| `grid_strategy` (MicroGridStrategy) | 1.0%, size 0.50 | none | smoke + `test_backtesting.py` | usable; tests exercise backtest harness |
| `dca_strategy` (DCAStrategy) | interval 24, take-profit 2.0%, size 0.50 | none | smoke only | usable (smoke-tested) |
| `no_trade` (NoTradeStrategy) | — | none | backtest tests | control baseline |

Evidence: `tests/modules/strategies/test_strategy_smoke.py` has **2 test functions** that loop all variants (`compare_strategies.build_strategies` + DCA + grid) and check `seed_prices`/`evaluate` do not raise and intents satisfy invariants. There are **no indicator unit tests** (no test imports `modules.indicators`). `BotSession.warmup_from_csv` seeds only **closing prices** (`application/bot_session.py:198-215`, especially 210-212), so OHLC strategies are only partially warmed up: PARTIALLY VERIFIED, behavior with partially seeded OHLC state untested. "Usable" therefore means "runs without error and emits valid intents", not "profitable" or "validated".

## 4. Stage B.C — market data and exchange

| Claim | Source | Class |
|---|---|---|
| Binance Spot REST | `adapters/exchange/binance_adapter.py` (stdlib `urllib`) | VERIFIED |
| Endpoints used | `GET /api/v3/ping, /time, /ticker/bookTicker, /ticker/24hr, /ticker/price`; signed `GET /api/v3/account`, `GET/POST/DELETE /api/v3/order` | VERIFIED |
| Order endpoints | `POST/DELETE/GET /api/v3/order` only; `newOrderRespType=RESULT`; MARKET and LIMIT(GTC) only | VERIFIED |
| Idempotent client order id | `newClientOrderId = "qt_" + order_id[:28]`; duplicate (−2010) → status query (`adapters/exchange/binance_adapter.py:210-232`; client id at 218, duplicate handling at 230-232) | VERIFIED (not exercised against a real exchange; unit tests mock) |
| Market-data polling | `BotSession._poll_loop` calls `adapter.get_market_snapshot` each `poll_interval` (default 60 s) | VERIFIED |
| Exchange market filters | **No** `exchangeInfo`, `LOT_SIZE`, `stepSize`, `tickSize` use anywhere in non-test code; only a hard-coded `min_notional=5.50` in `trading_service.py:77-81` | **INCORRECT** if docs imply venue-filter validation exists; README now says PROPOSED |
| Application WebSocket | Stdlib server in `api/websocket/` (`ws_server.py`, `handshake.py`, `frames.py`, `manager.py`, `commands.py`, `bridge.py`) broadcasting EventBus events to clients | VERIFIED |
| Native Binance market-data WebSocket | No `wss://`, `stream.binance`, or WS client dependency anywhere in non-test code | **VERIFIED ABSENT** |
| Rate limit / circuit breaker | token-bucket limiter, 5-failure breaker, 3 retries with backoff on 5xx/network | VERIFIED |
| Slippage | `ExecutionEngine` fills IMMEDIATE at last price with 0.1% fee (`execution_engine.py:30,52,212`); no slippage model in paper execution (only in `core/robustness/stress_tester.py`) | VERIFIED |
| API "live" mode | `api/server.py:75` hard-codes `testnet=True` for the live-mode adapter | VERIFIED (undocumented before) |
| Live fee accounting | `LiveBrokerAdapter._emit_fill` records `"fee": "0"` (`broker_facade.py:246`) | VERIFIED; fidelity UNKNOWN |

## 5. Stage B.D — AI/ML

`ai/__init__.py`, `ai/agents/__init__.py`, `ai/observations/__init__.py`, `ai/training/__init__.py` are **all zero bytes**; `tests/ai/` is empty. No `torch`, `tensorflow`, `sklearn`, `numpy`, `pandas`, `gym`, `stable_baselines` import exists in the repo (only third-party import anywhere is `click`).

| Capability | Class | Evidence |
|---|---|---|
| Supervised ML | INCORRECT if claimed | none |
| Reinforcement learning | INCORRECT if claimed (`pyproject` description claims it) | none |
| LSTM / Transformer | INCORRECT if claimed | none |
| Multi-agent AI | PROPOSED / historical | `ai/agents/` empty; "Agent Roles" in the original CLAUDE.md are IDE workflow roles, not code |
| Automated model training | INCORRECT if claimed | `ai/training/` empty |
| Rule-based adaptivity | VERIFIED | `regime_switcher.py` (TRENDING/RANGING/VOLATILE/CALM → strategy), `position_sizer.py` ATR sizing |
| Optimization / robustness | PARTIALLY VERIFIED | `modules/backtesting/{optimizer,walk_forward,monte_carlo,overfitting_detector,reality_checks}.py`, `core/optimization`, `core/robustness` exist and their tests pass; fidelity of each not independently validated |

## 6. Stage B.E — persistence and infrastructure

| Claim | Evidence | Class |
|---|---|---|
| SQLite persistence | `infra/persistence/state_store.py` (`sqlite3`): wallet, positions, event log; `StateStore.attach(event_bus)` | VERIFIED |
| Persisted state restored on start | CLI paths and `infra/reconciler.py` call `store.load()`; **API `ApiServer._build_service` does not** | PARTIALLY VERIFIED |
| PostgreSQL | `docker-compose.yml` defines a `postgres:15-alpine` service labelled "ENABLED" with a plaintext dev password; **no Python code uses PostgreSQL** (no driver, no connection string use) | **INCORRECT** if listed as integrated; compose-only |
| Redis | Compose block is commented out; no code | VERIFIED ABSENT |
| Supabase / Kubernetes | No references in code, config or scripts (outside historical docs) | VERIFIED ABSENT |
| Dockerfile / deployment scripts | None found | VERIFIED ABSENT |
| Dashboard | `frontend/` contains Python CLI packages only; no React app | VERIFIED (React claims INCORRECT) |

## 7. Stage B — claim register for each canonical document

| Document | Claim | Source / evidence | Class | Correction applied |
|---|---|---|---|---|
| README | 17 strategy modules | §3 | VERIFIED | now links to table |
| README | "REST and WebSocket/session control components" | `api/**`, tests/api | VERIFIED | clarified: application WS only, no exchange WS |
| README | "Binance Spot integration" | §4 | VERIFIED | adds no filters/WS caveat |
| README | "Python CLI-oriented application" | `qt.py`, `frontend/cli` (click) | VERIFIED | adds `click` dependency |
| README | Standard-library-only | §2 | INCORRECT | corrected |
| README | "known REST order-submission safety inconsistency" | Safety audit SAF-01 | VERIFIED (now demonstrated) | evidence linked |
| README | "Trading is disabled by default" | `paper_trade.py` paper default; API mode default `paper` (`api/config.py`); live needs token + arm phrase | VERIFIED | — |
| README | "Do not start `live_trade.py` automatically" | instruction, not behavior | PROPOSED (policy) | retained as policy |
| README | "Small-capital-aware order sizing and venue-rule validation" | sizing: ATR sizer + $5.50 floor; venue rules: not implemented | PARTIALLY VERIFIED | marks venue rules PROPOSED |
| CLAUDE.md | Python 3.12; stdlib only; Decimal; core locked; custom runner | §2; `Decimal` used throughout core; `run_tests.py` works | PARTIALLY VERIFIED (stdlib claim INCORRECT) | corrected; also restored dropped repo specifics |
| CLAUDE.md | "One shared BotSession owns the loop" | `paper_trade.py:293`, `live_trade.py:172`, `session_control.py:handle_start` | VERIFIED | — |
| CLAUDE.md | $5.50 minimum notional | `trading_service.py:77-81` | VERIFIED | — |
| PRODUCT_SCOPE | Initial boundaries (spot, one venue, paper-first) | consistent with code (Binance spot only; `ExchangeAdapter` has `mock_adapter.py`) | VERIFIED as description of v1.6; the rest PROPOSED | observed-defaults table added |
| PRODUCT_SCOPE | BTC/ETH/SOL, 4h/1d bars, two sleeves | nothing in code (default BTCUSDT, 1h) | PROPOSED | left as proposal, flagged |
| SYSTEM_OVERVIEW | "Observed inventory" | previously inventory-only | PARTIALLY VERIFIED | replaced with source-referenced architecture |
| SYSTEM_OVERVIEW | "Monetary calculations use Decimal" | `Decimal` in core/application; `status.py`/CLI use `float()` for display | PARTIALLY VERIFIED | caveat added |
| SYSTEM_OVERVIEW | "Restart does not silently restore live-trading authorization" (as invariant) | live arm in-memory: true; but see SAF-04 intra-process | PARTIALLY VERIFIED | stated as invariant to meet, not as observed |
| EXECUTION_SAFETY | REST ignores BotSession halt | SAF-01 | **VERIFIED (reproduced)** | evidence added; status OPEN |
| EXECUTION_SAFETY | Required behaviors / tests | design requirements | PROPOSED | extended with SAF-02…12 |
| RESEARCH_AND_BACKTESTING | Policy bullets (OOS, walk-forward, reproducibility) | modules exist (walk_forward, monte_carlo, overfitting_detector); enforcement not verified | PROPOSED (policy) with PARTIALLY VERIFIED tooling | inventory + fee/slippage facts added |
| AI_ML_POLICY | Advisory-only policy | nothing violates it today; no ML exists | PROPOSED | observed-state section added |
| IMPLEMENTATION_STATUS | "Test suite passing: UNKNOWN" | Run: 1204/1205 | OUTDATED | rewritten with recorded run |
| IMPLEMENTATION_STATUS | "Integrated AI/ML: Not demonstrated" | `ai/` empty | VERIFIED (strengthened: absent) | — |
| VALIDATION_POLICY | Runner `run_tests.py` | exists; works without pytest via shim `pytest.py` at root | VERIFIED | shim caveat added |
| ARCHIVE_AND_TEST_NOTES | "package has not run the suite; source not included" | now both false | OUTDATED | rewritten |
| ARCHIVE_AND_TEST_NOTES | "some adapter tests attempted external exchange access" | In this run with a network guard, no test failed on blocked network; adapter tests use mocks (`tests/adapters/exchange/test_binance_adapter.py` uses a URL string only) | UNKNOWN (not reproduced) | reworded |
| ROADMAP | M0–M6 sequence | proposal | PROPOSED | M1 reproduction marked done |
| CHANGE_REGISTER | "Applied", "no tests run" | accurate for overlay step | VERIFIED (historical) | audit entries appended |
| SOURCE_PROVENANCE | "does not include source code" | this archive does | OUTDATED | rewritten |
| SOURCE_PROVENANCE | "ZIP/RAR share nine modified paths" | 9 = 8 CRLF-only + CLAUDE.md CRLF; matches this ZIP; RAR not present | PARTIALLY VERIFIED (ZIP side only) | RAR comparison UNKNOWN |
| SOURCE_PROVENANCE | No LICENSE, no remote | confirmed | VERIFIED | — |
| docs/README | Canonical list | consistent; omitted new audit folder | PARTIALLY VERIFIED | `07-audit/` added |

## 8. Incidental defects found (outside the stated checklist)

| ID | Defect | Evidence | Impact |
|---|---|---|---|
| INC-01 | `qt analytics balance` and `qt bot status <name>` (`bot_status`) crash with `AttributeError: 'Position' object has no attribute 'average_price'` whenever an open position exists in the state DB | `frontend/cli/analytics_commands.py:137`, `bot_commands.py:178`; field is `avg_price` (`core/position/position.py:32`); reproduced on a pristine extraction, and it is the **one failing test**, `tests/test_cli.py::TestCLIIntegration::test_qt_analytics_balance` | CLI display only; not execution path |
| INC-02 | `ai/` package is four empty files; `pyproject` description claims RL | — | documentation integrity |
| INC-03 | `.cursorrules` and `.windsurfrules` still carry the old instruction text (e.g., "1139") | grep | stale instructions for IDE agents; left untouched (not in the documentation set) |
| INC-04 | Root `pytest.py` shim shadows real pytest when `python -m pytest` is run from the repo root | `pytest.py` header | CI hazard |
| INC-05 | Tracked noise files: `err.txt` (0 bytes), `out.txt`, `test_output_full.txt` | file listing | hygiene |
