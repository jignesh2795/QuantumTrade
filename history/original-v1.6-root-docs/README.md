# QuantumTrade — Institutional-Grade Quantitative Trading System

**Version:** 1.6.0  
**Date:** August 19, 2026  
**Tests:** 1139/1139 passing ✅  
**Lines:** ~42,000 (26,500 production + 15,500 tests)  
**Status:** 🟢 Phase 6 + v1.6 REST & WebSocket Access Layer Complete — Service Boundary & Streaming Live

---

## Overview

QuantumTrade is a complete, deterministic, event-driven quantitative trading framework for developing, optimizing, validating, and safely deploying trading strategies on Binance. It starts with a $14 account, uses real market data, and provides multi-layer safety controls at every stage.

---

## Quick Start (One Command)

```bash
# Full pipeline: generate data → optimize → walk-forward → recommend
python quickstart.py

# Or via CLI
python qt.py quickstart

# Start Unified REST & WebSocket API Server (v1.6)
python bin/qt_server.py
```

## Recommended Workflow

```
1. qt strategy optimize         Find best strategy params
2. qt strategy backtest -s rsi  Verify on 1-year data
3. qt mode switch paper         Begin paper trading
4. qt mode freeze -s rsi        Lock params for paper trading
5. qt analytics performance     Check results after 30 days
6. qt mode validate -s rsi      Confirm live-readiness
7. qt mode switch live          Go live 🚀
```

---

## System Architecture

```
┌─────────────────────────────────────────────────────────────┐
│  ACCESS LAYER (v1.6): REST API + WebSocket Streaming        │
│  ApiServer (8000/8001) · EventBusBridge · ConnectionManager │
│  REST Routes · RFC 6455 WebSockets · Token Auth · Live Arm  │
├─────────────────────────────────────────────────────────────┤
│  APPLICATION LAYER: BotSession & Service Boundary           │
│  BotSession (Shared Loop) · TradingEngineService Facade     │
│  BrokerAdapter (PaperBroker / LiveBroker)                   │
├─────────────────────────────────────────────────────────────┤
│  PHASE 6: CLI INTERFACE                                      │
│  qt.py — bot / strategy / mode / analytics / status         │
├─────────────────────────────────────────────────────────────┤
│  PHASE 5: EXCHANGE + LIVE TRADING                            │
│  BinanceAdapter · Paper Trading · Live Trading · Telegram   │
│  SQLite Persistence · Balance Reconciler                    │
├─────────────────────────────────────────────────────────────┤
│  PHASE 4: CAPITAL ALLOCATION & PORTFOLIO                     │
│  CapitalManager · KillSwitch · PortfolioManager             │
├─────────────────────────────────────────────────────────────┤
│  PHASE 3: ROBUSTNESS RESEARCH                                │
│  RobustnessAnalyzer · RegimeAnalyzer · StressTester         │
├─────────────────────────────────────────────────────────────┤
│  PHASE 2: OPTIMIZATION                                       │
│  Optimizer (Grid Search) · WalkForwardOptimizer             │
├─────────────────────────────────────────────────────────────┤
│  PHASE 1: BACKTESTING & ANALYTICS                            │
│  BacktestRunner · PerformanceMetrics                        │
├─────────────────────────────────────────────────────────────┤
│  FOUNDATION: CORE TRADING PIPELINE (LOCKED)                 │
│  Clock · Events · Orders · Risk · Execution                 │
│  Wallet · Position · Strategy Interface                     │
└─────────────────────────────────────────────────────────────┘
```

---

## Strategies Available

| Strategy | Type | Best For |
|---|---|---|
| `SMACrossover` | Trend following | Trending markets |
| `RSIReversion` | Mean reversion | Ranging markets |
| `MACDCrossover` | Momentum | Trending + reversals |
| `BollingerReversion` | Mean reversion | Ranging + volatility |
| `MicroGridStrategy` | Market making | Sideways/ranging |
| `DCAStrategy` | Dollar-cost averaging | All regimes (long-term) |

---

## Key Scripts

### Research & Optimization
```bash
python generate_realistic_data.py               # Generate 1-year realistic synthetic BTC data
python download_data.py                         # Download real Binance data (needs network)
python compare_strategies.py --csv data/BTCUSDT_1h.csv   # Compare all strategies
python run_optimizer.py --strategy rsi          # Grid search for best params
python run_walkforward.py --strategy rsi --auto-optimize  # Walk-forward validation
python run_backtest.py --strategy rsi --period 21 --oversold 25 --overbought 70
```

