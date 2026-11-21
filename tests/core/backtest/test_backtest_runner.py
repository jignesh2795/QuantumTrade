"""
Unit tests for core.backtest.backtest_runner module.

Tests cover:
    - No trades scenario
    - Single profitable trade
    - Losing trade
    - Multiple trades across snapshots
    - Deterministic repeatability
    - Wallet and Position integration
    - Equity curve correctness
    - Multiple intents from strategy
    - Risk rejection path
    - Partial fills
    - Multi-symbol trading
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from core.backtest.backtest_runner import BacktestRunner
from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.events.event_bus import EventBus
from core.execution.execution_engine import ExecutionConfig, ExecutionEngine
from core.order.order_manager import OrderManager
from core.position.position_manager import PositionManager
from core.risk.risk_engine import RiskConfig, RiskEngine
from core.strategy.strategy import Strategy
from core.time.clock import SimulatedClock
from core.wallet.wallet import Wallet
from core.wallet.wallet_manager import WalletManager


class DummyStrategy(Strategy):
    """Simple strategy for testing that always buys."""

    def __init__(self, buy_quantity: Decimal = Decimal("1.0")):
        self.buy_quantity = buy_quantity

    def evaluate(self, snapshot: MarketSnapshot, positions=None) -> StrategyResult:
        """Always generate a BUY intent."""
        intent = TradeIntent(
            symbol=snapshot.symbol,
            side="BUY",
            order_type="LIMIT",
            price=snapshot.last_trade_price,
            quantity=self.buy_quantity,
            strategy_id="dummy",
        )
        return StrategyResult(intents=[intent])


class NoTradeStrategy(Strategy):
    """Strategy that never trades."""

    def evaluate(self, snapshot: MarketSnapshot, positions=None) -> StrategyResult:
        """Never generate intents."""
        return StrategyResult(intents=[])


class BuyThenSellStrategy(Strategy):
    """Strategy that buys on first snapshot, sells on second."""

    def __init__(self):
        self.snapshot_count = 0

    def evaluate(self, snapshot: MarketSnapshot, positions=None) -> StrategyResult:
        """Buy on first snapshot, sell on second."""
        self.snapshot_count += 1

        if self.snapshot_count == 1:
            # First snapshot - buy
            intent = TradeIntent(
                symbol=snapshot.symbol,
                side="BUY",
                order_type="LIMIT",
                price=snapshot.last_trade_price,
                quantity=Decimal("10"),
                strategy_id="buy_then_sell",
            )
        elif self.snapshot_count == 2:
            # Second snapshot - sell
            intent = TradeIntent(
                symbol=snapshot.symbol,
                side="SELL",
                order_type="LIMIT",
                price=snapshot.last_trade_price,
                quantity=Decimal("10"),
                strategy_id="buy_then_sell",
            )
        else:
            # No more trades
            return StrategyResult(intents=[])

        return StrategyResult(intents=[intent])


class MultiIntentStrategy(Strategy):
    """Strategy that generates multiple intents per snapshot."""

    def evaluate(self, snapshot: MarketSnapshot, positions=None) -> StrategyResult:
        """Generate multiple BUY intents."""
        intents = [
            TradeIntent(
                symbol=snapshot.symbol,
                side="BUY",
                order_type="LIMIT",
                price=snapshot.last_trade_price,
                quantity=Decimal("1.0"),
                strategy_id="multi",
            ),
            TradeIntent(
                symbol=snapshot.symbol,
                side="BUY",
                order_type="LIMIT",
                price=snapshot.last_trade_price,
                quantity=Decimal("2.0"),
                strategy_id="multi",
            ),
        ]
        return StrategyResult(intents=intents)


class MultiSymbolStrategy(Strategy):
    """Strategy that trades multiple symbols."""

    def evaluate(self, snapshot: MarketSnapshot, positions=None) -> StrategyResult:
        """Buy current symbol — uses small fixed notional (00) for any symbol."""
        # Use 00 notional to avoid risk rejection across different price levels
        price = snapshot.last_trade_price
        quantity = (Decimal("100") / price).quantize(Decimal("0.00001"))
        intent = TradeIntent(
            symbol=snapshot.symbol,
            side="BUY",
            order_type="LIMIT",
            price=price,
            quantity=quantity,
            strategy_id="multi_symbol",
        )
        return StrategyResult(intents=[intent])


class TestBacktestRunnerNoTrades:
    """Test backtest with no trades."""

    def test_no_trades_balance_unchanged(self) -> None:
        """Test that balance is unchanged when no trades occur."""
        # Setup
        start_time = datetime(2024, 1, 1, tzinfo=timezone.utc)
        clock = SimulatedClock(start_time)
        event_bus = EventBus()

        wallet = Wallet(balance=Decimal("10000"))
        wallet_manager = WalletManager(wallet, event_bus, clock)
        position_manager = PositionManager(event_bus, clock)

        risk_engine = RiskEngine(RiskConfig())
        order_manager = OrderManager(risk_engine, event_bus, clock)

        exec_config = ExecutionConfig(fill_policy="IMMEDIATE", fee_rate=Decimal("0"))
        execution_engine = ExecutionEngine(event_bus, clock, exec_config)

        strategy = NoTradeStrategy()
        runner = BacktestRunner(
            strategy=strategy,
            order_manager=order_manager,
            execution_engine=execution_engine,
            wallet_manager=wallet_manager,
            position_manager=position_manager,
            event_bus=event_bus,
            clock=clock,
        )

        # Create snapshots
        snapshots = [
            MarketSnapshot(
                symbol="BTCUSDT",
                timestamp=start_time + timedelta(minutes=i),
                last_trade_price=Decimal("50000"),
            )
            for i in range(10)
        ]

        # Run backtest
        result = runner.run(snapshots)

        # Verify no trading
        assert result.start_balance == Decimal("10000")
        assert result.end_balance == Decimal("10000")
        assert result.total_pnl == Decimal("0")
        assert result.return_pct == Decimal("0")
        assert result.trades == 0
        assert len(result.equity_curve) == 10


class TestBacktestRunnerProfitableTrace:
    """Test backtest with profitable trade."""

    def test_single_profitable_trade(self) -> None:
        """Test backtest with one profitable trade."""
        # Setup
        start_time = datetime(2024, 1, 1, tzinfo=timezone.utc)
        clock = SimulatedClock(start_time)
        event_bus = EventBus()

        wallet = Wallet(balance=Decimal("10000"))
        wallet_manager = WalletManager(wallet, event_bus, clock)
        position_manager = PositionManager(event_bus, clock)

        risk_engine = RiskEngine(RiskConfig())
        order_manager = OrderManager(risk_engine, event_bus, clock)

        exec_config = ExecutionConfig(fill_policy="IMMEDIATE", fee_rate=Decimal("0"))
        execution_engine = ExecutionEngine(event_bus, clock, exec_config)

        strategy = BuyThenSellStrategy()
        runner = BacktestRunner(
            strategy=strategy,
            order_manager=order_manager,
            execution_engine=execution_engine,
            wallet_manager=wallet_manager,
            position_manager=position_manager,
            event_bus=event_bus,
            clock=clock,
        )

        # Create snapshots - buy at 100, sell at 120
        snapshots = [
            MarketSnapshot(
                symbol="BTCUSDT",
                timestamp=start_time,
                last_trade_price=Decimal("100"),
            ),
            MarketSnapshot(
                symbol="BTCUSDT",
                timestamp=start_time + timedelta(minutes=1),
                last_trade_price=Decimal("120"),
            ),
        ]

        # Run backtest
        result = runner.run(snapshots)

        # Verify profitable trade
        # Buy 10 @ 100 = -1000, Sell 10 @ 120 = +1200, Profit = 200
        assert result.start_balance == Decimal("10000")
        assert result.end_balance == Decimal("10200")
        assert result.total_pnl == Decimal("200")
        assert result.return_pct == Decimal("2.0")
        assert result.trades == 2  # 1 buy + 1 sell

        # Verify position closed
        position = result.positions.get("BTCUSDT")
        assert position is not None
        assert position.quantity == Decimal("0")
        assert position.realized_pnl == Decimal("200")


class TestBacktestRunnerLosingTrade:
    """Test backtest with losing trade."""

    def test_losing_trade(self) -> None:
        """Test backtest with one losing trade."""
        # Setup
        start_time = datetime(2024, 1, 1, tzinfo=timezone.utc)
        clock = SimulatedClock(start_time)
        event_bus = EventBus()

        wallet = Wallet(balance=Decimal("10000"))
        wallet_manager = WalletManager(wallet, event_bus, clock)
        position_manager = PositionManager(event_bus, clock)

        risk_engine = RiskEngine(RiskConfig())
        order_manager = OrderManager(risk_engine, event_bus, clock)

        exec_config = ExecutionConfig(fill_policy="IMMEDIATE", fee_rate=Decimal("0"))
        execution_engine = ExecutionEngine(event_bus, clock, exec_config)

        strategy = BuyThenSellStrategy()
        runner = BacktestRunner(
            strategy=strategy,
            order_manager=order_manager,
            execution_engine=execution_engine,
            wallet_manager=wallet_manager,
            position_manager=position_manager,
            event_bus=event_bus,
            clock=clock,
        )

        # Create snapshots - buy at 120, sell at 100 (loss)
        snapshots = [
            MarketSnapshot(
                symbol="BTCUSDT",
                timestamp=start_time,
                last_trade_price=Decimal("120"),
            ),
            MarketSnapshot(
                symbol="BTCUSDT",
                timestamp=start_time + timedelta(minutes=1),
                last_trade_price=Decimal("100"),
            ),
        ]

        # Run backtest
        result = runner.run(snapshots)

        # Verify losing trade
        # Buy 10 @ 120 = -1200, Sell 10 @ 100 = +1000, Loss = -200
        assert result.start_balance == Decimal("10000")
        assert result.end_balance == Decimal("9800")
        assert result.total_pnl == Decimal("-200")
        assert result.return_pct == Decimal("-2.0")
        assert result.trades == 2


class TestBacktestRunnerMultipleTrades:
    """Test backtest with multiple trades."""

    def test_multiple_trades_across_snapshots(self) -> None:
        """Test backtest with multiple trades across snapshots."""
        # Setup
        start_time = datetime(2024, 1, 1, tzinfo=timezone.utc)
        clock = SimulatedClock(start_time)
        event_bus = EventBus()

        wallet = Wallet(balance=Decimal("10000"))
        wallet_manager = WalletManager(wallet, event_bus, clock)
        position_manager = PositionManager(event_bus, clock)

        risk_engine = RiskEngine(RiskConfig())
        order_manager = OrderManager(risk_engine, event_bus, clock)

        exec_config = ExecutionConfig(fill_policy="IMMEDIATE", fee_rate=Decimal("0"))
        execution_engine = ExecutionEngine(event_bus, clock, exec_config)

        # Strategy that buys small amount each snapshot
        strategy = DummyStrategy(buy_quantity=Decimal("0.1"))
        runner = BacktestRunner(
            strategy=strategy,
            order_manager=order_manager,
            execution_engine=execution_engine,
            wallet_manager=wallet_manager,
            position_manager=position_manager,
            event_bus=event_bus,
            clock=clock,
        )

        # Create 5 snapshots
        snapshots = [
            MarketSnapshot(
                symbol="BTCUSDT",
                timestamp=start_time + timedelta(minutes=i),
                last_trade_price=Decimal("100"),
            )
            for i in range(5)
        ]

        # Run backtest
        result = runner.run(snapshots)

        # Verify multiple trades
        assert result.trades == 5
        # Each trade: buy 0.1 @ 100 = 10
        # Total cost: 5 * 10 = 50
        # end_balance = cash + open position value = 9950 + 0.5*100 = 10000
        assert result.end_balance == Decimal("10000")


class TestBacktestRunnerDeterminism:
    """Test deterministic repeatability."""

    def test_deterministic_repeatability(self) -> None:
        """Test that same snapshots produce same results."""
        start_time = datetime(2024, 1, 1, tzinfo=timezone.utc)

        snapshots = [
            MarketSnapshot(
                symbol="BTCUSDT",
                timestamp=start_time + timedelta(minutes=i),
                last_trade_price=Decimal("100") + Decimal(i),
            )
            for i in range(5)
        ]

        def run_backtest():
            clock = SimulatedClock(start_time)
            event_bus = EventBus()

            wallet = Wallet(balance=Decimal("10000"))
            wallet_manager = WalletManager(wallet, event_bus, clock)
            position_manager = PositionManager(event_bus, clock)

            risk_engine = RiskEngine(RiskConfig())
            order_manager = OrderManager(risk_engine, event_bus, clock)

            exec_config = ExecutionConfig(fill_policy="IMMEDIATE", fee_rate=Decimal("0"))
            execution_engine = ExecutionEngine(event_bus, clock, exec_config)

            strategy = DummyStrategy(buy_quantity=Decimal("0.1"))
            runner = BacktestRunner(
                strategy=strategy,
                order_manager=order_manager,
                execution_engine=execution_engine,
                wallet_manager=wallet_manager,
                position_manager=position_manager,
                event_bus=event_bus,
                clock=clock,
            )

            return runner.run(snapshots)

        # Run twice
        result1 = run_backtest()
        result2 = run_backtest()

        # Verify identical results
        assert result1.start_balance == result2.start_balance
        assert result1.end_balance == result2.end_balance
        assert result1.total_pnl == result2.total_pnl
        assert result1.return_pct == result2.return_pct
        assert result1.trades == result2.trades
        assert result1.equity_curve == result2.equity_curve


class TestBacktestRunnerEquityCurve:
    """Test equity curve correctness."""

    def test_equity_curve_one_entry_per_snapshot(self) -> None:
        """Test that equity curve has one entry per snapshot."""
        # Setup
        start_time = datetime(2024, 1, 1, tzinfo=timezone.utc)
        clock = SimulatedClock(start_time)
        event_bus = EventBus()

        wallet = Wallet(balance=Decimal("10000"))
        wallet_manager = WalletManager(wallet, event_bus, clock)
        position_manager = PositionManager(event_bus, clock)

        risk_engine = RiskEngine(RiskConfig())
        order_manager = OrderManager(risk_engine, event_bus, clock)

        exec_config = ExecutionConfig(fill_policy="IMMEDIATE", fee_rate=Decimal("0"))
        execution_engine = ExecutionEngine(event_bus, clock, exec_config)

        strategy = NoTradeStrategy()
        runner = BacktestRunner(
            strategy=strategy,
            order_manager=order_manager,
            execution_engine=execution_engine,
            wallet_manager=wallet_manager,
            position_manager=position_manager,
            event_bus=event_bus,
            clock=clock,
        )

        # Create 20 snapshots
        snapshots = [
            MarketSnapshot(
                symbol="BTCUSDT",
                timestamp=start_time + timedelta(minutes=i),
                last_trade_price=Decimal("100"),
            )
            for i in range(20)
        ]

        # Run backtest
        result = runner.run(snapshots)

        # Verify equity curve length
        assert len(result.equity_curve) == 20

        # All entries should be Decimal
        for equity in result.equity_curve:
            assert isinstance(equity, Decimal)


class TestBacktestRunnerMultipleIntents:
    """Test strategy producing multiple intents."""

    def test_strategy_producing_multiple_intents(self) -> None:
        """Test that strategy can produce multiple intents per snapshot."""
        # Setup
        start_time = datetime(2024, 1, 1, tzinfo=timezone.utc)
        clock = SimulatedClock(start_time)
        event_bus = EventBus()

        wallet = Wallet(balance=Decimal("10000"))
        wallet_manager = WalletManager(wallet, event_bus, clock)
        position_manager = PositionManager(event_bus, clock)

        risk_engine = RiskEngine(RiskConfig())
        order_manager = OrderManager(risk_engine, event_bus, clock)

        exec_config = ExecutionConfig(fill_policy="IMMEDIATE", fee_rate=Decimal("0"))
        execution_engine = ExecutionEngine(event_bus, clock, exec_config)

        strategy = MultiIntentStrategy()
        runner = BacktestRunner(
            strategy=strategy,
            order_manager=order_manager,
            execution_engine=execution_engine,
            wallet_manager=wallet_manager,
            position_manager=position_manager,
            event_bus=event_bus,
            clock=clock,
        )

        # Create 1 snapshot
        snapshots = [
            MarketSnapshot(
                symbol="BTCUSDT",
                timestamp=start_time,
                last_trade_price=Decimal("100"),
            )
        ]

        # Run backtest
        result = runner.run(snapshots)

        # Verify multiple trades from one snapshot
        # Should have 2 filled orders (buy 1.0, buy 2.0)
        assert result.trades == 2


class TestBacktestRunnerRiskRejection:
    """Test risk rejection path."""

    def test_risk_rejection_no_balance_change(self) -> None:
        """Test that rejected orders don't affect balance."""
        # Setup
        start_time = datetime(2024, 1, 1, tzinfo=timezone.utc)
        clock = SimulatedClock(start_time)
        event_bus = EventBus()

        # Very small balance to trigger rejections
        wallet = Wallet(balance=Decimal("10"))
        wallet_manager = WalletManager(wallet, event_bus, clock)
        position_manager = PositionManager(event_bus, clock)

        risk_engine = RiskEngine(RiskConfig())
        order_manager = OrderManager(risk_engine, event_bus, clock)

        exec_config = ExecutionConfig(fill_policy="IMMEDIATE", fee_rate=Decimal("0"))
        execution_engine = ExecutionEngine(event_bus, clock, exec_config)

        # Strategy tries to buy expensive asset
        strategy = DummyStrategy(buy_quantity=Decimal("10"))
        runner = BacktestRunner(
            strategy=strategy,
            order_manager=order_manager,
            execution_engine=execution_engine,
            wallet_manager=wallet_manager,
            position_manager=position_manager,
            event_bus=event_bus,
            clock=clock,
        )

        # Create snapshot with high price
        snapshots = [
            MarketSnapshot(
                symbol="BTCUSDT",
                timestamp=start_time,
                last_trade_price=Decimal("1000"),  # Too expensive
            )
        ]

        # Run backtest
        result = runner.run(snapshots)

        # Verify no trades (rejected by risk)
        assert result.trades == 0
        assert result.end_balance == Decimal("10")  # Unchanged


