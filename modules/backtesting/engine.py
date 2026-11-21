"""
engine.py — Backtesting engine facade.

Provides a simple, high-level interface to run backtests without
wiring up individual core components manually.

BacktestEngine assembles the full component graph (WalletManager,
PositionManager, RiskEngine, OrderManager, ExecutionEngine,
BacktestRunner) and exposes a single ``run()`` method.

Architecture:
  - Wraps core.backtest.backtest_runner (low-level orchestration)
  - Wraps core.analytics.performance_metrics (metric calculation)
  - Stateless: creates fresh components for each run() call
  - Thread-safe: no shared mutable state

Usage:
    from modules.backtesting.engine import BacktestEngine
    from modules.strategies.sma_crossover import SMACrossoverStrategy
    from modules.backtesting.data_handler import DataHandler

    engine = BacktestEngine(initial_balance=Decimal("14"))
    handler = DataHandler()
    snapshots = handler.load("data/BTCUSDT_1h.csv")
    strategy = SMACrossoverStrategy(...)

    result = engine.run(snapshots, strategy)
    print(f"Return: {result.return_pct:.2f}%")
    print(f"Sharpe: {result.metrics.sharpe_ratio:.3f}")
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from core.analytics.metrics_result import MetricsResult
from core.analytics.performance_metrics import calculate_metrics
from core.backtest.backtest_result import BacktestResult
from core.backtest.backtest_runner import BacktestRunner
from core.contracts.market_snapshot import MarketSnapshot
from core.events.event_bus import EventBus
from core.execution.execution_engine import ExecutionConfig, ExecutionEngine
from core.order.order_manager import OrderManager
from core.position.position_manager import PositionManager
from core.risk.risk_engine import RiskConfig, RiskEngine
from core.strategy.strategy import Strategy
from core.time.clock import SimulatedClock
from core.wallet.wallet import Wallet
from core.wallet.wallet_manager import WalletManager


# ── Result ─────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class BacktestEngineResult:
    """
    Combined result from BacktestEngine.run().

    Merges BacktestResult (equity curve, positions) with
    MetricsResult (Sharpe, drawdown, win rate) and includes
    a list of fill events captured during the run.

    Attributes:
        backtest:  Raw BacktestResult (equity curve, trades, wallet).
        metrics:   Calculated performance metrics.
        fills:     List of OrderFilled event metadata dicts.
        strategy_id: ID of the strategy that generated this result.
        n_snapshots: Number of candles processed.
    """
    backtest: BacktestResult
    metrics: MetricsResult
    fills: list[dict]
    strategy_id: str
    n_snapshots: int

    # Convenience aliases
    @property
    def return_pct(self) -> Decimal:
        return self.backtest.return_pct

    @property
    def total_pnl(self) -> Decimal:
        return self.backtest.total_pnl

    @property
    def trades(self) -> int:
        return self.backtest.trades

    @property
    def sharpe(self) -> Decimal | None:
        return self.metrics.sharpe_ratio

    @property
    def max_drawdown_pct(self) -> Decimal:
        return self.metrics.max_drawdown_pct

    @property
    def win_rate_pct(self) -> Decimal | None:
        return self.metrics.win_rate_pct

    @property
    def equity_curve(self) -> list[Decimal]:
        return self.backtest.equity_curve

    def to_dict(self) -> dict:
        """Serialisable summary for reporting and comparison."""
        return {
            "strategy_id":    self.strategy_id,
            "return_pct":     float(self.return_pct),
            "total_pnl":      float(self.total_pnl),
            "trades":         self.trades,
            "sharpe":         float(self.sharpe) if self.sharpe else None,
            "max_dd_pct":     float(self.max_drawdown_pct),
            "win_rate_pct":   float(self.win_rate_pct) if self.win_rate_pct else None,
            "n_snapshots":    self.n_snapshots,
            "start_balance":  float(self.backtest.start_balance),
            "end_balance":    float(self.backtest.end_balance),
        }


# ── Engine ─────────────────────────────────────────────────────────────────────

class BacktestEngine:
    """
    High-level backtesting engine.

    Assembles the full QuantumTrade component graph and runs a
    strategy against historical snapshots. Each call to run() is
    completely independent — no state is shared between calls.

    Args:
        initial_balance: Starting USDT balance (default: 14.0).
        max_position_pct: Max fraction of balance per position (default: 0.5).
        max_trades_per_day: Risk engine daily trade cap (default: 50).
        min_notional: Minimum order value in USDT (default: 5.50).
        fill_policy: Execution fill policy (default: "IMMEDIATE").

    Example:
        >>> engine = BacktestEngine(initial_balance=Decimal("14"))
        >>> result = engine.run(snapshots, strategy)
        >>> print(f"Sharpe: {result.sharpe}")
    """

    def __init__(
        self,
        initial_balance: Decimal = Decimal("14"),
        max_position_pct: Decimal = Decimal("0.50"),
        max_trades_per_day: int = 50,
        min_notional: Decimal = Decimal("5.50"),
        fill_policy: str = "IMMEDIATE",
    ) -> None:
        self._initial_balance    = initial_balance
        self._max_position_pct   = max_position_pct
        self._max_trades_per_day = max_trades_per_day
        self._min_notional       = min_notional
        self._fill_policy        = fill_policy

    def run(
        self,
        snapshots: list[MarketSnapshot],
        strategy: Strategy,
        start_time: datetime | None = None,
    ) -> BacktestEngineResult:
        """
        Run a full backtest.

        Creates a fresh component graph, replays all snapshots through
        the strategy, captures fills, and returns combined results.

        Args:
            snapshots: Ordered historical MarketSnapshot list (oldest first).
            strategy: Strategy instance to evaluate.
            start_time: Simulation start time (default: first snapshot time).

        Returns:
            BacktestEngineResult with full metrics and fill log.

        Raises:
            ValueError: If snapshots is empty.
        """
        if not snapshots:
            raise ValueError("snapshots must be non-empty")

        t0 = start_time or snapshots[0].timestamp

        # Build fresh component graph
        event_bus = EventBus()
        clock     = SimulatedClock(initial_time=t0)
        wallet    = Wallet(balance=self._initial_balance)
        wm = WalletManager(wallet, event_bus, clock)
        pm = PositionManager(event_bus, clock)
        rm = RiskEngine(RiskConfig(
            max_position_size_pct=self._max_position_pct,
            max_trades_per_day=self._max_trades_per_day,
            min_notional=self._min_notional,
        ))
        om = OrderManager(rm, event_bus, clock)
        ee = ExecutionEngine(event_bus, clock, ExecutionConfig(fill_policy=self._fill_policy))
        runner = BacktestRunner(
            strategy=strategy,
            order_manager=om,
            execution_engine=ee,
            wallet_manager=wm,
            position_manager=pm,
            event_bus=event_bus,
            clock=clock,
        )

        # Capture fills
        fills: list[dict] = []
        event_bus.subscribe("OrderFilled", lambda e: fills.append(dict(e.metadata)))

        # Run
        backtest = runner.run(snapshots)
        metrics  = calculate_metrics(backtest)

        # Infer strategy_id
        sid = getattr(strategy, "strategy_id", None) or type(strategy).__name__

        return BacktestEngineResult(
            backtest=backtest,
            metrics=metrics,
            fills=fills,
            strategy_id=sid,
            n_snapshots=len(snapshots),
        )

    def run_many(
        self,
        snapshots: list[MarketSnapshot],
        strategies: list[Strategy],
    ) -> list[BacktestEngineResult]:
        """
        Run multiple strategies against the same snapshot sequence.

        Each strategy gets a fresh component graph — no shared state.

        Args:
            snapshots: Common historical data for all runs.
            strategies: Strategy instances to compare.

        Returns:
            List of BacktestEngineResult in the same order as strategies.
        """
        return [self.run(snapshots, s) for s in strategies]

    def run_ranked(
        self,
        snapshots: list[MarketSnapshot],
        strategies: list[Strategy],
        rank_by: str = "sharpe",
    ) -> list[BacktestEngineResult]:
        """
        Run multiple strategies and return them ranked by metric.

        Args:
            snapshots: Common historical data.
            strategies: Strategy instances to compare.
            rank_by: Metric to rank by. One of:
                     "sharpe", "return_pct", "max_drawdown_pct" (lower=better),
                     "trades", "win_rate_pct".

        Returns:
            Results sorted best-first by the chosen metric.
        """
        results = self.run_many(snapshots, strategies)
        reverse = rank_by != "max_drawdown_pct"

        def _key(r: BacktestEngineResult) -> float:
            val = getattr(r, rank_by, None)
            if val is None:
                return -1e9 if reverse else 1e9
            return float(val)

        return sorted(results, key=_key, reverse=reverse)
