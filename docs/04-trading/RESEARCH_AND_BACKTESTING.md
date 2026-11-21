# Strategy Research and Backtesting Policy

## Strategy inventory

The v1.6 source inventory reported 17 strategy implementation modules. Maintain a generated inventory with source path, class/function entry point, required indicators, supported symbols/timeframes, parameter schema, and test references. Do not infer strategy quality from the count.

### Verified inventory (2026-11-21)

17 modules; the per-strategy table (entry point, parameters, indicators, tests, status) is in `docs/07-audit/QUANTUMTRADE_V1_6_SOURCE_RECONCILIATION.md` §3. Summary: 2 strategies have dedicated tests, 15 are smoke-tested (`tests/modules/strategies/test_strategy_smoke.py`, 2 test functions), no indicator unit tests exist, 2 are experimental, and warm-up seeds closing prices only.

### Verified execution-model facts

Paper/backtest fills are IMMEDIATE at the last trade price with a 0.1% fee (`core/execution/execution_engine.py`); **no slippage model** in execution (only `core/robustness/stress_tester.py`); live fills record fee `"0"`. Backtesting, walk-forward, Monte Carlo, optimizer, overfitting-detector and reality-check modules exist under `modules/backtesting/` and their tests pass; the requirements below are policy, and enforcement of each is not verified.

## Strategy lifecycle

1. Define the hypothesis and intended market regime.
2. Validate input data and strategy configuration.
3. Run deterministic historical backtests.
4. Include realistic fees, spread, slippage, precision, lot size, and minimum notional.
5. Separate training/in-sample data from out-of-sample evaluation.
6. Run walk-forward and parameter-stability analysis where applicable.
7. Evaluate robustness across market regimes and stress conditions.
8. Paper trade and compare expected versus realized behavior.
9. Require explicit operator approval for any live eligibility decision.

## Data integrity requirements

- Explicit timezone and candle-boundary semantics.
- Missing, duplicated, out-of-order, and malformed candle detection.
- Provenance for downloaded/imported datasets.
- Versioned data and configuration identifiers.
- No look-ahead or survivorship bias.
- Reproducible random seeds where randomness is used.
- Clear handling of partial candles.
- Venue-specific trading rules recorded with test evidence.

## Reporting requirements

Every result should include dataset identity, date range, timeframe, strategy version, parameter set, fee/slippage assumptions, execution model, metrics, warnings, and software revision.

A profitable backtest alone is not evidence of a profitable live strategy.
