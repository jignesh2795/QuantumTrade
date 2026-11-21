"""
Unit tests for stress testing.

Tests cover:
    - Stress scenario application
    - Equity curve transformations
    - Metric recalculation
    - Deterministic behavior
    - No mutation of inputs
"""

from decimal import Decimal

from core.analytics.metrics_result import MetricsResult
from core.backtest.backtest_result import BacktestResult
from core.position.position import Position
from core.robustness.stress import StressConfig, StressScenario
from core.robustness.stress_tester import StressTester
from core.wallet.wallet import Wallet


def create_backtest_result(equity_curve: list[Decimal] | None = None) -> BacktestResult:
    """Create test backtest result."""
    if equity_curve is None:
        equity_curve = [
            Decimal("10000"),
            Decimal("10500"),
            Decimal("11000"),
            Decimal("10800"),
            Decimal("11500"),
        ]

    if not equity_curve:
        start_balance = Decimal("10000")
        end_balance = Decimal("10000")
        total_pnl = Decimal("0")
        return_pct = Decimal("0")
        wallet = Wallet(balance=end_balance)
    else:
        start_balance = equity_curve[0]
        end_balance = equity_curve[-1]
        total_pnl = end_balance - start_balance
        return_pct = (total_pnl / start_balance) * Decimal("100")
        wallet = Wallet(balance=end_balance)

    return BacktestResult(
        start_balance=start_balance,
        end_balance=end_balance,
        total_pnl=total_pnl,
        return_pct=return_pct,
        trades=len(equity_curve) - 1,
        equity_curve=equity_curve,
        positions={},
        wallet=wallet,
    )


class TestStressTesterBasic:
    """Test basic stress tester functionality."""

    def test_apply_returns_results(self) -> None:
        """Test that apply returns stress results."""
        tester = StressTester()
        result = create_backtest_result()
        config = StressConfig()

        stress_results = tester.apply(result, config)

        # Should return results for multiple scenarios
        assert len(stress_results) > 0

    def test_apply_no_mutation(self) -> None:
        """Test that original result is not mutated."""
        tester = StressTester()
        result = create_backtest_result()
        original_equity = result.equity_curve.copy()

        config = StressConfig()
        tester.apply(result, config)

        # Original should be unchanged
        assert result.equity_curve == original_equity


class TestGapDownScenario:
    """Test price gap down stress scenario."""

    def test_gap_down_reduces_equity(self) -> None:
        """Test that gap down reduces equity."""
        tester = StressTester()

        equity = [Decimal("10000")] * 10
        result = create_backtest_result(equity)

        config = StressConfig(gap_pct=Decimal("10"))
        stress_results = tester.apply(result, config)

        # Find gap down result
        gap_down = next(
            r for r in stress_results
            if r.scenario == StressScenario.PRICE_GAP_DOWN
        )

        # Should have negative return delta
        assert gap_down.delta_return_pct < Decimal("0")

    def test_gap_down_at_midpoint(self) -> None:
        """Test that gap occurs at midpoint."""
        tester = StressTester()

        equity = [Decimal("10000")] * 10
        result = create_backtest_result(equity)

        config = StressConfig(gap_pct=Decimal("10"))
        stress_results = tester.apply(result, config)

        gap_down = next(
            r for r in stress_results
            if r.scenario == StressScenario.PRICE_GAP_DOWN
        )

        # After gap, equity should be reduced
        stressed_equity = gap_down.stressed_metrics.equity_curve
        midpoint = len(stressed_equity) // 2

        # First half unchanged, second half reduced
        assert stressed_equity[0] == equity[0]
        assert stressed_equity[midpoint] < equity[midpoint]


class TestHighVolatilityScenario:
    """Test high volatility stress scenario."""

    def test_high_volatility_amplifies_changes(self) -> None:
        """Test that volatility amplifies deviations."""
        tester = StressTester()

        equity = [
            Decimal("10000"),
            Decimal("10500"),
            Decimal("10000"),
            Decimal("10500"),
        ]
        result = create_backtest_result(equity)

        config = StressConfig(volatility_multiplier=Decimal("2"))
        stress_results = tester.apply(result, config)

        volatile = next(
            r for r in stress_results
            if r.scenario == StressScenario.HIGH_VOLATILITY
        )

        # Should increase drawdown
        assert volatile.delta_drawdown_pct > Decimal("0")


