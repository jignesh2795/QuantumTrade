"""
StressTester - Deterministic stress testing engine.

This module implements stress testing by transforming equity curves
and recalculating performance metrics under adverse conditions.

Classes:
    StressTester: Stress scenario simulator

Architectural rationale:
    - Pure equity curve transformation
    - No re-execution of strategies
    - Deterministic simulation
    - Reuses PerformanceMetrics
"""

from decimal import Decimal

from core.analytics.metrics_result import MetricsResult
from core.analytics.performance_metrics import calculate_metrics
from core.backtest.backtest_result import BacktestResult
from core.position.position import Position
from core.robustness.stress import StressConfig, StressResult, StressScenario
from core.wallet.wallet import Wallet


class StressTester:
    """
    Deterministic stress testing engine.

    Simulates adverse market conditions by transforming equity curves
    without re-running strategies or execution engines.

    Approach:
        1. Transform equity curve based on stress scenario
        2. Recalculate metrics using PerformanceMetrics
        3. Compare to baseline

    Does NOT:
        - Re-run strategies
        - Re-execute orders
        - Use randomness
        - Mutate inputs

    Example:
        >>> tester = StressTester()
        >>> config = StressConfig(gap_pct=Decimal("10"))
        >>> results = tester.apply(backtest_result, config)
        >>>
        >>> for result in results:
        ...     print(f"{result.scenario.value}: {result.delta_return_pct}%")
    """

    def apply(
        self,
        backtest_result: BacktestResult,
        config: StressConfig,
    ) -> list[StressResult]:
        """
        Apply all stress scenarios to backtest result.

        Args:
            backtest_result: Baseline backtest result
            config: Stress test configuration

        Returns:
            List of StressResult for each scenario

        Note:
            This is deterministic. Same inputs produce same outputs.

        Example:
            >>> result = backtest_runner.run(snapshots)
            >>> config = StressConfig()
            >>> stress_results = tester.apply(result, config)
        """
        # Calculate baseline metrics
        baseline_metrics = calculate_metrics(backtest_result)

        results: list[StressResult] = []

        # Apply each stress scenario
        scenarios = [
            StressScenario.PRICE_GAP_DOWN,
            StressScenario.HIGH_VOLATILITY,
            StressScenario.LOW_LIQUIDITY,
            StressScenario.FEE_SPIKE,
        ]

        for scenario in scenarios:
            stress_result = self._apply_scenario(
                backtest_result,
                scenario,
                config,
                baseline_metrics,
            )
            results.append(stress_result)

        return results

    def _apply_scenario(
        self,
        backtest_result: BacktestResult,
        scenario: StressScenario,
        config: StressConfig,
        baseline_metrics: MetricsResult,
    ) -> StressResult:
        """
        Apply single stress scenario.

        Args:
            backtest_result: Baseline result
            scenario: Stress scenario to apply
            config: Stress configuration
            baseline_metrics: Baseline performance metrics

        Returns:
            StressResult for this scenario
        """
        # Transform equity curve based on scenario
        stressed_equity = self._transform_equity_curve(
            backtest_result.equity_curve,
            scenario,
            config,
        )

        # Create stressed backtest result
        stressed_result = self._create_stressed_result(
            backtest_result,
            stressed_equity,
        )

        # Recalculate metrics
        stressed_metrics = calculate_metrics(stressed_result)

        # Calculate deltas
        delta_return = stressed_metrics.return_pct - baseline_metrics.return_pct
        delta_drawdown = stressed_metrics.max_drawdown_pct - baseline_metrics.max_drawdown_pct

        return StressResult(
            scenario=scenario,
            stressed_metrics=stressed_metrics,
            delta_return_pct=delta_return,
            delta_drawdown_pct=delta_drawdown,
        )

    def _transform_equity_curve(
        self,
        equity_curve: list[Decimal],
        scenario: StressScenario,
        config: StressConfig,
    ) -> list[Decimal]:
        """
        Transform equity curve for stress scenario.

        Args:
            equity_curve: Original equity curve
            scenario: Stress scenario
            config: Stress configuration

        Returns:
            Transformed equity curve
        """
        if scenario == StressScenario.PRICE_GAP_DOWN:
            return self._apply_gap_down(equity_curve, config.gap_pct)
        elif scenario == StressScenario.PRICE_GAP_UP:
            return self._apply_gap_up(equity_curve, config.gap_pct)
        elif scenario == StressScenario.HIGH_VOLATILITY:
            return self._apply_high_volatility(equity_curve, config.volatility_multiplier)
        elif scenario == StressScenario.LOW_LIQUIDITY:
            return self._apply_low_liquidity(equity_curve, config.liquidity_impact_pct)
        elif scenario == StressScenario.FEE_SPIKE:
            return self._apply_fee_spike(equity_curve, config.fee_multiplier)
        else:
            return equity_curve.copy()

    def _apply_gap_down(
        self,
        equity_curve: list[Decimal],
        gap_pct: Decimal,
    ) -> list[Decimal]:
        """
        Simulate sudden downward price gap.

        Reduces equity by gap percentage at midpoint.

        Args:
            equity_curve: Original equity
            gap_pct: Gap percentage

        Returns:
            Transformed equity curve
        """
        if not equity_curve:
            return []

        stressed = equity_curve.copy()
        midpoint = len(stressed) // 2

        # Apply gap at midpoint
        gap_factor = Decimal("1") - (gap_pct / Decimal("100"))

        for i in range(midpoint, len(stressed)):
            stressed[i] = stressed[i] * gap_factor

        return stressed

    def _apply_gap_up(
        self,
        equity_curve: list[Decimal],
        gap_pct: Decimal,
    ) -> list[Decimal]:
        """
        Simulate sudden upward price gap.

        Args:
            equity_curve: Original equity
            gap_pct: Gap percentage

        Returns:
            Transformed equity curve
        """
        if not equity_curve:
            return []

        stressed = equity_curve.copy()
        midpoint = len(stressed) // 2

        # Apply gap at midpoint
        gap_factor = Decimal("1") + (gap_pct / Decimal("100"))

        for i in range(midpoint, len(stressed)):
            stressed[i] = stressed[i] * gap_factor

        return stressed

    def _apply_high_volatility(
        self,
        equity_curve: list[Decimal],
        multiplier: Decimal,
    ) -> list[Decimal]:
        """
        Simulate increased volatility.

        Amplifies equity changes from mean.

        Args:
            equity_curve: Original equity
            multiplier: Volatility multiplier

        Returns:
            Transformed equity curve
        """
        if len(equity_curve) < 2:
            return equity_curve.copy()

        # Calculate mean
        mean = sum(equity_curve, Decimal("0")) / Decimal(len(equity_curve))

        # Amplify deviations from mean
        stressed = []
        for equity in equity_curve:
            deviation = equity - mean
            amplified_deviation = deviation * multiplier
            stressed_value = mean + amplified_deviation
            
            # Don't allow negative equity
            stressed_value = max(Decimal("0"), stressed_value)
            stressed.append(stressed_value)

        return stressed

    def _apply_low_liquidity(
        self,
        equity_curve: list[Decimal],
        impact_pct: Decimal,
    ) -> list[Decimal]:
        """
        Simulate low liquidity (slippage on trades).

        Reduces positive changes, amplifies negative changes.

        Args:
            equity_curve: Original equity
            impact_pct: Slippage percentage

        Returns:
            Transformed equity curve
        """
        if len(equity_curve) < 2:
            return equity_curve.copy()

        stressed = [equity_curve[0]]
        
        for i in range(1, len(equity_curve)):
            change = equity_curve[i] - equity_curve[i - 1]
            
            # Apply slippage
            if change > 0:
                # Reduce gains
                slippage = change * (impact_pct / Decimal("100"))
                new_equity = equity_curve[i] - slippage
            else:
                # Amplify losses
                slippage = abs(change) * (impact_pct / Decimal("100"))
                new_equity = equity_curve[i] - slippage
            
            # Don't allow negative equity
            new_equity = max(Decimal("0"), new_equity)
            stressed.append(new_equity)

        return stressed

    def _apply_fee_spike(
        self,
        equity_curve: list[Decimal],
        multiplier: Decimal,
    ) -> list[Decimal]:
        """
        Simulate fee spike.

        Reduces equity at each trade (change point) by fee multiple.

        Args:
            equity_curve: Original equity
            multiplier: Fee multiplier

        Returns:
            Transformed equity curve
        """
        if len(equity_curve) < 2:
            return equity_curve.copy()

        # Estimate base fee as small percentage
        base_fee_pct = Decimal("0.1")  # 0.1%
        fee_pct = base_fee_pct * multiplier

        stressed = [equity_curve[0]]

        for i in range(1, len(equity_curve)):
            # If equity changed, assume a trade occurred
            if equity_curve[i] != equity_curve[i - 1]:
                # Apply fee
                fee = equity_curve[i] * (fee_pct / Decimal("100"))
                new_equity = equity_curve[i] - fee
                
                # Don't allow negative equity
                new_equity = max(Decimal("0"), new_equity)
                stressed.append(new_equity)
            else:
                # No trade, no fee
                stressed.append(equity_curve[i])

        return stressed

    def _create_stressed_result(
        self,
        original_result: BacktestResult,
        stressed_equity: list[Decimal],
    ) -> BacktestResult:
        """
        Create BacktestResult with stressed equity curve.

        Args:
            original_result: Original backtest result
            stressed_equity: Stressed equity curve

        Returns:
            New BacktestResult with stressed equity
        """
        # Calculate new end balance and PnL
        start_balance = original_result.start_balance
        end_balance = stressed_equity[-1] if stressed_equity else start_balance
        total_pnl = end_balance - start_balance
        return_pct = (total_pnl / start_balance) * Decimal("100") if start_balance > 0 else Decimal("0")

        # Create new wallet with stressed balance
        stressed_wallet = Wallet(balance=end_balance)

        return BacktestResult(
            start_balance=start_balance,
            end_balance=end_balance,
            total_pnl=total_pnl,
            return_pct=return_pct,
            trades=original_result.trades,
            equity_curve=stressed_equity,
            positions=original_result.positions.copy(),
            wallet=stressed_wallet,
        )
