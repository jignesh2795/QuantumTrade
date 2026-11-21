"""
Unit tests for core.events.domain_event module.

Tests cover:
    - Valid event creation
    - UTC timestamp validation
    - Non-empty event_type validation
    - Non-None payload validation
    - Immutability enforcement
    - Metadata defensive copy
    - Serialization and deserialization
"""

from datetime import datetime, timedelta, timezone

import pytest

from core.events.domain_event import DomainEvent


class TestDomainEventCreation:
    """Test basic DomainEvent creation for valid cases."""

    def test_create_valid_event(self) -> None:
        """Test creating a valid domain event."""
        payload = {"symbol": "BTCUSDT", "price": 50000}

        event = DomainEvent(
            event_type="MarketSnapshotReceived",
            timestamp=datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc),
            payload=payload,
        )

        assert event.event_type == "MarketSnapshotReceived"
        assert event.payload == payload
        assert event.metadata == {}
        assert event.event_id is not None


class TestTimestampValidation:
    """Test UTC timestamp validation."""

    def test_reject_naive_timestamp(self) -> None:
        """Test that naive datetime is rejected."""
        naive_time = datetime(2024, 1, 1, 12, 0, 0)

        with pytest.raises(ValueError, match="must be UTC-aware"):
            DomainEvent(
                event_type="TestEvent",
                timestamp=naive_time,
                payload={"data": "test"},
            )

    def test_reject_non_utc_timestamp(self) -> None:
        """Test that non-UTC timezone is rejected."""
        non_utc_time = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone(timedelta(hours=5)))

        with pytest.raises(ValueError, match="must be in UTC timezone"):
            DomainEvent(
                event_type="TestEvent",
                timestamp=non_utc_time,
                payload={"data": "test"},
            )


class TestEventTypeValidation:
    """Test event_type validation."""

    def test_reject_empty_event_type(self) -> None:
        """Test that empty event_type is rejected."""
        with pytest.raises(ValueError, match="Event type must be a non-empty string"):
            DomainEvent(
                event_type="",
                timestamp=datetime.now(timezone.utc),
                payload={"data": "test"},
            )

    def test_reject_whitespace_event_type(self) -> None:
        """Test that whitespace-only event_type is rejected."""
        with pytest.raises(ValueError, match="Event type must be a non-empty string"):
            DomainEvent(
                event_type="   ",
                timestamp=datetime.now(timezone.utc),
                payload={"data": "test"},
            )


class TestPayloadValidation:
    """Test payload validation."""

    def test_reject_none_payload(self) -> None:
        """Test that None payload is rejected."""
        with pytest.raises(ValueError, match="Payload must not be None"):
            DomainEvent(
                event_type="TestEvent",
                timestamp=datetime.now(timezone.utc),
                payload=None,
            )

    def test_accept_various_payload_types(self) -> None:
        """Test that various payload types are accepted."""
        payloads = [
            {"key": "value"},
            "string payload",
            123,
            [1, 2, 3],
            {"nested": {"data": "value"}},
        ]

        for payload in payloads:
            event = DomainEvent(
                event_type="TestEvent",
                timestamp=datetime.now(timezone.utc),
                payload=payload,
            )
            assert event.payload == payload


class TestImmutability:
    """Test immutability enforcement."""

    def test_cannot_modify_fields(self) -> None:
        """Test that fields cannot be modified after creation."""
        event = DomainEvent(
            event_type="TestEvent",
            timestamp=datetime.now(timezone.utc),
            payload={"data": "test"},
        )

        with pytest.raises(Exception):  # FrozenInstanceError
            event.event_type = "Modified"  # type: ignore


class TestMetadataDefensiveCopy:
    """Test metadata defensive copy."""

    def test_metadata_mutation_does_not_affect_event(self) -> None:
        """Test that mutating passed metadata dict doesn't affect event."""
        metadata = {"key": "value"}

        event = DomainEvent(
            event_type="TestEvent",
            timestamp=datetime.now(timezone.utc),
            payload={"data": "test"},
            metadata=metadata,
        )

        # Mutate original dict
        metadata["new_key"] = "new_value"

        # Event should not be affected
        assert "new_key" not in event.metadata
        assert event.metadata == {"key": "value"}


class TestSerialization:
    """Test serialization and deserialization."""

    def test_to_dict_serialization(self) -> None:
        """Test that to_dict produces correct structure."""
        event = DomainEvent(
            event_type="TestEvent",
            timestamp=datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc),
            payload={"symbol": "BTCUSDT"},
            metadata={"source": "test"},
        )

        data = event.to_dict()

        assert "event_id" in data
        assert data["event_type"] == "TestEvent"
        assert data["timestamp"] == "2024-01-01T12:00:00+00:00"
        assert data["payload"] == {"symbol": "BTCUSDT"}
        assert data["metadata"] == {"source": "test"}

    def test_to_dict_calls_payload_to_dict_if_available(self) -> None:
        """Test that payload.to_dict() is called if available."""

        class MockPayload:
            def to_dict(self) -> dict:
                return {"serialized": True}

        payload = MockPayload()

        event = DomainEvent(
            event_type="TestEvent",
            timestamp=datetime.now(timezone.utc),
            payload=payload,
        )

        data = event.to_dict()

        assert data["payload"] == {"serialized": True}

    def test_from_dict_reconstruction(self) -> None:
        """Test that from_dict reconstructs event correctly."""
        data = {
            "event_id": "550e8400-e29b-41d4-a716-446655440000",
            "event_type": "TestEvent",
            "timestamp": "2024-01-01T12:00:00+00:00",
            "payload": {"key": "value"},
            "metadata": {"source": "test"},
        }

        event = DomainEvent.from_dict(data)

        assert str(event.event_id) == data["event_id"]
        assert event.event_type == "TestEvent"
        assert event.payload == {"key": "value"}
        assert event.metadata == {"source": "test"}
