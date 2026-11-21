"""
Optimizer - Deterministic strategy parameter optimization engine.

This module implements the Optimizer which orchestrates multiple backtests
across different parameter combinations to find optimal strategies.

Classes:
    Optimizer: Core optimization orchestrator

Architectural rationale:
    - Pure orchestration (no trading logic)
    - Deterministic execution
    - No shared state between runs
    - Fresh BacktestRunner for each run
    - Collects and ranks results
"""

from collections.abc import Callable, Iterable
from decimal import Decimal
from typing import Any

from core.analytics.metrics_result import MetricsResult
from core.analytics.performance_metrics import calculate_metrics
from core.backtest.backtest_result import BacktestResult
from core.backtest.backtest_runner import BacktestRunner
from core.contracts.market_snapshot import MarketSnapshot
from core.optimization.optimization_result import OptimizationResult
from core.optimization.optimization_run_result import OptimizationRunResult
from core.optimization.parameter_grid import ParameterGrid
from core.optimization.strategy_factory import StrategyFactory


class Optimizer:
    """
    Deterministic strategy parameter optimization engine.

    Orchestrates multiple backtests across parameter combinations,
    collects results, and ranks strategies by performance metrics.

    Responsibilities:
        - Generate parameter combinations
        - Create fresh strategy for each run
        - Create fresh BacktestRunner for each run
        - Run backtests
        - Calculate metrics
        - Rank results
        - Select best strategies

    Does NOT:
        - Contain trading logic
        - Mutate shared state
        - Reuse BacktestRunner
        - Know strategy internals

    Example:
        >>> optimizer = Optimizer(
        ...     strategy_factory=my_factory,
        ...     backtest_runner_factory=runner_factory,
        ... )
        >>>
        >>> grid = ParameterGrid({"fast": [10, 20], "slow": [50, 100]})
        >>> result = optimizer.run(snapshots, grid)
        >>>
        >>> print(result.best_by_sharpe.parameters)
        >>> print(result.best_by_sharpe.metrics.sharpe_ratio)
    """

    def __init__(
        self,
        strategy_factory: StrategyFactory,
        backtest_runner_factory: Callable[[Any], BacktestRunner],
        metrics_calculator: Callable[
            [BacktestResult], MetricsResult
        ] = calculate_metrics,
    ):
        """
        Initialize Optimizer with dependencies.

        Args:
            strategy_factory: Factory for creating strategy instances
            backtest_runner_factory: Factory for creating BacktestRunner instances
            metrics_calculator: Function to calculate metrics from backtest results

        Example:
            >>> def create_runner(strategy):
            ...     # Create fresh BacktestRunner with strategy
            ...     return BacktestRunner(
            ...         strategy=strategy,
            ...         order_manager=order_manager,
            ...         execution_engine=execution_engine,
            ...         wallet_manager=wallet_manager,
            ...         position_manager=position_manager,
            ...         event_bus=event_bus,
            ...         clock=clock,
            ...     )
            >>>
            >>> optimizer = Optimizer(
            ...     strategy_factory=factory,
            ...     backtest_runner_factory=create_runner,
            ... )
        """
        self.strategy_factory = strategy_factory
        self.backtest_runner_factory = backtest_runner_factory
        self.metrics_calculator = metrics_calculator

    def run(
        self,
        snapshots: Iterable[MarketSnapshot],
        parameter_grid: ParameterGrid,
    ) -> OptimizationRunResult:
        """
        Run optimization over parameter grid.

        Executes a backtest for each parameter combination, collects results,
        and selects best strategies by different criteria.

        Args:
            snapshots: Historical market snapshots for backtesting
            parameter_grid: Grid of parameter combinations to test

        Returns:
            OptimizationRunResult with all results and best strategies

        Note:
            This method is deterministic. Same inputs produce same outputs.
            Each backtest run uses a fresh BacktestRunner to avoid state leakage.

        Example:
            >>> snapshots = [...]  # Historical data
            >>> grid = ParameterGrid({"period": [10, 20, 30]})
            >>> result = optimizer.run(snapshots, grid)
            >>> print(f"Tested {result.total_runs} combinations")
            >>> print(f"Best Sharpe: {result.best_by_sharpe.metrics.sharpe_ratio}")
        """
        # Convert snapshots to list for reuse
        snapshot_list = list(snapshots)

        # Collect results for all parameter combinations
        results: list[OptimizationResult] = []

        for parameters in parameter_grid:
            # Run single backtest with these parameters
            opt_result = self._run_single(snapshot_list, parameters)
            results.append(opt_result)

        # Select best strategies
        best_by_sharpe = self._select_best_by_sharpe(results)
        best_by_return = self._select_best_by_return(results)
        best_by_drawdown = self._select_best_by_drawdown(results)

        return OptimizationRunResult(
            results=results,
            best_by_sharpe=best_by_sharpe,
            best_by_return=best_by_return,
            best_by_drawdown=best_by_drawdown,
            total_runs=len(results),
        )

    def _run_single(
        self,
        snapshots: list[MarketSnapshot],
        parameters: dict[str, Any],
    ) -> OptimizationResult:
        """
        Run single backtest with given parameters.

        Args:
            snapshots: Historical market snapshots
            parameters: Parameter dictionary for this run

        Returns:
            OptimizationResult for this parameter combination

        Note:
            Creates fresh Strategy and BacktestRunner to avoid state leakage.
        """
        # Create strategy with parameters
        strategy = self.strategy_factory.create(parameters)

        # Create fresh BacktestRunner
        runner = self.backtest_runner_factory(strategy)

        # Run backtest
        backtest_result = runner.run(snapshots)

        # Calculate metrics
        metrics = self.metrics_calculator(backtest_result)

        # Create optimization result
        return OptimizationResult(
            strategy_name=self.strategy_factory.strategy_name(),
            parameters=parameters,
            metrics=metrics,
            backtest_result=backtest_result,
        )

    def _select_best_by_sharpe(
        self,
        results: list[OptimizationResult],
    ) -> OptimizationResult | None:
        """
        Select strategy with highest Sharpe ratio.

        Args:
            results: All optimization results

        Returns:
            Best result by Sharpe ratio, or None if no results
        """
        if not results:
            return None

        # Filter out results with None Sharpe ratio
        valid_results = [r for r in results if r.metrics.sharpe_ratio is not None]

        if not valid_results:
            # Fall back to best by return when Sharpe is not computable
            # (happens when no trades occurred — equity curve is flat)
            return max(results, key=lambda r: r.metrics.return_pct)

        # Return result with maximum Sharpe ratio
        return max(valid_results, key=lambda r: r.metrics.sharpe_ratio)

    def _select_best_by_return(
        self,
        results: list[OptimizationResult],
    ) -> OptimizationResult | None:
        """
        Select strategy with highest return percentage.

        Args:
            results: All optimization results

        Returns:
            Best result by return percentage, or None if no results
        """
        if not results:
            return None

        return max(results, key=lambda r: r.metrics.return_pct)

    def _select_best_by_drawdown(
        self,
        results: list[OptimizationResult],
    ) -> OptimizationResult | None:
        """
        Select strategy with lowest maximum drawdown.

        Args:
            results: All optimization results

        Returns:
            Best result by lowest max drawdown, or None if no results

        Note:
            Lower drawdown is better, so we select minimum.
        """
        if not results:
            return None

        return min(results, key=lambda r: r.metrics.max_drawdown_pct)
