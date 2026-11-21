# QuantumTrade — AI IDE Context File
# Automatically read by Claude Code, Cursor (.cursorrules), Windsurf (.windsurfrules)
# Version: v1.6.0 | Tests: 1139/1139 passing

## Project Summary
Algorithmic crypto trading bot. Python 3.12. No external pip deps (stdlib only).
Starting capital: $14 USDT on Binance. Paper-trading ready. REST & WebSocket access layer live.

## Critical Rules (never break these)
- ALL monetary values use Python `Decimal` — never `float` for money math
- `core/**` remains locked and untouched
- Tests use custom `run_tests.py` (no pytest, no unittest.TestCase, no setup_method)
- Run `python run_tests.py` after EVERY code change — must stay at 1139+
- Binance minimum notional: $5.50 per order
- No new pip dependencies — stdlib only
- Single shared `BotSession` owns trading execution loop
- Never run `live_trade.py` automatically — human confirmation required

## Entry Points
```
bin/qt_server.py        — Unified REST (8000) + WebSocket (8001) API server
paper_trade.py          — paper trading (real prices, sim fills) ← START HERE
live_trade.py           — real money (needs BINANCE_API_KEY) ← HUMAN ONLY
compare_strategies.py   — batch backtest all 27 strategy variants
report.py               — HTML equity curve report
status.py               — terminal dashboard (reads SQLite)
run_tests.py            — 1139-test suite (no pytest needed; 66 CLI tests need optional click)
qt.py                   — unified CLI entry point
generate_realistic_data.py
download_data.py
```

## Architecture
```
core/
  wallet/           — Wallet, WalletManager, fee events
  order/            — Order, OrderManager, lifecycle
  position/         — Position, PositionManager
  risk/             — RiskEngine (position limits, daily trade cap, notional floor)
  execution/        — ExecutionEngine (IMMEDIATE fill at last_trade_price)
  events/           — EventBus (pub/sub), DomainEvent
  backtest/         — BacktestRunner, BacktestResult (has equity_curve field)
  analytics/        — calculate_metrics() → Sharpe, MaxDD, WinRate, ProfitFactor
  optimization/     — Optimizer (grid search), WalkForwardOptimizer
  robustness/       — RegimeAnalyzer, StressTester, RobustnessScore
  capital/          — CapitalManager, KillSwitch, TradeGuard
  contracts/        — MarketSnapshot, TradeIntent, StrategyResult (immutable DTOs)
  time/             — SystemClock, SimulatedClock (deterministic testing)

modules/
  strategies/       — 17 strategies (all extend Strategy, implement evaluate+seed_prices)
  indicators/       — ATR, RSI, MACD, Bollinger, Stochastic, CCI, VWAP, etc.
  data/loader.py    — load_csv(), generate_synthetic_snapshots()

adapters/
  exchange/binance_adapter.py       — REST: get_market_snapshot(), place_order()
  live/live_trading_engine.py       — orchestrates live polling + execution
  safety/live_safety_monitor.py     — circuit breaker, daily loss limit, spread check

infra/persistence/state_store.py    — SQLite: wallet + positions survive restart

position_sizer.py   — ATR-based dynamic sizing (1% risk, 14-period ATR) ← wired in
regime_switcher.py  — auto-switches strategy by TRENDING/RANGING/VOLATILE/CALM
telegram_notifier.py — async alerts (fills, errors, daily P&L, startup/shutdown)
logger.py           — SessionLogger (rotating files in logs/)
```

## Strategies Available (modules/strategies/)
sma_crossover, ema_crossover, hma_crossover, macd_crossover,
rsi_reversion, bollinger_reversion, supertrend_strategy,
vwap_reversion, zscore_reversion, stochastic_strategy,
cci_strategy, donchian_breakout, candlestick_strategy,
chart_pattern_strategy, dca_strategy, grid_strategy, no_trade

## Key Numbers
- Best full-year: CHART_50_2 +23.27% Sharpe 0.186 (1 trade — low confidence)
- Best risk-adjusted: ZSCORE_20 +2.48% Sharpe 0.096
- Best stable: VWAP_1.5pct +3.45% Sharpe 0.093, Win rate 47.6%
- Data: data/BTCUSDT_1h.csv — 8,760 hourly candles (1 year realistic synthetic)

## Common Commands
```bash
python run_tests.py
python compare_strategies.py --csv data/BTCUSDT_1h.csv
python report.py
python paper_trade.py --strategy vwap --trailing-stop 5.0
python paper_trade.py --regime-switch
python status.py --watch
python download_data.py --symbol BTCUSDT --interval 1h --days 365
```

## Test Patterns
```python
# Correct test class pattern:
class TestMyModule:
    def test_something(self):
        assert ...

# DO NOT use:
# class TestFoo(unittest.TestCase)  ← wrong
# def setup_method(self)            ← not supported by run_tests.py
# import pytest                     ← not installed
```

## Strategy Interface (all strategies must implement)
```python
class MyStrategy(Strategy):
    def __init__(self, symbol, strategy_id, position_size_pct=Decimal("0.25")):
        self.symbol = symbol
        self.strategy_id = strategy_id
        self.position_size_pct = position_size_pct  # ATR sizer updates this live

    def evaluate(self, snapshot: MarketSnapshot, positions=None) -> StrategyResult:
        # return StrategyResult with 0 or 1 TradeIntent
        ...

    def seed_prices(self, prices: list[float]) -> None:
        # pre-seed indicator deque for warm-up before live session
        ...
```

## Agent Roles (for multi-agent workflows)
- **Data Agent**: fetch/validate market data, classify regime
- **Strategy Agent**: compare strategies, recommend best fit
- **Optimiser Agent**: grid search parameters, walk-forward validation
- **Risk Agent**: review changes for risk impact before approval
- **Test Agent**: write 15+ tests for any new module
- **Monitor Agent**: parse logs, report session health, go/no-go for live

## What's Blocked
- Network is blocked in sandbox — cannot hit Binance API
- live_trade.py — requires explicit human confirmation
- pip install — no new dependencies allowed
