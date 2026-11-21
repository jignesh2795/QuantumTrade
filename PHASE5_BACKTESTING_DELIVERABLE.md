# Phase 5: Backtesting Engine — Deliverable

**Status:** ✅ COMPLETE  
**Weeks:** 11–13  
**Tests:** 104 new tests, all passing  

---

## What Was Built

### `modules/backtesting/engine.py` — BacktestEngine
High-level facade that assembles the full component graph (Wallet, RiskEngine, OrderManager, ExecutionEngine) and runs any strategy against historical snapshots. Returns `BacktestEngineResult` with equity curve, fills, metrics, and strategy ID.

**Key classes:** `BacktestEngine`, `BacktestEngineResult`  
**Key methods:** `.run()`, `.run_many()`, `.run_ranked()`

### `modules/backtesting/data_handler.py` — DataHandler  
Loads CSV data (Binance format + standard OHLCV), generates synthetic regime-switching price series, resamples timeframes (1m→4h→1d), generates walk-forward windows, validates data integrity.

**Key classes:** `DataHandler`, `TimeFrame`, `DataWindow`, `DataValidationError`  
**Timeframes:** M1, M5, M15, M30, H1, H4, D1, W1  
**Fix applied:** Added `datetime.fromisoformat()` to handle `2024-01-01 00:00:00+00:00` timestamps from project CSVs.

### `modules/backtesting/results_analyzer.py` — ResultsAnalyzer
Formats backtest results for terminal display, compares multiple strategies in ranked tables, computes equity curve statistics (volatility, smoothness, recovery factor), exports to CSV.

**Key class:** `ResultsAnalyzer`  
**Key methods:** `.summarise()`, `.compare()`, `.equity_stats()`, `.trade_analysis()`

### `modules/backtesting/walk_forward.py` — WalkForwardValidator
Rolling-window out-of-sample validation. Splits data into train/validation windows with configurable sizes and step, runs strategy on each, aggregates consistency and degradation metrics.

**Key classes:** `WalkForwardValidator`, `WalkForwardConfig`, `WalkForwardResult`, `WindowResult`  
**Pass criteria (defaults):** ≥50% profitable windows, ≤80% return degradation  

### `modules/backtesting/monte_carlo.py` — MonteCarloSimulator
Block bootstrap Monte Carlo: resamples log-return series in blocks (preserving autocorrelation), reconstructs price series, reruns strategy across N simulations. Returns confidence intervals, probability of profitability.

**Key classes:** `MonteCarloSimulator`, `MonteCarloConfig`, `MonteCarloResult`  
**Config:** `runs`, `block_size`, `seed`, `confidence_levels`

### `modules/backtesting/overfitting_detector.py` — OverfittingDetector
Five independent statistical tests on walk-forward results to detect overfitting:
1. **Sharpe Decay** — val Sharpe < 50% of train Sharpe
2. **Return Degradation** — val return < 20% of train return  
3. **Consistency** — < 50% of val windows profitable
4. **Parameter Instability** — best params vary significantly across windows
5. **Equity Flatness** — absolute return < 0.5% (strategy does nothing meaningful)

**Key classes:** `OverfittingDetector`, `OverfittingConfig`, `OverfittingReport`, `OverfittingFlag`

### `modules/backtesting/reality_checks.py` — RealityChecker
Seven sanity checks that catch common backtesting artefacts:
1. **Trade Frequency** — too few or too many trades (< 2 or > 500)
2. **Fee Impact** — estimated fees > 50% of gross return
3. **Equity Smoothness** — unrealistically smooth equity curve (Sharpe > 5)
4. **Return Sanity** — return > 1000% (suspect data)
5. **Drawdown Realism** — max drawdown > 90%
6. **Fill Bias** — all fills at exact ask/bid (signals data quality issues)
7. **Capital Utilisation** — capital never used (strategy never buys)

**Key classes:** `RealityChecker`, `RealityCheckConfig`, `RealityCheckReport`, `CheckResult`

### `modules/backtesting/optimizer.py` — StrategyOptimiser
Grid-search parameter optimizer. Accepts a `StrategySpec` with `param_grid` dict, generates all combinations via Cartesian product, runs each through `BacktestEngine`, returns ranked `OptimisationSummary`.

**Key classes:** `StrategyOptimiser`, `StrategySpec`, `OptimisationSummary`, `OptimisationResult`  
**Key methods:** `.optimise()`, `.optimise_all()`

---

## Bug Fixes Applied

| File | Bug | Fix |
|------|-----|-----|
| `tests/modules/backtesting/test_backtesting.py` | `ROOT = Path(__file__).parent.parent.parent` → inserted `tests/` into sys.path, shadowing production `core/` | Changed to `.parent.parent.parent.parent` |
| `modules/backtesting/data_handler.py` | `volume=` instead of `volume_24h=` in `MarketSnapshot` constructor calls | Renamed throughout |
| `modules/backtesting/data_handler.py` | `s.volume` attribute access | Changed to `s.volume_24h` |
| `modules/backtesting/data_handler.py` | `_parse_timestamp` didn't handle `2024-01-01 00:00:00+00:00` format | Added `datetime.fromisoformat()` as first parser |
| `modules/backtesting/monte_carlo.py` | `volume=orig.volume` and `volume_24h=orig.volume` | Fixed to `volume_24h=orig.volume_24h` |
| `modules/backtesting/walk_forward.py` | `val_profitable` used `> 0` (strict) so NoTradeStrategy (0% return) counted as unprofitable | Changed to `>= 0` |
| `modules/backtesting/optimizer.py` | `f"...{self.best.sharpe:.3f if ... else 'N/A'}"` → None.format() error | Fixed using nested f-string |

---

## Deliverables Checklist

- ✅ Full backtesting engine (`BacktestEngine`)
- ✅ Historical data handler with CSV + synthetic data + caching
- ✅ Walk-forward validation with pass/fail criteria
- ✅ Overfitting detection (5 independent tests)
- ✅ Reality checks (7 sanity validations)
- ✅ Parameter optimizer (grid search)
- ✅ Monte Carlo simulation with confidence intervals
- ✅ Results analyzer with comparison tables
- ✅ 104 tests, all passing
- ✅ Integrated with `run_backtest.py` CLI script

---

## Test Coverage Summary

| Class | Tests |
|-------|-------|
| TestDataHandler | 13 |
| TestBacktestEngine | 11 |
| TestResultsAnalyzer | 15 |
| TestWalkForwardValidator | 18 |
| TestMonteCarloSimulator | 11 |
| TestOverfittingDetector | 11 |
| TestRealityChecker | 11 |
| TestStrategyOptimiser | 8 |
| TestPhase5Integration | 6 |
| **Total** | **104** |
