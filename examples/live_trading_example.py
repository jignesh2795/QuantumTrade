"""
Live Trading Example - Complete demonstration of live trading adapter.

    DEPRECATED (v1.5.1): use live_trade.py (TradingEngineService + LiveBrokerAdapter).
    Kept for reference; no new callers should be introduced.

This example shows how to set up and use the live trading adapter
to trade on a real exchange (testnet).

IMPORTANT:
- Start with TESTNET only
- Use small capital
- Monitor continuously
- Have emergency stop ready
"""

from decimal import Decimal
from datetime import datetime, timezone
import time

# Core components (UNCHANGED from backtesting!)
from core.time.clock import SystemClock
from core.events.event_bus import EventBus
from core.wallet.wallet import Wallet
from core.wallet.wallet_manager import WalletManager
from core.position.position_manager import PositionManager
from core.order.order_manager import OrderManager
from core.risk.risk_engine import RiskEngine, RiskConfig
from core.strategy.strategy import Strategy
from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent

# Capital & Portfolio management
from core.capital.capital_manager import CapitalManager
from core.capital.allocation_policy import CapitalAllocationPolicy
from core.capital.kill_switch import KillSwitch, KillSwitchConfig
from core.portfolio.portfolio_manager import PortfolioManager
from core.portfolio.portfolio_policy import PortfolioPolicy, AllocationPolicy
from core.robustness.regime import MarketRegime

# Adapter components (NEW!)
from adapters.exchange.binance_adapter import BinanceAdapter
from adapters.exchange.exchange_config import ExchangeConfig
from adapters.live.live_trading_engine import LiveTradingEngine
from adapters.safety.live_safety_monitor import LiveSafetyMonitor, LiveSafetyConfig


class SimpleMovingAverageCrossStrategy(Strategy):
    """
    Simple strategy for demonstration.
    
    Buys when fast MA crosses above slow MA.
    Sells when fast MA crosses below slow MA.
    """
    
    def __init__(self, fast_period: int = 10, slow_period: int = 20):
        self.fast_period = fast_period
        self.slow_period = slow_period
        self.prices = []
        self.last_signal = None
    
    def evaluate(self, snapshot: MarketSnapshot) -> StrategyResult:
        """Evaluate strategy on current market data."""
        self.prices.append(snapshot.last_trade_price)
        
        # Need enough data
        if len(self.prices) < self.slow_period:
            return StrategyResult(intents=[])
        
        # Calculate moving averages
        fast_ma = sum(self.prices[-self.fast_period:]) / Decimal(self.fast_period)
        slow_ma = sum(self.prices[-self.slow_period:]) / Decimal(self.slow_period)
        
        intents = []
        
        # Buy signal
        if fast_ma > slow_ma and self.last_signal != "BUY":
            intent = TradeIntent(
                symbol=snapshot.symbol,
                side="BUY",
                order_type="LIMIT",
                price=snapshot.last_trade_price,
                quantity=Decimal("0.001"),  # Small size for testing!
                strategy_id="sma_cross",
            )
            intents.append(intent)
            self.last_signal = "BUY"
        
        # Sell signal
        elif fast_ma < slow_ma and self.last_signal != "SELL":
            intent = TradeIntent(
                symbol=snapshot.symbol,
                side="SELL",
                order_type="LIMIT",
                price=snapshot.last_trade_price,
                quantity=Decimal("0.001"),
                strategy_id="sma_cross",
            )
            intents.append(intent)
            self.last_signal = "SELL"
        
        return StrategyResult(intents=intents)


