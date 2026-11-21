"""
Unit tests for core.robustness module.

Tests cover:
    - Deterministic output
    - Stable strategy approval
    - Overfit strategy rejection
    - Sharpe decay calculation
    - Drawdown expansion calculation
    - OOS consistency scoring
    - Parameter stability scoring
    - Composite stability score
    - Edge cases
    - Decimal precision
"""

from datetime import datetime, timezone
from decimal import Decimal

from core.analytics.metrics_result import MetricsResult
from core.backtest.backtest_result import BacktestResult
from core.optimization.walk_forward_optimizer import WalkForwardResult
from core.position.position import Position
from core.robustness.robustness_analyzer import RobustnessAnalyzer
from core.wallet.wallet import Wallet


def create_metrics(
    return_pct: Decimal = Decimal("10"),
    sharpe_ratio: Decimal | None = Decimal("1.5"),
    max_drawdown_pct: Decimal = Decimal("10"),
) -> MetricsResult:
    """Create test MetricsResult."""
    return MetricsResult(
        start_balance=Decimal("10000"),
        end_balance=Decimal("10000") + Decimal("10000") * return_pct / Decimal("100"),
        total_pnl=Decimal("10000") * return_pct / Decimal("100"),
        return_pct=return_pct,
        max_drawdown_pct=max_drawdown_pct,
        max_drawdown_abs=Decimal("1000"),
        win_rate_pct=Decimal("60"),
        loss_rate_pct=Decimal("40"),
        avg_win=Decimal("100"),
        avg_loss=Decimal("50"),
        profit_factor=Decimal("2.0"),
        sharpe_ratio=sharpe_ratio,
        trades=10,
        equity_curve=[Decimal("10000"), Decimal("11000")],
    )


def create_backtest_result() -> BacktestResult:
    """Create test BacktestResult."""
    wallet = Wallet(balance=Decimal("11000"))
    return BacktestResult(
        start_balance=Decimal("10000"),
        end_balance=Decimal("11000"),
        total_pnl=Decimal("1000"),
        return_pct=Decimal("10"),
        trades=10,
        equity_curve=[Decimal("10000"), Decimal("11000")],
        positions={},
        wallet=wallet,
    )


def create_walk_forward_result(
    window_number: int = 0,
    best_training_params: dict = None,
    training_metrics: MetricsResult = None,
    validation_metrics: MetricsResult = None,
) -> WalkForwardResult:
    """Create test WalkForwardResult."""
    if best_training_params is None:
        best_training_params = {"threshold": Decimal("1.0")}

    if training_metrics is None:
        training_metrics = create_metrics()

    if validation_metrics is None:
        validation_metrics = create_metrics()

    return WalkForwardResult(
        window_number=window_number,
        training_start_index=0,
        training_end_index=100,
        validation_start_index=100,
        validation_end_index=150,
        best_training_params=best_training_params,
        training_metrics=training_metrics,
        validation_metrics=validation_metrics,
        validation_backtest=create_backtest_result(),
    )


class TestRobustnessAnalyzerBasic:
    """Test basic robustness analyzer functionality."""

    def test_analyze_empty_results(self) -> None:
        """Test analyzer with empty results."""
        analyzer = RobustnessAnalyzer()
        results = analyzer.analyze([])

        assert len(results) == 0

    def test_analyze_single_window(self) -> None:
        """Test analyzer with single walk-forward window."""
        analyzer = RobustnessAnalyzer()

        window = create_walk_forward_result(
            best_training_params={"threshold": Decimal("1.0")},
            training_metrics=create_metrics(
                return_pct=Decimal("15"),
                sharpe_ratio=Decimal("2.0"),
                max_drawdown_pct=Decimal("8"),
            ),
            validation_metrics=create_metrics(
                return_pct=Decimal("12"),
                sharpe_ratio=Decimal("1.8"),
                max_drawdown_pct=Decimal("10"),
            ),
        )

        results = analyzer.analyze([window])

        assert len(results) == 1
        result = results[0]
        
        # Should have calculated all metrics
        assert result.stability_score >= 0
        assert result.oos_consistency_score >= 0
        assert result.parameter_stability_score >= 0
        assert result.sharpe_decay_pct >= 0


