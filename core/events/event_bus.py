"""
EventBus - Synchronous in-memory event dispatcher.

This module implements an event bus for decoupled communication between
domain components.

Classes:
    EventBus: In-memory synchronous event dispatcher

Architectural rationale:
    - Decouples publishers from subscribers
    - Maintains deterministic handler ordering
    - Provides handler isolation (one failure doesn't stop others)
    - Zero persistence (Phase A simplification)
"""

from collections import defaultdict
from typing import Callable, Dict, List

from core.events.domain_event import DomainEvent


class EventBus:
    """
    Synchronous in-memory event dispatcher.

    EventBus manages event subscriptions and dispatches events to registered
    handlers. Handlers are invoked synchronously in registration order.

    Attributes:
        _handlers: Map of event_type to list of handler functions

    Invariants:
        - Handlers invoked in subscription order
        - One failing handler does not block others
        - No event mutation allowed
        - No domain state stored

    Example:
        >>> bus = EventBus()
        >>>
        >>> def on_snapshot(event: DomainEvent) -> None:
        ...     snapshot = event.payload
        ...     print(f"Received: {snapshot.symbol}")
        >>>
        >>> bus.subscribe("MarketSnapshotReceived", on_snapshot)
        >>> bus.publish(event)
    """

    def __init__(self) -> None:
        """Initialize EventBus with empty handler registry."""
        self._handlers: Dict[str, List[Callable[[DomainEvent], None]]] = defaultdict(list)

    def subscribe(
        self,
        event_type: str,
        handler: Callable[[DomainEvent], None],
    ) -> None:
        """
        Register a handler for a specific event type.

        Args:
            event_type: Type of event to subscribe to
            handler: Callable that receives DomainEvent

        Note:
            Same handler can be subscribed multiple times.
            Each subscription results in additional invocation.
        """
        self._handlers[event_type].append(handler)

    def unsubscribe(
        self,
        event_type: str,
        handler: Callable[[DomainEvent], None],
    ) -> None:
        """
        Remove a handler from a specific event type.

        Args:
            event_type: Type of event to unsubscribe from
            handler: Handler to remove

        Note:
            Only removes first occurrence if handler was subscribed multiple times.
            Does nothing if handler not found.
        """
        if handler in self._handlers[event_type]:
            self._handlers[event_type].remove(handler)

    def publish(self, event: DomainEvent) -> None:
        """
        Dispatch event to all subscribed handlers.

        Handlers are invoked synchronously in registration order.
        If a handler raises an exception, other handlers still execute,
        and the exception is re-raised after all handlers complete.

        Args:
            event: DomainEvent to dispatch

        Raises:
            TypeError: If event is not a DomainEvent
            Exception: Re-raises first handler exception after all handlers run

        Note:
            If multiple handlers fail, only first exception is raised.
            This is acceptable for Phase A (synchronous, single-threaded).
        """
        if not isinstance(event, DomainEvent):
            raise TypeError(
                f"Event must be DomainEvent instance. "
                f"Got type: {type(event)}"
            )

        handlers = self._handlers.get(event.event_type, [])

        first_exception = None

        for handler in handlers:
            try:
                handler(event)
            except Exception as e:
                if first_exception is None:
                    first_exception = e

        if first_exception is not None:
            raise first_exception

    def clear(self) -> None:
        """
        Remove all subscriptions.

        This is primarily a test utility for cleaning up between tests.
        """
        self._handlers.clear()
