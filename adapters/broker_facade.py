"""
broker_facade.py — Unified Broker Adapter facade for QuantumTrade.

Provides an abstract BrokerAdapter interface and concrete implementations:
- PaperBrokerAdapter: Integrates SimulatedClock & ExecutionEngine for paper trading.
- LiveBrokerAdapter: Wraps an ExchangeAdapter (e.g. BinanceAdapter) for live trading.

Keeps strategy and application code completely broker- and exchange-agnostic.
"""

from abc import ABC, abstractmethod
from decimal import Decimal
from typing import Optional

import time

from core.contracts.market_snapshot import MarketSnapshot
from core.events.domain_event import DomainEvent
from core.events.event_bus import EventBus
from core.execution.execution_engine import ExecutionEngine
from core.order.order import Order
from core.order.order_lifecycle import OrderLifecycle
from core.time.clock import Clock
from adapters.exchange.exchange_adapter import ExchangeAdapter
from adapters.exchange.models import ExchangeBalance, ExchangeOrder, ExchangePosition


def _safe_print(msg: str) -> None:
    """Console-safe logging: emoji glyphs crash cp1252 consoles (Windows)."""
    try:
        print(msg)
    except UnicodeEncodeError:
        print(msg.encode("ascii", errors="replace").decode("ascii"))


class BrokerAdapter(ABC):
    """Abstract Broker Facade interface for order execution and market snapshot delivery."""

    @abstractmethod
    def connect(self) -> bool:
        """Establish connection to broker / execution system."""
        pass

    @abstractmethod
    def disconnect(self) -> None:
        """Disconnect from broker."""
        pass

    @abstractmethod
    def get_market_snapshot(self, symbol: str) -> MarketSnapshot:
        """Get current market snapshot for a symbol."""
        pass

    @abstractmethod
    def execute_order(self, order: Order, snapshot: MarketSnapshot) -> Optional[ExchangeOrder]:
        """Execute or submit an approved order."""
        pass

    @abstractmethod
    def get_balance(self, asset: str) -> ExchangeBalance:
        """Fetch balance for asset."""
        pass

    @abstractmethod
    def get_position(self, symbol: str) -> ExchangePosition:
        """Fetch position for symbol."""
        pass

    @property
    @abstractmethod
    def is_connected(self) -> bool:
        """Check connection status."""
        pass


class PaperBrokerAdapter(BrokerAdapter):
    """Broker facade for paper trading using ExecutionEngine and simulated fills."""

    def __init__(self, execution_engine: ExecutionEngine):
        self.execution_engine = execution_engine
        self._connected = True
        self._latest_snapshots: dict[str, MarketSnapshot] = {}

    def connect(self) -> bool:
        self._connected = True
        return True

    def disconnect(self) -> None:
        self._connected = False

    def update_snapshot(self, snapshot: MarketSnapshot) -> None:
        """Feed current market snapshot into paper broker."""
        self._latest_snapshots[snapshot.symbol] = snapshot

    def get_market_snapshot(self, symbol: str) -> MarketSnapshot:
        snapshot = self._latest_snapshots.get(symbol)
        if snapshot is None:
            raise ValueError(f"No market snapshot available for {symbol}")
        return snapshot

    def execute_order(self, order: Order, snapshot: MarketSnapshot) -> Optional[ExchangeOrder]:
        """
        Execute an APPROVED order through the deterministic ExecutionEngine.

        The engine returns the list of updated Order objects for the transition
        chain (e.g. [SUBMITTED, FILLED]); the most advanced entry is used to
        build the exchange-facing result.

        Returns:
            ExchangeOrder describing the execution, or None if the order was
            not executable at the current snapshot price.
        """
        updated_orders = self.execution_engine.execute(order, snapshot)
        if not updated_orders:
            return None

        filled = updated_orders[-1]
        fill_price = (
            snapshot.last_trade_price if order.order_type == "MARKET" else order.price
        )
        return ExchangeOrder(
            exchange_order_id=str(order.order_id),
            symbol=order.symbol,
            side=order.side,
            order_type=order.order_type,
            quantity=order.quantity,
            price=fill_price,
            status=filled.state.name,
            filled_quantity=filled.filled_quantity,
            average_fill_price=(fill_price if filled.filled_quantity > 0 else None),
        )

    def get_balance(self, asset: str) -> ExchangeBalance:
        # Paper broker tracks no external balances; wallet state is authoritative.
        return ExchangeBalance(asset=asset, free=Decimal("0"), locked=Decimal("0"))

    def get_position(self, symbol: str) -> ExchangePosition:
        # Paper broker has no external position state; PositionManager is authoritative.
        return ExchangePosition(
            symbol=symbol,
            quantity=Decimal("0"),
            average_entry_price=Decimal("0"),
            unrealized_pnl=Decimal("0"),
        )

    @property
    def is_connected(self) -> bool:
        return self._connected


