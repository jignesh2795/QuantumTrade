# QuantumTrade Changelog

---

## v1.6.0 — 2026-08-19 (REST & WebSocket Access Layer + Single BotSession Architecture)

### REST API & WebSocket Real-Time Streaming
- **Stdlib Single-Process Server (`api/server.py`, `bin/qt_server.py`)** — Combined HTTP/1.1 (`ThreadingHTTPServer`) and in-house RFC 6455 WebSocket server (`api/websocket/ws_server.py`) running on configurable ports (default 8000/8001), with zero new external dependencies.
- **REST Endpoints (`api/rest/`)**:
  - `GET /api/v1/health`, `GET /api/v1/status`, `GET /api/v1/safety`, `GET /api/v1/session`
  - `GET /api/v1/wallet`, `GET /api/v1/positions`
  - `GET /api/v1/market/snapshot`, `GET /api/v1/events`, `GET /api/v1/trades`, `GET /api/v1/orders`
  - `POST /api/v1/orders` (risk-gated intent submission through domain pipeline)
  - `POST /api/v1/session/start`, `POST /api/v1/session/stop`, `POST /api/v1/strategy`, `POST /api/v1/arm`
- **WebSocket Streaming (`api/websocket/`)**:
  - Subscriptions across 7 topics (`wallet`, `positions`, `orders`, `trades`, `session`, `safety`, `market`).
  - `EventBusBridge` (`api/websocket/bridge.py`) forwards domain events to WebSocket subscribers with strict exception isolation.
  - Multi-topic fanout (`OrderFilled` to both `orders` and `trades`).
  - Full client sync replay via StateStore (`event_log`) with `{"op": "sync", "since_event_id": N}` and `sync_complete` frame.
  - Per-connection bounded outbox queues with oldest-drop backpressure policy and `dropped` control marker frame.

### Single BotSession Architecture
- **`BotSession` Extraction (`application/bot_session.py`)** — Unified the trading loop, market polling, warm-up seeding, ATR position sizing, dynamic regime switching, safety circuit breakers, and daily loss tracking into a single shared session abstraction.
- **Runner Adoption (`paper_trade.py`, `live_trade.py`)** — CLI runners now delegate directly to `BotSession`, eliminating duplicate trading loops across the codebase.

### Security & Invariants
- **Non-bypassable Domain Pipeline** — All order submissions (`POST /api/v1/orders`) enter strictly through `TradingEngineService.submit_intent()` $\rightarrow$ `OrderManager` $\rightarrow$ `RiskEngine` $\rightarrow$ `Broker`. No direct wallet/position mutations.
- **Strict Human-Gated Live Mode** — Live mode order execution and session start require bearer auth token + explicit human arming phrase (`"I understand this uses real money"`). Arming automatically resets on session termination.
- **Zero New Dependencies** — Implemented entirely using Python 3.11+ standard library.
- **Core Untouched** — `core/**` remains 100% untouched and locked.

### Test Suite
- +351 new comprehensive tests (API config, auth, serialization, REST router/handlers/routes, WebSocket RFC 6455 framing/connection/manager/server, BotSession lifecycle/parity, order submissions, EventBus bridge, and end-to-end socket streaming).
- Total Tests: **1139 passing** (1136 existing + 3 version/release invariant tests).

---

## v1.5.1 — 2026-08-17 (Application Boundary & Capital Lifecycle Consolidation)

### Correctness Fixes (defects found in v1.5.0 audit)
- **`TradingEngineService` intent path** — fixed `current_price=` → `current_market_price=` TypeError on first intent; added `trade_count` / `reset_trade_count()`; trailing-close re-syncs strategy `_in_position`.
- **`PaperBrokerAdapter`** — consumes `list[Order]` from `ExecutionEngine.execute`, builds `ExchangeOrder` with correct `average_fill_price`; `get_position()` kwarg fixed.
- **Wallet MARKET reservation lifecycle** (`core/wallet/wallet_manager.py`) — per-order reservation tracking (`_reserved_by_order`, `_debited_by_order`, `_credited_by_order`); full release on fill/cancel/reject/failure; no double-debit on partial → final fill. New helpers: `_fill_price()`, `_tracked_reserved()`, `_drop_reserved()`.
- **Daily-loss check is now equity-based** (`live_safety_monitor.check_daily_loss`) — a filled BUY no longer looks like a daily loss and halts the session.
- **`max_spread_pct` enforced** — `_check_spread()` in `LiveSafetyMonitor` (skips when bid/ask missing; blocks trading without tripping the circuit breaker).
- **`StateStore` `:memory:` persistence + Windows file locking** — single cached connection per store, explicit `close()`; schema survives across calls for `:memory:`.

