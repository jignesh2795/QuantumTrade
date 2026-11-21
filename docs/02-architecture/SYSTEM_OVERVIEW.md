# System Overview

**Document type:** observed baseline plus proposed target boundaries.

## Observed v1.6 architecture (source-verified)

```
CLI (qt.py, paper_trade.py, live_trade.py)   REST (api/rest)   WebSocket (api/websocket, broadcast-only)
        \                                       |                 ^ EventBusBridge
         +----------------> BotSession <--------+                 |
                     (application/bot_session.py: tick, halt, warm-up)
                                   |
                    TradingEngineService (application/trading_service.py)
                       submit_intent -> OrderManager -> RiskEngine -> BrokerAdapter
                                   |                     |
                    EventBus -> Wallet/Position managers, StateStore (SQLite)
                                   BrokerAdapter: PaperBrokerAdapter (ExecutionEngine)
                                                  LiveBrokerAdapter -> BinanceAdapter (REST, spot)
```

- Strategies: 17 modules, one `Strategy.evaluate` contract; regime switching (`regime_switcher.py`) and ATR sizing (`position_sizer.py`) are rule-based.
- Safety: `LiveSafetyMonitor` (breaker, price move, spread, hourly rate, daily loss) is applied only in `BotSession.tick`; `submit_intent` applies RiskEngine only (SAF-09).
- Market data: REST polling of Binance `bookTicker`/`24hr` per poll interval. **No exchange WebSocket client exists**; the app WebSocket only forwards internal events to clients.
- Persistence: SQLite only. PostgreSQL appears only as a Docker Compose service; Redis is commented out; no Kubernetes/Supabase/Dockerfile/deploy scripts.
- AI/ML: none (`ai/` is four empty files).
- UI: Python CLI; no React dashboard.

Historical documents describing a React dashboard, broad broker matrix, integrated multi-agent AI and a production cloud stack are not supported by the source.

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
- Monetary calculations use Decimal where required by v1.6 (observed in core/application; CLI/status display code uses `float()` for output).
- Exchange-specific constraints are validated before submission.
- Unknown order outcomes require reconciliation.
- A restart does not silently restore live-trading authorization. (Observed: the live arm is in-memory per process, so restart is fail-closed; within a process a halted session can be restarted without re-arming, SAF-04.)
- Backtests must be reproducible from versioned inputs and configuration.

## Adapter evolution

Keep the initial venue scope narrow. Define and test a stable adapter contract before adding a second venue. Do not add a generic abstraction that hides material differences in precision, lot size, minimum notional, rate limits, order types, or status semantics.
