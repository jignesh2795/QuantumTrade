"""
trading_service.py — QuantumTrade Application Service Boundary (v1.5).

Provides TradingEngineService, an application facade that orchestrates existing
core components (EventBus, OrderManager, RiskEngine, ExecutionEngine, WalletManager,
PositionManager, StateStore, LiveSafetyMonitor, TrailingStopManager) without altering
their internal domain contracts or business rules.

This service acts as the clean entry point for CLI, REST API (v1.6), and future UI (v1.7).
"""

from decimal import Decimal
from typing import Any, Dict, List, Optional

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.trade_intent import TradeIntent
from core.events.event_bus import EventBus
from core.execution.execution_engine import ExecutionConfig, ExecutionEngine
from core.order.order_manager import OrderManager
from core.position.position import Position
from core.position.position_manager import PositionManager
from core.risk.risk_engine import RiskConfig, RiskEngine
from core.risk.trailing_stop import TrailingStopManager
from core.strategy.strategy import Strategy
from core.time.clock import Clock, SystemClock
from core.wallet.wallet import Wallet
from core.wallet.wallet_manager import WalletManager
from adapters.broker_facade import BrokerAdapter, LiveBrokerAdapter, PaperBrokerAdapter
from adapters.safety.live_safety_monitor import LiveSafetyConfig, LiveSafetyMonitor
from infra.persistence.state_store import StateStore


