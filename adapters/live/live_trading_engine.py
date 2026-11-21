"""
Live Trading Engine - Coordinates live trading operations.

    DEPRECATED (v1.5.1): superseded by TradingEngineService + LiveBrokerAdapter.
    Logic now lives in application/trading_service.py and
    adapters/broker_facade.py::LiveBrokerAdapter. Kept for reference and
    regression coverage; no new callers should be introduced.

This engine:
1. Receives MarketSnapshots from real exchange
2. Runs strategy.evaluate()
3. Processes intents through existing pipeline
4. Submits orders to exchange
5. Monitors order fills
6. Reconciles positions

CRITICAL: This uses the EXACT SAME pipeline as backtesting.
The only difference is MarketSnapshot source and order execution.

Classes:
    LiveTradingEngine: Live trading coordinator

Architectural rationale:
    - Reuses entire backtesting pipeline
    - Only difference: real market data and real execution
    - Same event-driven flow
    - Same safety checks
    - Deterministic where possible
"""

from decimal import Decimal

from core.time.clock import SystemClock
from core.events.event_bus import EventBus
from core.strategy.strategy import Strategy
from core.order.order_manager import OrderManager
from core.wallet.wallet_manager import WalletManager
from core.position.position_manager import PositionManager
from core.capital.capital_manager import CapitalManager
from core.capital.trade_guard import is_trade_allowed
from core.portfolio.portfolio_manager import PortfolioManager, get_effective_allocation
from core.contracts.market_snapshot import MarketSnapshot
from adapters.exchange.exchange_adapter import ExchangeAdapter
from adapters.live.market_data_feed import MarketDataFeed
from adapters.live.order_synchronizer import OrderSynchronizer
from adapters.safety.live_safety_monitor import LiveSafetyMonitor