class TestBacktestRunnerPartialFills:
    """Test partial fill handling."""

    def test_partial_fills(self) -> None:
        """Test that partial fills are handled correctly."""
        # Setup
        start_time = datetime(2024, 1, 1, tzinfo=timezone.utc)
        clock = SimulatedClock(start_time)
        event_bus = EventBus()

        wallet = Wallet(balance=Decimal("10000"))
        wallet_manager = WalletManager(wallet, event_bus, clock)
        position_manager = PositionManager(event_bus, clock)

        risk_engine = RiskEngine(RiskConfig())
        order_manager = OrderManager(risk_engine, event_bus, clock)

        # Use PARTIAL fill policy
        exec_config = ExecutionConfig(
            fill_policy="PARTIAL",
            partial_fill_ratio=Decimal("0.5"), fee_rate=Decimal("0"),
        )
        execution_engine = ExecutionEngine(event_bus, clock, exec_config)

        strategy = DummyStrategy(buy_quantity=Decimal("10"))
        runner = BacktestRunner(
            strategy=strategy,
            order_manager=order_manager,
            execution_engine=execution_engine,
            wallet_manager=wallet_manager,
            position_manager=position_manager,
            event_bus=event_bus,
            clock=clock,
        )

        # Create 2 snapshots to allow partial fill completion
        snapshots = [
            MarketSnapshot(
                symbol="BTCUSDT",
                timestamp=start_time,
                last_trade_price=Decimal("100"),
            ),
            MarketSnapshot(
                symbol="BTCUSDT",
                timestamp=start_time + timedelta(minutes=1),
                last_trade_price=Decimal("100"),
            ),
        ]

        # Run backtest
        result = runner.run(snapshots)

        # Verify partial fills counted
        # First snapshot: 1 partial fill (5 units)
        # Second snapshot: 1 final fill (5 units) + 1 new order partial (5 units)
        # Total trades >= 2
        assert result.trades >= 2


