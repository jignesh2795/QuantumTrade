"""
walk_forward.py — Walk-forward validation for backtesting.

Provides rolling-window out-of-sample validation: trains (optimises)
on each training window, then evaluates on the held-out validation
window. Measures whether in-sample performance degrades out-of-sample
(a proxy for overfitting).

Classes:
    WalkForwardConfig: Validation configuration parameters.
    WindowResult: Result of a single train/val window.
    WalkForwardResult: Aggregated results across all windows.
    WalkForwardValidator: Orchestrates the validation process.

Usage:
    from modules.backtesting.walk_forward import WalkForwardValidator, WalkForwardConfig
    from modules.backtesting.engine import BacktestEngine

    engine = BacktestEngine()
    validator = WalkForwardValidator(engine)

    config = WalkForwardConfig(train_size=1500, val_size=500, step=500)
    result = validator.run(snapshots, strategy_factory_fn, config)

    print(result.summary())
    print(f"PASS: {result.passed}")
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Callable

from core.contracts.market_snapshot import MarketSnapshot
from core.strategy.strategy import Strategy
from modules.backtesting.data_handler import DataHandler, DataWindow
from modules.backtesting.engine import BacktestEngine, BacktestEngineResult


# ── Config ─────────────────────────────────────────────────────────────────────

@dataclass
class WalkForwardConfig:
    """
    Configuration for walk-forward validation.

    Attributes:
        train_size: Number of candles in each training window.
        val_size: Number of candles in each validation window.
        step: Advance step between windows.
        min_consistency: Fraction of profitable val windows required to pass
                         (default 0.50 = 50%).
        max_degradation: Max allowed degradation from train to val return
                         as a percentage (default 80%).
        min_val_trades: Minimum trades required in validation window
                        for the window to count as "active" (default 1).
    """
    train_size: int = 1500
    val_size: int = 500
    step: int = 500
    min_consistency: float = 0.50
    max_degradation: float = 80.0
    min_val_trades: int = 1


# ── Window result ──────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class WindowResult:
    """
    Results for a single walk-forward window.

    Attributes:
        window_num: 1-based window index.
        train_result: Engine result from training period.
        val_result: Engine result from validation period.
        params: Parameter dict used (if strategy_factory provided).
        train_start: Timestamp string of training period start.
        val_end: Timestamp string of validation period end.
    """
    window_num: int
    train_result: BacktestEngineResult
    val_result: BacktestEngineResult
    params: dict
    train_start: str
    val_end: str

    @property
    def train_return(self) -> float:
        return float(self.train_result.return_pct)

    @property
    def val_return(self) -> float:
        return float(self.val_result.return_pct)

    @property
    def val_trades(self) -> int:
        return self.val_result.trades

    @property
    def val_profitable(self) -> bool:
        return self.val_result.total_pnl >= Decimal("0")

    @property
    def degradation_pct(self) -> float:
        """
        How much the return degraded from train → validation.

        Positive = degraded (worse out-of-sample).
        Negative = improved out-of-sample (rare).
        Formula: ((train - val) / |train|) * 100
        """
        tr = self.train_return
        vr = self.val_return
        if abs(tr) < 1e-9:
            return 0.0
        return (tr - vr) / abs(tr) * 100


# ── Aggregate result ───────────────────────────────────────────────────────────

@dataclass
class WalkForwardResult:
    """
    Aggregated walk-forward validation result across all windows.

    Attributes:
        windows: Individual WindowResult objects.
        config: The WalkForwardConfig used.
        strategy_id: Strategy identifier.
    """
    windows: list[WindowResult]
    config: WalkForwardConfig
    strategy_id: str

    @property
    def n_windows(self) -> int:
        return len(self.windows)

    @property
    def avg_train_return(self) -> float:
        if not self.windows:
            return 0.0
        return sum(w.train_return for w in self.windows) / len(self.windows)

    @property
    def avg_val_return(self) -> float:
        if not self.windows:
            return 0.0
        return sum(w.val_return for w in self.windows) / len(self.windows)

    @property
    def consistency(self) -> float:
        """Fraction of validation windows with positive return."""
        if not self.windows:
            return 0.0
        profitable = sum(1 for w in self.windows if w.val_profitable)
        return profitable / len(self.windows)

    @property
    def degradation(self) -> float:
        """Average degradation from train → val across all windows."""
        if not self.windows:
            return 0.0
        return sum(w.degradation_pct for w in self.windows) / len(self.windows)

    @property
    def passed(self) -> bool:
        """
        True if the strategy passes walk-forward criteria:
          - consistency ≥ min_consistency threshold
          - degradation ≤ max_degradation threshold
        """
        return (
            self.consistency >= self.config.min_consistency
            and self.degradation <= self.config.max_degradation
        )

    @property
    def n_profitable(self) -> int:
        return sum(1 for w in self.windows if w.val_profitable)

    @property
    def total_val_trades(self) -> int:
        return sum(w.val_trades for w in self.windows)

    def summary(self) -> str:
        """Return formatted multi-line summary string."""
        lines = [
            "─" * 65,
            f"  WALK-FORWARD SUMMARY ({self.n_windows} windows)",
            "─" * 65,
            f"  Strategy:          {self.strategy_id}",
            f"  Avg training ret:  {'+' if self.avg_train_return >= 0 else ''}{self.avg_train_return:.2f}%",
            f"  Avg validation:    {'+' if self.avg_val_return >= 0 else ''}{self.avg_val_return:.2f}%",
            f"  Degradation:       {self.degradation:.1f}%  (val vs train — lower is better)",
            f"  Profitable wins:   {self.n_profitable}/{self.n_windows} ({self.consistency*100:.0f}%)",
            f"  Total val trades:  {self.total_val_trades}",
            "",
            f"  {'Win':<6} {'Period':<26} {'Train%':>8}  {'Val%':>8}  {'Trades':>7}  Status",
            f"  {'─'*6} {'─'*26} {'─'*8}  {'─'*8}  {'─'*7}  {'─'*6}",
        ]
        for w in self.windows:
            tr_sign = "+" if w.train_return >= 0 else ""
            vl_sign = "+" if w.val_return  >= 0 else ""
            status  = "OK" if w.val_profitable else "LOSS"
            period  = f"{w.train_start[:10]} -> {w.val_end[:10]}"
            lines.append(
                f"  {w.window_num:<6} {period:<26} "
                f"{tr_sign}{w.train_return:>6.2f}%  "
                f"{vl_sign}{w.val_return:>6.2f}%  "
                f"{w.val_trades:>7}  {status}"
            )

        lines += [
            "",
            "─" * 65,
            f"  RESULT: {'PASS' if self.passed else 'FAIL'}",
        ]
        if self.passed:
            lines.append(f"  Strategy performs consistently on out-of-sample data.")
            lines.append(
                f"  Consistency {self.consistency*100:.0f}% >= {self.config.min_consistency*100:.0f}%"
                f"  |  Degradation {self.degradation:.1f}% <= {self.config.max_degradation:.0f}%"
            )
        else:
            reasons = []
            if self.consistency < self.config.min_consistency:
                reasons.append(
                    f"consistency {self.consistency*100:.0f}% < {self.config.min_consistency*100:.0f}%"
                )
            if self.degradation > self.config.max_degradation:
                reasons.append(
                    f"degradation {self.degradation:.1f}% > {self.config.max_degradation:.0f}%"
                )
            lines.append(f"  Reasons: {', '.join(reasons)}")
        lines.append("─" * 65)
        return "\n".join(lines)


# ── Validator ──────────────────────────────────────────────────────────────────

class WalkForwardValidator:
    """
    Walk-forward validation orchestrator.

    Splits historical data into rolling train/validation windows,
    optionally re-optimises strategy parameters on each training set,
    evaluates on held-out validation data, and aggregates results.

    Args:
        engine: BacktestEngine instance to use for each run.
        data_handler: DataHandler for window splitting (auto-created if None).

    Example:
        # Fixed params
        result = validator.run(snapshots, lambda _: my_strategy, config)

        # Re-optimise per window (auto mode)
        def factory(train_snaps):
            best = optimizer.find_best(train_snaps)
            return best_strategy

        result = validator.run(snapshots, factory, config)
    """

    def __init__(
        self,
        engine: BacktestEngine | None = None,
        data_handler: DataHandler | None = None,
    ) -> None:
        self._engine  = engine or BacktestEngine()
        self._handler = data_handler or DataHandler(validate=False)

    def run(
        self,
        snapshots: list[MarketSnapshot],
        strategy_factory: Callable[[list[MarketSnapshot]], Strategy],
        config: WalkForwardConfig | None = None,
        strategy_id: str = "strategy",
    ) -> WalkForwardResult:
        """
        Execute walk-forward validation.

        Args:
            snapshots: Full historical data (oldest-first).
            strategy_factory: Callable(train_snapshots) → Strategy.
                              For fixed params: ``lambda _: MyStrategy()``.
                              For auto-optimise: call optimiser inside.
            config: Validation configuration (defaults if None).
            strategy_id: Label for the result summary.

        Returns:
            WalkForwardResult with all window results and pass/fail verdict.
        """
        config = config or WalkForwardConfig()
        windows: list[DataWindow] = self._handler.walk_forward_windows(
            snapshots,
            train=config.train_size,
            val=config.val_size,
            step=config.step,
        )

        window_results: list[WindowResult] = []

        for w in windows:
            # Build strategy on training data
            strategy = strategy_factory(w.train)
            params: dict = {}
            if hasattr(strategy, "strategy_id"):
                params["strategy_id"] = strategy.strategy_id

            # Train performance (in-sample)
            train_res = self._engine.run(w.train, strategy_factory(w.train))

            # Validation performance (out-of-sample — what matters)
            val_strategy = strategy_factory(w.train)   # same params, fresh instance
            val_res = self._engine.run(w.validation, val_strategy)

            window_results.append(WindowResult(
                window_num=w.window_num,
                train_result=train_res,
                val_result=val_res,
                params=params,
                train_start=w.train_start.strftime("%Y-%m-%d"),
                val_end=w.val_end.strftime("%Y-%m-%d"),
            ))

        return WalkForwardResult(
            windows=window_results,
            config=config,
            strategy_id=strategy_id,
        )