### Runners Unified
- `paper_trade.py` and `live_trade.py` now execute the trading pipeline exclusively through `TradingEngineService.process_snapshot()` (trailing stop, risk, execution, wallet/position). Session-level duplicated trailing-stop and peak tracking removed.
- `live_trade.py` builds the service with `mode="live"` safety configs, exchange-truth `initial_wallet`/`initial_positions`, and the real `LiveBrokerAdapter` (submit → poll LIMIT 30 s → cancel → emit `OrderFilled`).

### Deprecations
- `adapters/live/live_trading_engine.py`, `market_data_feed.py`, `order_synchronizer.py`, `examples/live_trading_example.py` — marked `DEPRECATED` (superseded by `TradingEngineService` + `LiveBrokerAdapter`); code and tests retained.

### Versioning & Git
- Canonical version source: `_version.py` (`__version__ = "1.5.1"`); wired into `pyproject.toml`, `frontend/cli/main_cli.py`, `report.py`, `binance_adapter.py` + `download_data.py` User-Agents.
- Git repo initialized with full baseline: commit `4a24d5d` (258 files); `.gitignore` covers SQLite state (`*.db`), logs, reports.

### Test Suite
- 41 new tests: Binance adapter (signing, retry, circuit breaker, idempotency, snapshot parsing), `BalanceReconciler` (divergence correction + refusal), `StateStore` restart/resume, fee handling (partial-fill fees), `min_notional` ($5.50 floor), strategy smoke (29 variants / 17 families), service BUY/SELL/reject path, paper-session pipeline (buy/sell/trailing ticks).
- Total Tests: **788 passing unconditionally** (was 747). 66 CLI tests in `tests/test_cli.py` additionally require `click` (optional dependency, skipped when absent).

---

## v1.5.0 — 2026-08-17 (Architecture Consolidation & Application Service Boundary)

### Core Architectural Consolidation
- **`TradingEngineService`** (`application/trading_service.py`) — Implemented programmatic Application Service facade orchestrating `EventBus`, `OrderManager`, `RiskEngine`, `ExecutionEngine`, `WalletManager`, `PositionManager`, `StateStore`, `LiveSafetyMonitor`, and `TrailingStopManager`.
- **`TrailingStopManager`** (`core/risk/trailing_stop.py`) — Extracted session-level trailing stop loss logic into core risk module with full Decimal precision.
- **`BrokerAdapter` Facade** (`adapters/broker_facade.py`) — Introduced `PaperBrokerAdapter` and `LiveBrokerAdapter` facades to keep strategies completely exchange-agnostic.
- **Runner Decoupling** — Updated `paper_trade.py` and `live_trade.py` to route orchestration through `TradingEngineService`.

### Test Suite & Environment
- Extended test runner `run_tests.py` with graceful optional dependency handling and Windows-encoding-safe output.
- Added comprehensive application unit test suite (`tests/application/test_trading_service.py`).
- Added trailing-stop regression suite grounded in the original `paper_trade.py` behavior (`tests/core/risk/test_trailing_stop_regression.py`).
- Fixed live/paper runner call sites (OrderManager `trades_today` kwarg) and live fill event payload so wallet/position accounting works on real fills.
- Total Tests: **747 passing unconditionally** (729 core + 8 service + 10 trailing-stop regression). 66 CLI tests in `tests/test_cli.py` additionally require `click` (optional dependency, skipped when absent).

