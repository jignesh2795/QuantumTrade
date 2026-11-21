"""
Unit tests for core.optimization module.

Tests cover:
    - ParameterGrid generation and determinism
    - Optimizer single run
    - Optimizer multiple runs
    - Best strategy selection
    - Walk-forward optimization
    - No state leakage between runs
    - Deterministic ordering
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from core.analytics.performance_metrics import calculate_metrics
from core.backtest.backtest_runner import BacktestRunner
from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.events.event_bus import EventBus
from core.execution.execution_engine import ExecutionConfig, ExecutionEngine
from core.optimization.optimizer import Optimizer
from core.optimization.parameter_grid import ParameterGrid
from core.optimization.strategy_factory import StrategyFactory
from core.optimization.walk_forward_optimizer import WalkForwardOptimizer
from core.order.order_manager import OrderManager
from core.position.position_manager import PositionManager
from core.risk.risk_engine import RiskConfig, RiskEngine
from core.strategy.strategy import Strategy
from core.time.clock import SimulatedClock
from core.wallet.wallet import Wallet
from core.wallet.wallet_manager import WalletManager


# Test Strategies
class SimpleStrategy(Strategy):
    """Simple strategy that buys based on threshold."""

    def __init__(self, threshold: Decimal):
        self.threshold = threshold
        self.last_price = None

    def evaluate(self, snapshot: MarketSnapshot, positions=None) -> StrategyResult:
        current_price = snapshot.last_trade_price

        if self.last_price is None:
            self.last_price = current_price
            return StrategyResult(intents=[])

        # Buy if price increase exceeds threshold
        price_change_pct = (
            (current_price - self.last_price) / self.last_price
        ) * Decimal("100")

        if price_change_pct > self.threshold:
            intent = TradeIntent(
                symbol=snapshot.symbol,
                side="BUY",
                order_type="LIMIT",
                price=current_price,
                quantity=Decimal("0.01"),
                strategy_id="simple",
            )
            self.last_price = current_price
            return StrategyResult(intents=[intent])

        self.last_price = current_price
        return StrategyResult(intents=[])


class SimpleStrategyFactory(StrategyFactory):
    """Factory for creating SimpleStrategy instances."""

    def create(self, parameters: dict) -> Strategy:
        return SimpleStrategy(threshold=parameters["threshold"])

    def strategy_name(self) -> str:
        return "SimpleStrategy"


# Test Fixtures
def create_snapshots(count: int = 50) -> list[MarketSnapshot]:
    """Create test market snapshots."""
    start_time = datetime(2024, 1, 1, tzinfo=timezone.utc)
    base_price = Decimal("50000")

    snapshots = []
    for i in range(count):
        # Simulate some price movement
        price_change = Decimal(i % 10 - 5) * Decimal("100")
        price = base_price + price_change

        snapshot = MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=start_time + timedelta(days=i),
            last_trade_price=price,
        )
        snapshots.append(snapshot)

    return snapshots


def create_backtest_runner_factory():
    """Create factory for BacktestRunner instances."""

    def factory(strategy: Strategy) -> BacktestRunner:
        # Fresh components for each run
        start_time = datetime(2024, 1, 1, tzinfo=timezone.utc)
        clock = SimulatedClock(start_time)
        event_bus = EventBus()

        wallet = Wallet(balance=Decimal("100000"))
        wallet_manager = WalletManager(wallet, event_bus, clock)
        position_manager = PositionManager(event_bus, clock)

        risk_engine = RiskEngine(RiskConfig())
        order_manager = OrderManager(risk_engine, event_bus, clock)

        exec_config = ExecutionConfig(fill_policy="IMMEDIATE")
        execution_engine = ExecutionEngine(event_bus, clock, exec_config)

        return BacktestRunner(
            strategy=strategy,
            order_manager=order_manager,
            execution_engine=execution_engine,
            wallet_manager=wallet_manager,
            position_manager=position_manager,
            event_bus=event_bus,
            clock=clock,
        )

    return factory


class TestParameterGrid:
    """Test ParameterGrid functionality."""

    def test_grid_generation(self) -> None:
        """Test basic grid generation."""
        grid = ParameterGrid({
            "threshold": [Decimal("1.0"), Decimal("2.0")],
            "lookback": [10, 20],
        })

        combinations = list(grid)

        # Should have 2 * 2 = 4 combinations
        assert len(combinations) == 4

        # Check all combinations present
        assert {"threshold": Decimal("1.0"), "lookback": 10} in combinations
        assert {"threshold": Decimal("1.0"), "lookback": 20} in combinations
        assert {"threshold": Decimal("2.0"), "lookback": 10} in combinations
        assert {"threshold": Decimal("2.0"), "lookback": 20} in combinations

    def test_grid_deterministic_ordering(self) -> None:
        """Test that grid generation is deterministic."""
        grid1 = ParameterGrid({
            "b_param": [1, 2],
            "a_param": [10, 20],
        })

        grid2 = ParameterGrid({
            "a_param": [10, 20],
            "b_param": [1, 2],
        })

        combinations1 = list(grid1)
        combinations2 = list(grid2)

        # Same combinations in same order despite different input order
        assert combinations1 == combinations2

    def test_grid_length(self) -> None:
        """Test grid length calculation."""
        grid = ParameterGrid({
            "param1": [1, 2, 3],
            "param2": [10, 20],
            "param3": [100, 200],
        })

        # 3 * 2 * 2 = 12
        assert len(grid) == 12
        assert len(list(grid)) == 12

    def test_grid_single_parameter(self) -> None:
        """Test grid with single parameter."""
        grid = ParameterGrid({"threshold": [Decimal("1.0"), Decimal("2.0")]})

        combinations = list(grid)

        assert len(combinations) == 2
        assert combinations[0] == {"threshold": Decimal("1.0")}
        assert combinations[1] == {"threshold": Decimal("2.0")}

    def test_grid_empty_raises_error(self) -> None:
        """Test that empty parameter space raises error."""
        with pytest.raises(ValueError, match="cannot be empty"):
            ParameterGrid({})

    def test_grid_empty_value_list_raises_error(self) -> None:
        """Test that empty value list raises error."""
        with pytest.raises(ValueError, match="cannot have empty value list"):
            ParameterGrid({"param": []})


class TestOptimizer:
    """Test Optimizer functionality."""

    def test_optimizer_single_run(self) -> None:
        """Test optimizer with single parameter combination."""
        factory = SimpleStrategyFactory()
        runner_factory = create_backtest_runner_factory()
        snapshots = create_snapshots(20)

        optimizer = Optimizer(
            strategy_factory=factory,
            backtest_runner_factory=runner_factory,
        )

        grid = ParameterGrid({"threshold": [Decimal("1.0")]})

        result = optimizer.run(snapshots, grid)

        # Should have 1 result
        assert result.total_runs == 1
        assert len(result.results) == 1

        # Check result structure
        opt_result = result.results[0]
        assert opt_result.strategy_name == "SimpleStrategy"
        assert opt_result.parameters == {"threshold": Decimal("1.0")}
        assert opt_result.metrics is not None
        assert opt_result.backtest_result is not None

    def test_optimizer_multiple_runs(self) -> None:
        """Test optimizer with multiple parameter combinations."""
        factory = SimpleStrategyFactory()
        runner_factory = create_backtest_runner_factory()
        snapshots = create_snapshots(30)

        optimizer = Optimizer(
            strategy_factory=factory,
            backtest_runner_factory=runner_factory,
        )

        grid = ParameterGrid({
            "threshold": [Decimal("0.5"), Decimal("1.0"), Decimal("2.0")],
        })

        result = optimizer.run(snapshots, grid)

        # Should have 3 results
        assert result.total_runs == 3
        assert len(result.results) == 3

        # All results should be unique
        params_list = [r.parameters for r in result.results]
        assert len(params_list) == len(set(tuple(p.items()) for p in params_list))

    def test_optimizer_best_by_sharpe(self) -> None:
        """Test selection of best strategy by Sharpe ratio."""
        factory = SimpleStrategyFactory()
        runner_factory = create_backtest_runner_factory()
        snapshots = create_snapshots(50)

        optimizer = Optimizer(
            strategy_factory=factory,
            backtest_runner_factory=runner_factory,
        )

        grid = ParameterGrid({
            "threshold": [Decimal("0.5"), Decimal("1.0"), Decimal("2.0")],
        })

        result = optimizer.run(snapshots, grid)

        # Should have best by Sharpe
        assert result.best_by_sharpe is not None

        # Verify it's actually the best
        if result.best_by_sharpe.metrics.sharpe_ratio is not None:
            for r in result.results:
                if r.metrics.sharpe_ratio is not None:
                    assert (
                        result.best_by_sharpe.metrics.sharpe_ratio
                        >= r.metrics.sharpe_ratio
                    )

    def test_optimizer_best_by_return(self) -> None:
        """Test selection of best strategy by return."""
        factory = SimpleStrategyFactory()
        runner_factory = create_backtest_runner_factory()
        snapshots = create_snapshots(50)

        optimizer = Optimizer(
            strategy_factory=factory,
            backtest_runner_factory=runner_factory,
        )

        grid = ParameterGrid({
            "threshold": [Decimal("0.5"), Decimal("1.0"), Decimal("2.0")],
        })

        result = optimizer.run(snapshots, grid)

        # Should have best by return
        assert result.best_by_return is not None

        # Verify it's actually the best
        for r in result.results:
            assert (
                result.best_by_return.metrics.return_pct >= r.metrics.return_pct
            )

    def test_optimizer_best_by_drawdown(self) -> None:
        """Test selection of best strategy by lowest drawdown."""
        factory = SimpleStrategyFactory()
        runner_factory = create_backtest_runner_factory()
        snapshots = create_snapshots(50)

        optimizer = Optimizer(
            strategy_factory=factory,
            backtest_runner_factory=runner_factory,
        )

        grid = ParameterGrid({
            "threshold": [Decimal("0.5"), Decimal("1.0"), Decimal("2.0")],
        })

        result = optimizer.run(snapshots, grid)

        # Should have best by drawdown
        assert result.best_by_drawdown is not None

        # Verify it's actually the best (lowest)
        for r in result.results:
            assert (
                result.best_by_drawdown.metrics.max_drawdown_pct
                <= r.metrics.max_drawdown_pct
            )

    def test_optimizer_deterministic(self) -> None:
        """Test that optimizer produces deterministic results."""
        factory = SimpleStrategyFactory()
        runner_factory = create_backtest_runner_factory()
        snapshots = create_snapshots(30)

        grid = ParameterGrid({
            "threshold": [Decimal("0.5"), Decimal("1.0")],
        })

        # Run twice
        optimizer1 = Optimizer(
            strategy_factory=factory,
            backtest_runner_factory=runner_factory,
        )
        result1 = optimizer1.run(snapshots, grid)

        optimizer2 = Optimizer(
            strategy_factory=factory,
            backtest_runner_factory=runner_factory,
        )
        result2 = optimizer2.run(snapshots, grid)

        # Results should be identical
        assert result1.total_runs == result2.total_runs

        for r1, r2 in zip(result1.results, result2.results):
            assert r1.parameters == r2.parameters
            assert r1.metrics.return_pct == r2.metrics.return_pct
            assert r1.metrics.sharpe_ratio == r2.metrics.sharpe_ratio

    def test_optimizer_no_state_leakage(self) -> None:
        """Test that runs don't leak state between them."""
        factory = SimpleStrategyFactory()
        runner_factory = create_backtest_runner_factory()
        snapshots = create_snapshots(30)

        optimizer = Optimizer(
            strategy_factory=factory,
            backtest_runner_factory=runner_factory,
        )

        grid = ParameterGrid({
            "threshold": [Decimal("1.0"), Decimal("2.0")],
        })

        result = optimizer.run(snapshots, grid)

        # Both runs should have same starting balance
        for r in result.results:
            assert r.backtest_result.start_balance == Decimal("100000")


