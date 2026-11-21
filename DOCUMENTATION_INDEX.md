# QuantumTrade — Documentation Index

**Version:** 1.6.0  
**Date:** August 19, 2026  
**Tests:** 1139/1139 ✅

---

## Core Documents (Start Here)

| Document | Purpose | Updated |
|---|---|---|
| `README.md` | Project overview, quick start, file structure | ✅ v1.6.0 |
| `PROJECT_STATUS.md` | Phase-by-phase completion status + system health | ✅ v1.6.0 |
| `CHANGELOG.md` | All versions from v1.1.0 → v1.6.0 | ✅ v1.6.0 |
| `POST_V1_5_1_V1_6_IMPLEMENTATION_PLAN.md` | v1.6 REST & WebSocket Access Layer Plan | ✅ v1.6.0 |
| `DOCUMENTATION_INDEX.md` | This file | ✅ v1.6.0 |

---

## Layer Deliverables (Original Implementation Docs)

These documents describe the initial architecture built in v1.1.0. Still valid — the components exist and all tests pass.

| Document | Layer | Version |
|---|---|---|
| `BACKTEST_RUNNER_DELIVERABLE.md` | Phase 1: BacktestRunner | v1.1.0 |
| `PERFORMANCE_ANALYTICS_DELIVERABLE.md` | Phase 1: PerformanceMetrics | v1.1.0 |
| `OPTIMIZATION_LAYER_DELIVERABLE.md` | Phase 2: Grid search + walk-forward | v1.1.0 |
| `RESEARCH_HARDENING_DELIVERABLE.md` | Phase 3: Regime + Stress testing | v1.1.0 |
| `CAPITAL_ALLOCATION_DELIVERABLE.md` | Phase 4a: CapitalManager + KillSwitch | v1.1.0 |
| `PORTFOLIO_ALLOCATION_DELIVERABLE.md` | Phase 4b: PortfolioManager | v1.1.0 |
| `LIVE_TRADING_ADAPTER_DELIVERABLE.md` | Phase 5: BinanceAdapter | v1.3.0 |
| `LIVE_ADAPTER_INTEGRATION_DELIVERABLE.md` | Phase 5: Live engine integration | v1.4.0 |
| `PHASE5_BACKTESTING_DELIVERABLE.md` | Phase 5: Backtesting extensions | v1.4.2 |

---

## Component Summaries

| Document | Component |
|---|---|
| `ORDER_DOMAIN_SUMMARY.md` | Order 8-state lifecycle |
| `ORDER_MANAGER_SUMMARY.md` | OrderManager: intent → order flow |
| `RISK_ENGINE_SUMMARY.md` | RiskEngine: pre-trade validation |
| `EXECUTION_ENGINE_SUMMARY.md` | ExecutionEngine: deterministic fills |
| `EXECUTION_ENGINE_VERIFICATION.md` | ExecutionEngine: determinism proofs |
| `WALLET_MANAGER_SUMMARY.md` | WalletManager: capital tracking |
| `WALLET_MANAGER_DELIVERABLE.md` | WalletManager: full implementation |
| `POSITION_MANAGER_DELIVERABLE.md` | PositionManager: position + P&L |
| `WALLET_POSITION_SUMMARY.md` | Wallet + Position integration |

---

## Reference Documents

| Document | Contents |
|---|---|
| `MASTER_SYSTEM_DOCUMENTATION.md` | Complete technical reference (~25 components) |
| `COMPLETE_SYSTEM_DOCUMENTATION.md` | Full system docs (v1.1.0 baseline) |
| `SYSTEM_STATUS_COMPLETE.md` | System status snapshot |
| `VERSION_1.1.0_COMPLETE_STATUS.md` | v1.1.0 completion status |
| `VERSION_1.1.0_STATUS.md` | v1.1.0 in-progress status |
| `PROJECT_PROGRESS.md` | Original roadmap progress tracker |

---

## Reading Order

### For New Users
1. `README.md` — Overview + quick start
2. `PROJECT_STATUS.md` — What's built and phase details
3. `CHANGELOG.md` — What changed in each version

### For Technical Deep Dive
1. `MASTER_SYSTEM_DOCUMENTATION.md` — Complete reference
2. Layer deliverables in order (Backtest → Optimization → Research → Capital → Portfolio)
3. Component summaries for individual pieces

### For Running the System
```bash
# Start here:
python quickstart.py             # Full pipeline, one command

# Or step by step:
python qt.py --help              # CLI reference
python qt.py strategy optimize  # Find best strategy
python qt.py mode switch paper  # Start paper trading
python status.py --watch        # Monitor live
```

---

## Document Inventory

### Up-to-date (v1.5.0)
- `README.md` ✅
- `PROJECT_STATUS.md` ✅
- `CHANGELOG.md` ✅
- `DOCUMENTATION_INDEX.md` ✅

### Current but describes earlier version
- All layer deliverables — describe v1.1.0 architecture, which is still intact and tested

### Superseded (kept for history)
- `VERSION_1.1.0_STATUS.md`, `VERSION_1.1.0_COMPLETE_STATUS.md` — replaced by `PROJECT_STATUS.md`
- `SYSTEM_STATUS_COMPLETE.md` — replaced by `PROJECT_STATUS.md`

---

## Source Code Map

```
core/                    Foundation + Phases 1-4
├── time/clock.py
├── events/event_bus.py
├── contracts/
├── order/               Order 8-state lifecycle
├── wallet/              Capital management
├── position/            Position + P&L tracking
├── risk/risk_engine.py  Pre-trade validation
├── execution/           Deterministic fills
├── backtest/            BacktestRunner
├── analytics/           PerformanceMetrics
├── optimization/        Grid search + walk-forward
├── robustness/          Regime + stress testing
├── capital/             CapitalManager + KillSwitch
└── portfolio/           PortfolioManager

modules/                 Strategies + indicators + advanced backtesting
├── strategies/          6 trading strategies
├── indicators/          SMA, EMA, RSI, ATR, MACD, Bollinger
├── backtesting/         Monte Carlo, overfitting detection
└── data/                CSV loader + GBM generator

adapters/               Exchange interfaces
├── exchange/binance_adapter.py
└── live/

infra/                  Infrastructure
├── persistence/state_store.py   SQLite
└── reconciler.py                Startup safety check

frontend/cli/           Phase 6: CLI
└── main_cli.py, bot_commands.py, strategy_commands.py,
    mode_commands.py, analytics_commands.py, display.py

tests/                  788 tests (66 CLI tests require optional click)
```
