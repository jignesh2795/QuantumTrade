# AI/ML Policy

## Observed v1.6 state (source-verified 2026-11-21)

No AI/ML capability is implemented. `ai/`, `ai/agents/`, `ai/observations/` and `ai/training/` each contain a single zero-byte `__init__.py`; `tests/ai/` is empty; no ML library is imported anywhere. Supervised ML, RL, LSTM/Transformer, multi-agent AI and automated model training are **absent** (the `pyproject.toml` description "RL-based" is incorrect). Rule-based adaptivity does exist: `regime_switcher.py` (regime → strategy) and `position_sizer.py` (ATR sizing). "Agent roles" in the original CLAUDE.md were IDE workflow roles, not code.

## Initial authority level

AI/ML is advisory and research-oriented. Models and agents may:

- Summarize market and strategy evidence.
- Propose hypotheses and candidate features.
- Rank research experiments.
- Suggest parameter candidates for deterministic evaluation.
- Classify market regimes for analysis.
- Explain risk and backtest results.

They may not independently authorize, route, or submit live orders.

## Required controls

- Model outputs are versioned and traceable.
- Training and evaluation data are separated.
- Leakage and look-ahead risks are tested.
- Predictions are compared with simple baselines.
- Confidence is calibrated and uncertainty is reported.
- Model drift and performance degradation are monitored.
- Every recommendation is evaluated by deterministic rules.
- Model failure or unavailability must not disable risk controls.

## Future research candidates

Potential research areas include tree-based models, sequence models, ensemble methods, Bayesian optimization, and reinforcement learning. These are research candidates, not commitments or currently integrated capabilities.
