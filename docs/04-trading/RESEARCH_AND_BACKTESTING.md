# Strategy Research and Backtesting Policy

## Strategy inventory

The v1.6 source inventory reported 17 strategy implementation modules. Maintain a generated inventory with source path, class/function entry point, required indicators, supported symbols/timeframes, parameter schema, and test references. Do not infer strategy quality from the count.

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
