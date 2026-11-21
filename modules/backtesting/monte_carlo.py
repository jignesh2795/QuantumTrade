"""
monte_carlo.py — Monte Carlo bootstrap robustness testing.

Generates confidence intervals on strategy performance by resampling
the historical return series using block bootstrap (Künsch 1989).
This preserves autocorrelation structure while measuring sensitivity
to the specific path of returns observed.

Block Bootstrap Algorithm:
  1. Compute per-candle log returns from snapshot prices.
  2. Draw random blocks (of length block_size) from the returns.
  3. Reconstruct a synthetic price series from the resampled returns.
  4. Run full backtest on synthetic series.
  5. Repeat N times. Aggregate percentiles.

Classes:
    MonteCarloConfig: Simulation parameters.
    MonteCarloResult: Aggregated simulation results with confidence intervals.
    MonteCarloSimulator: Orchestrates all runs.

Usage:
    from modules.backtesting.monte_carlo import MonteCarloSimulator, MonteCarloConfig

    sim = MonteCarloSimulator(engine)
    config = MonteCarloConfig(runs=200, block_size=24, seed=42)
    result = sim.run(snapshots, strategy_factory, config)

    print(result.summary())
    print(f"5th pct return: {result.percentile_return(5):.2f}%")
"""

from __future__ import annotations

import math
import random
import statistics
from dataclasses import dataclass
from decimal import Decimal
from datetime import datetime, timedelta, timezone
from typing import Callable

from core.contracts.market_snapshot import MarketSnapshot
from core.strategy.strategy import Strategy
from modules.backtesting.engine import BacktestEngine, BacktestEngineResult


# ── Config ─────────────────────────────────────────────────────────────────────

@dataclass
class MonteCarloConfig:
    """
    Monte Carlo simulation configuration.

    Attributes:
        runs: Number of synthetic series to simulate (default: 100).
        block_size: Block length for bootstrap in candles (default: 24).
                    Larger blocks = more autocorrelation preserved.
        seed: Random seed for reproducibility (default: 42).
        confidence_levels: Percentiles to compute (default: [5, 25, 50, 75, 95]).
    """
    runs: int = 100
    block_size: int = 24
    seed: int = 42
    confidence_levels: list[int] = None   # type: ignore

    def __post_init__(self):
        if self.confidence_levels is None:
            self.confidence_levels = [5, 25, 50, 75, 95]


# ── Result ─────────────────────────────────────────────────────────────────────

