"""
overfitting_detector.py — Strategy overfitting detection.

Analyses walk-forward results and in-sample vs out-of-sample comparisons
to flag overfitting. Uses multiple independent tests so a strategy must
pass several checks, not just one.

Detection Tests:
  1. Sharpe Decay Test:  out-of-sample Sharpe < 50% of in-sample Sharpe.
  2. Return Degradation: val return << train return (by configurable threshold).
  3. Consistency Test:   fewer than 50% of val windows are profitable.
  4. Parameter Instability: best params change significantly across windows.
  5. Equity Curve Flatness: strategy makes no meaningful return in practice.

Classes:
    OverfittingConfig: Detection thresholds.
    OverfittingFlag: Single detected issue.
    OverfittingReport: Full overfitting analysis.
    OverfittingDetector: Main detector.

Usage:
    from modules.backtesting.overfitting_detector import OverfittingDetector

    detector = OverfittingDetector()
    report = detector.analyse(walk_forward_result)
    print(report.summary())
    if report.is_overfit:
        print("WARNING: Strategy shows overfitting signs")
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from typing import Any

from modules.backtesting.walk_forward import WalkForwardResult, WindowResult


# ── Config ─────────────────────────────────────────────────────────────────────

@dataclass
class OverfittingConfig:
    """
    Thresholds for overfitting detection tests.

    Attributes:
        max_sharpe_decay_pct: Max allowed % drop in Sharpe (train→val).
                              If train Sharpe=1.0 and val Sharpe=0.4, decay=60%.
                              Default: 60%.
        max_return_degradation_pct: Max allowed % drop in return (train→val).
                              Default: 80%.
        min_consistency: Min fraction of val windows that must be profitable.
                              Default: 0.50 (50%).
        max_param_instability: Max allowed parameter variation across windows
                              (coefficient of variation). Default: 0.50.
        min_meaningful_return: Minimum absolute return % to not be "flat".
                              Default: 0.5%.
        severe_threshold: Number of failed tests to call strategy "severely overfit".
                              Default: 3.
    """
    max_sharpe_decay_pct: float = 60.0
    max_return_degradation_pct: float = 80.0
    min_consistency: float = 0.50
    max_param_instability: float = 0.50
    min_meaningful_return: float = 0.50
    severe_threshold: int = 3


# ── Flag ───────────────────────────────────────────────────────────────────────

class OverfittingTest(Enum):
    SHARPE_DECAY       = "sharpe_decay"
    RETURN_DEGRADATION = "return_degradation"
    CONSISTENCY        = "consistency"
    PARAM_INSTABILITY  = "param_instability"
    EQUITY_FLATNESS    = "equity_flatness"


@dataclass(frozen=True)
class OverfittingFlag:
    """A single detected overfitting symptom."""
    test: OverfittingTest
    passed: bool
    value: float
    threshold: float
    description: str


# ── Report ─────────────────────────────────────────────────────────────────────

@dataclass
class OverfittingReport:
    """
    Full overfitting analysis report.

    Attributes:
        strategy_id: Strategy identifier.
        flags: List of individual test results.
        overall_score: Overfitting risk score 0–100 (higher = more overfit).
        is_overfit: True if strategy shows significant overfitting signs.
        is_severely_overfit: True if ≥ severe_threshold tests fail.
        config: Detection configuration used.
    """
    strategy_id: str
    flags: list[OverfittingFlag]
    overall_score: float
    is_overfit: bool
    is_severely_overfit: bool
    config: OverfittingConfig

    @property
    def n_failed(self) -> int:
        return sum(1 for f in self.flags if not f.passed)

    @property
    def n_tests(self) -> int:
        return len(self.flags)

    def summary(self) -> str:
        """Return formatted multi-line summary string."""
        lines = [
            "=" * 65,
            f"  Overfitting Analysis  —  {self.strategy_id}",
            "=" * 65,
            f"  Overall Overfitting Score:  {self.overall_score:.0f}/100",
            f"  Tests Failed:               {self.n_failed}/{self.n_tests}",
            f"  Verdict: {'⚠  OVERFIT' if self.is_overfit else '✔  OK (no overfitting detected)'}",
            "",
            f"  {'Test':<28}  {'Result':<8}  {'Value':>8}  {'Threshold':>12}",
            f"  {'─'*28}  {'─'*8}  {'─'*8}  {'─'*12}",
        ]
        for flag in self.flags:
            icon   = "✔ PASS" if flag.passed else "✘ FAIL"
            name   = flag.test.value.replace("_", " ").title()
            lines.append(
                f"  {name:<28}  {icon:<8}  {flag.value:>7.1f}%  {flag.threshold:>11.1f}%"
            )
        lines += [
            "",
            "  Detail:",
        ]
        for flag in self.flags:
            status = "OK" if flag.passed else "ISSUE"
            lines.append(f"    [{status}] {flag.description}")

        if self.is_severely_overfit:
            lines += [
                "",
                "  ⚠  SEVERELY OVERFIT: This strategy is likely curve-fit to historical data.",
                "     It will likely underperform out-of-sample. Do not trade live.",
            ]
        elif self.is_overfit:
            lines += [
                "",
                "  ⚠  OVERFIT WARNING: Strategy shows overfitting signs.",
                "     Consider: fewer parameters, longer training data, simpler strategy.",
            ]
        else:
            lines += [
                "",
                "  ✔  No significant overfitting detected.",
                "     Strategy shows consistent in-sample and out-of-sample performance.",
            ]
        lines.append("=" * 65)
        return "\n".join(lines)


# ── Detector ───────────────────────────────────────────────────────────────────

class OverfittingDetector:
    """
    Multi-test overfitting detector.

    Runs five independent statistical tests on walk-forward results
    to detect whether a strategy is likely overfit to historical data.

    Example:
        >>> detector = OverfittingDetector()
        >>> report = detector.analyse(wf_result)
        >>> print(report.summary())
        >>> if report.is_overfit:
        ...     print("Do not trade this strategy live")
    """

    def __init__(self, config: OverfittingConfig | None = None) -> None:
        self._config = config or OverfittingConfig()

    def analyse(self, wf_result: WalkForwardResult) -> OverfittingReport:
        """
        Run all overfitting tests on walk-forward results.

        Args:
            wf_result: Completed WalkForwardResult from WalkForwardValidator.

        Returns:
            OverfittingReport with individual flags and overall verdict.
        """
        flags: list[OverfittingFlag] = []

        flags.append(self._test_sharpe_decay(wf_result))
        flags.append(self._test_return_degradation(wf_result))
        flags.append(self._test_consistency(wf_result))
        flags.append(self._test_param_instability(wf_result))
        flags.append(self._test_equity_flatness(wf_result))

        n_failed = sum(1 for f in flags if not f.passed)
        # Score: 0=clean, 100=severely overfit
        overall_score = (n_failed / len(flags)) * 100

        is_overfit          = n_failed >= 2
        is_severely_overfit = n_failed >= self._config.severe_threshold

        return OverfittingReport(
            strategy_id=wf_result.strategy_id,
            flags=flags,
            overall_score=overall_score,
            is_overfit=is_overfit,
            is_severely_overfit=is_severely_overfit,
            config=self._config,
        )

    # ── Individual tests ───────────────────────────────────────────────────────

    def _test_sharpe_decay(self, wf: WalkForwardResult) -> OverfittingFlag:
        """Test: Sharpe ratio decays significantly from train to validation."""
        train_sharpes = [
            float(w.train_result.sharpe) for w in wf.windows
            if w.train_result.sharpe is not None
        ]
        val_sharpes = [
            float(w.val_result.sharpe) for w in wf.windows
            if w.val_result.sharpe is not None
        ]

        if not train_sharpes or not val_sharpes:
            return OverfittingFlag(
                test=OverfittingTest.SHARPE_DECAY,
                passed=True,
                value=0.0,
                threshold=self._config.max_sharpe_decay_pct,
                description="Insufficient data to measure Sharpe decay (< 2 windows).",
            )

        avg_train = sum(train_sharpes) / len(train_sharpes)
        avg_val   = sum(val_sharpes)   / len(val_sharpes)

        if abs(avg_train) < 1e-6:
            decay = 0.0
        else:
            decay = max(0.0, (avg_train - avg_val) / abs(avg_train) * 100)

        passed = decay <= self._config.max_sharpe_decay_pct
        return OverfittingFlag(
            test=OverfittingTest.SHARPE_DECAY,
            passed=passed,
            value=decay,
            threshold=self._config.max_sharpe_decay_pct,
            description=(
                f"Sharpe decayed {decay:.1f}% from train ({avg_train:.3f}) "
                f"to validation ({avg_val:.3f}). "
                f"{'OK' if passed else 'Exceeds ' + str(self._config.max_sharpe_decay_pct) + '% threshold.'}."
            ),
        )

    def _test_return_degradation(self, wf: WalkForwardResult) -> OverfittingFlag:
        """Test: Return degrades excessively from in-sample to out-of-sample."""
        degradation = wf.degradation
        passed = degradation <= self._config.max_return_degradation_pct
        return OverfittingFlag(
            test=OverfittingTest.RETURN_DEGRADATION,
            passed=passed,
            value=degradation,
            threshold=self._config.max_return_degradation_pct,
            description=(
                f"Average return degradation from train to validation: {degradation:.1f}%. "
                f"{'OK' if passed else 'Exceeds ' + str(self._config.max_return_degradation_pct) + '% threshold.'}"
            ),
        )

    def _test_consistency(self, wf: WalkForwardResult) -> OverfittingFlag:
        """Test: Too few validation windows are profitable."""
        consistency = wf.consistency * 100
        passed = consistency / 100 >= self._config.min_consistency
        return OverfittingFlag(
            test=OverfittingTest.CONSISTENCY,
            passed=passed,
            value=consistency,
            threshold=self._config.min_consistency * 100,
            description=(
                f"{wf.n_profitable}/{wf.n_windows} validation windows profitable "
                f"({consistency:.0f}%). "
                f"{'OK' if passed else 'Below ' + str(self._config.min_consistency * 100) + '% threshold.'}"
            ),
        )

    def _test_param_instability(self, wf: WalkForwardResult) -> OverfittingFlag:
        """
        Test: Best parameters change dramatically across windows.

        High parameter instability suggests the strategy is highly sensitive
        to the exact historical period and will not generalise.
        """
        # Collect numeric params from each window
        param_series: dict[str, list[float]] = {}
        for w in wf.windows:
            for k, v in w.params.items():
                if k == "strategy_id":
                    continue
                try:
                    param_series.setdefault(k, []).append(float(v))
                except (TypeError, ValueError):
                    pass

        if not param_series:
            return OverfittingFlag(
                test=OverfittingTest.PARAM_INSTABILITY,
                passed=True,
                value=0.0,
                threshold=self._config.max_param_instability * 100,
                description="No numeric parameters to assess stability (fixed params mode).",
            )

        # Coefficient of variation per parameter
        cvs: list[float] = []
        for k, vals in param_series.items():
            if len(vals) < 2:
                continue
            mean = sum(vals) / len(vals)
            if abs(mean) < 1e-9:
                continue
            std = statistics.stdev(vals)
            cvs.append(std / abs(mean))

        max_cv = max(cvs) * 100 if cvs else 0.0
        passed = max_cv / 100 <= self._config.max_param_instability
        return OverfittingFlag(
            test=OverfittingTest.PARAM_INSTABILITY,
            passed=passed,
            value=max_cv,
            threshold=self._config.max_param_instability * 100,
            description=(
                f"Max parameter coefficient of variation: {max_cv:.1f}%. "
                f"{'OK — parameters are stable.' if passed else 'High instability — parameters vary greatly across windows.'}"
            ),
        )

    def _test_equity_flatness(self, wf: WalkForwardResult) -> OverfittingFlag:
        """
        Test: Strategy makes negligible real-world return.

        A strategy with high in-sample return but near-zero out-of-sample
        return is effectively a coin-flip — not worth trading.
        """
        avg_val_return = wf.avg_val_return
        passed = abs(avg_val_return) >= self._config.min_meaningful_return
        return OverfittingFlag(
            test=OverfittingTest.EQUITY_FLATNESS,
            passed=passed,
            value=abs(avg_val_return),
            threshold=self._config.min_meaningful_return,
            description=(
                f"Average validation return: {avg_val_return:+.2f}%. "
                f"{'Meaningful return in practice.' if passed else 'Near-zero return — not economically meaningful after fees.'}"
            ),
        )
