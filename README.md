# QuantumTrade

**Project documentation baseline:** v1.6 source snapshot  
**Source commit:** `8fae47794f6770f9d45497759733dfd95fc326aa`  
**Status:** Documentation modernization overlay — not a source-code release

QuantumTrade is being documented as a self-hosted, AI-assisted algorithmic cryptocurrency trading platform. The near-term product direction is deliberately narrower than the historical multi-broker product plans: prioritize a reliable spot-trading foundation, research, backtesting, risk controls, and paper trading before considering live execution or additional venues.

> **Important:** This README describes the proposed product direction and the known v1.6 baseline separately. It does not certify that every planned capability is implemented.

## What v1.6 is known to contain

The archived v1.6 source has been inspected as a historical implementation snapshot. The prior source inventory identified:

- 17 strategy implementation modules.
- Technical-indicator and strategy research utilities.
- Backtesting and optimization/robustness-related functionality.
- A Binance Spot integration.
- REST and WebSocket/session control components.
- A Python CLI-oriented application rather than the broad React product described in older plans.

These are inventory-level findings, not a guarantee that every path is production-ready. Consult `docs/06-quality/IMPLEMENTATION_STATUS.md` and the source tree before relying on an individual feature.

## Product direction

### Initial focus

- Self-hosted and local-first operation.
- Cryptocurrency spot as the initial market.
- One exchange/venue at a time.
- Research and historical backtesting.
- Paper trading and explicit operational safety gates.
- Small-capital-aware order sizing and venue-rule validation.
- AI/ML as research and decision-support capabilities, not an independent authority to submit orders.

### Explicitly not part of the initial release

- Futures, perpetuals, options, leverage, and margin.
- Multi-exchange simultaneous execution.
- Market making, arbitrage, DeFi, and on-chain workflows.
- Multi-user SaaS, marketplace, copy trading, or hosted cloud services.
- Autonomous AI/LLM/RL live order execution.

## Safety statement

Trading is disabled by default. Do not start `live_trade.py` automatically. No live trading, broker/exchange calls, or production deployment should be inferred from a successful test run. The known REST order-submission safety inconsistency is a release blocker; see `docs/03-safety/EXECUTION_SAFETY.md`.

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

## Development guardrails

The v1.6 repository instructions previously inspected specify Python 3.12, standard-library-only dependencies, `Decimal` for monetary values, preservation of `core/**` unless project instructions are explicitly changed, use of the project's custom `run_tests.py`, and human confirmation before live trading. Verify these instructions against the exact working tree before changing code.

## Versioning and evidence

A feature is **implemented** only when source evidence and relevant tests support that claim. A roadmap entry is not implementation evidence. A passing test suite is not proof of exchange safety or live readiness.