class TestBacktestRunnerMultiSymbol:
    """Test multi-symbol trading."""

    def test_multi_symbol_trading(self) -> None:
        """Test trading multiple symbols."""
        # Setup
        start_time = datetime(2024, 1, 1, tzinfo=timezone.utc)
        clock = SimulatedClock(start_time)
        event_bus = EventBus()

        wallet = Wallet(balance=Decimal("10000"))
        wallet_manager = WalletManager(wallet, event_bus, clock)
        position_manager = PositionManager(event_bus, clock)

        risk_engine = RiskEngine(RiskConfig())
        order_manager = OrderManager(risk_engine, event_bus, clock)

        exec_config = ExecutionConfig(fill_policy="IMMEDIATE", fee_rate=Decimal("0"))
        execution_engine = ExecutionEngine(event_bus, clock, exec_config)

        strategy = MultiSymbolStrategy()
        runner = BacktestRunner(
            strategy=strategy,
            order_manager=order_manager,
            execution_engine=execution_engine,
            wallet_manager=wallet_manager,
            position_manager=position_manager,
            event_bus=event_bus,
            clock=clock,
        )

        # Create snapshots for different symbols
        snapshots = [
            MarketSnapshot(
                symbol="BTCUSDT",
                timestamp=start_time,
                last_trade_price=Decimal("50000"),
            ),
            MarketSnapshot(
                symbol="ETHUSDT",
                timestamp=start_time + timedelta(minutes=1),
                last_trade_price=Decimal("2500"),
            ),
        ]

        # Run backtest
        result = runner.run(snapshots)

        # Verify multiple positions
        assert len(result.positions) == 2
        assert "BTCUSDT" in result.positions
        assert "ETHUSDT" in result.positions
        assert result.trades == 2