class TestSharpeDecay:
    """Test Sharpe decay calculation."""

    def test_sharpe_decay_small_degradation(self) -> None:
        """Test Sharpe decay with small degradation."""
        analyzer = RobustnessAnalyzer()

        # Train: Sharpe 2.0, Valid: Sharpe 1.8
        # Decay: (2.0 - 1.8) / 2.0 = 0.1 = 10%
        window = create_walk_forward_result(
            training_metrics=create_metrics(sharpe_ratio=Decimal("2.0")),
            validation_metrics=create_metrics(sharpe_ratio=Decimal("1.8")),
        )

        results = analyzer.analyze([window])
        
        expected_decay = Decimal("10.0")
        assert abs(results[0].sharpe_decay_pct - expected_decay) < Decimal("0.1")

    def test_sharpe_decay_large_degradation(self) -> None:
        """Test Sharpe decay with large degradation (overfitting)."""
        analyzer = RobustnessAnalyzer()

        # Train: Sharpe 3.0, Valid: Sharpe 0.5
        # Decay: (3.0 - 0.5) / 3.0 = 0.833 = 83.3%
        window = create_walk_forward_result(
            training_metrics=create_metrics(sharpe_ratio=Decimal("3.0")),
            validation_metrics=create_metrics(sharpe_ratio=Decimal("0.5")),
        )

        results = analyzer.analyze([window])
        
        # Large decay indicates overfitting
        assert results[0].sharpe_decay_pct > Decimal("80")

    def test_sharpe_decay_negative_training(self) -> None:
        """Test Sharpe decay with negative training Sharpe."""
        analyzer = RobustnessAnalyzer()

        # Train: Sharpe -1.0 (should result in decay = 1 = 100%)
        window = create_walk_forward_result(
            training_metrics=create_metrics(sharpe_ratio=Decimal("-1.0")),
            validation_metrics=create_metrics(sharpe_ratio=Decimal("0.5")),
        )

        results = analyzer.analyze([window])
        
        # Negative training Sharpe → decay = 100%
        assert results[0].sharpe_decay_pct == Decimal("100")

    def test_sharpe_decay_none_values(self) -> None:
        """Test Sharpe decay with None Sharpe ratios."""
        analyzer = RobustnessAnalyzer()

        window = create_walk_forward_result(
            training_metrics=create_metrics(sharpe_ratio=None),
            validation_metrics=create_metrics(sharpe_ratio=None),
        )

        results = analyzer.analyze([window])
        
        # Should handle None gracefully (default to worst case)
        assert results[0].sharpe_decay_pct == Decimal("100")


class TestDrawdownExpansion:
    """Test drawdown expansion calculation."""

    def test_drawdown_expansion_small_increase(self) -> None:
        """Test drawdown expansion with small increase."""
        analyzer = RobustnessAnalyzer()

        # Train: 10% DD, Valid: 12% DD
        # Expansion: (12 - 10) / 10 = 0.2 = 20%
        window = create_walk_forward_result(
            training_metrics=create_metrics(max_drawdown_pct=Decimal("10")),
            validation_metrics=create_metrics(max_drawdown_pct=Decimal("12")),
        )

        results = analyzer.analyze([window])
        
        expected_expansion = Decimal("20.0")
        assert abs(results[0].drawdown_expansion_pct - expected_expansion) < Decimal("0.1")

    def test_drawdown_expansion_large_increase(self) -> None:
        """Test drawdown expansion with large increase (fragile strategy)."""
        analyzer = RobustnessAnalyzer()

        # Train: 5% DD, Valid: 30% DD
        # Expansion: (30 - 5) / 5 = 5.0 = 500% (clamped to 100%)
        window = create_walk_forward_result(
            training_metrics=create_metrics(max_drawdown_pct=Decimal("5")),
            validation_metrics=create_metrics(max_drawdown_pct=Decimal("30")),
        )

        results = analyzer.analyze([window])
        
        # Large expansion indicates fragility (clamped to 100%)
        assert results[0].drawdown_expansion_pct == Decimal("100")

    def test_drawdown_expansion_decrease(self) -> None:
        """Test drawdown expansion with decrease (improved validation)."""
        analyzer = RobustnessAnalyzer()

        # Train: 15% DD, Valid: 10% DD
        # Expansion: (10 - 15) / 15 = -0.33 (clamped to 0%)
        window = create_walk_forward_result(
            training_metrics=create_metrics(max_drawdown_pct=Decimal("15")),
            validation_metrics=create_metrics(max_drawdown_pct=Decimal("10")),
        )

        results = analyzer.analyze([window])
        
        # Negative expansion clamped to 0
        assert results[0].drawdown_expansion_pct == Decimal("0")