class TradingEngineService:
    """
    Application Service Boundary for QuantumTrade.

    Orchestrates existing domain modules cleanly.
    Acts as a facade over EventBus, OrderManager, ExecutionEngine, WalletManager,
    PositionManager, RiskEngine, StateStore, and BrokerAdapter.
    """

    def __init__(
        self,
        symbol: str = "BTCUSDT",
        initial_balance: Decimal = Decimal("14.0"),
        mode: str = "paper",
        clock: Optional[Clock] = None,
        db_path: str = "quantumtrade.db",
        trailing_stop_pct: Optional[float | Decimal] = None,
        initial_wallet: Optional[Wallet] = None,
        initial_positions: Optional[Dict[str, Position]] = None,
    ):
        self.symbol = symbol
        self.initial_balance = Decimal(str(initial_balance))
        self.mode = mode.lower()
        self.clock = clock or SystemClock()
        self.db_path = db_path

        # Core Components Initialization
        self.event_bus = EventBus()

        initial_wallet = initial_wallet or Wallet(balance=self.initial_balance)
        self.wallet_manager = WalletManager(
            initial_wallet=initial_wallet,
            event_bus=self.event_bus,
            clock=self.clock,
        )
        self.position_manager = PositionManager(
            event_bus=self.event_bus,
            clock=self.clock,
        )
        if initial_positions:
            for position in initial_positions.values():
                self.position_manager.restore_position(position)

        # Live mode uses the tighter live safety profile; paper keeps its own.
        self.risk_config = RiskConfig(
            max_position_size_pct=Decimal("0.50"),
            max_trades_per_day=5,
            min_notional=Decimal("5.50"),
        )
        if self.mode == "live":
            self.safety_config = LiveSafetyConfig(
                max_loss_per_day_pct=Decimal("5"),
                max_trades_per_hour=10,
                max_spread_pct=Decimal("1"),
                max_price_move_pct=Decimal("10"),
            )
        else:
            self.safety_config = LiveSafetyConfig(
                max_loss_per_day_pct=Decimal("10"),
                max_trades_per_hour=20,
                max_spread_pct=Decimal("2"),
                max_price_move_pct=Decimal("15"),
            )
        self.risk_engine = RiskEngine(config=self.risk_config)
        self.order_manager = OrderManager(
            risk_engine=self.risk_engine,
            event_bus=self.event_bus,
            clock=self.clock,
        )
        self.execution_engine = ExecutionEngine(
            event_bus=self.event_bus,
            clock=self.clock,
            config=ExecutionConfig(fill_policy="IMMEDIATE"),
        )
        self.safety_monitor = LiveSafetyMonitor(
            config=self.safety_config,
            starting_balance=self.initial_balance,
        )
        self.trailing_stop_manager = TrailingStopManager(trailing_stop_pct=trailing_stop_pct)

        # Persistence setup
        self.state_store = StateStore(db_path=self.db_path)
        self.state_store.attach(
            self.event_bus,
            snapshot_provider=lambda: (
                self.wallet_manager.current_wallet,
                self.position_manager.all_positions(),
            ),
        )

        # Broker facade setup
        self.paper_broker = PaperBrokerAdapter(self.execution_engine)
        self.broker: BrokerAdapter = self.paper_broker

        # Active strategy & status tracking
        self.active_strategy: Optional[Strategy] = None
        self._is_running: bool = False
        self._trade_count: int = 0

    def attach_strategy(self, strategy: Strategy) -> None:
        """Attach strategy to trading engine service."""
        self.active_strategy = strategy

    def set_broker(self, broker: BrokerAdapter) -> None:
        """Override active broker facade."""
        self.broker = broker

    def start(self) -> None:
        """Start the trading engine service."""
        self.broker.connect()
        self._is_running = True

    def stop(self) -> None:
        """Stop trading engine service gracefully."""
        self._is_running = False
        self.broker.disconnect()

    @property
    def is_running(self) -> bool:
        """Check if trading service is running."""
        return self._is_running

    def process_snapshot(self, snapshot: MarketSnapshot) -> Dict[str, Any]:
        """
        Process a single market snapshot through the full trading pipeline:
        TrailingStop -> Strategy Evaluation -> Order Processing -> Execution.

        Returns:
            Dict containing processing result summary for the tick.
        """
        if not self._is_running:
            raise RuntimeError("TradingEngineService is not running. Call start() first.")

        if isinstance(self.broker, PaperBrokerAdapter):
            self.paper_broker.update_snapshot(snapshot)

        results: Dict[str, Any] = {
            "symbol": snapshot.symbol,
            "timestamp": snapshot.timestamp.isoformat(),
            "price": str(snapshot.last_trade_price),
            "intents_generated": 0,
            "orders_processed": 0,
            "fills": 0,
            "trailing_stop_triggered": False,
        }

        current_positions = self.position_manager.all_positions()
        current_pos = current_positions.get(snapshot.symbol)

        # 1. Trailing Stop Check
        if self.trailing_stop_manager.is_enabled:
            trail_intent = self.trailing_stop_manager.check_trailing_stop(
                snapshot=snapshot,
                position=current_pos,
                strategy_id=self.active_strategy.strategy_id if self.active_strategy else "DEFAULT",
            )
            if trail_intent is not None:
                results["trailing_stop_triggered"] = True
                trail_filled = self._execute_intent(trail_intent, snapshot, current_positions)
                if trail_filled:
                    # Re-sync strategy internal state so it does not emit a
                    # phantom SELL after the trailing-stop force-close (v1.4 parity).
                    if self.active_strategy is not None and hasattr(self.active_strategy, "_in_position"):
                        self.active_strategy._in_position = False
                return results

        # 2. Strategy Evaluation
        if self.active_strategy is not None:
            strategy_res = self.active_strategy.evaluate(snapshot, positions=current_positions)
            results["intents_generated"] = len(strategy_res.intents)

            for intent in strategy_res.intents:
                fill_occurred = self._execute_intent(intent, snapshot, current_positions)
                results["orders_processed"] += 1
                if fill_occurred:
                    results["fills"] += 1

        return results

    def submit_intent(
        self,
        intent: TradeIntent,
        snapshot: MarketSnapshot,
    ) -> tuple[bool, Optional[Any], Optional[str]]:
        """Public, risk-gated order entry. Returns (ok, exchange_order, rejected_reason)."""
        if not self._is_running:
            raise RuntimeError("TradingEngineService is not running. Call start() first.")

        order = self.order_manager.process_intent(
            intent=intent,
            wallet=self.wallet_manager.current_wallet,
            positions=self.position_manager.all_positions(),
            trades_today=self._trade_count,
            current_market_price=snapshot.last_trade_price,
        )

        if order.state.name == "REJECTED":
            # OrderManager emitted OrderRejected on the EventBus.
            # Query RiskEngine for the human-readable rejection reason for the caller.
            decision = self.risk_engine.evaluate(
                intent=intent,
                wallet=self.wallet_manager.current_wallet,
                positions=self.position_manager.all_positions(),
                trades_today=self._trade_count,
                current_market_price=snapshot.last_trade_price,
            )
            return False, None, decision.reason or "REJECTED"

        if order.state.name in ("APPROVED", "SUBMITTED"):
            ex_order = self.broker.execute_order(order, snapshot)
            if ex_order and ex_order.status in ("FILLED", "PARTIALLY_FILLED"):
                self.safety_monitor.record_trade()
                self._trade_count += 1
                if intent.side == "BUY":
                    self.trailing_stop_manager.update_peak_on_buy(intent.symbol, snapshot.last_trade_price)
            return True, ex_order, None

        return False, None, "UNHANDLED_STATE"

    def _execute_intent(
        self,
        intent: TradeIntent,
        snapshot: MarketSnapshot,
        positions: Dict[str, Position],
    ) -> bool:
        """Execute a single trade intent through OrderManager & Broker."""
        ok, ex_order, _ = self.submit_intent(intent, snapshot)
        if ok and ex_order and ex_order.status in ("FILLED", "PARTIALLY_FILLED"):
            return True
        return False

    def get_wallet(self) -> Wallet:
        """Get current wallet balance state."""
        return self.wallet_manager.current_wallet

    @property
    def trade_count(self) -> int:
        """Number of fills recorded this session (used as the daily trade cap input)."""
        return self._trade_count

    def reset_trade_count(self) -> None:
        """Reset the session trade counter (e.g. on a new UTC day in live trading)."""
        self._trade_count = 0

    def get_positions(self) -> Dict[str, Position]:
        """Get all open/tracked positions."""
        return self.position_manager.all_positions()

    def get_status(self) -> Dict[str, Any]:
        """Get current system health and state status summary."""
        wallet = self.get_wallet()
        positions = self.get_positions()
        open_pos = {k: float(v.quantity) for k, v in positions.items() if not v.is_closed}

        return {
            "mode": self.mode,
            "is_running": self._is_running,
            "symbol": self.symbol,
            "balance": float(wallet.balance),
            "available_balance": float(wallet.available),
            "trade_count": self._trade_count,
            "open_positions": open_pos,
            "trailing_stop_enabled": self.trailing_stop_manager.is_enabled,
            "active_strategy": self.active_strategy.strategy_id if self.active_strategy else None,
        }
