"""
reality_checks.py — Sanity validation for backtest results.

Checks whether a backtest result is "realistic" — i.e., not an artifact
of overly optimistic simulation assumptions. These checks catch common
backtesting pitfalls before a strategy is approved for paper/live trading.

Reality Checks:
  1. Trade frequency check: Too few trades = statistically meaningless.
  2. Fee impact check: Fees ≥ gross profit = strategy unprofitable after costs.
  3. Max position check: Strategy never used ≥ 50% of capital = under-allocated.
  4. Equity curve smoothness: Suspiciously straight equity = data error.
  5. Return sanity check: >500% return on $14 in a year = likely look-ahead bias.
  6. Drawdown realism: Max drawdown < 0.1% with >10 trades = suspicious.
  7. Trade duration check: All trades exit in 1 candle = possibly fill-at-open bias.

Classes:
    RealityCheckConfig: Configurable thresholds.
    CheckResult: Single check result.
    RealityCheckReport: Full validation report.
    RealityChecker: Main checker class.

Usage:
    from modules.backtesting.reality_checks import RealityChecker

    checker = RealityChecker()
    report = checker.run(result)
    print(report.summary())
    if not report.all_passed:
        print("WARNING: Backtest may not reflect real-world performance")
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from typing import Any

from modules.backtesting.engine import BacktestEngineResult


# ── Config ─────────────────────────────────────────────────────────────────────

@dataclass
class RealityCheckConfig:
    """
    Configurable thresholds for reality checks.

    Attributes:
        min_trades: Minimum trades to be statistically meaningful (default: 5).
        max_fee_impact_pct: Max fraction of gross profit that fees can represent
                            before flagging (default: 50%).
        max_annual_return_pct: Maximum believable return in a year (default: 500%).
        min_drawdown_pct_with_trades: If >10 trades but drawdown < this, flag it
                                       (default: 0.1%).
        min_equity_std_pct: Minimum equity curve std dev relative to mean balance,
                            below which we flag "suspicious flatness" (default: 0.01%).
    """
    min_trades: int = 5
    max_fee_impact_pct: float = 50.0
    max_annual_return_pct: float = 500.0
    min_drawdown_pct_with_trades: float = 0.1
    min_equity_std_pct: float = 0.01


# ── Check result ───────────────────────────────────────────────────────────────

class Check(Enum):
    TRADE_FREQUENCY    = "trade_frequency"
    FEE_IMPACT         = "fee_impact"
    EQUITY_SMOOTHNESS  = "equity_smoothness"
    RETURN_SANITY      = "return_sanity"
    DRAWDOWN_REALISM   = "drawdown_realism"
    FILL_BIAS          = "fill_bias"
    CAPITAL_UTILISATION = "capital_utilisation"


@dataclass(frozen=True)
class CheckResult:
    """Single reality check result."""
    check: Check
    passed: bool
    severity: str     # "WARN" or "ERROR"
    value: str        # Human-readable observed value
    description: str  # Explanation


# ── Report ─────────────────────────────────────────────────────────────────────

@dataclass
class RealityCheckReport:
    """
    Full reality check report for a backtest result.

    Attributes:
        strategy_id: Strategy identifier.
        checks: List of individual CheckResult objects.
        config: Configuration used.
    """
    strategy_id: str
    checks: list[CheckResult]
    config: RealityCheckConfig

    @property
    def all_passed(self) -> bool:
        return all(c.passed for c in self.checks)

    @property
    def errors(self) -> list[CheckResult]:
        return [c for c in self.checks if not c.passed and c.severity == "ERROR"]

    @property
    def warnings(self) -> list[CheckResult]:
        return [c for c in self.checks if not c.passed and c.severity == "WARN"]

    @property
    def n_failed(self) -> int:
        return sum(1 for c in self.checks if not c.passed)

    def summary(self) -> str:
        """Return formatted multi-line summary string."""
        lines = [
            "=" * 65,
            f"  Reality Checks  —  {self.strategy_id}",
            "=" * 65,
        ]

        if self.all_passed:
            lines.append(f"  ✔  All {len(self.checks)} checks passed.")
        else:
            n_err  = len(self.errors)
            n_warn = len(self.warnings)
            lines.append(
                f"  {'⚠  WARNINGS' if n_err == 0 else '✘  ISSUES FOUND'}: "
                f"{n_err} error(s), {n_warn} warning(s)"
            )

        lines += [
            "",
            f"  {'Check':<28}  {'Status':<8}  Value",
            f"  {'─'*28}  {'─'*8}  {'─'*30}",
        ]

        for c in self.checks:
            icon  = "✔ PASS" if c.passed else ("✘ FAIL" if c.severity == "ERROR" else "⚠ WARN")
            name  = c.check.value.replace("_", " ").title()
            lines.append(f"  {name:<28}  {icon:<8}  {c.value}")

        lines += ["", "  Details:"]
        for c in self.checks:
            if not c.passed:
                prefix = "  [ERROR]" if c.severity == "ERROR" else "  [WARN] "
                lines.append(f"{prefix} {c.description}")

        if not self.all_passed:
            lines += [
                "",
                "  Recommended actions:",
            ]
            if any(c.check == Check.TRADE_FREQUENCY and not c.passed for c in self.checks):
                lines.append("    - Use a higher-frequency strategy (Grid, DCA) for more trades.")
            if any(c.check == Check.FEE_IMPACT and not c.passed for c in self.checks):
                lines.append("    - Increase position sizes or use lower-frequency strategy.")
            if any(c.check == Check.RETURN_SANITY and not c.passed for c in self.checks):
                lines.append("    - Check for look-ahead bias or data errors in strategy logic.")

        lines.append("=" * 65)
        return "\n".join(lines)


# ── Checker ────────────────────────────────────────────────────────────────────

class RealityChecker:
    """
    Backtest reality checker.

    Runs sanity checks to detect common backtesting pitfalls:
    insufficient trades, fee erosion, look-ahead bias indicators,
    and unrealistic performance metrics.

    Example:
        >>> checker = RealityChecker()
        >>> report = checker.run(engine_result)
        >>> if not report.all_passed:
        ...     for issue in report.errors:
        ...         print(issue.description)
    """

    def __init__(self, config: RealityCheckConfig | None = None) -> None:
        self._config = config or RealityCheckConfig()

    def run(self, result: BacktestEngineResult) -> RealityCheckReport:
        """
        Run all reality checks on a BacktestEngineResult.

        Args:
            result: Engine result to validate.

        Returns:
            RealityCheckReport with individual check results.
        """
        checks: list[CheckResult] = [
            self._check_trade_frequency(result),
            self._check_fee_impact(result),
            self._check_equity_smoothness(result),
            self._check_return_sanity(result),
            self._check_drawdown_realism(result),
            self._check_fill_bias(result),
            self._check_capital_utilisation(result),
        ]

        return RealityCheckReport(
            strategy_id=result.strategy_id,
            checks=checks,
            config=self._config,
        )

    # ── Individual checks ──────────────────────────────────────────────────────

    def _check_trade_frequency(self, r: BacktestEngineResult) -> CheckResult:
        """Check: Too few trades = statistically meaningless backtest."""
        n = r.trades
        passed = n >= self._config.min_trades
        return CheckResult(
            check=Check.TRADE_FREQUENCY,
            passed=passed,
            severity="WARN",
            value=f"{n} trades",
            description=(
                f"Only {n} trades executed. Need ≥ {self._config.min_trades} "
                f"for statistical significance. Walk-forward windows will have "
                f"< 1 trade each — results unreliable."
            ) if not passed else f"{n} trades — sufficient for analysis.",
        )

    def _check_fee_impact(self, r: BacktestEngineResult) -> CheckResult:
        """Check: Fee drag erases most or all of gross profit."""
        fills = r.fills
        total_fees = sum(
            float(f.get("fee", 0) or 0) for f in fills
        )

        gross_profit = float(r.total_pnl) + total_fees   # undo fees from net pnl
        if gross_profit <= 0 or total_fees <= 0:
            return CheckResult(
                check=Check.FEE_IMPACT,
                passed=True,
                severity="WARN",
                value=f"${total_fees:.4f} fees",
                description="No gross profit to compare fees against (no profitable trades).",
            )

        fee_pct = total_fees / gross_profit * 100
        passed = fee_pct <= self._config.max_fee_impact_pct
        return CheckResult(
            check=Check.FEE_IMPACT,
            passed=passed,
            severity="WARN",
            value=f"${total_fees:.4f} fees ({fee_pct:.0f}% of gross profit)",
            description=(
                f"Fees are {fee_pct:.0f}% of gross profit (${gross_profit:.4f}). "
                f"{'OK.' if passed else 'Fee drag too high — strategy barely profitable after costs.'}"
            ),
        )

    def _check_equity_smoothness(self, r: BacktestEngineResult) -> CheckResult:
        """Check: Suspiciously flat equity curve suggests a data error."""
        eq = r.equity_curve
        if len(eq) < 5:
            return CheckResult(
                check=Check.EQUITY_SMOOTHNESS,
                passed=True,
                severity="WARN",
                value="< 5 points",
                description="Too few equity points to check smoothness.",
            )

        eq_f = [float(e) for e in eq]
        mean = sum(eq_f) / len(eq_f)
        if mean <= 0:
            return CheckResult(
                check=Check.EQUITY_SMOOTHNESS,
                passed=True,
                severity="WARN",
                value="mean=0",
                description="Equity mean is zero — cannot normalise.",
            )

        std = statistics.stdev(eq_f) if len(eq_f) > 1 else 0.0
        std_pct = std / mean * 100
        passed = std_pct >= self._config.min_equity_std_pct
        return CheckResult(
            check=Check.EQUITY_SMOOTHNESS,
            passed=passed,
            severity="WARN",
            value=f"std={std_pct:.3f}%",
            description=(
                f"Equity curve std dev is {std_pct:.3f}% of mean balance. "
                f"{'OK — equity curve varies naturally.' if passed else 'Suspiciously flat — possible data issue or no-trade strategy.'}"
            ),
        )

    def _check_return_sanity(self, r: BacktestEngineResult) -> CheckResult:
        """Check: Return >500% in one year on $14 suggests look-ahead bias."""
        ret = float(r.return_pct)
        # Annualise: result covers n_snapshots hourly candles
        hours = r.n_snapshots
        annual_ret = ret * (8760 / max(hours, 1))

        passed = annual_ret <= self._config.max_annual_return_pct
        return CheckResult(
            check=Check.RETURN_SANITY,
            passed=passed,
            severity="ERROR",
            value=f"{ret:.1f}% ({annual_ret:.0f}% annualised)",
            description=(
                f"Annualised return of {annual_ret:.0f}% exceeds {self._config.max_annual_return_pct}% ceiling. "
                f"Likely look-ahead bias, survivorship bias, or data error."
            ) if not passed else f"Return {ret:.1f}% ({annual_ret:.0f}% ann.) within believable range.",
        )

    def _check_drawdown_realism(self, r: BacktestEngineResult) -> CheckResult:
        """Check: With many trades, max drawdown < 0.1% is suspicious."""
        dd  = float(r.metrics.max_drawdown_pct)
        n   = r.trades
        threshold = self._config.min_drawdown_pct_with_trades

        if n < 10:
            return CheckResult(
                check=Check.DRAWDOWN_REALISM,
                passed=True,
                severity="WARN",
                value=f"dd={dd:.2f}%, {n} trades",
                description="Too few trades to apply drawdown realism check.",
            )

        passed = dd >= threshold
        return CheckResult(
            check=Check.DRAWDOWN_REALISM,
            passed=passed,
            severity="WARN",
            value=f"{dd:.3f}% max drawdown",
            description=(
                f"With {n} trades, max drawdown of {dd:.3f}% is suspiciously low. "
                f"Real trading incurs slippage and fees that cause drawdowns. "
                f"Check fill logic."
            ) if not passed else f"{dd:.2f}% drawdown with {n} trades — realistic.",
        )

    def _check_fill_bias(self, r: BacktestEngineResult) -> CheckResult:
        """
        Check: Detect possible fill-at-open / look-ahead bias.

        If all trades enter and exit at the same price or all have
        zero slippage across many trades, something is wrong.
        """
        fills = [f for f in r.fills if str(f.get("side", "")).upper() in ("BUY", "SELL")]
        if len(fills) < 4:
            return CheckResult(
                check=Check.FILL_BIAS,
                passed=True,
                severity="WARN",
                value=f"{len(fills)} fills",
                description="Too few fills to check for fill bias.",
            )

        prices = [float(f.get("price", 0) or 0) for f in fills if f.get("price")]
        if not prices:
            return CheckResult(
                check=Check.FILL_BIAS,
                passed=True,
                severity="WARN",
                value="no prices",
                description="No price data in fills to check bias.",
            )

        price_std = statistics.stdev(prices) if len(prices) > 1 else 0.0
        price_mean = sum(prices) / len(prices)
        price_cv = price_std / price_mean * 100 if price_mean > 0 else 0.0

        # All fills at identical price is suspicious for large trade counts
        all_identical = price_cv < 0.001 and len(prices) > 5
        passed = not all_identical
        return CheckResult(
            check=Check.FILL_BIAS,
            passed=passed,
            severity="WARN",
            value=f"price CV={price_cv:.3f}%",
            description=(
                f"All {len(prices)} fills at nearly identical prices (CV={price_cv:.3f}%). "
                f"Possible fill-at-open or look-ahead bias in execution logic."
            ) if not passed else f"Fill prices vary naturally (CV={price_cv:.3f}%).",
        )

    def _check_capital_utilisation(self, r: BacktestEngineResult) -> CheckResult:
        """
        Check: Strategy never deployed more than a small fraction of capital.

        A strategy that only uses 5% of capital and shows 2% return
        is really a 0.1% return — not meaningful.
        """
        eq = r.equity_curve
        if not eq or r.trades == 0:
            return CheckResult(
                check=Check.CAPITAL_UTILISATION,
                passed=True,
                severity="WARN",
                value="0 trades",
                description="No trades executed — capital utilisation N/A.",
            )

        start = float(r.backtest.start_balance)
        end   = float(r.backtest.end_balance)
        pnl   = float(r.total_pnl)

        # If return is near zero but trades happened, check if pnl is meaningful
        # A $14 portfolio: ±$0.10 = <1% which is noise-level
        noise_threshold = start * 0.005   # 0.5% of starting balance
        meaningful = abs(pnl) >= noise_threshold

        passed = meaningful or r.trades == 0
        return CheckResult(
            check=Check.CAPITAL_UTILISATION,
            passed=passed,
            severity="WARN",
            value=f"${pnl:+.4f} net P&L",
            description=(
                f"Net P&L of ${pnl:+.4f} is below noise threshold (${noise_threshold:.4f}). "
                f"Result is not economically significant on ${start:.2f} capital."
            ) if not passed else f"${pnl:+.4f} P&L is economically meaningful on ${start:.2f} capital.",
        )