class TestOOSConsistency:
    """Test out-of-sample consistency scoring."""

    def test_oos_consistency_all_passing(self) -> None:
        """Test OOS consistency with all windows passing."""
        analyzer = RobustnessAnalyzer()

        # All windows pass: return > 0, sharpe > 0, dd < 25%
        windows = [
            create_walk_forward_result(
                window_number=i,
                validation_metrics=create_metrics(
                    return_pct=Decimal("10"),
                    sharpe_ratio=Decimal("1.5"),
                    max_drawdown_pct=Decimal("10"),
                ),
            )
            for i in range(5)
        ]

        results = analyzer.analyze(windows)
        
        # 100% consistency
        assert results[0].oos_consistency_score == Decimal("100")

    def test_oos_consistency_partial_passing(self) -> None:
        """Test OOS consistency with some windows failing."""
        analyzer = RobustnessAnalyzer()

        # 3 passing, 2 failing windows
        windows = [
            # Passing
            create_walk_forward_result(
                window_number=0,
                validation_metrics=create_metrics(
                    return_pct=Decimal("10"),
                    sharpe_ratio=Decimal("1.5"),
                    max_drawdown_pct=Decimal("10"),
                ),
            ),
            # Passing
            create_walk_forward_result(
                window_number=1,
                validation_metrics=create_metrics(
                    return_pct=Decimal("5"),
                    sharpe_ratio=Decimal("1.0"),
                    max_drawdown_pct=Decimal("15"),
                ),
            ),
            # Passing
            create_walk_forward_result(
                window_number=2,
                validation_metrics=create_metrics(
                    return_pct=Decimal("8"),
                    sharpe_ratio=Decimal("1.2"),
                    max_drawdown_pct=Decimal("12"),
                ),
            ),
            # Failing: negative return
            create_walk_forward_result(
                window_number=3,
                validation_metrics=create_metrics(
                    return_pct=Decimal("-5"),
                    sharpe_ratio=Decimal("0.5"),
                    max_drawdown_pct=Decimal("20"),
                ),
            ),
            # Failing: high drawdown
            create_walk_forward_result(
                window_number=4,
                validation_metrics=create_metrics(
                    return_pct=Decimal("3"),
                    sharpe_ratio=Decimal("0.8"),
                    max_drawdown_pct=Decimal("30"),
                ),
            ),
        ]

        results = analyzer.analyze(windows)
        
        # 3/5 = 60% consistency
        assert results[0].oos_consistency_score == Decimal("60")

    def test_oos_consistency_all_failing(self) -> None:
        """Test OOS consistency with all windows failing."""
        analyzer = RobustnessAnalyzer()

        # All windows fail
        windows = [
            create_walk_forward_result(
                window_number=i,
                validation_metrics=create_metrics(
                    return_pct=Decimal("-10"),
                    sharpe_ratio=Decimal("-0.5"),
                    max_drawdown_pct=Decimal("30"),
                ),
            )
            for i in range(3)
        ]

        results = analyzer.analyze(windows)
        
        # 0% consistency
        assert results[0].oos_consistency_score == Decimal("0")


class TestParameterStability:
    """Test parameter stability scoring."""

    def test_parameter_stability_all_same(self) -> None:
        """Test parameter stability with same params across all windows."""
        analyzer = RobustnessAnalyzer()

        # All windows use same parameters
        same_params = {"threshold": Decimal("1.0")}
        windows = [
            create_walk_forward_result(
                window_number=i,
                best_training_params=same_params,
            )
            for i in range(5)
        ]

        results = analyzer.analyze(windows)
        
        # 100% stability
        assert results[0].parameter_stability_score == Decimal("100")

    def test_parameter_stability_varying(self) -> None:
        """Test parameter stability with varying parameters."""
        analyzer = RobustnessAnalyzer()

        # Different parameters across windows
        windows = [
            create_walk_forward_result(
                window_number=0,
                best_training_params={"threshold": Decimal("1.0")},
            ),
            create_walk_forward_result(
                window_number=1,
                best_training_params={"threshold": Decimal("1.0")},
            ),
            create_walk_forward_result(
                window_number=2,
                best_training_params={"threshold": Decimal("2.0")},
            ),
            create_walk_forward_result(
                window_number=3,
                best_training_params={"threshold": Decimal("1.5")},
            ),
        ]

        results = analyzer.analyze(windows)
        
        # Most common params appear 2/4 = 50% of time
        assert results[0].parameter_stability_score == Decimal("50")


