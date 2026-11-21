"""
Wallet Events - Domain events for wallet state changes.

This module defines wallet-specific events emitted when capital is
reserved, released, debited, or credited.

Events:
    WalletReserved: Capital reserved for pending order
    WalletReleased: Reserved capital released
    WalletDebited: Capital removed from wallet
    WalletCredited: Capital added to wallet

Architectural rationale:
    - Event-driven wallet state tracking
    - Audit trail for all capital movements
    - Integration with EventBus
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict
from uuid import UUID

from core.events.domain_event import DomainEvent


def create_wallet_reserved_event(
    amount: Decimal,
    balance: Decimal,
    reserved: Decimal,
    available: Decimal,
    order_id: UUID,
    timestamp: datetime,
    metadata: Dict[str, Any] | None = None,
) -> DomainEvent:
    """
    Create WalletReserved event.

    Args:
        amount: Amount reserved
        balance: Total wallet balance after reservation
        reserved: Total reserved amount after reservation
        available: Available capital after reservation
        order_id: Order for which capital is reserved
        timestamp: Event timestamp
        metadata: Optional additional metadata

    Returns:
        DomainEvent with WalletReserved type
    """
    event_metadata = {
        "amount": str(amount),
        "balance": str(balance),
        "reserved": str(reserved),
        "available": str(available),
        "order_id": str(order_id),
    }
    if metadata:
        event_metadata.update(metadata)

    return DomainEvent(
        event_type="WalletReserved",
        timestamp=timestamp,
        payload={
            "amount": amount,
            "balance": balance,
            "reserved": reserved,
            "available": available,
            "order_id": order_id,
        },
        metadata=event_metadata,
    )


def create_wallet_released_event(
    amount: Decimal,
    balance: Decimal,
    reserved: Decimal,
    available: Decimal,
    order_id: UUID,
    timestamp: datetime,
    metadata: Dict[str, Any] | None = None,
) -> DomainEvent:
    """
    Create WalletReleased event.

    Args:
        amount: Amount released
        balance: Total wallet balance after release
        reserved: Total reserved amount after release
        available: Available capital after release
        order_id: Order for which capital is released
        timestamp: Event timestamp
        metadata: Optional additional metadata

    Returns:
        DomainEvent with WalletReleased type
    """
    event_metadata = {
        "amount": str(amount),
        "balance": str(balance),
        "reserved": str(reserved),
        "available": str(available),
        "order_id": str(order_id),
    }
    if metadata:
        event_metadata.update(metadata)

    return DomainEvent(
        event_type="WalletReleased",
        timestamp=timestamp,
        payload={
            "amount": amount,
            "balance": balance,
            "reserved": reserved,
            "available": available,
            "order_id": order_id,
        },
        metadata=event_metadata,
    )


def create_wallet_debited_event(
    amount: Decimal,
    balance: Decimal,
    reserved: Decimal,
    available: Decimal,
    order_id: UUID | None,
    timestamp: datetime,
    metadata: Dict[str, Any] | None = None,
) -> DomainEvent:
    """
    Create WalletDebited event.

    Args:
        amount: Amount debited (removed from wallet)
        balance: Total wallet balance after debit
        reserved: Total reserved amount after debit
        available: Available capital after debit
        order_id: Order that caused debit (if applicable)
        timestamp: Event timestamp
        metadata: Optional additional metadata

    Returns:
        DomainEvent with WalletDebited type
    """
    event_metadata = {
        "amount": str(amount),
        "balance": str(balance),
        "reserved": str(reserved),
        "available": str(available),
        "order_id": str(order_id) if order_id else None,
    }
    if metadata:
        event_metadata.update(metadata)

    return DomainEvent(
        event_type="WalletDebited",
        timestamp=timestamp,
        payload={
            "amount": amount,
            "balance": balance,
            "reserved": reserved,
            "available": available,
            "order_id": order_id,
        },
        metadata=event_metadata,
    )


def create_wallet_credited_event(
    amount: Decimal,
    balance: Decimal,
    reserved: Decimal,
    available: Decimal,
    order_id: UUID | None,
    timestamp: datetime,
    metadata: Dict[str, Any] | None = None,
) -> DomainEvent:
    """
    Create WalletCredited event.

    Args:
        amount: Amount credited (added to wallet)
        balance: Total wallet balance after credit
        reserved: Total reserved amount after credit
        available: Available capital after credit
        order_id: Order that caused credit (if applicable)
        timestamp: Event timestamp
        metadata: Optional additional metadata

    Returns:
        DomainEvent with WalletCredited type
    """
    event_metadata = {
        "amount": str(amount),
        "balance": str(balance),
        "reserved": str(reserved),
        "available": str(available),
        "order_id": str(order_id) if order_id else None,
    }
    if metadata:
        event_metadata.update(metadata)

    return DomainEvent(
        event_type="WalletCredited",
        timestamp=timestamp,
        payload={
            "amount": amount,
            "balance": balance,
            "reserved": reserved,
            "available": available,
            "order_id": order_id,
        },
        metadata=event_metadata,
    )