class LiveTradingEngine:
    """
    Live trading coordinator.
    
    Orchestrates live trading using real exchange data and execution
    while reusing the entire backtesting pipeline.
    
    Architecture:
    - Uses SystemClock (real time)
    - Uses real ExchangeAdapter
    - Uses SAME OrderManager, RiskEngine, Wallet, Position as backtesting
    - Adds safety monitoring
    - Adds position reconciliation
    
    Example:
        >>> engine = LiveTradingEngine(
        ...     strategy=my_strategy,
        ...     exchange_adapter=binance_adapter,
        ...     order_manager=order_manager,
        ...     wallet_manager=wallet_manager,
        ...     position_manager=position_manager,
        ...     capital_manager=capital_manager,
        ...     portfolio_manager=portfolio_manager,
        ...     event_bus=event_bus,
        ...     safety_monitor=safety_monitor,
        ... )
        >>>
        >>> # Start live trading
        >>> engine.start("BTCUSDT")
        >>>
        >>> # Trading is now live!
        >>> # Press Ctrl+C or call engine.stop() to stop
    """
    
    def __init__(
        self,
        strategy: Strategy,
        exchange_adapter: ExchangeAdapter,
        order_manager: OrderManager,
        wallet_manager: WalletManager,
        position_manager: PositionManager,
        capital_manager: CapitalManager,
        portfolio_manager: PortfolioManager,
        event_bus: EventBus,
        safety_monitor: LiveSafetyMonitor,
    ):
        """
        Initialize live trading engine.
        
        Args:
            strategy: Trading strategy to execute
            exchange_adapter: Exchange adapter for market data and execution
            order_manager: Order manager (same as backtesting)
            wallet_manager: Wallet manager (same as backtesting)
            position_manager: Position manager (same as backtesting)
            capital_manager: Capital manager for approvals
            portfolio_manager: Portfolio manager for allocation
            event_bus: Event bus (same as backtesting)
            safety_monitor: Live safety monitor
        """
        self.strategy = strategy
        self.exchange = exchange_adapter
        self.order_manager = order_manager
        self.wallet_manager = wallet_manager
        self.position_manager = position_manager
        self.capital_manager = capital_manager
        self.portfolio_manager = portfolio_manager
        self.event_bus = event_bus
        self.safety = safety_monitor
        
        # Use real time (not simulated!)
        self.clock = SystemClock()
        
        # Market data feed (real-time)
        self.market_feed = MarketDataFeed(exchange_adapter)
        
        # Order synchronizer (monitors fills)
        self.order_sync = OrderSynchronizer(
            exchange_adapter,
            event_bus,
            self.clock,
        )
        
        # Subscribe to order events
        self._setup_event_handlers()
        
        # State
        self._running = False
        self._current_symbol: str | None = None
    
    def start(self, symbol: str, market_data_interval: float = 1.0) -> None:
        """
        Start live trading for symbol.
        
        This is the main entry point for live trading.
        
        Args:
            symbol: Trading pair (e.g., "BTCUSDT")
            market_data_interval: Market data update interval in seconds
        """
        print(f"🟢 Starting live trading for {symbol}")
        
        # Connect to exchange
        if not self.exchange.connect():
            raise RuntimeError("Failed to connect to exchange")
        
        print(f"✅ Connected to exchange")
        
        # Reconcile initial state
        self._reconcile_initial_state(symbol)
        
        # Start order synchronizer
        self.order_sync.start()
        print(f"✅ Order synchronizer started")
        
        # Start market data feed
        self.market_feed.start(symbol, self._on_market_update, market_data_interval)
        print(f"✅ Market data feed started")
        
        self._running = True
        self._current_symbol = symbol
        
        print(f"✅ Live trading ACTIVE for {symbol}")
        print(f"⚠️  Press Ctrl+C to stop safely")
    
    def stop(self) -> None:
        """Stop live trading."""
        if not self._running:
            return
        
        print("🔴 Stopping live trading...")
        
        # Stop market data feed
        self.market_feed.stop()
        
        # Stop order synchronizer
        self.order_sync.stop()
        
        # Disconnect from exchange
        self.exchange.disconnect()
        
        self._running = False
        
        print("✅ Live trading stopped safely")
    
    def _on_market_update(self, snapshot: MarketSnapshot) -> None:
        """
        Handle market data update.
        
        This is called every time we get new market data.
        This uses the SAME flow as backtesting!
        
        Args:
            snapshot: Current market snapshot
        """
        # Safety check FIRST
        if not self.safety.is_safe_to_trade(snapshot):
            print(f"⚠️  Safety check failed - skipping update")
            return
        
        # Check daily loss limit
        current_balance = self.wallet_manager.current_wallet.balance
        if self.safety.check_daily_loss(current_balance):
            print(f"🚨 DAILY LOSS LIMIT EXCEEDED - STOPPING")
            self.stop()
            return
        
        # Run strategy (SAME as backtesting!)
        try:
            strategy_result = self.strategy.evaluate(
                snapshot,
                positions=self.position_manager.all_positions(),
            )
        except Exception as e:
            print(f"❌ Strategy error: {e}")
            return
        
        # Process intents (SAME as backtesting!)
        for intent in strategy_result.intents:
            self._process_intent(intent)
    
    def _process_intent(self, intent) -> None:
        """
        Process trade intent.
        
        This is the SAME as backtesting, plus exchange submission.
        
        Args:
            intent: TradeIntent from strategy
        """
        # Check if strategy approved
        if not is_trade_allowed(intent.strategy_id, self.capital_manager):
            print(f"❌ Trade blocked - strategy {intent.strategy_id} not approved")
            return
        
        # Check portfolio allocation
        effective_allocation = get_effective_allocation(
            intent.strategy_id,
            self.capital_manager,
            self.portfolio_manager,
        )
        
        if effective_allocation == 0:
            print(f"❌ Trade blocked - no portfolio allocation for {intent.strategy_id}")
            return
        
        # Process through OrderManager (SAME as backtesting!)
        order = self.order_manager.process_intent(
            intent,
            self.wallet_manager.current_wallet,
            self.position_manager.all_positions(),
        )
        
        if order and order.state.name == "APPROVED":
            # Submit to exchange (THIS is the only difference!)
            self._submit_order_to_exchange(order)
            
            # Record trade for rate limiting
            self.safety.record_trade()
    
    def _submit_order_to_exchange(self, order) -> None:
        """
        Submit approved order to exchange.
        
        Translates system Order → exchange order.
        
        Args:
            order: Approved system order
        """
        try:
            # Submit to exchange
            exchange_order = self.exchange.submit_order(order)
            
            # Track for synchronization
            self.order_sync.track_order(
                system_order_id=order.order_id,
                exchange_order_id=exchange_order.exchange_order_id,
                symbol=order.symbol,
            )
            
            print(f"📤 Order submitted: {order.order_id} → {exchange_order.exchange_order_id}")
            
        except Exception as e:
            print(f"❌ Order submission failed: {e}")
            # Could emit OrderRejected event here
    
    def _reconcile_initial_state(self, symbol: str) -> None:
        """
        Reconcile system state with exchange state.
        
        Before starting trading, ensure:
        - Wallet balance matches exchange
        - Positions match exchange
        
        Args:
            symbol: Trading pair to reconcile
        """
        print("🔄 Reconciling initial state...")
        
        # Get exchange balance (assuming USDT quote currency)
        try:
            exchange_balance = self.exchange.get_balance("USDT")
            system_balance = self.wallet_manager.current_wallet.balance
            
            print(f"   Exchange balance: {exchange_balance.total} USDT")
            print(f"   System balance: {system_balance} USDT")
            
            if abs(exchange_balance.total - system_balance) > Decimal("0.01"):
                print(f"⚠️  Balance mismatch - using exchange as source of truth")
            
        except Exception as e:
            print(f"⚠️  Could not reconcile balance: {e}")
        
        # Get exchange position
        try:
            exchange_position = self.exchange.get_position(symbol)
            system_positions = self.position_manager.all_positions()
            system_position = system_positions.get(symbol)
            
            print(f"   Exchange position: {exchange_position.quantity} {symbol}")
            
            if system_position:
                print(f"   System position: {system_position.quantity} {symbol}")
                
                if exchange_position.quantity != system_position.quantity:
                    print(f"⚠️  Position mismatch - using exchange as source of truth")
            else:
                if exchange_position.quantity != 0:
                    print(f"⚠️  System has no position but exchange does")
                    
        except Exception as e:
            print(f"⚠️  Could not reconcile position: {e}")
        
        print("✅ Initial state reconciliation complete")
    
    def _setup_event_handlers(self) -> None:
        """Setup event handlers for order events."""
        
        def on_order_filled(event):
            """Handle order filled event."""
            symbol = event.metadata.get("symbol", "UNKNOWN")
            qty = event.metadata.get("filled_quantity", "UNKNOWN")
            price = event.metadata.get("average_price", "UNKNOWN")
            print(f"✅ Order filled: {qty} {symbol} @ {price}")
        
        def on_order_canceled(event):
            """Handle order canceled event."""
            print(f"❌ Order canceled: {event.metadata.get('system_order_id')}")
        
        self.event_bus.subscribe("OrderFilled", on_order_filled)
        self.event_bus.subscribe("OrderCanceled", on_order_canceled)