def setup_live_trading_system():
    """
    Setup complete live trading system.
    
    This is the EXACT SAME setup as backtesting,
    plus exchange adapter and safety monitor.
    """
    print("🔧 Setting up live trading system...")
    
    # 1. Core infrastructure (SAME as backtesting!)
    clock = SystemClock()  # Real time instead of simulated
    event_bus = EventBus()
    
    # 2. State managers (SAME as backtesting!)
    initial_balance = Decimal("1000")  # $1000 starting capital
    wallet = Wallet(balance=initial_balance)
    wallet_manager = WalletManager(wallet, event_bus, clock)
    position_manager = PositionManager(event_bus, clock)
    
    # 3. Risk & order management (SAME as backtesting!)
    risk_config = RiskConfig(
        max_position_size_pct=Decimal("10"),  # Conservative for live!
        max_total_exposure_pct=Decimal("50"),  # Conservative for live!
    )
    risk_engine = RiskEngine(risk_config)
    order_manager = OrderManager(risk_engine, event_bus, clock)
    
    # 4. Capital management (SAME as backtesting!)
    capital_policy = CapitalAllocationPolicy()
    kill_config = KillSwitchConfig(
        min_robustness_score=Decimal("75"),  # Stricter for live!
        max_drawdown_pct=Decimal("10"),  # Tighter for live!
        max_stress_degradation_pct=Decimal("25"),
        allowed_regimes={MarketRegime.TRENDING, MarketRegime.CALM},
        max_consecutive_losses=2,  # Less tolerance
    )
    kill_switch = KillSwitch(kill_config)
    capital_manager = CapitalManager(capital_policy, kill_switch, event_bus, clock)
    
    # 5. Portfolio management (SAME as backtesting!)
    portfolio_policy = PortfolioPolicy()
    portfolio_manager = PortfolioManager(
        capital_manager,
        portfolio_policy,
        AllocationPolicy.ROBUSTNESS_WEIGHTED,
        event_bus,
        clock,
    )
    
    # 6. Strategy (SAME as backtesting!)
    strategy = SimpleMovingAverageCrossStrategy(fast_period=5, slow_period=10)
    
    # 7. Exchange adapter (NEW for live!)
    exchange_config = ExchangeConfig(
        api_key="YOUR_API_KEY_HERE",  # Replace with actual key
        api_secret="YOUR_API_SECRET_HERE",  # Replace with actual secret
        testnet=True,  # ALWAYS START WITH TESTNET!
    )
    exchange = BinanceAdapter(exchange_config)
    
    # 8. Safety monitor (NEW for live!)
    safety_config = LiveSafetyConfig(
        max_loss_per_day_pct=Decimal("5"),  # 5% max daily loss
        max_trades_per_hour=20,  # Conservative rate limit
        max_spread_pct=Decimal("0.5"),  # 0.5% max spread
        max_price_move_pct=Decimal("5"),  # 5% circuit breaker
    )
    safety_monitor = LiveSafetyMonitor(safety_config, initial_balance)
    
    # 9. Live trading engine (NEW for live!)
    live_engine = LiveTradingEngine(
        strategy=strategy,
        exchange_adapter=exchange,
        order_manager=order_manager,
        wallet_manager=wallet_manager,
        position_manager=position_manager,
        capital_manager=capital_manager,
        portfolio_manager=portfolio_manager,
        event_bus=event_bus,
        safety_monitor=safety_monitor,
    )
    
    print("✅ Live trading system ready")
    
    return live_engine, capital_manager


def main():
    """
    Main entry point for live trading.
    
    BEFORE RUNNING THIS:
    1. Have a strategy that passed all tests (backtest, walk-forward, robustness)
    2. Start with TESTNET only
    3. Use SMALL capital
    4. Have monitoring set up
    5. Know your emergency procedures
    """
    print("\n" + "=" * 60)
    print("QuantumTrade Live Trading Adapter - Demo")
    print("=" * 60 + "\n")
    
    print("⚠️  IMPORTANT WARNINGS:")
    print("   - This is a DEMO using STUB Binance adapter")
    print("   - Real implementation needs actual Binance SDK")
    print("   - ALWAYS start with testnet")
    print("   - Use SMALL capital initially")
    print("   - Monitor CONTINUOUSLY")
    print("\n")
    
    # Setup system
    live_engine, capital_manager = setup_live_trading_system()
    
    # Approve strategy (after robustness testing!)
    print("📋 Approving strategy...")
    capital_manager.evaluate_strategy(
        strategy_id="sma_cross",
        robustness_score=Decimal("85"),  # Must have passed robustness tests!
        current_drawdown_pct=Decimal("0"),
        stress_degradation_pct=Decimal("15"),
        current_regime=MarketRegime.TRENDING,
        consecutive_losses=0,
    )
    
    if capital_manager.is_strategy_approved("sma_cross"):
        allocation = capital_manager.get_allocation("sma_cross")
        print(f"✅ Strategy approved with {allocation}% allocation")
    else:
        print("❌ Strategy not approved - cannot trade")
        return
    
    print("\n" + "=" * 60)
    print("Starting Live Trading")
    print("=" * 60 + "\n")
    
    try:
        # Start live trading
        live_engine.start("BTCUSDT", market_data_interval=5.0)  # 5 second updates
        
        print("\n⚠️  Press Ctrl+C to stop safely\n")
        
        # Keep running
        while True:
            time.sleep(1)
            
    except KeyboardInterrupt:
        print("\n\n🛑 Shutdown requested...")
        live_engine.stop()
        print("✅ Stopped safely")
        print("\n" + "=" * 60)
        print("Final State:")
        print("=" * 60)
        print(f"Wallet: {wallet_manager.current_wallet.balance} USDT")
        print(f"Positions: {len(position_manager.all_positions())}")
        print("\n")
    
    except Exception as e:
        print(f"\n❌ ERROR: {e}")
        print("🛑 Emergency stop...")
        live_engine.stop()
        raise


if __name__ == "__main__":
    print("""
    ⚠️  BEFORE RUNNING:
    
    1. Replace YOUR_API_KEY_HERE and YOUR_API_SECRET_HERE with real API keys
    2. Ensure testnet=True (never start with mainnet!)
    3. Implement actual BinanceAdapter (currently a stub)
    4. Run comprehensive tests on testnet
    5. Monitor continuously
    6. Have emergency stop procedures ready
    
    This is a DEMONSTRATION of the architecture.
    Real deployment requires additional implementation and testing.
    """)
    
    # Uncomment to run (after implementing real Binance adapter)
    # main()
