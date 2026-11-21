"""
Enhanced RobustnessAnalyzer - Complete robustness evaluation.

This module provides end-to-end robustness analysis including
regime classification, stress testing, and comprehensive scoring.

Classes:
    EnhancedRobustnessAnalyzer: Complete robustness evaluator

Architectural rationale:
    - Pure analytics (no trading/optimization)
    - Integrates regime and stress analysis
    - Deterministic evaluation
    - Reuses existing components
"""

from decimal import Decimal

from core.analytics.metrics_result import MetricsResult
from core.analytics.performance_metrics import calculate_metrics
from core.backtest.backtest_result import BacktestResult
from core.contracts.market_snapshot import MarketSnapshot
from core.robustness.regime import MarketRegime
from core.robustness.regime_analyzer import RegimeAnalyzer
from core.robustness.robustness_score import RobustnessReport, RobustnessScore
from core.robustness.stress import StressConfig
from core.robustness.stress_tester import StressTester
from core.wallet.wallet import Wallet


class EnhancedRobustnessAnalyzer:
    """
    Complete robustness evaluation engine.

    Combines regime analysis, stress testing, and robustness scoring
    to provide comprehensive strategy evaluation.

    Workflow:
        1. Classify market regimes
        2. Calculate regime-specific performance
        3. Apply stress tests
        4. Compute robustness scores
        5. Generate comprehensive report

    Example:
        >>> analyzer = EnhancedRobustnessAnalyzer()
        >>> report = analyzer.analyze(
        ...     snapshots=historical_data,
        ...     backtest_result=result,
        ...     regime_window=50,
        ...     stress_config=StressConfig(),
        ... )
        >>>
        >>> if report.score.overall_score > 70:
        ...     print("Strategy is production-ready")
    """

    def __init__(self):
        """Initialize enhanced robustness analyzer."""
        self.regime_analyzer = RegimeAnalyzer()
        self.stress_tester = StressTester()

    def analyze(
        self,
        snapshots: list[MarketSnapshot],
        backtest_result: BacktestResult,
        regime_window: int = 50,
        stress_config: StressConfig | None = None,
    ) -> RobustnessReport:
        """
        Perform complete robustness analysis.

        Args:
            snapshots: Historical market snapshots
            backtest_result: Baseline backtest result
            regime_window: Window size for regime classification
            stress_config: Stress test configuration

        Returns:
            RobustnessReport with complete analysis

        Note:
            This is deterministic. Same inputs produce same outputs.

        Example:
            >>> snapshots = load_data()
            >>> result = backtest_runner.run(snapshots)
            >>> report = analyzer.analyze(snapshots, result)
            >>> print(f"Overall Score: {report.score.overall_score}")
        """
        if stress_config is None:
            stress_config = StressConfig()

        # Calculate base metrics
        base_metrics = calculate_metrics(backtest_result)

        # Classify regimes
        regimes = self.regime_analyzer.analyze(snapshots, regime_window)

        # Calculate regime-specific performance
        regime_breakdown = self._calculate_regime_performance(
            snapshots,
            backtest_result,
            regimes,
        )

        # Apply stress tests
        stress_results = self.stress_tester.apply(backtest_result, stress_config)

        # Calculate robustness scores
        score = self._calculate_robustness_score(
            base_metrics,
            regime_breakdown,
            stress_results,
        )

        return RobustnessReport(
            base_metrics=base_metrics,
            regime_breakdown=regime_breakdown,
            stress_results=stress_results,
            score=score,
        )

    def _calculate_regime_performance(
        self,
        snapshots: list[MarketSnapshot],
        backtest_result: BacktestResult,
        regimes: list,
    ) -> dict[MarketRegime, MetricsResult]:
        """
        Calculate performance metrics for each regime.

        Args:
            snapshots: Market snapshots
            backtest_result: Backtest result
            regimes: Detected regimes

        Returns:
            Dictionary mapping regime to metrics
        """
        regime_breakdown: dict[MarketRegime, MetricsResult] = {}

        # Group equity curve segments by regime
        for regime_result in regimes:
            regime = regime_result.regime

            # Extract equity curve segment for this regime
            start_idx = regime_result.start_index
            end_idx = min(regime_result.end_index, len(backtest_result.equity_curve))

            if start_idx >= end_idx or end_idx > len(backtest_result.equity_curve):
                continue

            regime_equity = backtest_result.equity_curve[start_idx:end_idx]

            if not regime_equity:
                continue

            # Create mini backtest result for this regime
            regime_start_balance = regime_equity[0]
            regime_end_balance = regime_equity[-1]
            regime_pnl = regime_end_balance - regime_start_balance
            regime_return = (
                (regime_pnl / regime_start_balance) * Decimal("100")
                if regime_start_balance > 0
                else Decimal("0")
            )

            regime_wallet = Wallet(balance=regime_end_balance)

            regime_backtest = BacktestResult(
                start_balance=regime_start_balance,
                end_balance=regime_end_balance,
                total_pnl=regime_pnl,
                return_pct=regime_return,
                trades=backtest_result.trades,  # Approximate
                equity_curve=regime_equity,
                positions=backtest_result.positions.copy(),
                wallet=regime_wallet,
            )

            # Calculate metrics for this regime
            regime_metrics = calculate_metrics(regime_backtest)

            # Store or aggregate if regime already exists
            if regime not in regime_breakdown:
                regime_breakdown[regime] = regime_metrics
            else:
                # Average with existing metrics (simple approach)
                existing = regime_breakdown[regime]
                regime_breakdown[regime] = self._average_metrics(
                    existing,
                    regime_metrics,
                )

        return regime_breakdown

    def _average_metrics(
        self,
        metrics1: MetricsResult,
        metrics2: MetricsResult,
    ) -> MetricsResult:
        """
        Average two MetricsResult objects.

        Args:
            metrics1: First metrics
            metrics2: Second metrics

        Returns:
            Averaged metrics
        """
        # Simple averaging of key metrics
        avg_return = (metrics1.return_pct + metrics2.return_pct) / Decimal("2")
        avg_drawdown = (metrics1.max_drawdown_pct + metrics2.max_drawdown_pct) / Decimal("2")

        avg_sharpe = None
        if metrics1.sharpe_ratio is not None and metrics2.sharpe_ratio is not None:
            avg_sharpe = (metrics1.sharpe_ratio + metrics2.sharpe_ratio) / Decimal("2")

        # Combine equity curves
        combined_equity = metrics1.equity_curve + metrics2.equity_curve

        return MetricsResult(
            start_balance=metrics1.start_balance,
            end_balance=metrics2.end_balance,
            total_pnl=metrics1.total_pnl + metrics2.total_pnl,
            return_pct=avg_return,
            max_drawdown_pct=avg_drawdown,
            max_drawdown_abs=(metrics1.max_drawdown_abs + metrics2.max_drawdown_abs) / Decimal("2"),
            win_rate_pct=(metrics1.win_rate_pct + metrics2.win_rate_pct) / Decimal("2"),
            loss_rate_pct=(metrics1.loss_rate_pct + metrics2.loss_rate_pct) / Decimal("2"),
            avg_win=(metrics1.avg_win + metrics2.avg_win) / Decimal("2"),
            avg_loss=(metrics1.avg_loss + metrics2.avg_loss) / Decimal("2"),
            profit_factor=(metrics1.profit_factor + metrics2.profit_factor) / Decimal("2"),
            sharpe_ratio=avg_sharpe,
            trades=metrics1.trades + metrics2.trades,
            equity_curve=combined_equity,
        )

    def _calculate_robustness_score(
        self,
        base_metrics: MetricsResult,
        regime_breakdown: dict[MarketRegime, MetricsResult],
        stress_results: list,
    ) -> RobustnessScore:
        """
        Calculate comprehensive robustness scores.

        Args:
            base_metrics: Baseline metrics
            regime_breakdown: Performance by regime
            stress_results: Stress test results

        Returns:
            RobustnessScore
        """
        # Calculate regime consistency
        regime_consistency = self._calculate_regime_consistency(
            base_metrics,
            regime_breakdown,
        )

        # Calculate stress resilience
        stress_resilience = self._calculate_stress_resilience(
            base_metrics,
            stress_results,
        )

        # Calculate drawdown stability
        drawdown_stability = self._calculate_drawdown_stability(
            base_metrics,
            regime_breakdown,
            stress_results,
        )

        # Calculate overall score (weighted average)
        overall_score = (
            regime_consistency * Decimal("0.4") +
            stress_resilience * Decimal("0.35") +
            drawdown_stability * Decimal("0.25")
        )

        return RobustnessScore(
            regime_consistency=regime_consistency,
            stress_resilience=stress_resilience,
            drawdown_stability=drawdown_stability,
            overall_score=overall_score,
        )

    def _calculate_regime_consistency(
        self,
        base_metrics: MetricsResult,
        regime_breakdown: dict[MarketRegime, MetricsResult],
    ) -> Decimal:
        """
        Calculate regime consistency score.

        Measures how stable performance is across different regimes.

        Args:
            base_metrics: Baseline metrics
            regime_breakdown: Performance by regime

        Returns:
            Consistency score (0-100)
        """
        if not regime_breakdown:
            return Decimal("50")  # Neutral if no regime data

        # Calculate return variance across regimes
        returns = [metrics.return_pct for metrics in regime_breakdown.values()]

        if not returns:
            return Decimal("50")

        # Calculate coefficient of variation
        mean_return = sum(returns, Decimal("0")) / Decimal(len(returns))

        if mean_return == 0:
            return Decimal("50")

        variance = sum(
            (ret - mean_return) ** 2 for ret in returns
        ) / Decimal(len(returns))

        std_dev = variance.sqrt()
        cv = std_dev / abs(mean_return)

        # Lower CV = higher consistency
        # Convert to 0-100 scale (inverse relationship)
        consistency = max(Decimal("0"), Decimal("100") - (cv * Decimal("50")))
        consistency = min(Decimal("100"), consistency)

        return consistency

    def _calculate_stress_resilience(
        self,
        base_metrics: MetricsResult,
        stress_results: list,
    ) -> Decimal:
        """
        Calculate stress resilience score.

        Measures how well strategy holds up under stress.

        Args:
            base_metrics: Baseline metrics
            stress_results: Stress test results

        Returns:
            Resilience score (0-100)
        """
        if not stress_results:
            return Decimal("50")

        # Calculate average return degradation
        avg_degradation = sum(
            abs(result.delta_return_pct) for result in stress_results
        ) / Decimal(len(stress_results))

        # Convert to resilience score (inverse)
        # Lower degradation = higher resilience
        resilience = max(Decimal("0"), Decimal("100") - avg_degradation)
        resilience = min(Decimal("100"), resilience)

        return resilience

    def _calculate_drawdown_stability(
        self,
        base_metrics: MetricsResult,
        regime_breakdown: dict[MarketRegime, MetricsResult],
        stress_results: list,
    ) -> Decimal:
        """
        Calculate drawdown stability score.

        Measures consistency of max drawdown across conditions.

        Args:
            base_metrics: Baseline metrics
            regime_breakdown: Performance by regime
            stress_results: Stress test results

        Returns:
            Stability score (0-100)
        """
        # Collect all drawdowns
        drawdowns = [base_metrics.max_drawdown_pct]

        # Add regime drawdowns
        for metrics in regime_breakdown.values():
            drawdowns.append(metrics.max_drawdown_pct)

        # Add stressed drawdowns
        for result in stress_results:
            drawdowns.append(result.stressed_metrics.max_drawdown_pct)

        if len(drawdowns) < 2:
            return Decimal("50")

        # Calculate variance
        mean_dd = sum(drawdowns, Decimal("0")) / Decimal(len(drawdowns))

        if mean_dd == 0:
            return Decimal("100")  # Perfect stability (no drawdowns)

        variance = sum(
            (dd - mean_dd) ** 2 for dd in drawdowns
        ) / Decimal(len(drawdowns))

        std_dev = variance.sqrt()
        cv = std_dev / mean_dd

        # Lower CV = higher stability
        stability = max(Decimal("0"), Decimal("100") - (cv * Decimal("50")))
        stability = min(Decimal("100"), stability)

        return stability