class TestWalkForwardOptimizer:
    """Test WalkForwardOptimizer functionality."""

    def test_walk_forward_basic(self) -> None:
        """Test basic walk-forward optimization."""
        factory = SimpleStrategyFactory()
        runner_factory = create_backtest_runner_factory()

        optimizer = Optimizer(
            strategy_factory=factory,
            backtest_runner_factory=runner_factory,
        )

        wf_optimizer = WalkForwardOptimizer(
            optimizer=optimizer,
            backtest_runner_factory=runner_factory,
            training_size=20,
            validation_size=10,
            step_size=10,
        )

        # Create 50 snapshots (allows 2 walk-forward windows)
        snapshots = create_snapshots(50)

        grid = ParameterGrid({"threshold": [Decimal("0.5"), Decimal("1.0")]})

        results = wf_optimizer.run(snapshots, grid)

        # Should have 2 windows
        # Window 0: train 0-20, validate 20-30
        # Window 1: train 10-30, validate 30-40
        # Window 2: train 20-40, validate 40-50
        assert len(results) == 3

    def test_walk_forward_window_boundaries(self) -> None:
        """Test walk-forward window boundary calculations."""
        factory = SimpleStrategyFactory()
        runner_factory = create_backtest_runner_factory()

        optimizer = Optimizer(
            strategy_factory=factory,
            backtest_runner_factory=runner_factory,
        )

        wf_optimizer = WalkForwardOptimizer(
            optimizer=optimizer,
            backtest_runner_factory=runner_factory,
            training_size=15,
            validation_size=5,
            step_size=5,
        )

        snapshots = create_snapshots(30)
        grid = ParameterGrid({"threshold": [Decimal("1.0")]})

        results = wf_optimizer.run(snapshots, grid)

        # Check first window
        assert results[0].window_number == 0
        assert results[0].training_start_index == 0
        assert results[0].training_end_index == 15
        assert results[0].validation_start_index == 15
        assert results[0].validation_end_index == 20

        # Check second window (rolled forward by step_size)
        assert results[1].window_number == 1
        assert results[1].training_start_index == 5
        assert results[1].training_end_index == 20
        assert results[1].validation_start_index == 20
        assert results[1].validation_end_index == 25

    def test_walk_forward_validation_metrics(self) -> None:
        """Test that validation metrics are out-of-sample."""
        factory = SimpleStrategyFactory()
        runner_factory = create_backtest_runner_factory()

        optimizer = Optimizer(
            strategy_factory=factory,
            backtest_runner_factory=runner_factory,
        )

        wf_optimizer = WalkForwardOptimizer(
            optimizer=optimizer,
            backtest_runner_factory=runner_factory,
            training_size=20,
            validation_size=10,
            step_size=10,
        )

        snapshots = create_snapshots(40)
        grid = ParameterGrid({"threshold": [Decimal("0.5"), Decimal("1.0")]})

        results = wf_optimizer.run(snapshots, grid)

        # Each result should have both training and validation metrics
        for result in results:
            assert result.training_metrics is not None
            assert result.validation_metrics is not None
            assert result.best_training_params is not None

    def test_walk_forward_aggregate_metrics(self) -> None:
        """Test aggregation of validation metrics."""
        factory = SimpleStrategyFactory()
        runner_factory = create_backtest_runner_factory()

        optimizer = Optimizer(
            strategy_factory=factory,
            backtest_runner_factory=runner_factory,
        )

        wf_optimizer = WalkForwardOptimizer(
            optimizer=optimizer,
            backtest_runner_factory=runner_factory,
            training_size=20,
            validation_size=10,
            step_size=10,
        )

        snapshots = create_snapshots(50)
        grid = ParameterGrid({"threshold": [Decimal("1.0")]})

        results = wf_optimizer.run(snapshots, grid)

        # Aggregate validation metrics
        aggregated = wf_optimizer.aggregate_validation_metrics(results)

        assert "avg_return_pct" in aggregated
        assert "avg_sharpe" in aggregated
        assert "avg_max_drawdown_pct" in aggregated
        assert "total_windows" in aggregated
        assert aggregated["total_windows"] == len(results)

    def test_walk_forward_invalid_params_raise_error(self) -> None:
        """Test that invalid parameters raise errors."""
        factory = SimpleStrategyFactory()
        runner_factory = create_backtest_runner_factory()

        optimizer = Optimizer(
            strategy_factory=factory,
            backtest_runner_factory=runner_factory,
        )

        # Zero training size
        with pytest.raises(ValueError, match="training_size must be positive"):
            WalkForwardOptimizer(
                optimizer=optimizer,
                backtest_runner_factory=runner_factory,
                training_size=0,
                validation_size=10,
                step_size=5,
            )

        # Negative validation size
        with pytest.raises(ValueError, match="validation_size must be positive"):
            WalkForwardOptimizer(
                optimizer=optimizer,
                backtest_runner_factory=runner_factory,
                training_size=20,
                validation_size=-10,
                step_size=5,
            )

        # Zero step size
        with pytest.raises(ValueError, match="step_size must be positive"):
            WalkForwardOptimizer(
                optimizer=optimizer,
                backtest_runner_factory=runner_factory,
                training_size=20,
                validation_size=10,
                step_size=0,
            )


class TestStrategyFactory:
    """Test StrategyFactory functionality."""

    def test_factory_create(self) -> None:
        """Test factory creates strategy with parameters."""
        factory = SimpleStrategyFactory()

        params = {"threshold": Decimal("1.5")}
        strategy = factory.create(params)

        assert isinstance(strategy, SimpleStrategy)
        assert strategy.threshold == Decimal("1.5")

    def test_factory_strategy_name(self) -> None:
        """Test factory returns strategy name."""
        factory = SimpleStrategyFactory()

        assert factory.strategy_name() == "SimpleStrategy"