class LiveBrokerAdapter(BrokerAdapter):
    """
    Broker facade for live trading.

    Submits APPROVED orders to a real exchange through an ExchangeAdapter and
    emits domain OrderFilled events (via the authoritative OrderLifecycle) so
    WalletManager / PositionManager / StateStore stay in sync with real fills.

    MARKET orders fill synchronously; LIMIT orders are polled for up to
    LIMIT_POLL_TIMEOUT_SECONDS and cancelled on timeout to avoid stale orders.
    """

    LIMIT_POLL_TIMEOUT_SECONDS = 30

    def __init__(self, exchange_adapter: ExchangeAdapter, event_bus: EventBus, clock: Clock):
        self.exchange_adapter = exchange_adapter
        self._event_bus = event_bus
        self._clock = clock

    def connect(self) -> bool:
        return self.exchange_adapter.connect()

    def disconnect(self) -> None:
        self.exchange_adapter.disconnect()

    def get_market_snapshot(self, symbol: str) -> MarketSnapshot:
        return self.exchange_adapter.get_market_snapshot(symbol)

    def execute_order(self, order: Order, snapshot: MarketSnapshot) -> Optional[ExchangeOrder]:
        """
        Submit an approved order and wait for the fill.

        Returns the filled ExchangeOrder, or None if the order was rejected,
        cancelled (incl. timeout), or submission failed.
        """
        try:
            ex_order = self.exchange_adapter.submit_order(order)
            _safe_print(f"  📤 Submitted to exchange: {ex_order.exchange_order_id}")
        except Exception as e:
            _safe_print(f"  ❌ Order submission failed: {e}")
            return None

        # MARKET orders: Binance fills them synchronously in the response
        if order.order_type == "MARKET" or ex_order.is_filled:
            self._emit_fill(order, ex_order)
            return ex_order

        # LIMIT orders: poll for up to LIMIT_POLL_TIMEOUT_SECONDS
        for _ in range(self.LIMIT_POLL_TIMEOUT_SECONDS):
            time.sleep(1.0)
            try:
                ex_order = self.exchange_adapter.get_order_status(
                    ex_order.exchange_order_id, order.symbol
                )
            except Exception as e:
                _safe_print(f"  ⚠️  Status poll error: {e}")
                continue

            if ex_order.is_filled:
                self._emit_fill(order, ex_order)
                return ex_order
            if ex_order.is_canceled or ex_order.is_rejected:
                _safe_print(f"  ❌ Order {ex_order.status}: {ex_order.exchange_order_id}")
                return None

        # Timeout — cancel the stale order
        _safe_print(f"  ⏱  Order timed out — cancelling {ex_order.exchange_order_id}")
        try:
            self.exchange_adapter.cancel_order(ex_order.exchange_order_id, order.symbol)
        except Exception:
            pass
        return None

    def _emit_fill(self, order: Order, ex_order: ExchangeOrder) -> None:
        """
        Emit OrderFilled domain event with real exchange fill details.

        Advances the system Order through the authoritative lifecycle so
        WalletManager / PositionManager receive a domain Order payload
        (ExchangeOrder lacks order_id and breaks wallet/position accounting).
        """
        submitted = OrderLifecycle.submit(order)
        filled = OrderLifecycle.fill(submitted, ex_order.filled_quantity)
        fill_price = ex_order.average_fill_price or order.price or ex_order.price
        event = DomainEvent(
            event_type="OrderFilled",
            timestamp=self._clock.now(),
            payload=filled,
            metadata={
                "system_order_id": str(order.order_id),
                "exchange_order_id": ex_order.exchange_order_id,
                "symbol": order.symbol,
                "side": order.side,
                "filled_quantity": str(ex_order.filled_quantity),
                "price": str(fill_price),
                "fee": "0",   # Binance includes fee in fill qty for spot
            },
        )
        self._event_bus.publish(event)
        _safe_print(f"  ✅ Filled: {order.side} {ex_order.filled_quantity} @ ${fill_price}")

    def get_balance(self, asset: str) -> ExchangeBalance:
        return self.exchange_adapter.get_balance(asset)

    def get_position(self, symbol: str) -> ExchangePosition:
        return self.exchange_adapter.get_position(symbol)

    @property
    def is_connected(self) -> bool:
        return self.exchange_adapter.is_connected
