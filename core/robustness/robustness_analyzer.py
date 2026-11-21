"""
RobustnessAnalyzer - Pure analyzer for strategy robustness evaluation.

This module implements the RobustnessAnalyzer which evaluates walk-forward
optimization results to detect overfitting and assess strategy stability.

Classes:
    RobustnessAnalyzer: Pure robustness evaluation engine

Architectural rationale:
    - Pure functions (no side effects)
    - Deterministic calculations
    - No state mutation
    - Detects overfitting via train/validation comparison
"""

from collections import defaultdict
from decimal import Decimal
from typing import Any

from core.optimization.walk_forward_optimizer import WalkForwardResult
from core.robustness.robustness_result import RobustnessResult


class RobustnessAnalyzer:
    """
    Pure analyzer that evaluates walk-forward optimization results.

    Detects overfitting by comparing in-sample (training) versus
    out-of-sample (validation) performance across multiple time windows.

    Responsibilities:
        - Calculate Sharpe decay (training → validation)
        - Calculate drawdown expansion (training → validation)
        - Measure out-of-sample consistency
        - Assess parameter stability across windows
        - Compute composite stability score
        - Determine pass/fail threshold

    Does NOT:
        - Optimize parameters
        - Run backtests
        - Trade or execute
        - Mutate any state
        - Perform ML

    Example:
        >>> analyzer = RobustnessAnalyzer()
        >>> robustness_results = analyzer.analyze(walk_forward_results)
        >>>
        >>> # Filter approved strategies
        >>> approved = [r for r in robustness_results if r.pass_threshold]
        >>>
        >>> # Rank by stability
        >>> ranked = sorted(robustness_results, key=lambda r: r.stability_score, reverse=True)
    """

    def analyze(
        self,
        walk_forward_results: list[WalkForwardResult],
    ) -> list[RobustnessResult]:
        """
        Analyze walk-forward results for robustness.

        Groups results by parameter configuration, aggregates metrics
        across windows, and computes robustness scores.

        Args:
            walk_forward_results: List of walk-forward window results

        Returns:
            List of RobustnessResult sorted by stability_score (descending)

        Note:
            This is a pure function with no side effects. Same input
            always produces same output (deterministic).

        Example:
            >>> results = walk_forward_optimizer.run(snapshots, grid)
            >>> robustness = analyzer.analyze(results)
            >>>
            >>> for r in robustness:
            ...     if r.pass_threshold:
            ...         print(f"✅ {r.strategy_name}: {r.stability_score}")
        """
        if not walk_forward_results:
            return []

        # Group results by (strategy_name, parameters)
        grouped = self._group_by_parameters(walk_forward_results)

        # Calculate robustness for each parameter set
        total_windows = sum(len(w) for w in grouped.values())
        robustness_results = []
        for (strategy_name, param_key), windows in grouped.items():
            # Reconstruct parameters dict from key
            parameters = dict(param_key)

            # Calculate robustness metrics
            result = self._calculate_robustness(
                strategy_name=strategy_name,
                parameters=parameters,
                windows=windows,
                total_windows=total_windows,
            )
            robustness_results.append(result)

        # Sort by stability score (descending)
        robustness_results.sort(
            key=lambda r: r.stability_score,
            reverse=True,
        )

        return robustness_results

    def _group_by_parameters(
        self,
        walk_forward_results: list[WalkForwardResult],
    ) -> dict[tuple[str, tuple], list[WalkForwardResult]]:
        """
        Group walk-forward results by parameter configuration.

        Args:
            walk_forward_results: All walk-forward window results

        Returns:
            Dictionary mapping (strategy_name, params_tuple) to list of windows
        """
        grouped: dict[tuple[str, tuple], list[WalkForwardResult]] = defaultdict(list)

        for window in walk_forward_results:
            # Use first training result to get strategy name
            # All windows should have same strategy, but be defensive
            strategy_name = "unknown"

            # Convert parameters dict to sortable tuple for grouping
            param_items = tuple(sorted(window.best_training_params.items()))

            # Group by (strategy_name, parameters)
            key = (strategy_name, param_items)
            grouped[key].append(window)

        return grouped

    def _calculate_robustness(
        self,
        strategy_name: str,
        parameters: dict[str, Any],
        windows: list[WalkForwardResult],
        total_windows: int = 0,
    ) -> RobustnessResult:
        """
        Calculate robustness metrics for a parameter configuration.

        Args:
            strategy_name: Name of strategy
            parameters: Parameter configuration
            windows: Walk-forward windows where this config was best
            total_windows: Total windows across all parameter configs

        Returns:
            RobustnessResult with all metrics
        """
        # Calculate component scores
        sharpe_decay = self._calculate_sharpe_decay(windows)
        drawdown_expansion = self._calculate_drawdown_expansion(windows)
        oos_consistency = self._calculate_oos_consistency(windows)
        parameter_stability = self._calculate_parameter_stability(windows, parameters, total_windows)

        # Calculate composite stability score
        stability_score = self._calculate_stability_score(
            oos_consistency,
            parameter_stability,
            sharpe_decay,
            drawdown_expansion,
        )

        # Determine pass/fail
        pass_threshold = self._evaluate_pass_threshold(
            stability_score,
            oos_consistency,
            sharpe_decay,
        )

        return RobustnessResult(
            strategy_name=strategy_name,
            parameters=parameters,
            stability_score=stability_score,
            oos_consistency_score=oos_consistency,
            parameter_stability_score=parameter_stability,
            sharpe_decay_pct=sharpe_decay * Decimal("100"),
            drawdown_expansion_pct=drawdown_expansion * Decimal("100"),
            pass_threshold=pass_threshold,
        )

    def _calculate_sharpe_decay(
        self,
        windows: list[WalkForwardResult],
    ) -> Decimal:
        """
        Calculate average Sharpe decay from training to validation.

        Formula: (sharpe_train - sharpe_valid) / sharpe_train

        Args:
            windows: Walk-forward windows

        Returns:
            Average decay ratio (0-1, higher = more decay)
        """
        decays = []

        for window in windows:
            train_sharpe = window.training_metrics.sharpe_ratio
            valid_sharpe = window.validation_metrics.sharpe_ratio

            # Skip if either is None
            if train_sharpe is None or valid_sharpe is None:
                continue

            # If training Sharpe <= 0, decay is 1 (total degradation)
            if train_sharpe <= 0:
                decays.append(Decimal("1"))
                continue

            # Calculate decay
            decay = (train_sharpe - valid_sharpe) / train_sharpe

            # Clamp to [0, 1]
            decay = max(Decimal("0"), min(Decimal("1"), decay))
            decays.append(decay)

        # Return average, or 1 if no valid windows
        if not decays:
            return Decimal("1")

        return sum(decays, Decimal("0")) / Decimal(len(decays))

    def _calculate_drawdown_expansion(
        self,
        windows: list[WalkForwardResult],
    ) -> Decimal:
        """
        Calculate average drawdown expansion from training to validation.

        Formula: (dd_valid - dd_train) / max(dd_train, epsilon)

        Args:
            windows: Walk-forward windows

        Returns:
            Average expansion ratio (0-1+, higher = more expansion)
        """
        expansions = []
        epsilon = Decimal("0.01")  # Prevent division by zero

        for window in windows:
            train_dd = window.training_metrics.max_drawdown_pct
            valid_dd = window.validation_metrics.max_drawdown_pct

            # Calculate expansion
            denominator = max(train_dd, epsilon)
            expansion = (valid_dd - train_dd) / denominator

            # Clamp to [0, 1]
            expansion = max(Decimal("0"), min(Decimal("1"), expansion))
            expansions.append(expansion)

        # Return average, or 1 if no windows
        if not expansions:
            return Decimal("1")

        return sum(expansions, Decimal("0")) / Decimal(len(expansions))

    def _calculate_oos_consistency(
        self,
        windows: list[WalkForwardResult],
    ) -> Decimal:
        """
        Calculate out-of-sample consistency score.

        A window "passes" if validation metrics meet:
        - return_pct > 0
        - sharpe_ratio > 0 (if not None)
        - max_drawdown_pct < 25

        Args:
            windows: Walk-forward windows

        Returns:
            Consistency score (0-100, % of passing windows)
        """
        if not windows:
            return Decimal("0")

        passing_windows = 0

        for window in windows:
            metrics = window.validation_metrics

            # Check criteria
            passes = True

            # Must have positive return
            if metrics.return_pct <= 0:
                passes = False

            # Must have positive Sharpe (if available)
            if metrics.sharpe_ratio is not None and metrics.sharpe_ratio <= 0:
                passes = False

            # Must have acceptable drawdown
            if metrics.max_drawdown_pct >= Decimal("25"):
                passes = False

            if passes:
                passing_windows += 1

        # Calculate percentage
        consistency = (Decimal(passing_windows) / Decimal(len(windows))) * Decimal("100")

        return consistency

    def _calculate_parameter_stability(
        self,
        windows: list[WalkForwardResult],
        parameters: dict[str, Any],
        total_windows: int = 0,
    ) -> Decimal:
        """
        Calculate parameter stability across windows.

        Measures how often the given parameters were chosen as best across
        ALL optimization windows. A score of 50 means these params won in
        50% of all windows.

        Args:
            windows: Walk-forward windows where this config was best
            parameters: Parameter configuration to check
            total_windows: Total windows across all configurations

        Returns:
            Stability score (0-100, % of all windows with these parameters)
        """
        if not windows:
            return Decimal("0")

        denominator = total_windows if total_windows > 0 else len(windows)

        # All windows in this group matched by construction
        stability = (Decimal(len(windows)) / Decimal(denominator)) * Decimal("100")

        return stability

    def _calculate_stability_score(
        self,
        oos_consistency: Decimal,
        parameter_stability: Decimal,
        sharpe_decay: Decimal,
        drawdown_expansion: Decimal,
    ) -> Decimal:
        """
        Calculate composite stability score.

        Weights:
        - OOS consistency: 35%
        - Parameter stability: 25%
        - Sharpe preservation: 25%
        - Drawdown control: 15%

        Args:
            oos_consistency: OOS consistency score (0-100)
            parameter_stability: Parameter stability score (0-100)
            sharpe_decay: Sharpe decay ratio (0-1)
            drawdown_expansion: Drawdown expansion ratio (0-1)

        Returns:
            Stability score (0-100)
        """
        # Convert decay/expansion to preservation scores (0-100)
        sharpe_preservation = (Decimal("1") - sharpe_decay) * Decimal("100")
        drawdown_control = (Decimal("1") - drawdown_expansion) * Decimal("100")

        # Weighted average
        stability_score = (
            oos_consistency * Decimal("0.35") +
            parameter_stability * Decimal("0.25") +
            sharpe_preservation * Decimal("0.25") +
            drawdown_control * Decimal("0.15")
        )

        # Clamp to [0, 100]
        stability_score = max(Decimal("0"), min(Decimal("100"), stability_score))

        return stability_score

    def _evaluate_pass_threshold(
        self,
        stability_score: Decimal,
        oos_consistency: Decimal,
        sharpe_decay: Decimal,
    ) -> bool:
        """
        Determine if strategy passes robustness threshold.

        Criteria:
        - stability_score >= 65
        - oos_consistency_score >= 60
        - sharpe_decay_avg <= 0.5

        Args:
            stability_score: Overall stability score (0-100)
            oos_consistency: OOS consistency score (0-100)
            sharpe_decay: Average Sharpe decay ratio (0-1)

        Returns:
            True if strategy passes all criteria
        """
        return (
            stability_score >= Decimal("65") and
            oos_consistency >= Decimal("60") and
            sharpe_decay <= Decimal("0.5")
        )
