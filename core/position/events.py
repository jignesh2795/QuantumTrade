"""
Position Events - Domain events for position state changes.

This module defines position-specific events emitted when positions
are opened, increased, reduced, or closed.

Events:
    PositionOpened: New position opened
    PositionIncreased: Existing position increased
    PositionReduced: Position quantity reduced
    PositionClosed: Position fully closed

Architectural rationale:
    - Event-driven position tracking
    - Audit trail for all position changes
    - Integration with EventBus
"""

from datetime import datetime
from decimal import Decimal
from typing import Any, Dict
from uuid import UUID

from core.events.domain_event import DomainEvent


def create_position_opened_event(
    symbol: str,
    quantity: Decimal,
    avg_price: Decimal,
    realized_pnl: Decimal,
    order_id: UUID,
    timestamp: datetime,
    metadata: Dict[str, Any] | None = None,
) -> DomainEvent:
    """
    Create PositionOpened event.

    Args:
        symbol: Trading pair symbol
        quantity: Position quantity (positive for long, negative for short)
        avg_price: Average entry price
        realized_pnl: Realized PnL (should be 0 for new position)
        order_id: Order that opened position
        timestamp: Event timestamp
        metadata: Optional additional metadata

    Returns:
        DomainEvent with PositionOpened type
    """
    event_metadata = {
        "symbol": symbol,
        "quantity": str(quantity),
        "avg_price": str(avg_price),
        "realized_pnl": str(realized_pnl),
        "order_id": str(order_id),
    }
    if metadata:
        event_metadata.update(metadata)

    return DomainEvent(
        event_type="PositionOpened",
        timestamp=timestamp,
        payload={
            "symbol": symbol,
            "quantity": quantity,
            "avg_price": avg_price,
            "realized_pnl": realized_pnl,
            "order_id": order_id,
        },
        metadata=event_metadata,
    )


def create_position_increased_event(
    symbol: str,
    quantity: Decimal,
    avg_price: Decimal,
    realized_pnl: Decimal,
    order_id: UUID,
    timestamp: datetime,
    metadata: Dict[str, Any] | None = None,
) -> DomainEvent:
    """
    Create PositionIncreased event.

    Args:
        symbol: Trading pair symbol
        quantity: New total position quantity
        avg_price: New average price
        realized_pnl: Cumulative realized PnL
        order_id: Order that increased position
        timestamp: Event timestamp
        metadata: Optional additional metadata

    Returns:
        DomainEvent with PositionIncreased type
    """
    event_metadata = {
        "symbol": symbol,
        "quantity": str(quantity),
        "avg_price": str(avg_price),
        "realized_pnl": str(realized_pnl),
        "order_id": str(order_id),
    }
    if metadata:
        event_metadata.update(metadata)

    return DomainEvent(
        event_type="PositionIncreased",
        timestamp=timestamp,
        payload={
            "symbol": symbol,
            "quantity": quantity,
            "avg_price": avg_price,
            "realized_pnl": realized_pnl,
            "order_id": order_id,
        },
        metadata=event_metadata,
    )


def create_position_reduced_event(
    symbol: str,
    quantity: Decimal,
    avg_price: Decimal,
    realized_pnl: Decimal,
    order_id: UUID,
    timestamp: datetime,
    metadata: Dict[str, Any] | None = None,
) -> DomainEvent:
    """
    Create PositionReduced event.

    Args:
        symbol: Trading pair symbol
        quantity: New total position quantity (after reduction)
        avg_price: Average price (unchanged on reduction)
        realized_pnl: Cumulative realized PnL (increased)
        order_id: Order that reduced position
        timestamp: Event timestamp
        metadata: Optional additional metadata

    Returns:
        DomainEvent with PositionReduced type
    """
    event_metadata = {
        "symbol": symbol,
        "quantity": str(quantity),
        "avg_price": str(avg_price),
        "realized_pnl": str(realized_pnl),
        "order_id": str(order_id),
    }
    if metadata:
        event_metadata.update(metadata)

    return DomainEvent(
        event_type="PositionReduced",
        timestamp=timestamp,
        payload={
            "symbol": symbol,
            "quantity": quantity,
            "avg_price": avg_price,
            "realized_pnl": realized_pnl,
            "order_id": order_id,
        },
        metadata=event_metadata,
    )


def create_position_closed_event(
    symbol: str,
    realized_pnl: Decimal,
    order_id: UUID,
    timestamp: datetime,
    metadata: Dict[str, Any] | None = None,
) -> DomainEvent:
    """
    Create PositionClosed event.

    Args:
        symbol: Trading pair symbol
        realized_pnl: Final realized PnL
        order_id: Order that closed position
        timestamp: Event timestamp
        metadata: Optional additional metadata

    Returns:
        DomainEvent with PositionClosed type
    """
    event_metadata = {
        "symbol": symbol,
        "quantity": "0",
        "realized_pnl": str(realized_pnl),
        "order_id": str(order_id),
    }
    if metadata:
        event_metadata.update(metadata)

    return DomainEvent(
        event_type="PositionClosed",
        timestamp=timestamp,
        payload={
            "symbol": symbol,
            "quantity": Decimal("0"),
            "avg_price": None,
            "realized_pnl": realized_pnl,
            "order_id": order_id,
        },
        metadata=event_metadata,
    )
