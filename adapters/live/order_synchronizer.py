"""
Order Synchronizer - Monitors exchange orders and emits system events.

    DEPRECATED (v1.5.1): superseded by TradingEngineService + LiveBrokerAdapter.
    Kept for reference and regression coverage; no new callers should be introduced.

This component:
1. Polls exchange for order status
2. Detects fills/partial fills
3. Emits OrderFilled events
4. System reacts via existing event handlers

Classes:
    OrderSynchronizer: Order status monitoring coordinator

Architectural rationale:
    - Bridges exchange state to system events
    - Runs in background thread (ONLY component that does this)
    - Stateless (doesn't store order details, just IDs)
    - Emits events for system to react
"""

import threading
import time
from typing import Dict, Optional

from core.events.event_bus import EventBus
from core.events.domain_event import DomainEvent
from core.time.clock import Clock
from adapters.exchange.exchange_adapter import ExchangeAdapter
from adapters.exchange.models import ExchangeOrder


class OrderSynchronizer:
    """
    Synchronizes exchange order state with system.
    
    Runs in background thread to poll exchange for order updates.
    Emits events when orders fill, allowing system to react.
    
    This is the ONLY component that uses threading, because:
    - Must continuously monitor exchange
    - Exchange doesn't push updates (must poll)
    - Non-blocking (doesn't hold up main trading loop)
    
    Example:
        >>> synchronizer = OrderSynchronizer(
        ...     exchange=exchange_adapter,
        ...     event_bus=event_bus,
        ...     clock=clock,
        ...     poll_interval_seconds=1.0,
        ... )
        >>>
        >>> # Start monitoring
        >>> synchronizer.start()
        >>>
        >>> # Track an order
        >>> synchronizer.track_order(
        ...     system_order_id="order_123",
        ...     exchange_order_id="456789",
        ...     symbol="BTCUSDT",
        ... )
        >>>
        >>> # Stop monitoring
        >>> synchronizer.stop()
    """
    
    def __init__(
        self,
        exchange: ExchangeAdapter,
        event_bus: EventBus,
        clock: Clock,
        poll_interval_seconds: float = 1.0,
    ):
        """
        Initialize order synchronizer.
        
        Args:
            exchange: Exchange adapter for checking orders
            event_bus: Event bus for publishing events
            clock: Clock for timestamps
            poll_interval_seconds: How often to check orders
        """
        self.exchange = exchange
        self.event_bus = event_bus
        self.clock = clock
        self.poll_interval = poll_interval_seconds
        
        # Track active orders: system_id → (exchange_id, symbol)
        self._active_orders: Dict[str, tuple[str, str]] = {}
        self._lock = threading.Lock()
        
        # Threading
        self._running = False
        self._thread: Optional[threading.Thread] = None
    
    def start(self) -> None:
        """Start monitoring orders."""
        if self._running:
            return
        
        self._running = True
        self._thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self._thread.start()
    
    def stop(self) -> None:
        """Stop monitoring orders."""
        self._running = False
        if self._thread:
            self._thread.join(timeout=5.0)
    
    def track_order(
        self,
        system_order_id: str,
        exchange_order_id: str,
        symbol: str,
    ) -> None:
        """
        Start tracking an order.
        
        Args:
            system_order_id: System's order ID
            exchange_order_id: Exchange's order ID
            symbol: Trading pair
        """
        with self._lock:
            self._active_orders[system_order_id] = (exchange_order_id, symbol)
    
    def stop_tracking(self, system_order_id: str) -> None:
        """
        Stop tracking an order.
        
        Args:
            system_order_id: System's order ID
        """
        with self._lock:
            self._active_orders.pop(system_order_id, None)
    
    def _monitor_loop(self) -> None:
        """
        Background monitoring loop.
        
        Continuously checks all active orders for status updates.
        """
        while self._running:
            try:
                self._check_all_orders()
            except Exception as e:
                # Log error but continue monitoring
                print(f"❌ Order sync error: {e}")
            
            time.sleep(self.poll_interval)
    
    def _check_all_orders(self) -> None:
        """Check all active orders for updates."""
        # Get snapshot of active orders
        with self._lock:
            orders_to_check = list(self._active_orders.items())
        
        for system_id, (exchange_id, symbol) in orders_to_check:
            try:
                exchange_order = self.exchange.get_order_status(exchange_id, symbol)
                
                # Handle status changes
                if exchange_order.status == "FILLED":
                    self._handle_fill(system_id, exchange_order)
                    self.stop_tracking(system_id)
                
                elif exchange_order.status == "PARTIALLY_FILLED":
                    self._handle_partial_fill(system_id, exchange_order)
                
                elif exchange_order.status == "CANCELED":
                    self._handle_cancel(system_id, exchange_order)
                    self.stop_tracking(system_id)
                
                elif exchange_order.status == "REJECTED":
                    self._handle_rejection(system_id, exchange_order)
                    self.stop_tracking(system_id)
                    
            except Exception as e:
                print(f"❌ Error checking order {exchange_id}: {e}")
    
    def _handle_fill(self, system_order_id: str, exchange_order: ExchangeOrder) -> None:
        """
        Handle complete order fill.
        
        Emits OrderFilled event - system will react automatically!
        
        Args:
            system_order_id: System's order ID
            exchange_order: Exchange order details
        """
        # Emit fill event using DomainEvent
        event = DomainEvent(
            event_type="OrderFilled",
            timestamp=self.clock.now(),
            payload=exchange_order,
            metadata={
                "system_order_id": system_order_id,
                "exchange_order_id": exchange_order.exchange_order_id,
                "symbol": exchange_order.symbol,
                "filled_quantity": exchange_order.filled_quantity,
                "average_price": exchange_order.average_fill_price,
                "side": exchange_order.side,
            },
        )
        
        self.event_bus.publish(event)
        
        print(f"✅ Order filled: {system_order_id} @ {exchange_order.average_fill_price}")
    
    def _handle_partial_fill(
        self,
        system_order_id: str,
        exchange_order: ExchangeOrder,
    ) -> None:
        """
        Handle partial order fill.
        
        Args:
            system_order_id: System's order ID
            exchange_order: Exchange order details
        """
        print(f"📊 Partial fill: {system_order_id} - {exchange_order.filled_quantity}/{exchange_order.quantity}")
    
    def _handle_cancel(self, system_order_id: str, exchange_order: ExchangeOrder) -> None:
        """
        Handle order cancellation.
        
        Args:
            system_order_id: System's order ID
            exchange_order: Exchange order details
        """
        # Emit cancel event using DomainEvent
        event = DomainEvent(
            event_type="OrderCanceled",
            timestamp=self.clock.now(),
            payload=exchange_order,
            metadata={
                "system_order_id": system_order_id,
                "exchange_order_id": exchange_order.exchange_order_id,
                "symbol": exchange_order.symbol,
            },
        )
        
        self.event_bus.publish(event)
        
        print(f"❌ Order canceled: {system_order_id}")
    
    def _handle_rejection(self, system_order_id: str, exchange_order: ExchangeOrder) -> None:
        """
        Handle order rejection.
        
        Args:
            system_order_id: System's order ID
            exchange_order: Exchange order details
        """
        print(f"❌ Order rejected by exchange: {system_order_id}")
