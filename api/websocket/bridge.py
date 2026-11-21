"""
api.websocket.bridge — EventBus to WebSocket broadcast bridge (v1.6, plan D.3/D.5/I.1-#14).

Responsibilities:
    - Subscribes to production DomainEvent types on the service's EventBus.
    - Normalizes event type names (e.g. OrderCanceled -> OrderCancelled).
    - Serializes event payloads safely via api.serialization.to_jsonable (Decimals as strings, ISO datetimes).
    - Broadcasts to appropriate topics via ConnectionManager.broadcast(topic, payload).
    - Maps OrderFilled to BOTH "orders" and "trades" topics.
    - SWALLOWS ALL EXCEPTIONS: EventBus is synchronous and re-raises handler exceptions;
      the bridge must never allow transport or serialization errors to propagate back
      into the domain trading execution loop.
    - Provides synthetic broadcast helpers for session, safety, market, and status topics.
"""

import logging
from typing import Any, Dict

from api.serialization import to_jsonable
from api.websocket.manager import ConnectionManager
from core.events.domain_event import DomainEvent
from core.events.event_bus import EventBus

logger = logging.getLogger("quantumtrade.api.websocket.bridge")

# Stream topic mappings per plan D.3
EVENT_TOPICS: Dict[str, str] = {
    # Wallet topic (plan D.3)
    "WalletReserved": "wallet",
    "WalletReleased": "wallet",
    "WalletDebited": "wallet",
    "WalletCredited": "wallet",
    "WalletFeeDebited": "wallet",
    # Positions topic (plan D.3)
    "PositionOpened": "positions",
    "PositionIncreased": "positions",
    "PositionReduced": "positions",
    "PositionClosed": "positions",
    # Orders topic (plan D.3)
    "OrderApproved": "orders",
    "OrderRejected": "orders",
    "OrderSubmitted": "orders",
    "OrderPartiallyFilled": "orders",
    "OrderFilled": "orders",
    "OrderCancelled": "orders",
    "OrderCanceled": "orders",  # normalized to OrderCancelled
    # Trades topic (plan D.3)
    "TradeFeeCharged": "trades",
}


def normalize_event_type(event_type: str) -> str:
    """Normalize spelling mismatches (e.g. OrderCanceled -> OrderCancelled)."""
    if event_type == "OrderCanceled":
        return "OrderCancelled"
    return event_type


class EventBusBridge:
    """Bridges DomainEvents from EventBus to WebSocket ConnectionManager broadcasts."""

    def __init__(self, event_bus: EventBus, manager: ConnectionManager) -> None:
        self._event_bus = event_bus
        self._manager = manager
        self._is_active = False
        self._handler = self._safe_handle_event

    @property
    def is_active(self) -> bool:
        return self._is_active

    def start(self) -> None:
        """Subscribe to all production domain event types on the EventBus (idempotent)."""
        if self._is_active:
            return
        for event_type in EVENT_TOPICS:
            self._event_bus.subscribe(event_type, self._handler)
        self._is_active = True

    def stop(self) -> None:
        """Unsubscribe from all domain event types on the EventBus (idempotent)."""
        if not self._is_active:
            return
        for event_type in EVENT_TOPICS:
            self._event_bus.unsubscribe(event_type, self._handler)
        self._is_active = False

    def _safe_handle_event(self, event: DomainEvent) -> None:
        """Synchronous EventBus handler. MUST NEVER RAISE EXCEPTIONS."""
        try:
            self._dispatch_event(event)
        except Exception as exc:  # noqa: BLE001
            # Gotcha 5 of the interface survey: EventBus is synchronous and re-raises.
            # We log but NEVER propagate.
            logger.warning("EventBusBridge swallowed exception handling event %s: %s", getattr(event, "event_type", "?"), exc)

    def _dispatch_event(self, event: DomainEvent) -> None:
        raw_type = getattr(event, "event_type", "")
        norm_type = normalize_event_type(raw_type)
        topic = EVENT_TOPICS.get(raw_type, "events")

        payload_dict = {
            "type": norm_type,
            "event_id": str(getattr(event, "event_id", "")),
            "timestamp": event.timestamp.isoformat() if hasattr(event, "timestamp") and hasattr(event.timestamp, "isoformat") else str(getattr(event, "timestamp", "")),
            "payload": to_jsonable(getattr(event, "payload", None)),
            "metadata": to_jsonable(getattr(event, "metadata", {})),
        }

        # Broadcast to primary topic
        self._manager.broadcast(topic, payload_dict)

        # Plan D.3: OrderFilled represents an executed trade; also broadcast to "trades"
        if norm_type == "OrderFilled" and topic != "trades":
            self._manager.broadcast("trades", payload_dict)

    # ── Synthetic Broadcast Helpers (plan D.3 / D.5) ──────────────────────────

    def broadcast_session(self, event_type: str, session_info: Any) -> int:
        """Broadcast session lifecycle event (start/stop/strategy) on topic 'session'."""
        try:
            return self._manager.broadcast("session", {
                "type": event_type,
                "payload": to_jsonable(session_info),
            })
        except Exception as exc:  # noqa: BLE001
            logger.warning("EventBusBridge error broadcasting session event: %s", exc)
            return 0

    def broadcast_safety(self, safety_state: Any) -> int:
        """Broadcast safety state change on topic 'safety'."""
        try:
            return self._manager.broadcast("safety", {
                "type": "SafetyStateChanged",
                "payload": to_jsonable(safety_state),
            })
        except Exception as exc:  # noqa: BLE001
            logger.warning("EventBusBridge error broadcasting safety state: %s", exc)
            return 0

    def broadcast_market(self, snapshot: Any) -> int:
        """Broadcast market snapshot on topic 'market'."""
        try:
            return self._manager.broadcast("market", {
                "type": "MarketSnapshot",
                "payload": to_jsonable(snapshot),
            })
        except Exception as exc:  # noqa: BLE001
            logger.warning("EventBusBridge error broadcasting market snapshot: %s", exc)
            return 0

    def broadcast_status(self, status: Any) -> int:
        """Broadcast system status update on topic 'status'."""
        try:
            return self._manager.broadcast("status", {
                "type": "StatusUpdate",
                "payload": to_jsonable(status),
            })
        except Exception as exc:  # noqa: BLE001
            logger.warning("EventBusBridge error broadcasting status: %s", exc)
            return 0