### Paper & Live Trading
```bash
python paper_trade.py --symbol BTCUSDT --strategy rsi   # Paper trading
python status.py --watch                                 # Live dashboard (10s refresh)
tail -f logs/paper_*.log                                 # Watch log file
python live_trade.py                                     # Live trading (after 30 paper days)
```

### CLI Interface
```bash
python qt.py --help                     # Full command reference
python qt.py strategy optimize         # Optimize params
python qt.py strategy backtest -s rsi  # Backtest
python qt.py mode switch paper          # Switch to paper mode
python qt.py analytics performance     # View performance metrics
python qt.py status                    # Live dashboard
python qt.py test                      # Run test suite
```

---

## File Structure

```
quantumtrade/
├── core/                        # Foundation + trading pipeline (Phases 1-4)
│   ├── time/                    #   Clock abstraction
│   ├── events/                  #   EventBus, DomainEvent
│   ├── contracts/               #   MarketSnapshot, TradeIntent, etc.
│   ├── order/                   #   8-state order lifecycle
│   ├── wallet/                  #   Capital tracking
│   ├── position/                #   Position tracking + P&L
│   ├── risk/                    #   Pre-trade validation
│   ├── execution/               #   Deterministic fills
│   ├── backtest/                #   BacktestRunner
│   ├── analytics/               #   PerformanceMetrics (Sharpe, drawdown, etc.)
│   ├── optimization/            #   Grid search + walk-forward optimizer
│   ├── robustness/              #   Regime analysis + stress testing
│   ├── capital/                 #   CapitalManager + KillSwitch
│   └── portfolio/               #   PortfolioManager (multi-strategy)
│
├── modules/
│   ├── strategies/              # 6 trading strategies
│   ├── indicators/              # SMA, EMA, RSI, ATR, MACD, Bollinger
│   ├── backtesting/             # Monte Carlo, overfitting detection
│   └── data/                    # CSV loader + GBM data generator
│
├── adapters/
│   ├── exchange/                # BinanceAdapter (stdlib only, no SDK)
│   └── live/                    # LiveTradingEngine, MarketDataFeed
│
├── infra/
│   ├── persistence/             # SQLite StateStore
│   └── reconciler.py            # Startup balance reconciler
│
├── frontend/cli/                # qt.py CLI (click-based)
│
├── tests/                       # 788 tests (66 more in test_cli.py require click)
│
├── qt.py                        # Main CLI entry point
├── paper_trade.py               # Paper trading runner
├── live_trade.py                # Live trading runner
├── run_backtest.py              # Backtest runner
├── run_optimizer.py             # Parameter optimizer
├── run_walkforward.py           # Walk-forward validator
├── compare_strategies.py        # Strategy comparison
├── generate_realistic_data.py   # Regime-switching synthetic data
├── download_data.py             # Binance data downloader
├── quickstart.py                # Full pipeline in one command
├── status.py                    # Live terminal dashboard
├── telegram_notifier.py         # Telegram alert system
├── logger.py                    # Session file logger
└── data/BTCUSDT_1h.csv         # 8,760 candles of realistic synthetic data
```

---

## Safety Architecture

```
Trade Request
     ↓
[1] RiskEngine           — Position limits, min notional, capital checks
     ↓
[2] LiveSafetyMonitor    — Daily loss limit, trade rate limiter
     ↓
[3] KillSwitch           — 5-check automatic strategy termination
     ↓
[4] PortfolioManager     — Global 100% capital constraint
     ↓
[5] Balance Reconciler   — Startup diff: exchange vs local state
     ↓
Execute / Reject
```

---

## Deployment Sequence

```bash
# Step 1 — Paper Trading (30 days)
python paper_trade.py --symbol BTCUSDT --strategy rsi
python status.py --watch

# Step 2 — Telegram (optional but recommended)
export TELEGRAM_BOT_TOKEN="your_token"
export TELEGRAM_CHAT_ID="your_chat_id"

# Step 3 — Testnet validation
export BINANCE_API_KEY="testnet_key"
export BINANCE_API_SECRET="testnet_secret"
python live_trade.py --testnet

# Step 4 — Live (after 30 profitable paper days)
export BINANCE_API_KEY="live_key_no_withdrawal"
export BINANCE_API_SECRET="live_secret"
python live_trade.py   # Must type confirmation phrase
```

---

## Statistics

| Metric | Value |
|---|---|
| Version | 1.5.0 |
| Tests | 788/788 passing (66 CLI tests need `click` optional dep) |
| Production lines | ~24,000 |
| Test lines | ~15,000 |
| Strategies | 6 |
| Phases complete | 6/6 |
