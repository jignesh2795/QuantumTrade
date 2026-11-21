"""
PositionManager - Event-driven position tracking coordinator.

This module implements the PositionManager which tracks positions
by reacting to order fill events.

Classes:
    PositionManager: Event-driven position state coordinator

Architectural rationale:
    - Single authority for position state
    - Event-driven updates (no direct mutations)
    - Deterministic via Clock injection
    - No execution, wallet, or risk logic
"""

from decimal import Decimal

from core.events.domain_event import DomainEvent
from core.events.event_bus import EventBus
from core.order.order import Order
from core.position.events import (
    create_position_closed_event,
    create_position_increased_event,
    create_position_opened_event,
    create_position_reduced_event,
)
from core.position.position import Position
from core.time.clock import Clock


class PositionManager:
    """
    Event-driven position tracking coordinator.

    PositionManager is the single authority for position state.
    It subscribes to order fill events and updates positions accordingly.

    Responsibilities:
        - Track positions per symbol
        - Open positions on first BUY
        - Increase positions on additional BUYs
        - Reduce positions on SELLs
        - Close positions when quantity reaches zero
        - Calculate and accumulate realized PnL
        - Emit position events for audit trail

    Does NOT:
        - Execute orders
        - Manage wallet capital
        - Evaluate risk
        - Persist data

    Example:
        >>> manager = PositionManager(event_bus, clock)
        >>>
        >>> # Manager automatically handles fill events
        >>> # OrderFilled (BUY) → opens/increases position
        >>> # OrderFilled (SELL) → reduces/closes position
        >>>
        >>> position = manager.get_position("BTCUSDT")
    """

    def __init__(
        self,
        event_bus: EventBus,
        clock: Clock,
    ) -> None:
        """
        Initialize PositionManager with dependencies.

        Args:
            event_bus: Event bus for subscribing and publishing
            clock: Clock for deterministic timestamps
        """
        self._positions: dict[str, Position] = {}
        self._event_bus = event_bus
        self._clock = clock

        # Subscribe to fill events
        self._subscribe_to_events()

    def get_position(self, symbol: str) -> Position | None:
        """
        Get position for symbol.

        Args:
            symbol: Trading pair symbol

        Returns:
            Position if exists, None otherwise
        """
        return self._positions.get(symbol)

    def all_positions(self) -> dict[str, Position]:
        """
        Get all positions (copy).

        Returns:
            Copy of positions dictionary
        """
        return self._positions.copy()

    def restore_position(self, position: Position) -> None:
        """
        Inject a position directly into the manager at startup.

        Used by the reconciler / live_trade.py startup sequence to seed
        the manager with exchange-verified state before the trading loop
        begins. Should only be called once per symbol, before any events fire.

        Args:
            position: Position to restore (from BalanceReconciler)
        """
        self._positions[position.symbol] = position

    def _subscribe_to_events(self) -> None:
        """Subscribe to order fill events."""
        self._event_bus.subscribe("OrderFilled", self._handle_order_filled)
        self._event_bus.subscribe("OrderPartiallyFilled", self._handle_order_filled)

    def _handle_order_filled(self, event: DomainEvent) -> None:
        """
        Handle OrderFilled or OrderPartiallyFilled event.

        Args:
            event: Fill event

        Raises:
            ValueError: If attempting to sell more than position
            ValueError: If attempting to sell with no position
        """
        order: Order = event.payload
        fill_price = Decimal(event.metadata["price"])
        
        # For partial fills, use the fill quantity from this event
        # For full fills, use the filled_quantity
        if event.event_type == "OrderPartiallyFilled":
            fill_quantity = Decimal(event.metadata["filled_quantity"])
        else:
            fill_quantity = order.filled_quantity

        if order.side == "BUY":
            self._handle_buy_fill(order.symbol, fill_quantity, fill_price, order.order_id)
        else:  # SELL
            self._handle_sell_fill(order.symbol, fill_quantity, fill_price, order.order_id)

    def _handle_buy_fill(
        self,
        symbol: str,
        quantity: Decimal,
        price: Decimal,
        order_id,
    ) -> None:
        """
        Handle BUY fill - open or increase position.

        Args:
            symbol: Trading pair symbol
            quantity: Filled quantity
            price: Fill price
            order_id: Order ID
        """
        existing_position = self._positions.get(symbol)

        if existing_position is None or existing_position.is_closed:
            # Open new position
            new_position = Position.open(symbol, quantity, price)
            self._positions[symbol] = new_position
            self._emit_position_opened(new_position, order_id)
        else:
            # Increase existing position
            new_position = existing_position.increase(quantity, price)
            self._positions[symbol] = new_position
            self._emit_position_increased(new_position, order_id)

    def _handle_sell_fill(
        self,
        symbol: str,
        quantity: Decimal,
        price: Decimal,
        order_id,
    ) -> None:
        """
        Handle SELL fill - reduce or close position.

        Args:
            symbol: Trading pair symbol
            quantity: Filled quantity
            price: Fill price
            order_id: Order ID

        Raises:
            ValueError: If no position exists
            ValueError: If attempting to sell more than position
        """
        existing_position = self._positions.get(symbol)

        if existing_position is None or existing_position.is_closed:
            raise ValueError(
                f"Cannot sell {symbol} - no open position exists. "
                f"This is a system bug."
            )

        if quantity > abs(existing_position.quantity):
            raise ValueError(
                f"Cannot sell {quantity} of {symbol} - "
                f"position is only {abs(existing_position.quantity)}. "
                f"This is a system bug."
            )

        # Reduce or close position
        new_position = existing_position.decrease(quantity, price)

        if new_position.is_closed:
            # Position closed
            self._positions[symbol] = new_position
            self._emit_position_closed(new_position, order_id)
        else:
            # Position reduced
            self._positions[symbol] = new_position
            self._emit_position_reduced(new_position, order_id)

    def _emit_position_opened(self, position: Position, order_id) -> None:
        """
        Emit PositionOpened event.

        Args:
            position: Opened position
            order_id: Order that opened position
        """
        event = create_position_opened_event(
            symbol=position.symbol,
            quantity=position.quantity,
            avg_price=position.avg_price,
            realized_pnl=position.realized_pnl,
            order_id=order_id,
            timestamp=self._clock.now(),
        )
        self._event_bus.publish(event)

    def _emit_position_increased(self, position: Position, order_id) -> None:
        """
        Emit PositionIncreased event.

        Args:
            position: Increased position
            order_id: Order that increased position
        """
        event = create_position_increased_event(
            symbol=position.symbol,
            quantity=position.quantity,
            avg_price=position.avg_price,
            realized_pnl=position.realized_pnl,
            order_id=order_id,
            timestamp=self._clock.now(),
        )
        self._event_bus.publish(event)

    def _emit_position_reduced(self, position: Position, order_id) -> None:
        """
        Emit PositionReduced event.

        Args:
            position: Reduced position
            order_id: Order that reduced position
        """
        event = create_position_reduced_event(
            symbol=position.symbol,
            quantity=position.quantity,
            avg_price=position.avg_price,
            realized_pnl=position.realized_pnl,
            order_id=order_id,
            timestamp=self._clock.now(),
        )
        self._event_bus.publish(event)

    def _emit_position_closed(self, position: Position, order_id) -> None:
        """
        Emit PositionClosed event.

        Args:
            position: Closed position
            order_id: Order that closed position
        """
        event = create_position_closed_event(
            symbol=position.symbol,
            realized_pnl=position.realized_pnl,
            order_id=order_id,
            timestamp=self._clock.now(),
        )
        self._event_bus.publish(event)