@dataclass
class MonteCarloResult:
    """
    Aggregated Monte Carlo simulation results.

    Attributes:
        returns: List of return_pct from each simulated run.
        sharpes: List of Sharpe ratios from each run.
        drawdowns: List of max drawdown % from each run.
        trades: List of trade counts.
        config: The MonteCarloConfig used.
        strategy_id: Strategy identifier.
        baseline_return: Return on original (non-resampled) data.
    """
    returns: list[float]
    sharpes: list[float]
    drawdowns: list[float]
    trades: list[int]
    config: MonteCarloConfig
    strategy_id: str
    baseline_return: float

    @property
    def n_runs(self) -> int:
        return len(self.returns)

    def percentile_return(self, pct: int) -> float:
        """Return the pct-th percentile return across all runs."""
        return _percentile(self.returns, pct)

    def percentile_sharpe(self, pct: int) -> float:
        sh = [s for s in self.sharpes if s is not None]
        return _percentile(sh, pct) if sh else 0.0

    def percentile_drawdown(self, pct: int) -> float:
        return _percentile(self.drawdowns, pct)

    @property
    def mean_return(self) -> float:
        return statistics.mean(self.returns) if self.returns else 0.0

    @property
    def std_return(self) -> float:
        return statistics.stdev(self.returns) if len(self.returns) > 1 else 0.0

    @property
    def probability_positive(self) -> float:
        """Fraction of runs with positive return."""
        if not self.returns:
            return 0.0
        return sum(1 for r in self.returns if r > 0) / len(self.returns)

    @property
    def worst_case_return(self) -> float:
        return min(self.returns) if self.returns else 0.0

    @property
    def best_case_return(self) -> float:
        return max(self.returns) if self.returns else 0.0

    def summary(self) -> str:
        """Return formatted multi-line summary string."""
        cfg = self.config
        lvls = cfg.confidence_levels

        lines = [
            "=" * 65,
            f"  Monte Carlo Bootstrap Results  —  {self.strategy_id}",
            f"  ({self.n_runs} runs, block_size={cfg.block_size})",
            "=" * 65,
            f"  Baseline return (original data): {'+' if self.baseline_return >= 0 else ''}{self.baseline_return:.2f}%",
            "",
            f"  Return Distribution:",
            f"    Mean:          {'+' if self.mean_return >= 0 else ''}{self.mean_return:.2f}%",
            f"    Std Dev:       {self.std_return:.2f}%",
            f"    Best case:     +{self.best_case_return:.2f}%",
            f"    Worst case:    {self.worst_case_return:.2f}%",
            f"    P(positive):   {self.probability_positive*100:.1f}%",
            "",
            f"  Confidence Intervals (return %):",
        ]
        for lvl in lvls:
            ret = self.percentile_return(lvl)
            sh  = self.percentile_sharpe(lvl)
            dd  = self.percentile_drawdown(100 - lvl)   # worst drawdown at tail
            sign = "+" if ret >= 0 else ""
            lines.append(f"    {lvl:>3}th pct:   {sign}{ret:.2f}%  (Sharpe {sh:.3f}, MaxDD {dd:.1f}%)")

        lines += [
            "",
            f"  Interpretation:",
        ]
        if self.probability_positive >= 0.70:
            lines.append(f"    Strategy profitable in {self.probability_positive*100:.0f}% of scenarios — robust.")
        elif self.probability_positive >= 0.55:
            lines.append(f"    Strategy profitable in {self.probability_positive*100:.0f}% of scenarios — marginal.")
        else:
            lines.append(f"    Strategy profitable in only {self.probability_positive*100:.0f}% of scenarios — risky.")

        if self.percentile_return(5) > 0:
            lines.append(f"    Even in worst 5% of outcomes, strategy stays positive.")
        else:
            lines.append(f"    5th percentile return is {self.percentile_return(5):.1f}% — tail risk present.")

        lines.append("=" * 65)
        return "\n".join(lines)


# ── Simulator ──────────────────────────────────────────────────────────────────

