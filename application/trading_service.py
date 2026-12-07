"""
trading_service.py — QuantumTrade Application Service Boundary (v1.5).

Provides TradingEngineService, an application facade that orchestrates existing
core components (EventBus, OrderManager, RiskEngine, ExecutionEngine, WalletManager,
PositionManager, StateStore, LiveSafetyMonitor, TrailingStopManager) without altering
their internal domain contracts or business rules.

This service acts as the clean entry point for CLI, REST API (v1.6), and future UI (v1.7).
"""

import threading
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
from application.trading_contracts import GateDecision, ServiceReadiness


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

        # One service-owned lock serializes the strategy and REST order paths.
        # A halt flag is raised before waiting for this lock to drain in-flight work.
        self._submission_lock = threading.RLock()
        self._halt_requested = threading.Event()
        self._live_armed = False
        self._reconciliation_ready = self.mode == "paper"
        if self.state_store.list_active_halts():
            self._halt_requested.set()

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

    @property
    def is_live_armed(self) -> bool:
        """Whether this service instance is explicitly armed for live orders."""
        return self._live_armed

    @property
    def is_halted(self) -> bool:
        """Persistent account/symbol halt state, including an in-flight request."""
        return self._halt_requested.is_set() or bool(self.state_store.list_active_halts())

    @property
    def reconciliation_ready(self) -> bool:
        return self._reconciliation_ready

    def mark_reconciliation_ready(self, ready: bool) -> None:
        """Set readiness only after an external reconciliation workflow succeeds."""
        with self._submission_lock:
            self._reconciliation_ready = bool(ready)

    def arm_live(self) -> None:
        """Arm this service process; API phrase/authentication remains at the edge."""
        if self.mode != "live":
            raise RuntimeError("Only a live-mode service can be armed")
        with self._submission_lock:
            if self.is_halted:
                raise RuntimeError("Cannot arm while a safety halt is active")
            self._live_armed = True

    def disarm_live(self) -> None:
        with self._submission_lock:
            self._live_armed = False

    def evaluate_lifecycle_gate(self) -> GateDecision:
        """Evaluate the service-owned lifecycle and durable safety latches."""
        if self._halt_requested.is_set():
            return GateDecision(False, "ERR_SAFETY_HALTED", "A safety halt is active")
        active_halts = self.state_store.list_active_halts()
        if active_halts:
            self._halt_requested.set()
            return GateDecision(False, "ERR_SAFETY_HALTED", "A persisted safety halt is active")
        if not self._is_running:
            return GateDecision(False, "ERR_SERVICE_NOT_RUNNING", "Trading service is not running")
        unresolved = self.state_store.list_unresolved_order_records()
        if unresolved:
            return GateDecision(
                False, "ERR_RECONCILIATION_REQUIRED",
                f"{len(unresolved)} unresolved order record(s) require reconciliation",
                retryable=True,
            )
        if self.mode == "live":
            if not self._live_armed:
                return GateDecision(False, "ERR_LIVE_NOT_ARMED", "Live service is not armed")
            if not self._reconciliation_ready:
                return GateDecision(
                    False, "ERR_RECONCILIATION_REQUIRED",
                    "Live account reconciliation is not confirmed", retryable=True,
                )
        return GateDecision(True, "OK", "Lifecycle gate is open")

    def get_readiness(self) -> ServiceReadiness:
        active_halts = self.state_store.list_active_halts()
        unresolved = self.state_store.list_unresolved_order_records()
        halted = self._halt_requested.is_set() or bool(active_halts)
        lifecycle = "HALTED" if halted else ("RUNNING" if self._is_running else "STOPPED")
        return ServiceReadiness(
            lifecycle=lifecycle,
            mode=self.mode,
            symbol=self.symbol,
            halted=halted,
            active_halt_keys=tuple(item.scope_key for item in active_halts),
            unresolved_order_count=len(unresolved),
            reconciliation_ready=self._reconciliation_ready,
            live_armed=self._live_armed,
        )

    def latch_halt(
        self, reason: str, *, source: str, scope: str = "ACCOUNT",
        symbol: str | None = None, details: Dict[str, Any] | None = None,
    ):
        """Persist a halt; block new submissions before waiting for the service lock."""
        self._halt_requested.set()
        with self._submission_lock:
            record = self.state_store.record_halt(
                reason=reason, source=source, scope=scope, symbol=symbol, details=details,
                created_at=self.clock.now(),
            )
            self._is_running = False
            self._live_armed = False
            try:
                self.broker.disconnect()
            except Exception:
                # The durable latch remains authoritative even if disconnect fails.
                pass
            return record

    def acknowledge_and_clear_halt(
        self, scope_key: str = "ACCOUNT", acknowledged_by: str = "",
    ):
        """Clear a persisted halt only through explicit acknowledgement."""
        with self._submission_lock:
            current = self.state_store.get_halt_state(scope_key)
            if current is None:
                raise KeyError(scope_key)
            if current.reason in {"daily_loss", "circuit_breaker"}:
                raise RuntimeError(
                    f"{current.reason} halt requires its reason-specific recovery workflow"
                )
            record = self.state_store.acknowledge_and_clear_halt(
                scope_key=scope_key, acknowledged_by=acknowledged_by,
            )
            if not self.state_store.list_active_halts():
                self._halt_requested.clear()
            # Clearing never starts the service or arms live execution.
            return record

    def start(self) -> None:
        """Start the service without ever clearing a persisted safety halt."""
        with self._submission_lock:
            if self.is_halted:
                raise RuntimeError("Cannot start while a safety halt is active")
            if self._is_running:
                return
            self.broker.connect()
            self._is_running = True

    def stop(self) -> None:
        """Idempotently stop the service and always disarm live execution."""
        with self._submission_lock:
            was_running = self._is_running
            self._is_running = False
            self._live_armed = False
            if was_running:
                self.broker.disconnect()

    @property
    def is_running(self) -> bool:
        """Check if trading service is running."""
        return self._is_running

    def process_snapshot(self, snapshot: MarketSnapshot) -> Dict[str, Any]:
        """Serialize strategy evaluation with REST submissions."""
        with self._submission_lock:
            return self._process_snapshot_locked(snapshot)

    def _process_snapshot_locked(self, snapshot: MarketSnapshot) -> Dict[str, Any]:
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
        """Single serialized submit boundary shared by REST and strategy paths."""
        with self._submission_lock:
            if not self._is_running:
                raise RuntimeError("TradingEngineService is not running. Call start() first.")
            decision = self.evaluate_lifecycle_gate()
            if not decision.allowed:
                return False, None, f"{decision.code}: {decision.reason}"
            return self._submit_intent_locked(intent, snapshot)

    def _submit_intent_locked(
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