class TestBacktestRunnerWalletIntegration:
    """Test wallet integration."""

    def test_wallet_state_updated(self) -> None:
        """Test that wallet state is properly updated."""
        # Setup
        start_time = datetime(2024, 1, 1, tzinfo=timezone.utc)
        clock = SimulatedClock(start_time)
        event_bus = EventBus()

        initial_balance = Decimal("10000")
        wallet = Wallet(balance=initial_balance)
        wallet_manager = WalletManager(wallet, event_bus, clock)
        position_manager = PositionManager(event_bus, clock)

        risk_engine = RiskEngine(RiskConfig())
        order_manager = OrderManager(risk_engine, event_bus, clock)

        exec_config = ExecutionConfig(fill_policy="IMMEDIATE", fee_rate=Decimal("0"))
        execution_engine = ExecutionEngine(event_bus, clock, exec_config)

        strategy = DummyStrategy(buy_quantity=Decimal("1.0"))
        runner = BacktestRunner(
            strategy=strategy,
            order_manager=order_manager,
            execution_engine=execution_engine,
            wallet_manager=wallet_manager,
            position_manager=position_manager,
            event_bus=event_bus,
            clock=clock,
        )

        # Create snapshot
        snapshots = [
            MarketSnapshot(
                symbol="BTCUSDT",
                timestamp=start_time,
                last_trade_price=Decimal("100"),
            )
        ]

        # Run backtest
        result = runner.run(snapshots)

        # Verify wallet updated
        # Bought 1.0 @ 100 = 100 spent
        assert result.wallet.balance == initial_balance - Decimal("100")
        assert result.wallet.reserved == Decimal("0")


