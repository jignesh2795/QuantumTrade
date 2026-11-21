"""
ExecutionEngine - Deterministic paper trading execution.

This module implements synchronous, deterministic order execution for paper trading.

Classes:
    ExecutionConfig: Configuration for execution behavior
    ExecutionEngine: Paper trading execution engine

Architectural rationale:
    - Deterministic execution (no randomness)
    - Clock injection for timestamps
    - Event-driven architecture
    - No wallet/position management
    - Pure order lifecycle advancement
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from core.contracts.market_snapshot import MarketSnapshot
from core.events.domain_event import DomainEvent
from core.events.event_bus import EventBus
from core.order.order import Order
from core.order.order_lifecycle import OrderLifecycle
from core.order.order_state import OrderState
from core.time.clock import Clock

# Binance spot trading fee: 0.1% per trade (maker and taker)
BINANCE_FEE_RATE = Decimal("0.001")


@dataclass(frozen=True)
class ExecutionConfig:
    """
    Configuration for execution engine behavior.

    Attributes:
        fill_policy: How orders are filled ("IMMEDIATE" or "PARTIAL")
        partial_fill_ratio: Ratio of quantity to fill first (0 < ratio < 1)
        fee_rate: Trading fee as fraction (default 0.001 = 0.1% Binance spot)
                  Use Decimal("0") for zero-fee testing.

    Fill policies:
        IMMEDIATE: Fill entire order at once
        PARTIAL: Fill quantity * ratio first, rest later
    """

    fill_policy: Literal["IMMEDIATE", "PARTIAL"]
    partial_fill_ratio: Decimal = Decimal("0.5")
    fee_rate: Decimal = Decimal("0.001")

    def __post_init__(self) -> None:
        """Validate configuration."""
        if self.fill_policy == "PARTIAL":
            if self.partial_fill_ratio <= 0 or self.partial_fill_ratio >= 1:
                raise ValueError(
                    f"partial_fill_ratio must be 0 < ratio < 1. "
                    f"Got: {self.partial_fill_ratio}"
                )


class ExecutionEngine:
    """
    Deterministic paper trading execution engine.

    Simulates order execution synchronously with configurable fill behavior.
    Advances order lifecycle states and emits domain events.

    Does NOT:
        - Manage wallet state
        - Manage position state
        - Make risk decisions
        - Persist data
        - Call real exchanges

    Does:
        - Advance Order lifecycle
        - Emit execution events
        - Return updated Order objects

    Example:
        >>> config = ExecutionConfig(fill_policy="IMMEDIATE")
        >>> engine = ExecutionEngine(event_bus, clock, config)
        >>> updated_orders = engine.execute(approved_order, market_snapshot)
    """

    def __init__(
        self,
        event_bus: EventBus,
        clock: Clock,
        config: ExecutionConfig,
    ) -> None:
        """
        Initialize ExecutionEngine with dependencies.

        Args:
            event_bus: Event bus for publishing events
            clock: Clock for deterministic timestamps
            config: Execution configuration
        """
        self.event_bus = event_bus
        self.clock = clock
        self.config = config

    def execute(
        self,
        order: Order,
        snapshot: MarketSnapshot,
    ) -> list[Order]:
        """
        Execute order against market snapshot.

        Preconditions:
            - order.state MUST be APPROVED
            - snapshot.symbol MUST match order.symbol

        Args:
            order: Order to execute (must be APPROVED)
            snapshot: Market snapshot for execution

        Returns:
            List of Order states after execution (empty if no execution)

        Raises:
            ValueError: If preconditions not met

        Events emitted:
            - OrderSubmitted: When order is submitted
            - OrderPartiallyFilled: When partial fill occurs
            - OrderFilled: When order is completely filled
            - OrderExecutionFailed: When execution fails
        """
        # Validate preconditions
        self._validate_preconditions(order, snapshot)

        # Check if order is executable
        if not self._is_executable(order, snapshot):
            # Order not executable, return empty list (no state change)
            return []

        # Execute order based on fill policy
        if self.config.fill_policy == "IMMEDIATE":
            return self._execute_immediate(order, snapshot)
        else:
            return self._execute_partial(order, snapshot)

    def _validate_preconditions(
        self,
        order: Order,
        snapshot: MarketSnapshot,
    ) -> None:
        """
        Validate execution preconditions.

        Args:
            order: Order to validate
            snapshot: Market snapshot to validate

        Raises:
            ValueError: If preconditions not met
        """
        if order.state not in (OrderState.APPROVED, OrderState.PARTIALLY_FILLED):
            raise ValueError(
                f"Order must be in APPROVED state. "
                f"Got state: {order.state.name}"
            )

        if order.symbol != snapshot.symbol:
            raise ValueError(
                f"Order symbol must match snapshot symbol. "
                f"Order: {order.symbol}, Snapshot: {snapshot.symbol}"
            )

    def _is_executable(
        self,
        order: Order,
        snapshot: MarketSnapshot,
    ) -> bool:
        """
        Check if order is executable at current market price.

        Args:
            order: Order to check
            snapshot: Market snapshot

        Returns:
            True if order can be executed
        """
        # MARKET orders always executable
        if order.order_type == "MARKET":
            return True

        # LIMIT orders require price check
        execution_price = snapshot.last_trade_price

        if order.side == "BUY":
            # BUY LIMIT: execute if market price <= limit price
            return execution_price <= order.price  # type: ignore
        else:
            # SELL LIMIT: execute if market price >= limit price
            return execution_price >= order.price  # type: ignore

    def _execute_immediate(
        self,
        order: Order,
        snapshot: MarketSnapshot,
    ) -> list[Order]:
        """Execute order with immediate full fill."""
        execution_price = self._get_execution_price(order, snapshot)
        fee = order.quantity * execution_price * self.config.fee_rate

        # Transition: APPROVED → SUBMITTED
        submitted_order = OrderLifecycle.submit(order)
        self._emit_order_submitted(submitted_order, execution_price)

        # Transition: SUBMITTED → FILLED
        filled_order = OrderLifecycle.fill(submitted_order, order.quantity)
        self._emit_order_filled(filled_order, execution_price)

        # Emit fee event so WalletManager can debit it
        self._emit_trade_fee(filled_order, fee)

        return [filled_order]

    def _execute_partial(
        self,
        order: Order,
        snapshot: MarketSnapshot,
    ) -> list[Order]:
        """Execute order with partial fill based on configuration."""
        execution_price = self._get_execution_price(order, snapshot)

        if order.state == OrderState.APPROVED:
            submitted_order = OrderLifecycle.submit(order)
            self._emit_order_submitted(submitted_order, execution_price)

            fill_quantity = order.quantity * self.config.partial_fill_ratio
            partial_order = OrderLifecycle.partial_fill(submitted_order, fill_quantity)
            self._emit_order_partially_filled(partial_order, fill_quantity, execution_price)

            # Fee on partial fill
            partial_fee = fill_quantity * execution_price * self.config.fee_rate
            self._emit_trade_fee(partial_order, partial_fee)

            return [partial_order]

        elif order.state == OrderState.PARTIALLY_FILLED:
            remaining_quantity = order.remaining_quantity
            filled_order = OrderLifecycle.fill(order, remaining_quantity)
            self._emit_order_filled(filled_order, execution_price)

            # Fee on remaining fill
            remaining_fee = remaining_quantity * execution_price * self.config.fee_rate
            self._emit_trade_fee(filled_order, remaining_fee)

            return [filled_order]

        else:
            raise ValueError(f"Unexpected order state: {order.state.name}")

    def _get_execution_price(
        self,
        order: Order,
        snapshot: MarketSnapshot,
    ) -> Decimal:
        """
        Get execution price for order.

        Args:
            order: Order being executed
            snapshot: Market snapshot

        Returns:
            Execution price
        """
        if order.order_type == "MARKET":
            return snapshot.last_trade_price
        else:
            # LIMIT orders execute at their limit price
            return order.price  # type: ignore

    def _emit_trade_fee(self, order: Order, fee: Decimal) -> None:
        """
        Emit TradeFeeCharged event.
        WalletManager subscribes to this and debits the fee from balance.
        """
        self.event_bus.publish(
            DomainEvent(
                event_type="TradeFeeCharged",
                timestamp=self.clock.now(),
                payload=order,
                metadata={
                    "order_id": str(order.order_id),
                    "symbol": order.symbol,
                    "fee": str(fee),
                    "fee_rate": str(self.config.fee_rate),
                },
            )
        )

    def _emit_order_submitted(
        self,
        order: Order,
        price: Decimal,
    ) -> None:
        """
        Emit OrderSubmitted event.

        Args:
            order: Submitted order
            price: Execution price
        """
        self.event_bus.publish(
            DomainEvent(
                event_type="OrderSubmitted",
                timestamp=self.clock.now(),
                payload=order,
                metadata={
                    "order_id": str(order.order_id),
                    "symbol": order.symbol,
                    "price": str(price),
                },
            )
        )

    def _emit_order_partially_filled(
        self,
        order: Order,
        filled_quantity: Decimal,
        price: Decimal,
    ) -> None:
        """
        Emit OrderPartiallyFilled event.

        Args:
            order: Partially filled order
            filled_quantity: Quantity filled in this fill
            price: Execution price
        """
        self.event_bus.publish(
            DomainEvent(
                event_type="OrderPartiallyFilled",
                timestamp=self.clock.now(),
                payload=order,
                metadata={
                    "order_id": str(order.order_id),
                    "symbol": order.symbol,
                    "filled_quantity": str(filled_quantity),
                    "price": str(price),
                },
            )
        )

    def _emit_order_filled(
        self,
        order: Order,
        price: Decimal,
    ) -> None:
        """
        Emit OrderFilled event.

        Args:
            order: Filled order
            price: Execution price
        """
        self.event_bus.publish(
            DomainEvent(
                event_type="OrderFilled",
                timestamp=self.clock.now(),
                payload=order,
                metadata={
                    "order_id": str(order.order_id),
                    "symbol": order.symbol,
                    "filled_quantity": str(order.filled_quantity),
                    "price": str(price),
                },
            )
        )
