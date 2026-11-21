"""
optimizer.py — Strategy parameter optimiser for backtesting.

Grid-search optimiser that tests all parameter combinations for a given
strategy and ranks results by Sharpe ratio (or other metrics).

Integrates with the BacktestEngine facade for clean, isolated runs.

Classes:
    OptimizerConfig: Search configuration.
    StrategySpec: Defines a strategy and its parameter grid.
    OptimiserResult: Single parameter combination result.
    OptimisationSummary: All results with ranking.
    StrategyOptimiser: Main optimiser class.

Usage:
    from modules.backtesting.optimizer import StrategyOptimiser, StrategySpec, OptimizerConfig
    from modules.backtesting.engine import BacktestEngine

    optimiser = StrategyOptimiser(BacktestEngine())

    spec = StrategySpec.for_grid(grid_pct_values=[1.0, 1.5, 2.0, 3.0])
    summary = optimiser.optimise(snapshots, spec)

    print(summary.top_n_table(10))
    best = summary.best
    print(f"Best: {best.strategy_id} Sharpe={best.sharpe:.3f}")
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Callable

from core.contracts.market_snapshot import MarketSnapshot
from core.strategy.strategy import Strategy
from modules.backtesting.engine import BacktestEngine, BacktestEngineResult


# ── Config ─────────────────────────────────────────────────────────────────────

@dataclass
class OptimizerConfig:
    """
    Optimiser configuration.

    Attributes:
        rank_by: Metric to rank by. One of:
                 "sharpe", "return_pct", "max_drawdown_pct" (lower=better).
        min_trades: Skip results with fewer trades (default: 2).
        max_combinations: Safety cap on grid size (default: 500).
    """
    rank_by: str = "sharpe"
    min_trades: int = 2
    max_combinations: int = 500


# ── Strategy spec ──────────────────────────────────────────────────────────────

@dataclass
class StrategySpec:
    """
    Defines a strategy and its parameter grid for optimisation.

    Attributes:
        name: Human-readable strategy name.
        factory: Callable(params: dict) → Strategy instance.
        param_grid: Dict of {param_name: [values_to_try]}.

    Example:
        >>> spec = StrategySpec(
        ...     name="SMA",
        ...     factory=lambda p: SMACrossoverStrategy(fast=p["fast"], slow=p["slow"], ...),
        ...     param_grid={"fast": [8, 12, 20], "slow": [30, 50, 60]},
        ... )
    """
    name: str
    factory: Callable[[dict], Strategy]
    param_grid: dict[str, list[Any]]

    @property
    def n_combinations(self) -> int:
        if not self.param_grid:
            return 1
        total = 1
        for vals in self.param_grid.values():
            total *= len(vals)
        return total

    def combinations(self) -> list[dict]:
        """Return all parameter combinations as list of dicts."""
        if not self.param_grid:
            return [{}]
        keys = list(self.param_grid.keys())
        vals = list(self.param_grid.values())
        return [dict(zip(keys, combo)) for combo in itertools.product(*vals)]

    # ── Convenience factory methods ────────────────────────────────────────────

    @classmethod
    def for_sma(
        cls,
        fast_values: list[int] | None = None,
        slow_values: list[int] | None = None,
        position_size_pct: float = 0.25,
        symbol: str = "BTCUSDT",
    ) -> "StrategySpec":
        from modules.strategies.sma_crossover import SMACrossoverStrategy
        fast_values = fast_values or [8, 10, 12, 15, 20]
        slow_values = slow_values or [30, 40, 50, 60, 80]

        def factory(p: dict) -> Strategy:
            return SMACrossoverStrategy(
                symbol=symbol,
                fast_period=p["fast"],
                slow_period=p["slow"],
                position_size_pct=Decimal(str(position_size_pct)),
                strategy_id=f"SMA_{p['fast']}_{p['slow']}",
            )

        return cls(
            name="SMA Crossover",
            factory=factory,
            param_grid={
                "fast": fast_values,
                "slow": slow_values,
            },
        )

    @classmethod
    def for_rsi(
        cls,
        period_values: list[int] | None = None,
        oversold_values: list[float] | None = None,
        overbought_values: list[float] | None = None,
        position_size_pct: float = 0.25,
        symbol: str = "BTCUSDT",
    ) -> "StrategySpec":
        from modules.strategies.rsi_reversion import RSIReversionStrategy
        period_values     = period_values     or [7, 10, 14, 21]
        oversold_values   = oversold_values   or [25, 30, 35]
        overbought_values = overbought_values or [65, 70, 75]

        def factory(p: dict) -> Strategy:
            return RSIReversionStrategy(
                symbol=symbol,
                rsi_period=p["period"],
                oversold=Decimal(str(p["oversold"])),
                overbought=Decimal(str(p["overbought"])),
                position_size_pct=Decimal(str(position_size_pct)),
                strategy_id=f"RSI_{p['period']}_{p['oversold']}_{p['overbought']}",
            )

        return cls(
            name="RSI Reversion",
            factory=factory,
            param_grid={
                "period":     period_values,
                "oversold":   oversold_values,
                "overbought": overbought_values,
            },
        )

    @classmethod
    def for_grid(
        cls,
        grid_pct_values: list[float] | None = None,
        position_size_pct: float = 0.50,
        symbol: str = "BTCUSDT",
    ) -> "StrategySpec":
        from modules.strategies.grid_strategy import MicroGridStrategy
        grid_pct_values = grid_pct_values or [1.0, 1.5, 2.0, 3.0]

        def factory(p: dict) -> Strategy:
            return MicroGridStrategy(
                symbol=symbol,
                grid_pct=Decimal(str(p["grid_pct"])),
                position_size_pct=Decimal(str(position_size_pct)),
                strategy_id=f"GRID_{p['grid_pct']}",
            )

        return cls(
            name="Micro Grid",
            factory=factory,
            param_grid={"grid_pct": grid_pct_values},
        )

    @classmethod
    def for_dca(
        cls,
        buy_interval_values: list[int] | None = None,
        profit_pct_values: list[float] | None = None,
        position_size_pct: float = 0.50,
        symbol: str = "BTCUSDT",
    ) -> "StrategySpec":
        from modules.strategies.dca_strategy import DCAStrategy
        buy_interval_values = buy_interval_values or [12, 24, 48]
        profit_pct_values   = profit_pct_values   or [1.5, 2.0, 3.0]

        def factory(p: dict) -> Strategy:
            return DCAStrategy(
                symbol=symbol,
                buy_interval=p["buy_interval"],
                profit_pct=Decimal(str(p["profit_pct"])),
                position_size_pct=Decimal(str(position_size_pct)),
                strategy_id=f"DCA_{p['buy_interval']}_{p['profit_pct']}",
            )

        return cls(
            name="DCA",
            factory=factory,
            param_grid={
                "buy_interval": buy_interval_values,
                "profit_pct":   profit_pct_values,
            },
        )

    @classmethod
    def for_macd(
        cls,
        fast_values: list[int] | None = None,
        slow_values: list[int] | None = None,
        signal_values: list[int] | None = None,
        position_size_pct: float = 0.25,
        symbol: str = "BTCUSDT",
    ) -> "StrategySpec":
        from modules.strategies.macd_crossover import MACDCrossoverStrategy
        fast_values   = fast_values   or [10, 12]
        slow_values   = slow_values   or [24, 26]
        signal_values = signal_values or [8, 9]

        def factory(p: dict) -> Strategy:
            return MACDCrossoverStrategy(
                symbol=symbol,
                fast_period=p["fast"],
                slow_period=p["slow"],
                signal_period=p["signal"],
                position_size_pct=Decimal(str(position_size_pct)),
                strategy_id=f"MACD_{p['fast']}_{p['slow']}_{p['signal']}",
            )

        return cls(
            name="MACD Crossover",
            factory=factory,
            param_grid={
                "fast":   fast_values,
                "slow":   slow_values,
                "signal": signal_values,
            },
        )

    @classmethod
    def for_bollinger(
        cls,
        period_values: list[int] | None = None,
        std_values: list[float] | None = None,
        position_size_pct: float = 0.25,
        symbol: str = "BTCUSDT",
    ) -> "StrategySpec":
        from modules.strategies.bollinger_reversion import BollingerReversionStrategy
        period_values = period_values or [14, 20, 25]
        std_values    = std_values    or [1.5, 2.0, 2.5]

        def factory(p: dict) -> Strategy:
            return BollingerReversionStrategy(
                symbol=symbol,
                period=p["period"],
                std_multiplier=Decimal(str(p["std"])),
                position_size_pct=Decimal(str(position_size_pct)),
                strategy_id=f"BB_{p['period']}_{p['std']}",
            )

        return cls(
            name="Bollinger Reversion",
            factory=factory,
            param_grid={
                "period": period_values,
                "std":    std_values,
            },
        )


# ── Optimiser result ───────────────────────────────────────────────────────────

@dataclass(frozen=True)
class OptimiserResult:
    """Single parameter combination result."""
    params: dict
    engine_result: BacktestEngineResult

    @property
    def strategy_id(self) -> str:
        return self.engine_result.strategy_id

    @property
    def return_pct(self) -> float:
        return float(self.engine_result.return_pct)

    @property
    def sharpe(self) -> float | None:
        sh = self.engine_result.sharpe
        return float(sh) if sh is not None else None

    @property
    def max_drawdown_pct(self) -> float:
        return float(self.engine_result.max_drawdown_pct)

    @property
    def trades(self) -> int:
        return self.engine_result.trades

    @property
    def win_rate_pct(self) -> float | None:
        wr = self.engine_result.win_rate_pct
        return float(wr) if wr is not None else None


# ── Summary ────────────────────────────────────────────────────────────────────

@dataclass
class OptimisationSummary:
    """
    All optimisation results with ranking.

    Attributes:
        results: All OptimiserResult objects, sorted best-first.
        strategy_name: Strategy family name.
        n_tested: Total combinations tested.
        n_skipped: Combinations skipped (insufficient trades).
        config: OptimizerConfig used.
    """
    results: list[OptimiserResult]
    strategy_name: str
    n_tested: int
    n_skipped: int
    config: OptimizerConfig

    @property
    def best(self) -> OptimiserResult | None:
        return self.results[0] if self.results else None

    @property
    def worst(self) -> OptimiserResult | None:
        return self.results[-1] if self.results else None

    def top_n(self, n: int = 10) -> list[OptimiserResult]:
        return self.results[:n]

    def top_n_table(self, n: int = 10) -> str:
        """Return a formatted table of the top N results."""
        rows = self.top_n(n)
        if not rows:
            return "  No results."

        id_w = max(len(r.strategy_id) for r in rows)
        id_w = max(id_w, 12)
        header = (
            f"  {'Strategy':<{id_w}}  {'Return%':>8}  {'Sharpe':>7}  "
            f"{'MaxDD%':>7}  {'Trades':>7}  {'WinRate':>8}"
        )
        sep = f"  {'─'*id_w}  {'─'*8}  {'─'*7}  {'─'*7}  {'─'*7}  {'─'*8}"

        lines = [
            f"  Testing {self.n_tested} combinations  —  {self.strategy_name}",
            f"  Completed: {self.n_tested - self.n_skipped} results, {self.n_skipped} skipped",
            "",
            header,
            sep,
        ]

        for i, r in enumerate(rows):
            ret  = f"{'+' if r.return_pct >= 0 else ''}{r.return_pct:.2f}%"
            sh   = f"{r.sharpe:.3f}" if r.sharpe is not None else "N/A"
            dd   = f"{r.max_drawdown_pct:.2f}%"
            wr   = f"{r.win_rate_pct:.1f}%" if r.win_rate_pct is not None else "N/A"
            prefix = "▶ " if i == 0 else "  "
            lines.append(
                f"  {prefix}{r.strategy_id:<{id_w - 2}}  {ret:>8}  {sh:>7}  "
                f"{dd:>7}  {r.trades:>7}  {wr:>8}"
            )

        if self.best:
            lines += [
                "",
                f"  Best: {self.best.strategy_id}  "
                f"(Sharpe={f'{self.best.sharpe:.3f}' if self.best.sharpe else 'N/A'})",
            ]
        return "\n".join(lines)

    def filter_by_trades(self, min_trades: int) -> "OptimisationSummary":
        """Return a new summary with results filtered by minimum trades."""
        filtered = [r for r in self.results if r.trades >= min_trades]
        return OptimisationSummary(
            results=filtered,
            strategy_name=self.strategy_name,
            n_tested=self.n_tested,
            n_skipped=self.n_skipped + (len(self.results) - len(filtered)),
            config=self.config,
        )


# ── Optimiser ──────────────────────────────────────────────────────────────────

class StrategyOptimiser:
    """
    Grid-search strategy parameter optimiser.

    Tests all parameter combinations defined in a StrategySpec and
    ranks results by the configured metric.

    Args:
        engine: BacktestEngine to use for each run (fresh state per run).
        config: OptimizerConfig with ranking and filtering settings.

    Example:
        >>> optimiser = StrategyOptimiser(BacktestEngine())
        >>> spec = StrategySpec.for_grid(grid_pct_values=[1.0, 1.5, 2.0])
        >>> summary = optimiser.optimise(snapshots, spec)
        >>> print(summary.top_n_table(5))
        >>> best_params = summary.best.params
    """

    def __init__(
        self,
        engine: BacktestEngine | None = None,
        config: OptimizerConfig | None = None,
    ) -> None:
        self._engine = engine or BacktestEngine()
        self._config = config or OptimizerConfig()

    def optimise(
        self,
        snapshots: list[MarketSnapshot],
        spec: StrategySpec,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> OptimisationSummary:
        """
        Run grid-search optimisation.

        Args:
            snapshots: Historical data for all runs.
            spec: StrategySpec defining factory and parameter grid.
            progress_callback: Optional fn(current, total) for progress.

        Returns:
            OptimisationSummary with ranked results.

        Raises:
            ValueError: If parameter grid exceeds max_combinations.
        """
        combos = spec.combinations()
        n_total = len(combos)

        if n_total > self._config.max_combinations:
            raise ValueError(
                f"Parameter grid has {n_total} combinations, exceeding "
                f"max_combinations={self._config.max_combinations}. "
                f"Reduce grid size or increase config.max_combinations."
            )

        results: list[OptimiserResult] = []
        n_skipped = 0

        for i, params in enumerate(combos):
            if progress_callback:
                progress_callback(i + 1, n_total)

            try:
                strategy = spec.factory(params)
                engine_result = self._engine.run(snapshots, strategy)

                if engine_result.trades < self._config.min_trades:
                    n_skipped += 1
                    continue

                results.append(OptimiserResult(params=params, engine_result=engine_result))
            except Exception:
                n_skipped += 1
                continue

        # Sort
        def _key(r: OptimiserResult) -> float:
            metric = self._config.rank_by
            if metric == "max_drawdown_pct":
                return -r.max_drawdown_pct   # lower is better → negate for sort
            val = getattr(r, metric, None)
            if val is None:
                return -1e9
            return float(val)

        results.sort(key=_key, reverse=True)

        return OptimisationSummary(
            results=results,
            strategy_name=spec.name,
            n_tested=n_total,
            n_skipped=n_skipped,
            config=self._config,
        )

    def optimise_all(
        self,
        snapshots: list[MarketSnapshot],
        specs: list[StrategySpec],
        progress_callback: Callable[[str, int, int], None] | None = None,
    ) -> list[OptimiserResult]:
        """
        Optimise multiple strategy families and return a unified ranked list.

        Args:
            snapshots: Common historical data.
            specs: List of StrategySpec (one per strategy family).
            progress_callback: Optional fn(strategy_name, current, total).

        Returns:
            All OptimiserResult objects from all specs, ranked best-first.
        """
        all_results: list[OptimiserResult] = []

        for spec in specs:
            def cb(cur, tot, name=spec.name):
                if progress_callback:
                    progress_callback(name, cur, tot)

            summary = self.optimise(snapshots, spec, cb)
            all_results.extend(summary.results)

        # Re-rank globally
        def _key(r: OptimiserResult) -> float:
            metric = self._config.rank_by
            if metric == "max_drawdown_pct":
                return -r.max_drawdown_pct
            val = getattr(r, metric, None)
            return float(val) if val is not None else -1e9

        all_results.sort(key=_key, reverse=True)
        return all_results
