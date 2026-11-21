"""
WalletManager - Event-driven capital management coordinator.

This module implements the WalletManager which manages wallet state
by reacting to order lifecycle and execution events.

Classes:
    WalletManager: Event-driven wallet state coordinator

Architectural rationale:
    - Single authority for wallet state
    - Event-driven updates (no direct mutations)
    - Prevents double spending via reservations
    - Deterministic via Clock injection
    - No execution or order creation logic
"""

from decimal import Decimal

from core.events.domain_event import DomainEvent
from core.events.event_bus import EventBus
from core.order.order import Order
from core.time.clock import Clock
from core.wallet.events import (
    create_wallet_credited_event,
    create_wallet_debited_event,
    create_wallet_released_event,
    create_wallet_reserved_event,
)
from core.wallet.wallet import Wallet


class WalletManager:
    """
    Event-driven wallet state coordinator.

    WalletManager is the single authority for wallet state transitions.
    It subscribes to order lifecycle and execution events and updates
    the wallet accordingly.

    Responsibilities:
        - Reserve capital for BUY orders
        - Release capital on cancellation/rejection
        - Debit capital on fills
        - Credit proceeds from SELL orders
        - Emit wallet events for audit trail

    Does NOT:
        - Create or place orders
        - Evaluate risk
        - Manage positions
        - Persist data

    Example:
        >>> wallet = Wallet(balance=Decimal("10000"))
        >>> manager = WalletManager(wallet, event_bus, clock)
        >>>
        >>> # Manager automatically handles events
        >>> # OrderSubmitted → reserves capital
        >>> # OrderFilled → debits cost
    """

    def __init__(
        self,
        initial_wallet: Wallet,
        event_bus: EventBus,
        clock: Clock,
    ) -> None:
        """
        Initialize WalletManager with dependencies.

        Args:
            initial_wallet: Starting wallet state
            event_bus: Event bus for subscribing and publishing
            clock: Clock for deterministic timestamps
        """
        self._wallet = initial_wallet
        self._event_bus = event_bus
        self._clock = clock

        # Per-order reservation/cost tracking so MARKET orders (which have no
        # limit price) and partial-fill sequences resolve capital correctly.
        self._reserved_by_order: dict[str, Decimal] = {}
        self._debited_by_order: dict[str, Decimal] = {}
        self._credited_by_order: dict[str, Decimal] = {}

        # Subscribe to relevant events
        self._subscribe_to_events()

    @property
    def current_wallet(self) -> Wallet:
        """
        Get current wallet state (read-only).

        Returns:
            Current Wallet instance
        """
        return self._wallet

    def _subscribe_to_events(self) -> None:
        """Subscribe to order lifecycle and execution events."""
        self._event_bus.subscribe("OrderSubmitted", self._handle_order_submitted)
        self._event_bus.subscribe("OrderCancelled", self._handle_order_cancelled)
        self._event_bus.subscribe("OrderRejected", self._handle_order_rejected)
        self._event_bus.subscribe("OrderFailed", self._handle_order_failed)
        self._event_bus.subscribe("OrderPartiallyFilled", self._handle_order_partially_filled)
        self._event_bus.subscribe("OrderFilled", self._handle_order_filled)
        self._event_bus.subscribe("TradeFeeCharged", self._handle_trade_fee_charged)

    def _handle_order_submitted(self, event: DomainEvent) -> None:
        """
        Handle OrderSubmitted event — reserve capital for BUY orders.
        For MARKET orders, uses execution price from event metadata (set by ExecutionEngine).
        For LIMIT orders, uses the order's own price.
        """
        order: Order = event.payload

        if order.side == "SELL":
            return

        # ExecutionEngine always puts execution price in metadata["price"]
        market_price_str = event.metadata.get("price")
        market_price = Decimal(market_price_str) if market_price_str else None

        required = self._calculate_order_cost(order, market_price)

        if required > self._wallet.available:
            raise ValueError(
                f"Insufficient funds to reserve for order {order.order_id}. "
                f"Required: {required}, Available: {self._wallet.available}. "
                f"This is a system bug — risk checks should have prevented this."
            )

        self._wallet = self._wallet.reserve(required)
        self._emit_wallet_reserved(required, order.order_id)
        self._reserved_by_order[str(order.order_id)] = required

    def _handle_order_cancelled(self, event: DomainEvent) -> None:
        """
        Handle OrderCancelled event.

        Release reserved capital.

        Args:
            event: OrderCancelled event
        """
        order: Order = event.payload

        # Only BUY orders have reserved capital
        if order.side == "SELL":
            return

        # Release everything still reserved for this order (unfilled portion).
        # Fill events already released the consumed part; tracking covers
        # MARKET orders which have no limit price to derive from.
        reserved = self._tracked_reserved(order, event)
        if reserved <= Decimal("0"):
            return

        to_release = min(reserved, self._wallet.reserved)

        if to_release > Decimal("0"):
            self._wallet = self._wallet.release(to_release)
            self._emit_wallet_released(to_release, order.order_id)

        self._drop_reserved(order, to_release)

    def _handle_order_rejected(self, event: DomainEvent) -> None:
        """
        Handle OrderRejected event.

        Release any reserved capital (order was rejected before submission).

        Args:
            event: OrderRejected event

        Note:
            Rejected orders should not have reserved capital since
            they're rejected before submission. This is a no-op for safety.
        """
        # OrderRejected happens before submission, so no capital reserved
        # This handler exists for completeness but typically does nothing
        pass

    def _handle_order_failed(self, event: DomainEvent) -> None:
        """
        Handle OrderFailed event.

        Release reserved capital.

        Args:
            event: OrderFailed event
        """
        order: Order = event.payload

        # Only BUY orders have reserved capital
        if order.side == "SELL":
            return

        # Release everything still reserved for this order. Fill events have
        # already released the consumed portion; this covers the unfilled part.
        reserved = self._tracked_reserved(order, event)
        if reserved <= Decimal("0"):
            return

        to_release = min(reserved, self._wallet.reserved)

        if to_release > Decimal("0"):
            self._wallet = self._wallet.release(to_release)
            self._emit_wallet_released(to_release, order.order_id)

        self._drop_reserved(order, to_release)

    def _handle_order_partially_filled(self, event: DomainEvent) -> None:
        """
        Handle OrderPartiallyFilled event.

        For BUY: Release proportional reserved + debit filled cost
        For SELL: Credit filled proceeds

        Args:
            event: OrderPartiallyFilled event
        """
        order: Order = event.payload
        fill_price = self._fill_price(event, order)
        filled_qty = Decimal(event.metadata["filled_quantity"])

        if order.side == "BUY":
            # Calculate filled cost (delta for this fill event)
            filled_cost = filled_qty * fill_price

            # Release reserved capital for the filled portion
            reserved = self._tracked_reserved(order, event)
            remaining_cost = order.remaining_quantity * fill_price
            to_release = max(Decimal("0"), reserved - remaining_cost)
            to_release = min(to_release, self._wallet.reserved)
            if to_release > Decimal("0"):
                self._wallet = self._wallet.release(to_release)
                self._emit_wallet_released(to_release, order.order_id)
                self._reserved_by_order[str(order.order_id)] = reserved - to_release

            # Debit filled cost from balance
            self._wallet = self._wallet.subtract_balance(filled_cost)
            self._emit_wallet_debited(filled_cost, order.order_id)
            self._debited_by_order[str(order.order_id)] = (
                self._debited_by_order.get(str(order.order_id), Decimal("0")) + filled_cost
            )

        else:  # SELL
            # Credit proceeds
            proceeds = filled_qty * fill_price
            self._wallet = self._wallet.add_balance(proceeds)
            self._emit_wallet_credited(proceeds, order.order_id)
            self._credited_by_order[str(order.order_id)] = (
                self._credited_by_order.get(str(order.order_id), Decimal("0")) + proceeds
            )

    def _handle_order_filled(self, event: DomainEvent) -> None:
        """
        Handle OrderFilled event.

        For BUY: Release remaining reserved + debit full cost
        For SELL: Credit proceeds

        Args:
            event: OrderFilled event
        """
        order: Order = event.payload
        fill_price = self._fill_price(event, order)

        if order.side == "BUY":
            # Release remaining reserved capital (all of it: order is terminal)
            reserved = self._tracked_reserved(order, event)
            if reserved > Decimal("0"):
                to_release = min(reserved, self._wallet.reserved)
                if to_release > Decimal("0"):
                    self._wallet = self._wallet.release(to_release)
                    self._emit_wallet_released(to_release, order.order_id)
                self._drop_reserved(order, to_release)

            # Debit only the cost portion not yet debited by prior partial fills
            cumulative_cost = order.filled_quantity * fill_price
            already_debited = self._debited_by_order.get(str(order.order_id), Decimal("0"))
            delta = max(Decimal("0"), cumulative_cost - already_debited)
            if delta > Decimal("0"):
                self._wallet = self._wallet.subtract_balance(delta)
                self._emit_wallet_debited(delta, order.order_id)
                self._debited_by_order[str(order.order_id)] = cumulative_cost

        else:  # SELL
            # Credit only the proceeds not yet credited by prior partial fills
            cumulative_proceeds = order.filled_quantity * fill_price
            already_credited = self._credited_by_order.get(str(order.order_id), Decimal("0"))
            delta = max(Decimal("0"), cumulative_proceeds - already_credited)
            if delta > Decimal("0"):
                self._wallet = self._wallet.add_balance(delta)
                self._emit_wallet_credited(delta, order.order_id)
                self._credited_by_order[str(order.order_id)] = cumulative_proceeds

    def _handle_trade_fee_charged(self, event: DomainEvent) -> None:
        """
        Handle TradeFeeCharged event.
        Debit the Binance trading fee (0.1%) from wallet balance.
        Fees are a real cost — must be tracked or P&L is overstated.
        """
        fee = Decimal(event.metadata["fee"])
        order_id = event.metadata["order_id"]
        symbol = event.metadata.get("symbol", "UNKNOWN")

        if fee <= Decimal("0"):
            return

        # Debit fee from balance (fee comes out of proceeds/remaining balance)
        if self._wallet.balance >= fee:
            self._wallet = self._wallet.subtract_balance(fee)
        else:
            # Edge case: fee exceeds remaining balance (very small account)
            self._wallet = Wallet(balance=Decimal("0"), reserved=Decimal("0"))

        # Emit audit event
        event_out = DomainEvent(
            event_type="WalletFeeDebited",
            timestamp=self._clock.now(),
            payload=fee,
            metadata={
                "order_id": str(order_id),
                "fee": str(fee),
                "symbol": symbol,
                "balance_after": str(self._wallet.balance),
            },
        )
        self._event_bus.publish(event_out)

    def _calculate_order_cost(self, order: Order, market_price: Decimal | None = None) -> Decimal:
        """
        Calculate capital required for order.

        For LIMIT orders: uses order.price.
        For MARKET orders: uses market_price from event metadata.
        """
        price = order.price if order.price is not None else market_price
        if price is None:
            raise ValueError(
                f"Cannot calculate cost for order {order.order_id} without price. "
                f"Pass market_price for MARKET orders."
            )
        return order.quantity * price

    def _fill_price(self, event: DomainEvent, order: Order) -> Decimal:
        """
        Resolve the execution price for a fill event.

        Prefers the price stamped in the event metadata (always set by the
        ExecutionEngine and live brokers), falling back to the order's limit
        price for directly-published unit-test events.
        """
        meta_price = (event.metadata or {}).get("price")
        if meta_price is not None:
            return Decimal(str(meta_price))
        if order.price is not None:
            return order.price
        raise ValueError(f"No fill price available for order {order.order_id}")

    def _tracked_reserved(self, order: Order, event: DomainEvent) -> Decimal:
        """
        Return the amount still reserved for an order.

        Uses the per-order reservation recorded at submit; falls back to the
        implied reservation (quantity x price) for directly-published events
        that bypass the submit handler. Zero means nothing to release.
        """
        tracked = self._reserved_by_order.get(str(order.order_id))
        if tracked is not None:
            return tracked

        meta_price = (event.metadata or {}).get("price")
        price = order.price
        if price is None and meta_price is not None:
            price = Decimal(str(meta_price))
        if price is None:
            return Decimal("0")
        return order.quantity * price

    def _drop_reserved(self, order: Order, released: Decimal) -> None:
        """Remove (or shrink) the per-order reservation after a release."""
        order_id = str(order.order_id)
        remaining = self._reserved_by_order.get(order_id, Decimal("0")) - released
        if remaining > Decimal("0"):
            self._reserved_by_order[order_id] = remaining
        else:
            self._reserved_by_order.pop(order_id, None)

    def _emit_wallet_reserved(self, amount: Decimal, order_id) -> None:
        """
        Emit WalletReserved event.

        Args:
            amount: Amount reserved
            order_id: Order for which capital is reserved
        """
        event = create_wallet_reserved_event(
            amount=amount,
            balance=self._wallet.balance,
            reserved=self._wallet.reserved,
            available=self._wallet.available,
            order_id=order_id,
            timestamp=self._clock.now(),
        )
        self._event_bus.publish(event)

    def _emit_wallet_released(self, amount: Decimal, order_id) -> None:
        """
        Emit WalletReleased event.

        Args:
            amount: Amount released
            order_id: Order for which capital is released
        """
        event = create_wallet_released_event(
            amount=amount,
            balance=self._wallet.balance,
            reserved=self._wallet.reserved,
            available=self._wallet.available,
            order_id=order_id,
            timestamp=self._clock.now(),
        )
        self._event_bus.publish(event)

    def _emit_wallet_debited(self, amount: Decimal, order_id) -> None:
        """
        Emit WalletDebited event.

        Args:
            amount: Amount debited
            order_id: Order that caused debit
        """
        event = create_wallet_debited_event(
            amount=amount,
            balance=self._wallet.balance,
            reserved=self._wallet.reserved,
            available=self._wallet.available,
            order_id=order_id,
            timestamp=self._clock.now(),
        )
        self._event_bus.publish(event)

    def _emit_wallet_credited(self, amount: Decimal, order_id) -> None:
        """
        Emit WalletCredited event.

        Args:
            amount: Amount credited
            order_id: Order that caused credit
        """
        event = create_wallet_credited_event(
            amount=amount,
            balance=self._wallet.balance,
            reserved=self._wallet.reserved,
            available=self._wallet.available,
            order_id=order_id,
            timestamp=self._clock.now(),
        )
        self._event_bus.publish(event)
