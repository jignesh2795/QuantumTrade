"""
DomainEvent - Immutable base class for all domain events.

This module defines the DomainEvent class, which represents facts that have
already happened in the domain.

Classes:
    DomainEvent: Immutable event contract

Architectural rationale:
    - Enables decoupled communication between components
    - Preserves architectural boundaries
    - Provides foundation for event sourcing and replay
    - Keeps core logic free of side effects
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict
from uuid import UUID, uuid4


@dataclass(frozen=True)
class DomainEvent:
    """
    Immutable representation of a domain event.

    Domain events represent facts that have already happened in the system.
    They enable decoupled communication between components without direct dependencies.

    Attributes:
        event_id: Unique identifier for this event (auto-generated UUID4)
        event_type: Non-empty string identifying event type
        timestamp: UTC timestamp when event occurred
        payload: Domain object carried by event
        metadata: Optional metadata for tracing/debugging

    Invariants:
        - Immutable (frozen dataclass)
        - UTC-aware timestamp
        - Non-empty event_type
        - Non-None payload
        - Metadata is defensively copied

    Example:
        >>> from datetime import datetime, timezone
        >>> from core.contracts.market_snapshot import MarketSnapshot
        >>>
        >>> snapshot = MarketSnapshot(...)
        >>> event = DomainEvent(
        ...     event_type="MarketSnapshotReceived",
        ...     timestamp=datetime.now(timezone.utc),
        ...     payload=snapshot,
        ...     metadata={"source": "binance"},
        ... )
    """

    event_type: str
    timestamp: datetime
    payload: Any
    metadata: dict[str, Any] = field(default_factory=dict)
    event_id: UUID = field(default_factory=uuid4)

    def __post_init__(self) -> None:
        """
        Validate invariants after initialization.

        Raises:
            ValueError: If any invariant is violated
            TypeError: If field types are incorrect

        Invariants checked:
            - UTC-aware timestamp
            - Non-empty event_type
            - Non-None payload
            - Metadata is dict
        """
        self._validate_utc_timestamp()
        self._validate_event_type()
        self._validate_payload()
        self._validate_metadata_type()
        self._defensive_copy_metadata()

    def _validate_utc_timestamp(self) -> None:
        """
        Validate that timestamp is UTC-aware.

        Raises:
            ValueError: If timestamp is naive or non-UTC
        """
        if self.timestamp.tzinfo is None:
            raise ValueError(
                f"Timestamp must be UTC-aware. "
                f"Got naive datetime: {self.timestamp}. "
                f"Use datetime(..., tzinfo=timezone.utc)"
            )

        if self.timestamp.tzinfo.utcoffset(self.timestamp) != timedelta(0):
            raise ValueError(
                f"Timestamp must be in UTC timezone. "
                f"Got timezone with offset: {self.timestamp.tzinfo.utcoffset(self.timestamp)}. "
                f"Use datetime(..., tzinfo=timezone.utc)"
            )

    def _validate_event_type(self) -> None:
        """
        Validate that event_type is non-empty.

        Raises:
            ValueError: If event_type is empty or whitespace-only
        """
        if not self.event_type or not self.event_type.strip():
            raise ValueError(
                "Event type must be a non-empty string. "
                f"Got event_type='{self.event_type}'"
            )

    def _validate_payload(self) -> None:
        """
        Validate that payload is not None.

        Raises:
            ValueError: If payload is None
        """
        if self.payload is None:
            raise ValueError(
                "Payload must not be None. "
                "Events must carry domain data."
            )

    def _validate_metadata_type(self) -> None:
        """
        Validate that metadata is a dict.

        Raises:
            TypeError: If metadata is not a dict
        """
        if not isinstance(self.metadata, dict):
            raise TypeError(
                f"Metadata must be a dict. "
                f"Got type: {type(self.metadata)}"
            )

    def _defensive_copy_metadata(self) -> None:
        """
        Defensively copy metadata to prevent shared mutation.

        Since dataclass is frozen, we use object.__setattr__ to replace
        metadata with a copy.
        """
        object.__setattr__(self, "metadata", dict(self.metadata))

    def to_dict(self) -> Dict[str, Any]:
        """
        Convert DomainEvent to dictionary representation.

        Returns:
            Dictionary containing all event fields with serializable types

        Note:
            UUID and datetime are converted to strings.
            Payload is converted to dict if to_dict() method available,
            otherwise stored as-is.
        """
        payload_serialized = self.payload
        if hasattr(self.payload, "to_dict") and callable(self.payload.to_dict):
            payload_serialized = self.payload.to_dict()

        return {
            "event_id": str(self.event_id),
            "event_type": self.event_type,
            "timestamp": self.timestamp.isoformat(),
            "payload": payload_serialized,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DomainEvent":
        """
        Reconstruct DomainEvent from dictionary representation.

        Args:
            data: Dictionary containing event fields

        Returns:
            DomainEvent instance

        Raises:
            KeyError: If required fields are missing
            ValueError: If field values are invalid

        Note:
            Payload is reconstructed as-is from the dictionary.
            For typed payloads, use domain-specific event classes.
        """
        kwargs: Dict[str, Any] = {
            "event_type": data["event_type"],
            "timestamp": datetime.fromisoformat(data["timestamp"]),
            "payload": data["payload"],
            "metadata": data.get("metadata", {}),
        }

        if "event_id" in data:
            kwargs["event_id"] = UUID(data["event_id"])

        return cls(**kwargs)