class TestStabilityScore:
    """Test composite stability score calculation."""

    def test_stability_score_stable_strategy(self) -> None:
        """Test stability score for stable strategy."""
        analyzer = RobustnessAnalyzer()

        # Stable strategy: good OOS, low decay, low expansion
        windows = [
            create_walk_forward_result(
                window_number=i,
                best_training_params={"threshold": Decimal("1.0")},
                training_metrics=create_metrics(
                    return_pct=Decimal("12"),
                    sharpe_ratio=Decimal("2.0"),
                    max_drawdown_pct=Decimal("10"),
                ),
                validation_metrics=create_metrics(
                    return_pct=Decimal("10"),
                    sharpe_ratio=Decimal("1.8"),
                    max_drawdown_pct=Decimal("11"),
                ),
            )
            for i in range(5)
        ]

        results = analyzer.analyze(windows)
        
        # Should have high stability score
        assert results[0].stability_score > Decimal("80")

    def test_stability_score_overfit_strategy(self) -> None:
        """Test stability score for overfit strategy."""
        analyzer = RobustnessAnalyzer()

        # Overfit: great training, poor validation
        windows = [
            create_walk_forward_result(
                window_number=i,
                best_training_params={"threshold": Decimal(str(i))},  # Varying params
                training_metrics=create_metrics(
                    return_pct=Decimal("30"),
                    sharpe_ratio=Decimal("3.0"),
                    max_drawdown_pct=Decimal("5"),
                ),
                validation_metrics=create_metrics(
                    return_pct=Decimal("-5"),
                    sharpe_ratio=Decimal("0.2"),
                    max_drawdown_pct=Decimal("30"),
                ),
            )
            for i in range(5)
        ]

        results = analyzer.analyze(windows)
        
        # Should have low stability score
        assert results[0].stability_score < Decimal("40")


class TestPassThreshold:
    """Test pass/fail threshold determination."""

    def test_pass_threshold_approved_strategy(self) -> None:
        """Test that robust strategy passes threshold."""
        analyzer = RobustnessAnalyzer()

        # Robust strategy
        windows = [
            create_walk_forward_result(
                window_number=i,
                best_training_params={"threshold": Decimal("1.0")},
                training_metrics=create_metrics(
                    return_pct=Decimal("15"),
                    sharpe_ratio=Decimal("2.0"),
                    max_drawdown_pct=Decimal("10"),
                ),
                validation_metrics=create_metrics(
                    return_pct=Decimal("12"),
                    sharpe_ratio=Decimal("1.7"),
                    max_drawdown_pct=Decimal("12"),
                ),
            )
            for i in range(5)
        ]

        results = analyzer.analyze(windows)
        
        # Should pass threshold
        assert results[0].pass_threshold is True

    def test_pass_threshold_rejected_strategy(self) -> None:
        """Test that overfit strategy fails threshold."""
        analyzer = RobustnessAnalyzer()

        # Overfit strategy
        windows = [
            create_walk_forward_result(
                window_number=i,
                best_training_params={"threshold": Decimal(str(i))},
                training_metrics=create_metrics(
                    return_pct=Decimal("25"),
                    sharpe_ratio=Decimal("3.0"),
                    max_drawdown_pct=Decimal("8"),
                ),
                validation_metrics=create_metrics(
                    return_pct=Decimal("-10"),
                    sharpe_ratio=Decimal("-0.5"),
                    max_drawdown_pct=Decimal("35"),
                ),
            )
            for i in range(5)
        ]

        results = analyzer.analyze(windows)
        
        # Should fail threshold
        assert results[0].pass_threshold is False


