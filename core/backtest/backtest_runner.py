"""
BacktestRunner - Deterministic backtest orchestration engine.

This module implements the BacktestRunner which coordinates
historical market data replay through the trading system.

Classes:
    BacktestRunner: Orchestrates backtest execution

Architectural rationale:
    - Pure orchestration (no trading logic)
    - Event-driven coordination
    - Deterministic replay
    - Strategy isolation via interface
"""

from collections.abc import Iterable
from decimal import Decimal

from core.backtest.backtest_result import BacktestResult
from core.contracts.market_snapshot import MarketSnapshot
from core.events.event_bus import EventBus
from core.execution.execution_engine import ExecutionEngine
from core.order.order_manager import OrderManager
from core.position.position_manager import PositionManager
from core.strategy.strategy import Strategy
from core.time.clock import SimulatedClock
from core.wallet.wallet_manager import WalletManager


class BacktestRunner:
    """
    Deterministic backtest orchestration engine.

    BacktestRunner coordinates the flow of historical market data through
    the trading system, allowing strategies to be backtested in a
    deterministic, event-driven manner.

    Responsibilities:
        - Replay historical MarketSnapshots
        - Feed snapshots to Strategy
        - Process TradeIntents through OrderManager
        - Execute approved orders via ExecutionEngine
        - Track equity curve
        - Produce BacktestResult

    Does NOT:
        - Contain trading logic (delegates to Strategy)
        - Contain risk logic (delegates to RiskEngine via OrderManager)
        - Contain execution logic (delegates to ExecutionEngine)
        - Modify domain objects directly

    Example:
        >>> runner = BacktestRunner(
        ...     strategy=my_strategy,
        ...     order_manager=order_manager,
        ...     execution_engine=execution_engine,
        ...     wallet_manager=wallet_manager,
        ...     position_manager=position_manager,
        ...     event_bus=event_bus,
        ...     clock=clock,
        ... )
        >>>
        >>> result = runner.run(historical_snapshots)
        >>> print(f"Return: {result.return_pct}%")
    """

    def __init__(
        self,
        strategy: Strategy,
        order_manager: OrderManager,
        execution_engine: ExecutionEngine,
        wallet_manager: WalletManager,
        position_manager: PositionManager,
        event_bus: EventBus,
        clock: SimulatedClock,
    ) -> None:
        """
        Initialize BacktestRunner with dependencies.

        Args:
            strategy: Trading strategy to backtest
            order_manager: Order intent processor
            execution_engine: Paper execution engine
            wallet_manager: Capital manager
            position_manager: Position tracker
            event_bus: Event bus for coordination
            clock: Simulated clock for deterministic time
        """
        self.strategy = strategy
        self.order_manager = order_manager
        self.execution_engine = execution_engine
        self.wallet_manager = wallet_manager
        self.position_manager = position_manager
        self.event_bus = event_bus
        self.clock = clock

        # Track metrics
        self.equity_curve: list[Decimal] = []
        self.trade_count = 0
        self.start_balance = wallet_manager.current_wallet.balance

        # Track last snapshot price for unrealized PnL calculation
        self._last_snapshot: MarketSnapshot | None = None

        # Subscribe to filled orders to count trades
        self.event_bus.subscribe("OrderFilled", self._on_order_filled)
        self.event_bus.subscribe("OrderPartiallyFilled", self._on_order_filled)

    def run(self, snapshots: Iterable[MarketSnapshot]) -> BacktestResult:
        """
        Run backtest over historical market snapshots.

        Execution flow for each snapshot:
        1. Advance clock to snapshot.timestamp
        2. Evaluate strategy → StrategyResult
        3. Process each TradeIntent → Order
        4. Execute approved orders
        5. WalletManager & PositionManager react via events
        6. Record equity

        Args:
            snapshots: Historical market snapshots to replay

        Returns:
            BacktestResult with performance metrics

        Note:
            This method is deterministic. Running with the same snapshots
            will produce identical results.
        """
        # Reset state
        self.equity_curve = []
        self.trade_count = 0
        self.start_balance = self.wallet_manager.current_wallet.balance
        self._last_snapshot = None

        # Process each snapshot
        for snapshot in snapshots:
            self._process_snapshot(snapshot)

        # Calculate final metrics
        return self._create_result()

    def _process_snapshot(self, snapshot: MarketSnapshot) -> None:
        """
        Process single market snapshot.

        Args:
            snapshot: Market snapshot to process
        """
        # 1. Advance clock
        self.clock.set_time(snapshot.timestamp)
        self._last_snapshot = snapshot

        # 2. Evaluate strategy (pass real positions for state sync)
        strategy_result = self.strategy.evaluate(
            snapshot,
            positions=self.position_manager.all_positions(),
        )

        # 3. Process each trade intent
        for intent in strategy_result.intents:
            order = self.order_manager.process_intent(
                intent=intent,
                wallet=self.wallet_manager.current_wallet,
                positions=self.position_manager.all_positions(),
                trades_today=self.trade_count,
                current_market_price=snapshot.last_trade_price,  # needed for MARKET orders
            )

            # 4. Execute approved orders
            # (Only APPROVED orders should reach ExecutionEngine)
            if order.state.name == "APPROVED":
                # Execute order against current market snapshot
                self.execution_engine.execute(order, snapshot)

        # 5. WalletManager & PositionManager react via EventBus
        # (This happens automatically through event subscriptions)

        # 6. Record equity
        self._record_equity()

    def _record_equity(self) -> None:
        """
        Record current total equity = cash balance + unrealized PnL of open positions.

        Uses the current snapshot price for marking positions to market.
        """
        current_equity = self.wallet_manager.current_wallet.balance

        if self._last_snapshot is not None:
            mark_price = self._last_snapshot.close_price or self._last_snapshot.last_trade_price
            for pos in self.position_manager.all_positions().values():
                if not pos.is_closed and pos.quantity > 0:
                    unrealized = (mark_price - pos.avg_price) * pos.quantity
                    current_equity += pos.quantity * pos.avg_price + unrealized

        self.equity_curve.append(current_equity)

    def _on_order_filled(self, event) -> None:
        """
        Count filled orders for trade statistics.

        Args:
            event: OrderFilled event
        """
        self.trade_count += 1

    def _create_result(self) -> BacktestResult:
        """
        Create final BacktestResult using total equity (cash + open positions).
        """
        # Cash balance
        cash_balance = self.wallet_manager.current_wallet.balance

        # Add unrealized value of open positions marked at last price
        position_value = Decimal("0")
        if self._last_snapshot is not None:
            mark_price = self._last_snapshot.close_price or self._last_snapshot.last_trade_price
            for pos in self.position_manager.all_positions().values():
                if not pos.is_closed and pos.quantity > 0:
                    position_value += pos.quantity * mark_price

        end_balance = cash_balance + position_value
        total_pnl = end_balance - self.start_balance

        # Avoid division by zero
        if self.start_balance == 0:
            return_pct = Decimal("0")
        else:
            return_pct = (total_pnl / self.start_balance) * Decimal("100")

        return BacktestResult(
            start_balance=self.start_balance,
            end_balance=end_balance,
            total_pnl=total_pnl,
            return_pct=return_pct,
            trades=self.trade_count,
            equity_curve=self.equity_curve.copy(),
            positions=self.position_manager.all_positions(),
            wallet=self.wallet_manager.current_wallet,
        )
