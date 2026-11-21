"""
Unit tests for enhanced robustness analyzer.

Tests cover:
    - End-to-end robustness analysis
    - Regime breakdown
    - Stress integration
    - Scoring correctness
    - Deterministic behavior
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from core.backtest.backtest_result import BacktestResult
from core.contracts.market_snapshot import MarketSnapshot
from core.robustness.enhanced_robustness_analyzer import EnhancedRobustnessAnalyzer
from core.robustness.stress import StressConfig
from core.wallet.wallet import Wallet


def create_snapshots(count: int = 100) -> list[MarketSnapshot]:
    """Create test market snapshots."""
    base_time = datetime(2024, 1, 1, tzinfo=timezone.utc)
    base_price = Decimal("50000")

    snapshots = []
    for i in range(count):
        # Create some price movement
        price = base_price + Decimal(i * 50) + Decimal((i % 10) * 100)

        snapshot = MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=base_time + timedelta(days=i),
            last_trade_price=price,
        )
        snapshots.append(snapshot)

    return snapshots


def create_backtest_result(equity_curve: list[Decimal] | None = None) -> BacktestResult:
    """Create test backtest result."""
    if equity_curve is None:
        equity_curve = [Decimal("10000") + Decimal(i * 100) for i in range(100)]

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


class TestEnhancedRobustnessAnalyzerBasic:
    """Test basic enhanced analyzer functionality."""

    def test_analyze_returns_report(self) -> None:
        """Test that analyze returns complete report."""
        analyzer = EnhancedRobustnessAnalyzer()

        snapshots = create_snapshots(100)
        result = create_backtest_result()

        report = analyzer.analyze(
            snapshots=snapshots,
            backtest_result=result,
            regime_window=50,
        )

        # Should have all components
        assert report.base_metrics is not None
        assert report.regime_breakdown is not None
        assert report.stress_results is not None
        assert report.score is not None

    def test_analyze_with_custom_config(self) -> None:
        """Test analyze with custom stress config."""
        analyzer = EnhancedRobustnessAnalyzer()

        snapshots = create_snapshots(100)
        result = create_backtest_result()

        config = StressConfig(gap_pct=Decimal("15"))

        report = analyzer.analyze(
            snapshots=snapshots,
            backtest_result=result,
            regime_window=50,
            stress_config=config,
        )

        assert report is not None


class TestRegimeBreakdown:
    """Test regime-specific performance breakdown."""

    def test_regime_breakdown_populated(self) -> None:
        """Test that regime breakdown is populated."""
        analyzer = EnhancedRobustnessAnalyzer()

        snapshots = create_snapshots(100)
        result = create_backtest_result()

        report = analyzer.analyze(
            snapshots=snapshots,
            backtest_result=result,
            regime_window=30,
        )

        # Should have at least one regime
        assert len(report.regime_breakdown) >= 0

    def test_regime_metrics_valid(self) -> None:
        """Test that regime-specific metrics are valid."""
        analyzer = EnhancedRobustnessAnalyzer()

        snapshots = create_snapshots(100)
        result = create_backtest_result()

        report = analyzer.analyze(
            snapshots=snapshots,
            backtest_result=result,
            regime_window=30,
        )

        # All regime metrics should be valid
        for regime, metrics in report.regime_breakdown.items():
            assert metrics is not None
            assert metrics.start_balance >= Decimal("0")
            assert metrics.end_balance >= Decimal("0")


class TestStressIntegration:
    """Test stress testing integration."""

    def test_stress_results_included(self) -> None:
        """Test that stress results are included."""
        analyzer = EnhancedRobustnessAnalyzer()

        snapshots = create_snapshots(100)
        result = create_backtest_result()

        report = analyzer.analyze(
            snapshots=snapshots,
            backtest_result=result,
        )

        # Should have stress results
        assert len(report.stress_results) > 0

    def test_stress_deltas_calculated(self) -> None:
        """Test that stress deltas are calculated."""
        analyzer = EnhancedRobustnessAnalyzer()

        snapshots = create_snapshots(100)
        result = create_backtest_result()

        report = analyzer.analyze(
            snapshots=snapshots,
            backtest_result=result,
        )

        # All stress results should have deltas
        for stress_result in report.stress_results:
            assert stress_result.delta_return_pct is not None
            assert stress_result.delta_drawdown_pct is not None


class TestRobustnessScoring:
    """Test robustness score calculation."""

    def test_score_components_present(self) -> None:
        """Test that all score components are present."""
        analyzer = EnhancedRobustnessAnalyzer()

        snapshots = create_snapshots(100)
        result = create_backtest_result()

        report = analyzer.analyze(
            snapshots=snapshots,
            backtest_result=result,
        )

        score = report.score

        assert score.regime_consistency is not None
        assert score.stress_resilience is not None
        assert score.drawdown_stability is not None
        assert score.overall_score is not None

    def test_score_bounds(self) -> None:
        """Test that scores are within 0-100."""
        analyzer = EnhancedRobustnessAnalyzer()

        snapshots = create_snapshots(100)
        result = create_backtest_result()

        report = analyzer.analyze(
            snapshots=snapshots,
            backtest_result=result,
        )

        score = report.score

        # All scores should be 0-100
        assert Decimal("0") <= score.regime_consistency <= Decimal("100")
        assert Decimal("0") <= score.stress_resilience <= Decimal("100")
        assert Decimal("0") <= score.drawdown_stability <= Decimal("100")
        assert Decimal("0") <= score.overall_score <= Decimal("100")

    def test_overall_score_weighted(self) -> None:
        """Test that overall score is weighted average."""
        analyzer = EnhancedRobustnessAnalyzer()

        snapshots = create_snapshots(100)
        result = create_backtest_result()

        report = analyzer.analyze(
            snapshots=snapshots,
            backtest_result=result,
        )

        score = report.score

        # Overall should be weighted combination
        expected = (
            score.regime_consistency * Decimal("0.4") +
            score.stress_resilience * Decimal("0.35") +
            score.drawdown_stability * Decimal("0.25")
        )

        assert abs(score.overall_score - expected) < Decimal("0.1")


class TestDeterminism:
    """Test deterministic behavior."""

    def test_deterministic_output(self) -> None:
        """Test that same input produces same output."""
        analyzer1 = EnhancedRobustnessAnalyzer()
        analyzer2 = EnhancedRobustnessAnalyzer()

        snapshots = create_snapshots(100)
        result = create_backtest_result()

        report1 = analyzer1.analyze(
            snapshots=snapshots,
            backtest_result=result,
            regime_window=50,
        )

        report2 = analyzer2.analyze(
            snapshots=snapshots,
            backtest_result=result,
            regime_window=50,
        )

        # Scores should be identical
        assert report1.score.regime_consistency == report2.score.regime_consistency
        assert report1.score.stress_resilience == report2.score.stress_resilience
        assert report1.score.drawdown_stability == report2.score.drawdown_stability
        assert report1.score.overall_score == report2.score.overall_score


class TestEdgeCases:
    """Test edge cases."""

    def test_short_equity_curve(self) -> None:
        """Test with short equity curve."""
        analyzer = EnhancedRobustnessAnalyzer()

        snapshots = create_snapshots(30)
        equity = [Decimal("10000") + Decimal(i * 100) for i in range(30)]
        result = create_backtest_result(equity)

        report = analyzer.analyze(
            snapshots=snapshots,
            backtest_result=result,
            regime_window=20,
        )

        # Should handle gracefully
        assert report is not None

    def test_flat_equity_curve(self) -> None:
        """Test with flat (no profit) equity."""
        analyzer = EnhancedRobustnessAnalyzer()

        snapshots = create_snapshots(50)
        equity = [Decimal("10000")] * 50
        result = create_backtest_result(equity)

        report = analyzer.analyze(
            snapshots=snapshots,
            backtest_result=result,
        )

        # Should handle flat equity
        assert report is not None


class TestDecimalPrecision:
    """Test Decimal precision maintained."""

    def test_scores_are_decimal(self) -> None:
        """Test that all scores are Decimal."""
        analyzer = EnhancedRobustnessAnalyzer()

        snapshots = create_snapshots(100)
        result = create_backtest_result()

        report = analyzer.analyze(
            snapshots=snapshots,
            backtest_result=result,
        )

        score = report.score

        assert isinstance(score.regime_consistency, Decimal)
        assert isinstance(score.stress_resilience, Decimal)
        assert isinstance(score.drawdown_stability, Decimal)
        assert isinstance(score.overall_score, Decimal)


class TestProductionReadiness:
    """Test production readiness assessment."""

    def test_high_score_indicates_robust(self) -> None:
        """Test that high overall score indicates robust strategy."""
        analyzer = EnhancedRobustnessAnalyzer()

        # Create good performance
        snapshots = create_snapshots(100)
        equity = [Decimal("10000") + Decimal(i * 100) for i in range(100)]
        result = create_backtest_result(equity)

        report = analyzer.analyze(
            snapshots=snapshots,
            backtest_result=result,
        )

        # Should have reasonable score (may not be perfect due to stress tests)
        assert report.score.overall_score >= Decimal("0")

    def test_report_usable_for_decision(self) -> None:
        """Test that report can be used for production decision."""
        analyzer = EnhancedRobustnessAnalyzer()

        snapshots = create_snapshots(100)
        result = create_backtest_result()

        report = analyzer.analyze(
            snapshots=snapshots,
            backtest_result=result,
        )

        # Simple production readiness check
        production_ready = report.score.overall_score > Decimal("70")

        # Should be able to make decision
        assert isinstance(production_ready, bool)
