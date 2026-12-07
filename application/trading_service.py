"""
trading_service.py — QuantumTrade Application Service Boundary (v1.5).

Provides TradingEngineService, an application facade that orchestrates existing
core components (EventBus, OrderManager, RiskEngine, ExecutionEngine, WalletManager,
PositionManager, StateStore, LiveSafetyMonitor, TrailingStopManager) without altering
their internal domain contracts or business rules.

This service acts as the clean entry point for CLI, REST API (v1.6), and future UI (v1.7).
"""

import json
import os
import threading
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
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
        max_snapshot_age_seconds: Decimal | None = None,
        max_future_clock_skew_seconds: Decimal | None = None,
    ):
        self.symbol = symbol
        self.initial_balance = Decimal(str(initial_balance))
        self.mode = mode.lower()
        self.clock = clock or SystemClock()
        self.db_path = db_path
        self.max_snapshot_age_seconds = self._positive_config_decimal(
            "QT_API_MAX_SNAPSHOT_AGE_SECONDS", max_snapshot_age_seconds
        )
        self.max_future_clock_skew_seconds = self._positive_config_decimal(
            "QT_API_MAX_FUTURE_CLOCK_SKEW_SECONDS", max_future_clock_skew_seconds
        )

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
            clock=self.clock,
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
        self._daily_baseline_initialized = self._restore_daily_risk_baseline()
        self._restore_safety_price_baseline()
        self._live_armed = False
        self._reconciliation_ready = self.mode == "paper"
        # Unknown after restart until reconciliation supplies authoritative free
        # base-asset quantity. Managed position total is not interchangeable with
        # exchange free quantity because some assets may be locked in open orders.
        self._reconciled_free_base_quantity: Dict[str, Decimal] = {}
        if self.state_store.list_active_halts():
            self._halt_requested.set()

        # Broker facade setup
        self.paper_broker = PaperBrokerAdapter(self.execution_engine)
        self.broker: BrokerAdapter = self.paper_broker

        # Active strategy & status tracking
        self.active_strategy: Optional[Strategy] = None
        self._is_running: bool = False
        self._trade_count: int = 0

    def _restore_daily_risk_baseline(self) -> bool:
        """Restore today's durable equity baseline, without clearing any halt."""
        latest = self.state_store.get_latest_event_by_type("DailyRiskBaselineSet")
        if latest is None:
            return False
        raw_metadata = latest.get("metadata", "{}")
        try:
            metadata = (
                json.loads(raw_metadata) if isinstance(raw_metadata, str)
                else dict(raw_metadata)
            )
            utc_date = str(metadata["utc_date"])
            equity = Decimal(str(metadata["equity"]))
            current_date = self.clock.now().date()
            persisted_date = datetime.strptime(utc_date, "%Y-%m-%d").date()
            if persisted_date > current_date:
                raise ValueError("persisted daily risk baseline date is in the future")
            if persisted_date != current_date:
                return False
            self.safety_monitor.restore_daily_baseline(equity, utc_date)
            return True
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise RuntimeError(
                "Cannot safely restore persisted daily risk baseline"
            ) from exc

    def _restore_safety_price_baseline(self) -> bool:
        """Restore the newest accepted price observation for this service symbol."""
        event_type = f"SafetyPriceBaselineSet:{self.symbol.strip().upper()}"
        latest = self.state_store.get_latest_event_by_type(event_type)
        if latest is None:
            return False
        raw_metadata = latest.get("metadata", "{}")
        try:
            metadata = (
                json.loads(raw_metadata) if isinstance(raw_metadata, str)
                else dict(raw_metadata)
            )
            if str(metadata["symbol"]).strip().upper() != self.symbol.strip().upper():
                return False
            price = Decimal(str(metadata["price"]))
            snapshot_id = str(metadata["snapshot_id"])
            timestamp = datetime.fromisoformat(str(metadata["timestamp"]))
            self.safety_monitor.restore_price_baseline(price, snapshot_id, timestamp)
            return True
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise RuntimeError(
                "Cannot safely restore persisted circuit-breaker price baseline"
            ) from exc

    def _persist_safety_price_baseline(self, snapshot: MarketSnapshot, now_utc) -> None:
        """Append one idempotent event for each accepted snapshot observation."""
        self.state_store.log_event(
            f"SafetyPriceBaselineSet:{snapshot.symbol.strip().upper()}",
            {
                "symbol": snapshot.symbol.strip().upper(),
                "price": str(snapshot.last_trade_price),
                "snapshot_id": str(snapshot.snapshot_id),
                "timestamp": snapshot.timestamp.astimezone(timezone.utc).isoformat(),
            },
            event_id=(
                f"safety-price-baseline:{snapshot.symbol.strip().upper()}:"
                f"{snapshot.snapshot_id}"
            ),
            timestamp=now_utc,
        )

    def _persist_daily_risk_baseline(self, equity: Decimal, now_utc) -> Decimal:
        """Persist one immutable daily-start equity record per UTC date."""
        if not equity.is_finite() or equity < 0:
            raise ValueError("daily risk baseline must be finite and non-negative")
        utc_date = now_utc.date().isoformat()
        inserted = self.state_store.log_event(
            "DailyRiskBaselineSet",
            {"utc_date": utc_date, "equity": str(equity)},
            event_id=f"daily-risk-baseline:{utc_date}",
            timestamp=now_utc,
        )
        if not inserted:
            latest = self.state_store.get_latest_event_by_type("DailyRiskBaselineSet")
            if latest is None:
                raise RuntimeError("Daily risk baseline event disappeared after idempotent write")
            raw_metadata = latest.get("metadata", "{}")
            metadata = json.loads(raw_metadata) if isinstance(raw_metadata, str) else dict(raw_metadata)
            if metadata.get("utc_date") != utc_date:
                raise RuntimeError("Daily risk baseline persistence returned an unexpected date")
            persisted_equity = Decimal(str(metadata["equity"]))
            self.safety_monitor.restore_daily_baseline(persisted_equity, utc_date)
            return persisted_equity
        return equity

    def attach_strategy(self, strategy: Strategy) -> None:
        """Attach strategy to trading engine service."""
        self.active_strategy = strategy

    def set_broker(self, broker: BrokerAdapter) -> None:
        """Attach a broker facade compatible with the service's execution mode."""
        if self.mode == "live" and isinstance(broker, PaperBrokerAdapter):
            raise ValueError("live mode cannot use PaperBrokerAdapter")
        if self.mode == "paper" and isinstance(broker, LiveBrokerAdapter):
            raise ValueError("paper mode cannot use LiveBrokerAdapter")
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

    @staticmethod
    def _positive_config_decimal(name: str, value: Decimal | None) -> Decimal | None:
        if value is None:
            raw = os.environ.get(name)
            if raw is None or not raw.strip():
                return None
            try:
                value = Decimal(raw)
            except (InvalidOperation, TypeError, ValueError) as exc:
                raise ValueError(f"{name} must be a positive finite Decimal") from exc
        else:
            try:
                value = Decimal(str(value))
            except (InvalidOperation, TypeError, ValueError) as exc:
                raise ValueError(f"{name} must be a positive finite Decimal") from exc
        if not value.is_finite() or value <= 0:
            raise ValueError(f"{name} must be a positive finite Decimal")
        return value

    def configure_snapshot_policy(
        self,
        *,
        max_snapshot_age_seconds: Decimal | None,
        max_future_clock_skew_seconds: Decimal | None,
    ) -> None:
        with self._submission_lock:
            self.max_snapshot_age_seconds = self._positive_config_decimal(
                "QT_API_MAX_SNAPSHOT_AGE_SECONDS", max_snapshot_age_seconds
            )
            self.max_future_clock_skew_seconds = self._positive_config_decimal(
                "QT_API_MAX_FUTURE_CLOCK_SKEW_SECONDS", max_future_clock_skew_seconds
            )

    def mark_reconciliation_ready(self, ready: bool) -> None:
        """Set readiness only after an external reconciliation workflow succeeds."""
        with self._submission_lock:
            self._reconciliation_ready = bool(ready)

    def set_reconciled_free_base_quantity(self, symbol: str, quantity: Decimal) -> None:
        value = Decimal(str(quantity))
        if not value.is_finite() or value < 0:
            raise ValueError("reconciled free base quantity must be finite and non-negative")
        with self._submission_lock:
            self._reconciled_free_base_quantity[symbol.strip().upper()] = value

    def _refresh_live_free_base_quantity(self, symbol: str) -> bool:
        """Refresh authoritative free base after a fill; never infer it from fills."""
        if not isinstance(self.broker, LiveBrokerAdapter):
            self._reconciled_free_base_quantity.pop(symbol.strip().upper(), None)
            return False
        try:
            exchange_position = self.broker.get_position(symbol)
            free_quantity = getattr(exchange_position, "free_quantity", None)
            if free_quantity is None:
                self._reconciled_free_base_quantity.pop(symbol.strip().upper(), None)
                return False
            self.set_reconciled_free_base_quantity(symbol, free_quantity)
            return True
        except Exception:
            # The exchange side effect may have completed, but free inventory is
            # not proven. New SELLs stay blocked until a later successful refresh.
            self._reconciled_free_base_quantity.pop(symbol.strip().upper(), None)
            return False

    def arm_live(self) -> None:
        """Arm this service process; API phrase/authentication remains at the edge."""
        if self.mode != "live":
            raise RuntimeError("Only a live-mode service can be armed")
        with self._submission_lock:
            if isinstance(self.broker, PaperBrokerAdapter):
                raise RuntimeError("Cannot arm live mode while PaperBrokerAdapter is attached")
            if self.is_halted:
                raise RuntimeError("Cannot arm while a safety halt is active")
            if not self._reconciliation_ready:
                raise RuntimeError("Cannot arm before successful startup reconciliation")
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

    @staticmethod
    def _seconds(delta) -> Decimal:
        return (
            Decimal(delta.days * 86400 + delta.seconds)
            + Decimal(delta.microseconds) / Decimal("1000000")
        )

    def _current_equity(self, snapshot: MarketSnapshot) -> Decimal:
        equity = self.wallet_manager.current_wallet.balance
        for position in self.position_manager.all_positions().values():
            if not position.is_closed and position.quantity > 0:
                equity += position.quantity * snapshot.last_trade_price
        return equity

    def observe_snapshot(self, snapshot: MarketSnapshot) -> GateDecision:
        """Serialize one stateful market observation under the service lock."""
        with self._submission_lock:
            return self._observe_snapshot_locked(snapshot)

    def _observe_snapshot_locked(self, snapshot: MarketSnapshot) -> GateDecision:
        """Persist daily baseline and advance the price observation exactly once."""
        if snapshot.symbol.strip().upper() != self.symbol.strip().upper():
            return GateDecision(False, "ERR_SYMBOL_MISMATCH", "Snapshot symbol does not match service symbol")
        now = self.clock.now()
        try:
            current_equity = self._current_equity(snapshot)
            current_date = now.date()
            if (
                not self._daily_baseline_initialized
                or self.safety_monitor.daily_reset_date != current_date
            ):
                persisted_equity = self._persist_daily_risk_baseline(current_equity, now)
                self.safety_monitor.restore_daily_baseline(
                    persisted_equity, current_date.isoformat()
                )
                self._daily_baseline_initialized = True

            safe = self.safety_monitor.observe_snapshot(
                snapshot, now_utc=now, current_equity=current_equity
            )
            if safe:
                self._persist_safety_price_baseline(snapshot, now)
        except Exception as exc:
            return GateDecision(False, "ERR_PERSISTENCE_FAILED", str(exc))
        if not safe:
            self.latch_halt(
                "circuit_breaker", source="LiveSafetyMonitor",
                details={"symbol": snapshot.symbol, "price": str(snapshot.last_trade_price)},
            )
            return GateDecision(False, "ERR_CIRCUIT_BREAKER", "Price-movement circuit breaker is active")
        return GateDecision(True, "OK", "Snapshot observed")

    def evaluate_snapshot_gate(self, snapshot: MarketSnapshot) -> GateDecision:
        """Serialize the common preflight for strategy ticks and order requests."""
        with self._submission_lock:
            return self._evaluate_snapshot_gate_locked(snapshot)

    def _evaluate_snapshot_gate_locked(self, snapshot: MarketSnapshot) -> GateDecision:
        """Common preflight for every strategy tick and external order request."""
        lifecycle = self.evaluate_lifecycle_gate()
        if not lifecycle.allowed:
            return lifecycle
        if snapshot.symbol.strip().upper() != self.symbol.strip().upper():
            return GateDecision(
                False, "ERR_SYMBOL_MISMATCH",
                "Snapshot symbol does not match configured service symbol",
            )

        max_age = self.max_snapshot_age_seconds
        max_future = self.max_future_clock_skew_seconds
        if max_age is None or max_future is None:
            return GateDecision(
                False, "ERR_SNAPSHOT_POLICY_MISSING",
                "Explicit positive snapshot-age and future-clock-skew limits are required",
            )
        if (
            not max_age.is_finite() or max_age <= 0
            or not max_future.is_finite() or max_future <= 0
        ):
            return GateDecision(
                False, "ERR_SNAPSHOT_POLICY_INVALID",
                "Snapshot time limits must be positive finite Decimals",
            )

        now = self.clock.now()
        try:
            self.safety_monitor._validate_utc(snapshot.timestamp, "snapshot.timestamp")
            self.safety_monitor._validate_utc(now, "clock.now()")
        except (TypeError, ValueError) as exc:
            return GateDecision(False, "ERR_SNAPSHOT_INVALID", str(exc))
        if not snapshot.last_trade_price.is_finite() or snapshot.last_trade_price <= 0:
            return GateDecision(False, "ERR_SNAPSHOT_INVALID", "Snapshot last trade price must be finite and positive")
        for field_name, quote_price in (
            ("bid_price", snapshot.bid_price),
            ("ask_price", snapshot.ask_price),
        ):
            if quote_price is not None and (
                not quote_price.is_finite() or quote_price <= 0
            ):
                return GateDecision(
                    False, "ERR_SNAPSHOT_INVALID",
                    f"Snapshot {field_name} must be finite and positive",
                )
        if (
            snapshot.bid_price is not None
            and snapshot.ask_price is not None
            and snapshot.bid_price > snapshot.ask_price
        ):
            return GateDecision(
                False, "ERR_SNAPSHOT_INVALID",
                "Snapshot bid price exceeds ask price",
            )
        age = self._seconds(now - snapshot.timestamp)
        if age > max_age:
            return GateDecision(
                False, "ERR_SNAPSHOT_STALE",
                "Market snapshot is older than the configured maximum age",
            )
        if age < -max_future:
            return GateDecision(
                False, "ERR_SNAPSHOT_FUTURE",
                "Market snapshot exceeds the permitted future clock skew",
            )
        return self.evaluate_safety_gate(snapshot)

    def evaluate_safety_gate(self, snapshot: MarketSnapshot) -> GateDecision:
        with self._submission_lock:
            return self._evaluate_safety_gate_locked(snapshot)

    def _evaluate_safety_gate_locked(self, snapshot: MarketSnapshot) -> GateDecision:
        observed = self.observe_snapshot(snapshot)
        if not observed.allowed:
            return observed
        wallet = self.wallet_manager.current_wallet
        equity = self._current_equity(snapshot)
        safe, reason = self.safety_monitor.evaluate_submission(
            snapshot,
            current_balance=wallet.balance,
            current_equity=equity,
            now_utc=self.clock.now(),
        )
        if safe:
            return GateDecision(True, "OK", "Safety checks passed")
        if reason == "DAILY_LOSS_LIMIT":
            self.latch_halt(
                "daily_loss", source="LiveSafetyMonitor",
                details={
                    "balance": str(wallet.balance),
                    "equity": str(equity),
                    "daily_starting_balance": str(self.safety_monitor.daily_starting_balance),
                    "daily_start_date": self.clock.now().date().isoformat(),
                },
            )
            return GateDecision(False, "ERR_DAILY_LOSS_LIMIT", "Daily loss limit was exceeded")
        if reason == "CIRCUIT_BREAKER":
            self.latch_halt(
                "circuit_breaker", source="LiveSafetyMonitor",
                details={"symbol": snapshot.symbol, "price": str(snapshot.last_trade_price)},
            )
            return GateDecision(False, "ERR_CIRCUIT_BREAKER", "Price-movement circuit breaker is active")
        mapping = {
            "SPREAD_LIMIT": ("ERR_SPREAD_LIMIT", "Market spread exceeds configured maximum"),
            "HOURLY_TRADE_LIMIT": ("ERR_HOURLY_TRADE_LIMIT", "Hourly trade limit reached"),
            "INVALID_EQUITY": ("ERR_EQUITY_INVALID", "Current equity is invalid"),
        }
        code, message = mapping.get(reason, ("ERR_SAFETY_CHECK", "Safety check rejected submission"))
        return GateDecision(False, code, message, retryable=reason in {"SPREAD_LIMIT", "HOURLY_TRADE_LIMIT"})

    def evaluate_order_gate(
        self, intent: TradeIntent, snapshot: MarketSnapshot
    ) -> GateDecision:
        """Serialize intent validation, inventory checks, freshness and safety."""
        with self._submission_lock:
            return self._evaluate_order_gate_locked(intent, snapshot)

    def _evaluate_order_gate_locked(
        self, intent: TradeIntent, snapshot: MarketSnapshot
    ) -> GateDecision:
        lifecycle = self.evaluate_lifecycle_gate()
        if not lifecycle.allowed:
            return lifecycle

        expected_symbol = self.symbol.strip().upper()
        intent_symbol = intent.symbol.strip().upper()
        snapshot_symbol = snapshot.symbol.strip().upper()
        if intent_symbol != expected_symbol or snapshot_symbol != expected_symbol:
            return GateDecision(
                False, "ERR_SYMBOL_MISMATCH",
                "Intent, snapshot, and service symbols must match",
            )
        if intent.side not in {"BUY", "SELL"} or intent.order_type not in {"MARKET", "LIMIT"}:
            return GateDecision(False, "ERR_INTENT_INVALID", "Unsupported order side or type")
        quantity = Decimal(str(intent.quantity))
        if not quantity.is_finite() or quantity <= 0:
            return GateDecision(False, "ERR_INTENT_INVALID", "Order quantity must be finite and positive")
        if intent.order_type == "LIMIT":
            if intent.price is None or not Decimal(str(intent.price)).is_finite() or intent.price <= 0:
                return GateDecision(False, "ERR_INTENT_INVALID", "LIMIT order requires a finite positive price")
        elif intent.price is not None:
            return GateDecision(False, "ERR_INTENT_INVALID", "MARKET order cannot specify a price")

        if intent.side == "SELL":
            position = self.position_manager.all_positions().get(expected_symbol)
            if position is None or position.is_closed or position.quantity <= 0:
                return GateDecision(False, "ERR_SELL_NO_INVENTORY", "SELL requires a positive managed spot position")
            if quantity > position.quantity:
                return GateDecision(False, "ERR_SELL_EXCEEDS_POSITION", "SELL quantity exceeds managed position")
            if self.mode == "live":
                free_base = self._reconciled_free_base_quantity.get(expected_symbol)
                if free_base is None:
                    return GateDecision(
                        False, "ERR_RECONCILIATION_REQUIRED",
                        "Reconciled free base-asset inventory is unknown",
                        retryable=True,
                    )
                if quantity > free_base:
                    return GateDecision(False, "ERR_SELL_EXCEEDS_FREE_BASE", "SELL exceeds reconciled free base inventory")

        return self.evaluate_snapshot_gate(snapshot)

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

        results: Dict[str, Any] = {
            "symbol": snapshot.symbol,
            "timestamp": snapshot.timestamp.isoformat(),
            "price": str(snapshot.last_trade_price),
            "intents_generated": 0,
            "orders_processed": 0,
            "fills": 0,
            "trailing_stop_triggered": False,
        }

        safety_decision = self.evaluate_snapshot_gate(snapshot)
        if not safety_decision.allowed:
            results["blocked"] = True
            results["block_code"] = safety_decision.code
            results["block_reason"] = safety_decision.reason
            return results

        if isinstance(self.broker, PaperBrokerAdapter):
            self.paper_broker.update_snapshot(snapshot)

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
            decision = self.evaluate_order_gate(intent, snapshot)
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
            # A halt request is signaled before its caller waits for this lock.
            # Recheck at the broker boundary so an order that has not yet crossed
            # into the adapter cannot slip through behind an emergency request.
            if self._halt_requested.is_set():
                return False, None, "ERR_SAFETY_HALTED: Halt requested before broker submission"
            if self.mode == "live":
                # A submitted order may change free/locked inventory even when
                # the adapter later returns an ambiguous Optional result.
                self._reconciled_free_base_quantity.pop(
                    intent.symbol.strip().upper(), None
                )
            ex_order = self.broker.execute_order(order, snapshot)
            if ex_order and ex_order.status in ("FILLED", "PARTIALLY_FILLED"):
                self.safety_monitor.record_trade(self.clock.now())
                self._trade_count += 1
                if self.mode == "live":
                    self._refresh_live_free_base_quantity(intent.symbol)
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
