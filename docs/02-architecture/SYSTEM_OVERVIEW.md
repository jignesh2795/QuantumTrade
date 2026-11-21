# System Overview

**Document type:** observed baseline plus proposed target boundaries.

## Observed v1.6 inventory

The recovered v1.6 source was previously inventoried as containing strategy implementations, indicators, backtesting/optimization utilities, Binance Spot integration, and REST/WebSocket/session controls. The inventory reported 17 strategy implementation modules. This document does not assert that all modules are equally mature or production-safe.

The archived application is Python/CLI-oriented. Historical documents describing a complete React dashboard, broad broker matrix, integrated multi-agent AI, and production cloud stack are not supported by the v1.6 source inventory.

## Target logical boundaries

1. **Market data:** exchange market data, normalized candles, timestamp and completeness checks.
2. **Research:** indicators, feature construction, strategy evaluation, parameter experiments.
3. **Strategy runtime:** deterministic strategy contract and signal generation.
4. **Risk controls:** capital, exposure, order-size, loss, and operational authorization checks.
5. **Execution boundary:** one authoritative order submission path and explicit mode separation.
6. **Exchange adapter:** venue-specific API and market-rule translation.
7. **Persistence and observability:** durable state, audit trail, structured logs, and recovery evidence.
8. **Operator control:** explicit start/stop, mode visibility, and emergency controls.

These are target boundaries. Do not assume they already exist as cleanly separated modules in v1.6.

## Architecture invariants

- One authoritative order-submission boundary.
- No strategy or AI component can bypass risk authorization.
- Paper and live modes must be explicit and distinguishable.
- Monetary calculations use Decimal where required by v1.6.
- Exchange-specific constraints are validated before submission.
- Unknown order outcomes require reconciliation.
- A restart does not silently restore live-trading authorization.
- Backtests must be reproducible from versioned inputs and configuration.

## Adapter evolution

Keep the initial venue scope narrow. Define and test a stable adapter contract before adding a second venue. Do not add a generic abstraction that hides material differences in precision, lot size, minimum notional, rate limits, order types, or status semantics.