class TestDeterminism:
    """Test deterministic behavior."""

    def test_deterministic_output(self) -> None:
        """Test that same input produces same output."""
        analyzer1 = RobustnessAnalyzer()
        analyzer2 = RobustnessAnalyzer()

        windows = [
            create_walk_forward_result(
                window_number=i,
                best_training_params={"threshold": Decimal("1.0")},
                training_metrics=create_metrics(
                    return_pct=Decimal("12"),
                    sharpe_ratio=Decimal("1.8"),
                ),
                validation_metrics=create_metrics(
                    return_pct=Decimal("10"),
                    sharpe_ratio=Decimal("1.5"),
                ),
            )
            for i in range(3)
        ]

        results1 = analyzer1.analyze(windows)
        results2 = analyzer2.analyze(windows)

        # Should produce identical results
        assert len(results1) == len(results2)
        
        for r1, r2 in zip(results1, results2):
            assert r1.stability_score == r2.stability_score
            assert r1.oos_consistency_score == r2.oos_consistency_score
            assert r1.parameter_stability_score == r2.parameter_stability_score
            assert r1.sharpe_decay_pct == r2.sharpe_decay_pct
            assert r1.drawdown_expansion_pct == r2.drawdown_expansion_pct
            assert r1.pass_threshold == r2.pass_threshold


class TestSortingAndRanking:
    """Test result sorting and ranking."""

    def test_results_sorted_by_stability(self) -> None:
        """Test that results are sorted by stability score."""
        analyzer = RobustnessAnalyzer()

        # Create windows with different stability characteristics
        stable_windows = [
            create_walk_forward_result(
                window_number=i,
                best_training_params={"threshold": Decimal("1.0")},
                training_metrics=create_metrics(sharpe_ratio=Decimal("2.0")),
                validation_metrics=create_metrics(sharpe_ratio=Decimal("1.8")),
            )
            for i in range(3)
        ]

        unstable_windows = [
            create_walk_forward_result(
                window_number=i + 3,
                best_training_params={"threshold": Decimal(str(i))},
                training_metrics=create_metrics(sharpe_ratio=Decimal("3.0")),
                validation_metrics=create_metrics(sharpe_ratio=Decimal("0.5")),
            )
            for i in range(3)
        ]

        all_windows = stable_windows + unstable_windows

        results = analyzer.analyze(all_windows)

        # Results should be sorted by stability (descending)
        for i in range(len(results) - 1):
            assert results[i].stability_score >= results[i + 1].stability_score


class TestEdgeCases:
    """Test edge cases and boundary conditions."""

    def test_single_window_edge_case(self) -> None:
        """Test with single walk-forward window."""
        analyzer = RobustnessAnalyzer()

        window = create_walk_forward_result()

        results = analyzer.analyze([window])

        # Should handle single window gracefully
        assert len(results) == 1
        assert results[0].parameter_stability_score == Decimal("100")

    def test_zero_drawdown_edge_case(self) -> None:
        """Test with zero training drawdown."""
        analyzer = RobustnessAnalyzer()

        window = create_walk_forward_result(
            training_metrics=create_metrics(max_drawdown_pct=Decimal("0")),
            validation_metrics=create_metrics(max_drawdown_pct=Decimal("5")),
        )

        results = analyzer.analyze([window])

        # Should handle zero drawdown without division by zero
        assert results[0].drawdown_expansion_pct >= Decimal("0")

    def test_decimal_precision_maintained(self) -> None:
        """Test that Decimal precision is maintained throughout."""
        analyzer = RobustnessAnalyzer()

        window = create_walk_forward_result(
            training_metrics=create_metrics(
                return_pct=Decimal("12.345"),
                sharpe_ratio=Decimal("1.876"),
            ),
            validation_metrics=create_metrics(
                return_pct=Decimal("10.123"),
                sharpe_ratio=Decimal("1.654"),
            ),
        )

        results = analyzer.analyze([window])

        # All scores should be Decimal type
        assert isinstance(results[0].stability_score, Decimal)
        assert isinstance(results[0].oos_consistency_score, Decimal)
        assert isinstance(results[0].parameter_stability_score, Decimal)
        assert isinstance(results[0].sharpe_decay_pct, Decimal)
        assert isinstance(results[0].drawdown_expansion_pct, Decimal)