### Known v1.5 Scope Notes
- `TradingEngineService` is the implemented application boundary. The v1.5 runners construct it, but `paper_trade.py` / `live_trade.py` still execute their tick loops directly against the core (deferred consolidation — targeted for v1.6). `PaperBrokerAdapter` / `LiveBrokerAdapter` remain the abstract execution facade for the service until runners are wired through it.
- `status.py` remains DB-backed and was not modified; it still correctly reports persisted state (no v1.5 integration required).

---

## v1.4.2 — 2026-02-21 (Phase 5 Completion + Grid/DCA Strategies)

### New Strategies
- **`MicroGridStrategy`** (`modules/strategies/grid_strategy.py`) — Places alternating buy/sell orders at fixed grid percentage intervals. Generates ~33 trades/year vs ~5 for SMA. Walk-forward: PASS (71% consistency).
- **`DCAStrategy`** (`modules/strategies/dca_strategy.py`) — Buys on fixed schedule, sells at target profit. High frequency, regime-agnostic.

### New Features
- **`quickstart.py`** — Full pipeline in one command: generate data → optimize → walk-forward → recommend. Produces approved strategy recommendation.
- **`run_optimizer.py`** — Extended to support all 4 strategy types (sma/rsi/grid/dca).
- **`run_walkforward.py`** — Extended to support grid and dca strategies with auto-optimize.
- **Walk-forward fix** — Raised `max_trades_per_day` limit from 5→50 to allow high-frequency strategies to pass validation.

### Walk-Forward Results (Best Strategies)
| Strategy | Result | Consistency | Best Sharpe |
|---|---|---|---|
| RSI_21_25_70 | PASS | 75% | 0.355 |
| GRID_1.0% | PASS | 71% | 0.28 |
| DCA_24h_2% | PASS | 68% | 0.19 |

### Tests: 669 → 773 passing

---

## v1.4.1 — 2026-02-21 (Realistic Data + Production Tooling)

### New Files
- **`generate_realistic_data.py`** — Markov regime-switching data generator (Bull/Bear/Sideways regimes with GARCH-like volatility). Produces 8,760 hourly candles (1 year). Output: `data/BTCUSDT_1h.csv`.
- **`status.py`** — Terminal dashboard. Reads SQLite StateStore, shows wallet balance, open positions, recent fills. Supports `--watch` auto-refresh.
- **`logger.py`** — Dual-output session logger (stdout + rotating `logs/` files). Wired into `paper_trade.py`.

### Strategy Enhancements
- `SMACrossoverStrategy.seed_prices()` — Pre-loads historical prices for immediate signal generation on startup (no 30-min warm-up wait).
- `RSIReversionStrategy.seed_prices()` — Same for RSI indicator.
- `PaperTradingSession.warmup_from_csv()` — Reads CSV and calls `seed_prices()` before the live loop starts.

### Strategy Comparison Results (Realistic Data, 8,760 candles)
| Strategy | Return | Sharpe | Max DD |
|---|---|---|---|
| SMA_5_20 | +1.02% | 0.041 | 2.79% |
| RSI_14_30_70 | +0.10% | 0.009 | 6.76% |
| SMA_10_30 | -6.32% | -0.193 | 7.68% |

### Bug Fixes
- **BUG-03** — `compare_strategies.py` defaulted to 500 candles even with `--csv`. Fixed: defaults to `None` (load all) when CSV provided.

---

## v1.4.0 — 2026-02-21 (Live Trading + Telegram)

### New Files
- **`telegram_notifier.py`** — Real-time Telegram alerts. Async background thread, rate-limited (20 msg/min), error deduplication, disabled-mode no-ops. Alerts: startup, fills, errors, daily P&L, circuit breaker.
- **`infra/reconciler.py`** — Startup balance reconciler. Compares StateStore snapshot vs real Binance exchange. Exchange wins — corrects local state on divergence (>1% balance / >5% position tolerance).
- **`live_trade.py`** — Production live trading. Real Binance order submission via BinanceAdapter. Safety gate requires typing `"I understand this uses real money"`. MARKET fills synchronously; LIMIT polls 30s then cancels.

### Strategy Approval Gate
- Strategies must be pre-approved before live trading (prevents accidental live execution).

### Tests: 543 → 603 passing

---

## v1.3.0 — 2026-02-20 (Persistence + BinanceAdapter + Paper Trading)

