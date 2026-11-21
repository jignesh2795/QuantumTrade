"""
Unit tests for core.events.event_bus module.

Tests cover:
    - Subscribe and publish to single handler
    - Multiple handlers receive same event
    - Handler execution order preserved
    - Unsubscribe removes handler
    - Clear removes all handlers
    - Publishing with no subscribers
    - Handler exception isolation
    - Event integrity preserved
    - Type validation
"""

from datetime import datetime, timezone

import pytest

from core.events.domain_event import DomainEvent
from core.events.event_bus import EventBus


class TestBasicSubscribePublish:
    """Test basic subscribe and publish functionality."""

    def test_subscribe_and_publish_single_handler(self) -> None:
        """Test that subscribed handler receives published event."""
        bus = EventBus()
        received_events = []

        def handler(event: DomainEvent) -> None:
            received_events.append(event)

        bus.subscribe("TestEvent", handler)

        event = DomainEvent(
            event_type="TestEvent",
            timestamp=datetime.now(timezone.utc),
            payload={"data": "test"},
        )

        bus.publish(event)

        assert len(received_events) == 1
        assert received_events[0] == event


class TestMultipleHandlers:
    """Test multiple handlers for same event type."""

    def test_multiple_handlers_receive_same_event(self) -> None:
        """Test that all subscribed handlers receive the event."""
        bus = EventBus()
        handler1_events = []
        handler2_events = []

        def handler1(event: DomainEvent) -> None:
            handler1_events.append(event)

        def handler2(event: DomainEvent) -> None:
            handler2_events.append(event)

        bus.subscribe("TestEvent", handler1)
        bus.subscribe("TestEvent", handler2)

        event = DomainEvent(
            event_type="TestEvent",
            timestamp=datetime.now(timezone.utc),
            payload={"data": "test"},
        )

        bus.publish(event)

        assert len(handler1_events) == 1
        assert len(handler2_events) == 1
        assert handler1_events[0] == event
        assert handler2_events[0] == event


class TestHandlerOrdering:
    """Test handler execution order."""

    def test_handler_execution_order_preserved(self) -> None:
        """Test that handlers are invoked in subscription order."""
        bus = EventBus()
        execution_order = []

        def handler1(event: DomainEvent) -> None:
            execution_order.append(1)

        def handler2(event: DomainEvent) -> None:
            execution_order.append(2)

        def handler3(event: DomainEvent) -> None:
            execution_order.append(3)

        bus.subscribe("TestEvent", handler1)
        bus.subscribe("TestEvent", handler2)
        bus.subscribe("TestEvent", handler3)

        event = DomainEvent(
            event_type="TestEvent",
            timestamp=datetime.now(timezone.utc),
            payload={"data": "test"},
        )

        bus.publish(event)

        assert execution_order == [1, 2, 3]


class TestUnsubscribe:
    """Test unsubscribe functionality."""

    def test_unsubscribe_removes_handler(self) -> None:
        """Test that unsubscribe removes handler from receiving events."""
        bus = EventBus()
        received_events = []

        def handler(event: DomainEvent) -> None:
            received_events.append(event)

        bus.subscribe("TestEvent", handler)
        bus.unsubscribe("TestEvent", handler)

        event = DomainEvent(
            event_type="TestEvent",
            timestamp=datetime.now(timezone.utc),
            payload={"data": "test"},
        )

        bus.publish(event)

        assert len(received_events) == 0


class TestClear:
    """Test clear functionality."""

    def test_clear_removes_all_handlers(self) -> None:
        """Test that clear removes all subscriptions."""
        bus = EventBus()
        handler1_events = []
        handler2_events = []

        def handler1(event: DomainEvent) -> None:
            handler1_events.append(event)

        def handler2(event: DomainEvent) -> None:
            handler2_events.append(event)

        bus.subscribe("TestEvent", handler1)
        bus.subscribe("AnotherEvent", handler2)

        bus.clear()

        event1 = DomainEvent(
            event_type="TestEvent",
            timestamp=datetime.now(timezone.utc),
            payload={"data": "test"},
        )
        event2 = DomainEvent(
            event_type="AnotherEvent",
            timestamp=datetime.now(timezone.utc),
            payload={"data": "test"},
        )

        bus.publish(event1)
        bus.publish(event2)

        assert len(handler1_events) == 0
        assert len(handler2_events) == 0


class TestNoSubscribers:
    """Test publishing with no subscribers."""

    def test_publishing_event_with_no_subscribers_does_nothing(self) -> None:
        """Test that publishing to unsubscribed event type doesn't error."""
        bus = EventBus()

        event = DomainEvent(
            event_type="UnsubscribedEvent",
            timestamp=datetime.now(timezone.utc),
            payload={"data": "test"},
        )

        # Should not raise exception
        bus.publish(event)


class TestHandlerExceptionIsolation:
    """Test handler exception isolation."""

    def test_one_handler_exception_does_not_stop_others(self) -> None:
        """Test that if one handler fails, others still execute."""
        bus = EventBus()
        handler1_executed = []
        handler2_executed = []

        def failing_handler(event: DomainEvent) -> None:
            raise RuntimeError("Handler failed")

        def working_handler1(event: DomainEvent) -> None:
            handler1_executed.append(True)

        def working_handler2(event: DomainEvent) -> None:
            handler2_executed.append(True)

        bus.subscribe("TestEvent", working_handler1)
        bus.subscribe("TestEvent", failing_handler)
        bus.subscribe("TestEvent", working_handler2)

        event = DomainEvent(
            event_type="TestEvent",
            timestamp=datetime.now(timezone.utc),
            payload={"data": "test"},
        )

        with pytest.raises(RuntimeError, match="Handler failed"):
            bus.publish(event)

        # Both working handlers should have executed
        assert len(handler1_executed) == 1
        assert len(handler2_executed) == 1


class TestEventIntegrity:
    """Test that event is passed unchanged to handlers."""

    def test_event_passed_unchanged_to_handlers(self) -> None:
        """Test that handlers receive the exact event instance."""
        bus = EventBus()
        received_event = []

        def handler(event: DomainEvent) -> None:
            received_event.append(event)

        bus.subscribe("TestEvent", handler)

        original_event = DomainEvent(
            event_type="TestEvent",
            timestamp=datetime.now(timezone.utc),
            payload={"data": "test"},
        )

        bus.publish(original_event)

        assert len(received_event) == 1
        assert received_event[0] is original_event


class TestTypeValidation:
    """Test type validation."""

    def test_reject_publishing_non_domain_event(self) -> None:
        """Test that publishing non-DomainEvent is rejected."""
        bus = EventBus()

        with pytest.raises(TypeError, match="Event must be DomainEvent instance"):
            bus.publish({"not": "an event"})  # type: ignore
