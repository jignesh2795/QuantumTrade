# QuantumTrade Product Scope

**Status:** Proposed current direction, to be confirmed against the active v1.6 checkout.

## Product statement

QuantumTrade is a self-hosted, AI-assisted algorithmic cryptocurrency trading platform focused on research, strategy evaluation, risk-aware paper trading, and carefully gated execution.

## Initial product boundary

| Dimension | Initial decision |
|---|---|
| Deployment | Self-hosted / local-first |
| Market | Cryptocurrency spot |
| Venue | One exchange at a time |
| Instruments | Begin with a narrow, explicitly configured spot universe |
| Modes | Research, backtest, paper; live remains separately gated |
| AI | Advisory/research only |
| Users | Personal/single-operator initial operating model |
| Cloud | Not required |
| Derivatives | Excluded initially |

The newer crypto-focused planning material described BTC/ETH, optionally SOL, 4h/1d bars, and two strategy sleeves. Treat these as proposed initial constraints, not proof of current implementation. Final symbols, timeframes, and strategy sleeves require an explicit product decision.

## Observed v1.6 defaults (source-verified)

Binance Spot only; default symbol BTCUSDT; 1h CSV warm-up data (`data/BTCUSDT_1h.csv`, synthetic per the original notes); default paper balance 14 USDT; MARKET and LIMIT orders; API mode defaults to paper. The BTC/ETH/SOL, 4h/1d and two-sleeve ideas above are not present in code.

## Historical scope

Older plans include Indian and global brokers, options, futures, scalping, arbitrage, market making, AI agents, marketplaces, monetization, mobile applications, and cloud deployment. Preserve these documents for historical context. Do not mark these capabilities as active commitments or implemented features without a new decision and source evidence.

## Non-goals for the initial release

- Derivatives, leverage, and margin.
- Multi-venue simultaneous execution.
- Market making, arbitrage, DeFi, and on-chain operations.
- Multi-user SaaS, marketplace, copy trading, and mobile applications.
- Autonomous AI-controlled live trading.
- Distributed/cloud infrastructure as a prerequisite.

## Scope change process

Every proposed expansion must state: user problem, expected value, dependencies, operational risk, source impact, test evidence required, and what existing scope it displaces.