class MonteCarloSimulator:
    """
    Block-bootstrap Monte Carlo simulator.

    Measures strategy robustness by running many backtests on
    synthetically resampled price series and computing confidence
    intervals on return, Sharpe, and drawdown.

    Args:
        engine: BacktestEngine for running each simulation.

    Example:
        >>> sim = MonteCarloSimulator(engine)
        >>> result = sim.run(snapshots, lambda _: grid_strategy, config)
        >>> print(result.summary())
    """

    def __init__(self, engine: BacktestEngine | None = None) -> None:
        self._engine = engine or BacktestEngine()

    def run(
        self,
        snapshots: list[MarketSnapshot],
        strategy_factory: Callable[[list[MarketSnapshot]], Strategy],
        config: MonteCarloConfig | None = None,
        strategy_id: str = "strategy",
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> MonteCarloResult:
        """
        Run Monte Carlo simulation.

        Args:
            snapshots: Original historical data (used to compute returns).
            strategy_factory: Callable(snapshots) → Strategy. Called once
                              per simulation run with the synthetic series.
            config: Simulation configuration.
            strategy_id: Label for the result.
            progress_callback: Optional fn(current_run, total_runs) for progress.

        Returns:
            MonteCarloResult with aggregated statistics.
        """
        config = config or MonteCarloConfig()
        rng = random.Random(config.seed)

        # Baseline run on original data
        baseline = self._engine.run(snapshots, strategy_factory(snapshots))
        baseline_return = float(baseline.return_pct)

        # Compute log returns
        returns_log = self._compute_returns(snapshots)
        if not returns_log:
            return MonteCarloResult(
                returns=[baseline_return], sharpes=[], drawdowns=[],
                trades=[baseline.trades], config=config,
                strategy_id=strategy_id, baseline_return=baseline_return,
            )

        sim_returns: list[float] = []
        sim_sharpes: list[float] = []
        sim_drawdowns: list[float] = []
        sim_trades: list[int] = []

        for i in range(config.runs):
            if progress_callback:
                progress_callback(i + 1, config.runs)

            # Block-bootstrap resample returns
            resampled_log = self._block_resample(returns_log, len(returns_log),
                                                  config.block_size, rng)

            # Reconstruct synthetic snapshots
            synthetic = self._reconstruct(snapshots, resampled_log)

            # Run backtest
            try:
                strategy = strategy_factory(synthetic)
                result = self._engine.run(synthetic, strategy)
                sim_returns.append(float(result.return_pct))
                sh = result.sharpe
                sim_sharpes.append(float(sh) if sh is not None else 0.0)
                sim_drawdowns.append(float(result.max_drawdown_pct))
                sim_trades.append(result.trades)
            except Exception:
                # Skip failed runs (shouldn't happen in normal operation)
                continue

        return MonteCarloResult(
            returns=sim_returns,
            sharpes=sim_sharpes,
            drawdowns=sim_drawdowns,
            trades=sim_trades,
            config=config,
            strategy_id=strategy_id,
            baseline_return=baseline_return,
        )

    # ── Private ────────────────────────────────────────────────────────────────

    def _compute_returns(self, snapshots: list[MarketSnapshot]) -> list[float]:
        """Compute per-candle log returns from snapshot prices."""
        returns = []
        for i in range(1, len(snapshots)):
            p0 = float(snapshots[i - 1].last_trade_price)
            p1 = float(snapshots[i].last_trade_price)
            if p0 > 0 and p1 > 0:
                returns.append(math.log(p1 / p0))
        return returns

    def _block_resample(
        self,
        returns: list[float],
        target_len: int,
        block_size: int,
        rng: random.Random,
    ) -> list[float]:
        """
        Block-bootstrap resample: randomly draw contiguous blocks.

        Preserves short-term autocorrelation (momentum, mean-reversion)
        while breaking long-term regime structure.
        """
        n = len(returns)
        result: list[float] = []
        while len(result) < target_len:
            start = rng.randint(0, max(0, n - block_size))
            block = returns[start : start + block_size]
            result.extend(block)
        return result[:target_len]

    def _reconstruct(
        self,
        original: list[MarketSnapshot],
        log_returns: list[float],
    ) -> list[MarketSnapshot]:
        """
        Reconstruct synthetic snapshots from resampled log returns.

        Starts from original first price, applies resampled returns
        sequentially. Timestamps are kept from the original series
        so strategy warm-up periods work correctly.
        """
        if not original or not log_returns:
            return []

        price = float(original[0].last_trade_price)
        result: list[MarketSnapshot] = [original[0]]

        n = min(len(original) - 1, len(log_returns))
        for i in range(n):
            price *= math.exp(log_returns[i])
            price = max(price, 0.01)   # floor at 1¢

            orig = original[i + 1]
            ratio = price / float(orig.last_trade_price) if float(orig.last_trade_price) > 0 else 1.0

            # Scale OHLC proportionally so candle structure is realistic
            close = Decimal(str(round(price, 2)))
            open_ = Decimal(str(round(float(orig.open_price or close) * ratio, 2)))
            high  = Decimal(str(round(float(orig.high_price or close) * ratio, 2)))
            low   = Decimal(str(round(float(orig.low_price or close) * ratio, 2)))

            result.append(MarketSnapshot(
                symbol=orig.symbol,
                timestamp=orig.timestamp,
                last_trade_price=close,
                bid_price=Decimal(str(round(price * 0.9999, 2))),
                ask_price=Decimal(str(round(price * 1.0001, 2))),
                open_price=open_,
                high_price=high,
                low_price=low,
                volume_24h=orig.volume_24h,
            ))

        return result


# ── Helpers ───────────────────────────────────────────────────────────────────

def _percentile(data: list[float], p: int) -> float:
    """Compute the p-th percentile of a list (linear interpolation)."""
    if not data:
        return 0.0
    n = len(data)
    sorted_d = sorted(data)
    idx = p / 100 * (n - 1)
    lo = int(idx)
    hi = min(lo + 1, n - 1)
    frac = idx - lo
    return sorted_d[lo] + frac * (sorted_d[hi] - sorted_d[lo])
