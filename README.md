# QuantumTrade

**Project documentation baseline:** v1.6 source snapshot  
**Source commit:** `8fae47794f6770f9d45497759733dfd95fc326aa`  
**Status:** Documentation modernization overlay, reconciled against the v1.6 source on 2026-11-21 (see `docs/07-audit/`). Not a source-code release.

QuantumTrade is being documented as a self-hosted, AI-assisted algorithmic cryptocurrency trading platform. The near-term product direction is deliberately narrower than the historical multi-broker product plans: prioritize a reliable spot-trading foundation, research, backtesting, risk controls, and paper trading before considering live execution or additional venues.

> **Important:** This README describes the proposed product direction and the known v1.6 baseline separately. It does not certify that every planned capability is implemented.

## What v1.6 contains (source-verified 2026-11-21)

- **17 strategy modules** in `modules/strategies/` (16 registered for API/CLI use, plus the `no_trade` control). Only `macd_crossover` and `bollinger_reversion` have dedicated tests; the rest are smoke-tested. `candlestick_strategy` and `chart_pattern_strategy` are experimental. See `docs/07-audit/QUANTUMTRADE_V1_6_SOURCE_RECONCILIATION.md` §3.
- Indicators, backtesting, walk-forward, Monte Carlo, optimization and robustness modules (fidelity not independently validated).
- **Binance Spot REST adapter** (stdlib `urllib`; MARKET/LIMIT orders; client-order-id idempotency within one submit call). There is **no** exchange WebSocket client and **no** exchange-filter validation (only a hard-coded $5.50 minimum notional).
- **Application REST + WebSocket server** (`bin/qt_server.py`, `api/`). The WebSocket is the app's own broadcast stream to clients, not a market-data feed. The API's "live" mode is hard-wired to Binance **testnet** (`api/server.py:75`).
- A shared `BotSession` loop used by `paper_trade.py`, `live_trade.py` and the API.
- **SQLite** persistence (`infra/persistence/state_store.py`).
- A Python/`click` CLI (`qt.py`). No React dashboard exists.

**Not present:** supervised ML, RL, LSTM/Transformer, multi-agent AI or model training (`ai/` consists of four empty files); PostgreSQL/Redis/Supabase/Kubernetes integration (PostgreSQL is a Docker Compose service only, with no code using it).

**Test status (recorded run, isolated copy, Python 3.12.3, network-guarded):** `python run_tests.py` exited 1 with **1204 passed, 1 failed** (1205 total). The failure, `test_qt_analytics_balance`, is a CLI bug (`average_price` vs `avg_price`), not an order-path issue. A passing suite is not live-readiness evidence.

## Product direction

### Initial focus

- Self-hosted and local-first operation.
- Cryptocurrency spot as the initial market.
- One exchange/venue at a time.
- Research and historical backtesting.
- Paper trading and explicit operational safety gates.
- Small-capital-aware order sizing (implemented: ATR sizer and $5.50 floor) and venue-rule validation (**proposed**, not implemented).
- AI/ML as research and decision-support capabilities, not an independent authority to submit orders.

### Explicitly not part of the initial release

- Futures, perpetuals, options, leverage, and margin.
- Multi-exchange simultaneous execution.
- Market making, arbitrage, DeFi, and on-chain workflows.
- Multi-user SaaS, marketplace, copy trading, or hosted cloud services.
- Autonomous AI/LLM/RL live order execution.

## Safety statement

Trading is disabled by default. Do not start `live_trade.py` automatically. No live trading, broker/exchange calls, or production deployment should be inferred from a successful test run. **SAF-01 is confirmed and OPEN:** after a BotSession daily-loss halt, REST `POST /api/v1/orders` still fills orders (reproduced offline in paper mode). Related findings SAF-02…SAF-12 are listed in `docs/07-audit/QUANTUMTRADE_V1_6_SAFETY_AUDIT.md`. Treat all of them as release blockers.

## Documentation map

- `docs/01-foundation/PRODUCT_SCOPE.md` — product identity and scope.
- `docs/02-architecture/SYSTEM_OVERVIEW.md` — observed architecture and target boundaries.
- `docs/03-safety/EXECUTION_SAFETY.md` — mandatory safety requirements and known blocker.
- `docs/04-trading/RESEARCH_AND_BACKTESTING.md` — strategy and backtest quality requirements.
- `docs/05-ai-ml/AI_ML_POLICY.md` — advisory-only AI policy.
- `docs/06-quality/IMPLEMENTATION_STATUS.md` — evidence status and limitations.
- `docs/06-quality/VALIDATION_POLICY.md` — test and release evidence rules.
- `docs/08-roadmap/ROADMAP.md` — incremental work sequence.
- `docs/DOCUMENTATION_CHANGE_REGISTER.md` — proposed document modifications.
- `docs/SOURCE_PROVENANCE.md` — archive identity and limitations.
- `docs/07-audit/` — source reconciliation, safety audit, documentation changelog, backlog, manifest and evidence.

## Development guardrails

The repository instructions specify `Decimal` for monetary values, preservation of `core/**` unless project instructions are explicitly changed, the custom `run_tests.py` runner, and human confirmation before live trading. Verified dependency facts: the engine and API are standard-library-only, but the CLI imports `click` (not declared in `pyproject.toml`), and the declared `pydantic` dependency is not imported anywhere. `pyproject.toml` requires Python >=3.11; repository instructions say 3.12; the author's bytecode is 3.14.

## Versioning and evidence

A feature is **implemented** only when source evidence and relevant tests support that claim. A roadmap entry is not implementation evidence. A passing test suite is not proof of exchange safety or live readiness.
