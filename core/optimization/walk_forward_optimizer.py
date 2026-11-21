"""
WalkForwardOptimizer - Rolling window optimization and validation.

This module implements walk-forward optimization which splits data into
rolling windows, optimizes on training data, and validates on test data.

Classes:
    WalkForwardResult: Single walk-forward window result
    WalkForwardOptimizer: Rolling window optimizer

Architectural rationale:
    - Prevents overfitting
    - Out-of-sample validation
    - Deterministic window splitting
    - No data leakage
"""

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from core.analytics.metrics_result import MetricsResult
from core.backtest.backtest_result import BacktestResult
from core.backtest.backtest_runner import BacktestRunner
from core.contracts.market_snapshot import MarketSnapshot
from core.optimization.optimization_result import OptimizationResult
from core.optimization.optimizer import Optimizer
from core.optimization.parameter_grid import ParameterGrid


@dataclass(frozen=True)
class WalkForwardResult:
    """
    Single walk-forward window result.

    Contains results from one training/validation cycle.

    Attributes:
        window_number: Index of this window (0-based)
        training_start_index: Start index of training data
        training_end_index: End index of training data
        validation_start_index: Start index of validation data
        validation_end_index: End index of validation data
        best_training_params: Best parameters found during training
        training_metrics: Metrics from training period
        validation_metrics: Metrics from validation period (out-of-sample)
        validation_backtest: Full backtest result from validation period
    """

    window_number: int
    training_start_index: int
    training_end_index: int
    validation_start_index: int
    validation_end_index: int
    best_training_params: dict[str, Any]
    training_metrics: MetricsResult
    validation_metrics: MetricsResult
    validation_backtest: BacktestResult