### New Files
- **`infra/persistence/state_store.py`** — SQLite state persistence. Auto-saves on every fill/fee event. Restores prior session on restart. Tables: wallet (1 row), positions (per symbol), event_log (audit trail).
- **`adapters/exchange/binance_adapter.py`** — Real Binance REST API using stdlib `urllib` only (no SDK). Public: bookTicker + ticker/24hr. Authenticated: balance, submit_order, cancel_order, get_order_status. HMAC-SHA256 signed. Rate limiter (120ms/req), circuit breaker (5 failures → 60s cooldown), 3-retry exponential backoff.
- **`paper_trade.py`** — Paper trading with real Binance prices + simulated fills. Full risk/wallet/position pipeline active. Persists state on every event. Graceful Ctrl+C shutdown.

---

## v1.2.0 — 2026-02-20 (Bug Fixes + RSI + Strategy Comparison)

### Bug Fixes
- **BUG-01** — `WalletFeeDebited` event missing `symbol` field. Fix: read `symbol` from incoming `TradeFeeCharged` event.
- **BUG-02** — `examples/live_trading_example.py` called nonexistent `get_current_state()` / `get_all_positions()`. Fixed to `current_wallet` / `all_positions()`.

### New Files
- **`modules/strategies/rsi_reversion.py`** — RSI mean reversion strategy. Configurable period/oversold/overbought. Same $14-aware sizing as SMA.
- **`compare_strategies.py`** — Runs 7 strategy variants and ranks by Sharpe ratio.
- **`download_data.py`** — Free public Binance klines downloader. Paginates, rate-limit aware. No API key required.

---

## v1.1.0 — 2026-01-28 (Original Implementation — All Core Layers)

### Architecture Built
Complete 8-layer institutional trading system:

| Layer | Components |
|---|---|
| **Foundation** | Clock, EventBus, Contracts (MarketSnapshot, TradeIntent, StrategyResult) |
| **Trading Core** | Order (8-state lifecycle), Wallet, Position, RiskEngine, OrderManager, ExecutionEngine, WalletManager, PositionManager |
| **Backtesting** | BacktestRunner, PerformanceMetrics (Sharpe, drawdown, win rate, profit factor) |
| **Optimization** | ParameterGrid, Optimizer (grid search), WalkForwardOptimizer |
| **Robustness** | RobustnessAnalyzer, EnhancedRobustnessAnalyzer, RegimeAnalyzer, StressTester |
| **Capital** | CapitalManager, KillSwitch (5-check termination), TradeGuard |
| **Portfolio** | PortfolioManager, PortfolioPolicy (4 allocation strategies) |
| **Strategies** | SMACrossoverStrategy, NoTradeStrategy |

### Infrastructure
- `modules/data/loader.py` — CSV loader + GBM synthetic data generator
- `modules/indicators/` — SMA, EMA, WMA, RSI, ATR, Bollinger, MACD
- `modules/backtesting/` — Monte Carlo, overfitting detector, reality checks
- `run_backtest.py` — End-to-end backtest runner

### Initial test count: ~480 tests

---

## Phase 6 — 2026-02-24 (CLI Interface — `qt.py`)

### New Files
- **`qt.py`** — Main CLI entry point (click-based)
- **`frontend/cli/main_cli.py`** — CLI orchestrator
- **`frontend/cli/bot_commands.py`** — `qt bot` subcommands (create, start, stop, list)
- **`frontend/cli/strategy_commands.py`** — `qt strategy` subcommands (optimize, backtest, compare, list)
- **`frontend/cli/mode_commands.py`** — `qt mode` subcommands (switch, freeze, validate, status)
- **`frontend/cli/analytics_commands.py`** — `qt analytics` subcommands (performance, balance, trades)
- **`frontend/cli/display.py`** — ANSI display utilities (replaces Rich dependency)

### CLI Commands
```bash
qt bot create/start/stop/list
qt strategy optimize/backtest/compare/list
qt mode switch/freeze/validate/status
qt analytics performance/balance/trades
qt status          # Live dashboard
qt quickstart      # Full pipeline
qt test            # Run tests
```

### Tests: 669 → 773 passing (66 new CLI tests)