class TestBacktestRunnerPositionIntegration:
    """Test position integration."""

    def test_position_state_updated(self) -> None:
        """Test that position state is properly updated."""
        # Setup
        start_time = datetime(2024, 1, 1, tzinfo=timezone.utc)
        clock = SimulatedClock(start_time)
        event_bus = EventBus()

        wallet = Wallet(balance=Decimal("10000"))
        wallet_manager = WalletManager(wallet, event_bus, clock)
        position_manager = PositionManager(event_bus, clock)

        risk_engine = RiskEngine(RiskConfig())
        order_manager = OrderManager(risk_engine, event_bus, clock)

        exec_config = ExecutionConfig(fill_policy="IMMEDIATE", fee_rate=Decimal("0"))
        execution_engine = ExecutionEngine(event_bus, clock, exec_config)

        strategy = DummyStrategy(buy_quantity=Decimal("5.0"))
        runner = BacktestRunner(
            strategy=strategy,
            order_manager=order_manager,
            execution_engine=execution_engine,
            wallet_manager=wallet_manager,
            position_manager=position_manager,
            event_bus=event_bus,
            clock=clock,
        )

        # Create snapshot
        snapshots = [
            MarketSnapshot(
                symbol="BTCUSDT",
                timestamp=start_time,
                last_trade_price=Decimal("100"),
            )
        ]

        # Run backtest
        result = runner.run(snapshots)

        # Verify position updated
        position = result.positions.get("BTCUSDT")
        assert position is not None
        assert position.quantity == Decimal("5.0")
        assert position.avg_price == Decimal("100")
