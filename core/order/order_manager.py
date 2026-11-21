"""
OrderManager - Manages order creation and lifecycle transitions.

This module coordinates TradeIntent processing through risk validation
and order creation.

Classes:
    OrderManager: Stateless order lifecycle coordinator

Architectural rationale:
    - Coordinates between Risk, Order, and Events
    - Pure orchestration (no execution logic)
    - Deterministic via Clock injection
    - Event-driven architecture
"""

from core.contracts.trade_intent import TradeIntent
from core.events.domain_event import DomainEvent
from core.events.event_bus import EventBus
from core.order.order import Order
from core.order.order_lifecycle import OrderLifecycle
from core.position.position import Position
from core.risk.risk_engine import RiskEngine
from core.time.clock import Clock
from core.wallet.wallet import Wallet


class OrderManager:
    """
    Manages order creation and lifecycle transitions.

    OrderManager orchestrates the flow from TradeIntent to Order,
    integrating risk validation and event emission.

    Responsibilities:
        - Accept TradeIntent
        - Validate via RiskEngine
        - Create Order (APPROVED or REJECTED)
        - Emit lifecycle events

    Does NOT:
        - Execute orders on exchange
        - Modify wallet state
        - Manage positions directly

    Example:
        >>> from core.risk.risk_engine import RiskEngine, RiskConfig
        >>> from core.events.event_bus import EventBus
        >>> from core.time.clock import SystemClock
        >>>
        >>> risk_engine = RiskEngine(RiskConfig())
        >>> event_bus = EventBus()
        >>> clock = SystemClock()
        >>> manager = OrderManager(risk_engine, event_bus, clock)
        >>>
        >>> order = manager.process_intent(
        ...     intent=trade_intent,
        ...     wallet=wallet,
        ...     positions={},
        ...     trades_today=0,
        ... )
    """

    def __init__(
        self,
        risk_engine: RiskEngine,
        event_bus: EventBus,
        clock: Clock,
    ) -> None:
        """
        Initialize OrderManager with dependencies.

        Args:
            risk_engine: Risk validation engine
            event_bus: Event dispatcher
            clock: Time source for deterministic timestamps
        """
        self.risk_engine = risk_engine
        self.event_bus = event_bus
        self.clock = clock

    def process_intent(
        self,
        intent: TradeIntent,
        wallet: Wallet,
        positions: dict[str, Position],
        trades_today: int = 0,
        current_market_price: "Decimal | None" = None,
    ) -> Order:
        """
        Process trade intent through risk validation and order creation.

        Flow:
            1. Create Order from TradeIntent (NEW state)
            2. Validate with RiskEngine
            3. Transition to APPROVED or REJECTED
            4. Emit lifecycle event

        Args:
            intent: TradeIntent to process
            wallet: Current wallet state (for risk checks)
            positions: Current positions by symbol (for risk checks)
            trades_today: Number of trades executed today (for risk checks)
            current_market_price: Current market price — required for MARKET orders

        Returns:
            Order in APPROVED or REJECTED state
        """
        from decimal import Decimal  # noqa: PLC0415

        # 1. Create order from intent (NEW state)
        order = Order.create(
            intent_id=intent.intent_id,
            symbol=intent.symbol,
            side=intent.side,
            order_type=intent.order_type,
            quantity=intent.quantity,
            price=intent.price,
        )

        # 2. Validate with risk engine (pass market price for MARKET order checks)
        decision = self.risk_engine.evaluate(
            intent=intent,
            wallet=wallet,
            positions=positions,
            trades_today=trades_today,
            current_market_price=current_market_price,
        )

        # 3. Transition based on decision
        if decision.approved:
            order = OrderLifecycle.approve(order)
            self._emit_order_approved(order)
        else:
            order = OrderLifecycle.reject(order)
            self._emit_order_rejected(order, decision.reason)

        return order

    def _emit_order_approved(self, order: Order) -> None:
        """
        Emit OrderApproved event.

        Args:
            order: Approved order
        """
        event = DomainEvent(
            event_type="OrderApproved",
            timestamp=self.clock.now(),
            payload=order,
            metadata={
                "order_id": str(order.order_id),
                "symbol": order.symbol,
                "side": order.side,
                "order_type": order.order_type,
            },
        )
        self.event_bus.publish(event)

    def _emit_order_rejected(self, order: Order, reason: str) -> None:
        """
        Emit OrderRejected event.

        Args:
            order: Rejected order
            reason: Rejection reason from RiskEngine
        """
        event = DomainEvent(
            event_type="OrderRejected",
            timestamp=self.clock.now(),
            payload=order,
            metadata={
                "order_id": str(order.order_id),
                "symbol": order.symbol,
                "side": order.side,
                "reason": reason,
            },
        )
        self.event_bus.publish(event)