class WalkForwardOptimizer:
    """
    Rolling window optimizer with out-of-sample validation.

    Implements walk-forward optimization which:
    1. Splits data into rolling training/validation windows
    2. Optimizes parameters on training window
    3. Validates best parameters on next validation window
    4. Rolls forward and repeats

    This prevents overfitting by always testing on unseen data.

    Example:
        >>> wf_optimizer = WalkForwardOptimizer(
        ...     optimizer=optimizer,
        ...     backtest_runner_factory=runner_factory,
        ...     training_size=200,
        ...     validation_size=50,
        ...     step_size=50,
        ... )
        >>>
        >>> results = wf_optimizer.run(snapshots, parameter_grid)
        >>>
        >>> # Analyze out-of-sample performance
        >>> for result in results:
        ...     print(f"Window {result.window_number}")
        ...     print(f"  Train Sharpe: {result.training_metrics.sharpe_ratio}")
        ...     print(f"  Valid Sharpe: {result.validation_metrics.sharpe_ratio}")
    """

    def __init__(
        self,
        optimizer: Optimizer,
        backtest_runner_factory: Callable[[Any], BacktestRunner],
        training_size: int,
        validation_size: int,
        step_size: int,
    ):
        """
        Initialize walk-forward optimizer.

        Args:
            optimizer: Optimizer instance for parameter search
            backtest_runner_factory: Factory for creating BacktestRunner instances
            training_size: Number of snapshots in training window
            validation_size: Number of snapshots in validation window
            step_size: Number of snapshots to roll forward each iteration

        Example:
            >>> wf_optimizer = WalkForwardOptimizer(
            ...     optimizer=optimizer,
            ...     backtest_runner_factory=create_runner,
            ...     training_size=252,  # 1 year
            ...     validation_size=63,  # 3 months
            ...     step_size=63,  # Roll forward 3 months
            ... )
        """
        if training_size <= 0:
            raise ValueError("training_size must be positive")
        if validation_size <= 0:
            raise ValueError("validation_size must be positive")
        if step_size <= 0:
            raise ValueError("step_size must be positive")

        self.optimizer = optimizer
        self.backtest_runner_factory = backtest_runner_factory
        self.training_size = training_size
        self.validation_size = validation_size
        self.step_size = step_size

    def run(
        self,
        snapshots: list[MarketSnapshot],
        parameter_grid: ParameterGrid,
    ) -> list[WalkForwardResult]:
        """
        Run walk-forward optimization over entire dataset.

        Args:
            snapshots: All available historical snapshots
            parameter_grid: Parameter grid to optimize over

        Returns:
            List of WalkForwardResult for each window

        Note:
            Each window:
            1. Train on training_size snapshots
            2. Find best parameters
            3. Validate on next validation_size snapshots
            4. Roll forward by step_size

        Example:
            >>> snapshots = [...]  # 500 snapshots
            >>> grid = ParameterGrid({"period": [10, 20, 30]})
            >>> results = wf_optimizer.run(snapshots, grid)
            >>> print(f"Completed {len(results)} walk-forward windows")
        """
        results: list[WalkForwardResult] = []
        window_number = 0

        # Starting index
        current_start = 0

        while True:
            # Calculate window boundaries
            training_end = current_start + self.training_size
            validation_end = training_end + self.validation_size

            # Check if we have enough data
            if validation_end > len(snapshots):
                break

            # Extract windows
            training_window = snapshots[current_start:training_end]
            validation_window = snapshots[training_end:validation_end]

            # Optimize on training window
            training_result = self.optimizer.run(training_window, parameter_grid)

            # Get best parameters by Sharpe ratio
            if training_result.best_by_sharpe is None:
                # No valid results in training, skip this window
                current_start += self.step_size
                window_number += 1
                continue

            best_params = training_result.best_by_sharpe.parameters
            best_training_metrics = training_result.best_by_sharpe.metrics

            # Validate on validation window with best parameters
            validation_backtest, validation_metrics = self._validate(
                validation_window,
                best_params,
            )

            # Create walk-forward result
            wf_result = WalkForwardResult(
                window_number=window_number,
                training_start_index=current_start,
                training_end_index=training_end,
                validation_start_index=training_end,
                validation_end_index=validation_end,
                best_training_params=best_params,
                training_metrics=best_training_metrics,
                validation_metrics=validation_metrics,
                validation_backtest=validation_backtest,
            )

            results.append(wf_result)

            # Roll forward
            current_start += self.step_size
            window_number += 1

        return results

    def _validate(
        self,
        validation_snapshots: list[MarketSnapshot],
        parameters: dict[str, Any],
    ) -> tuple[BacktestResult, MetricsResult]:
        """
        Run validation backtest with given parameters.

        Args:
            validation_snapshots: Validation window snapshots
            parameters: Parameter dictionary to validate

        Returns:
            Tuple of (BacktestResult, MetricsResult)
        """
        # Create strategy with parameters
        strategy = self.optimizer.strategy_factory.create(parameters)

        # Create fresh BacktestRunner
        runner = self.backtest_runner_factory(strategy)

        # Run backtest on validation data
        backtest_result = runner.run(validation_snapshots)

        # Calculate metrics
        metrics = self.optimizer.metrics_calculator(backtest_result)

        return backtest_result, metrics

    def aggregate_validation_metrics(
        self,
        results: list[WalkForwardResult],
    ) -> dict[str, Decimal]:
        """
        Aggregate validation metrics across all windows.

        Args:
            results: All walk-forward results

        Returns:
            Dictionary of aggregated metrics

        Example:
            >>> results = wf_optimizer.run(snapshots, grid)
            >>> aggregated = wf_optimizer.aggregate_validation_metrics(results)
            >>> print(f"Avg Out-of-Sample Sharpe: {aggregated['avg_sharpe']}")
        """
        if not results:
            return {
                "avg_return_pct": Decimal("0"),
                "avg_sharpe": Decimal("0"),
                "avg_max_drawdown_pct": Decimal("0"),
                "avg_win_rate_pct": Decimal("0"),
                "total_windows": 0,
            }

        # Calculate averages
        total_return = sum(
            r.validation_metrics.return_pct for r in results
        ) / Decimal(len(results))

        # Only average non-None Sharpe ratios
        sharpe_values = [
            r.validation_metrics.sharpe_ratio
            for r in results
            if r.validation_metrics.sharpe_ratio is not None
        ]
        avg_sharpe = (
            sum(sharpe_values, Decimal("0")) / Decimal(len(sharpe_values))
            if sharpe_values
            else Decimal("0")
        )

        total_drawdown = sum(
            r.validation_metrics.max_drawdown_pct for r in results
        ) / Decimal(len(results))

        total_win_rate = sum(
            r.validation_metrics.win_rate_pct for r in results
        ) / Decimal(len(results))

        return {
            "avg_return_pct": total_return,
            "avg_sharpe": avg_sharpe,
            "avg_max_drawdown_pct": total_drawdown,
            "avg_win_rate_pct": total_win_rate,
            "total_windows": len(results),
        }