class TestLowLiquidityScenario:
    """Test low liquidity stress scenario."""

    def test_low_liquidity_reduces_performance(self) -> None:
        """Test that low liquidity reduces gains."""
        tester = StressTester()

        equity = [
            Decimal("10000"),
            Decimal("11000"),  # Big gain
            Decimal("12000"),
        ]
        result = create_backtest_result(equity)

        config = StressConfig(liquidity_impact_pct=Decimal("1"))
        stress_results = tester.apply(result, config)

        illiquid = next(
            r for r in stress_results
            if r.scenario == StressScenario.LOW_LIQUIDITY
        )

        # Should reduce returns
        assert illiquid.delta_return_pct < Decimal("0")


class TestFeeSpikeScenario:
    """Test fee spike stress scenario."""

    def test_fee_spike_reduces_equity(self) -> None:
        """Test that fee spike reduces final equity."""
        tester = StressTester()

        equity = [
            Decimal("10000"),
            Decimal("10500"),
            Decimal("11000"),
        ]
        result = create_backtest_result(equity)

        config = StressConfig(fee_multiplier=Decimal("5"))
        stress_results = tester.apply(result, config)

        fee_spike = next(
            r for r in stress_results
            if r.scenario == StressScenario.FEE_SPIKE
        )

        # Should reduce returns
        assert fee_spike.delta_return_pct < Decimal("0")


class TestStressConfigDefaults:
    """Test stress configuration defaults."""

    def test_default_config_works(self) -> None:
        """Test that default config produces results."""
        tester = StressTester()
        result = create_backtest_result()

        # Use default config
        config = StressConfig()
        stress_results = tester.apply(result, config)

        assert len(stress_results) > 0


class TestDeterminism:
    """Test deterministic behavior."""

    def test_deterministic_output(self) -> None:
        """Test that same input produces same output."""
        tester1 = StressTester()
        tester2 = StressTester()

        result = create_backtest_result()
        config = StressConfig()

        results1 = tester1.apply(result, config)
        results2 = tester2.apply(result, config)

        # Should produce identical results
        assert len(results1) == len(results2)

        for r1, r2 in zip(results1, results2):
            assert r1.scenario == r2.scenario
            assert r1.delta_return_pct == r2.delta_return_pct
            assert r1.delta_drawdown_pct == r2.delta_drawdown_pct


class TestMetricsRecalculation:
    """Test that metrics are properly recalculated."""

    def test_stressed_metrics_differ_from_base(self) -> None:
        """Test that stressed metrics differ from baseline."""
        tester = StressTester()
        result = create_backtest_result()

        from core.analytics.performance_metrics import calculate_metrics
        base_metrics = calculate_metrics(result)

        config = StressConfig(gap_pct=Decimal("20"))
        stress_results = tester.apply(result, config)

        # At least one scenario should have different metrics
        for stress_result in stress_results:
            # Should have metrics
            assert stress_result.stressed_metrics is not None
            # At least return should differ for some scenarios
            if stress_result.scenario == StressScenario.PRICE_GAP_DOWN:
                assert (
                    stress_result.stressed_metrics.return_pct
                    != base_metrics.return_pct
                )


class TestEdgeCases:
    """Test edge cases."""

    def test_empty_equity_curve(self) -> None:
        """Test with empty equity curve."""
        tester = StressTester()

        equity = []
        result = create_backtest_result(equity)

        config = StressConfig()
        stress_results = tester.apply(result, config)

        # Should handle gracefully
        assert len(stress_results) >= 0

    def test_single_point_equity(self) -> None:
        """Test with single equity point."""
        tester = StressTester()

        equity = [Decimal("10000")]
        result = create_backtest_result(equity)

        config = StressConfig()
        stress_results = tester.apply(result, config)

        # Should handle gracefully
        assert len(stress_results) >= 0

    def test_flat_equity_curve(self) -> None:
        """Test with flat (no change) equity."""
        tester = StressTester()

        equity = [Decimal("10000")] * 10
        result = create_backtest_result(equity)

        config = StressConfig()
        stress_results = tester.apply(result, config)

        # Should still produce results
        assert len(stress_results) > 0


class TestDecimalPrecision:
    """Test Decimal precision maintained."""

    def test_deltas_are_decimal(self) -> None:
        """Test that delta values are Decimal."""
        tester = StressTester()
        result = create_backtest_result()

        config = StressConfig()
        stress_results = tester.apply(result, config)

        for stress_result in stress_results:
            assert isinstance(stress_result.delta_return_pct, Decimal)
            assert isinstance(stress_result.delta_drawdown_pct, Decimal)
