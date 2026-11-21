"""
StrategyResult - Immutable representation of strategy evaluation output.

This module defines the StrategyResult dataclass, which captures the output
of a strategy evaluation at a specific MarketSnapshot.

Classes:
    StrategyResult: Immutable data structure representing strategy output

Architectural rationale:
    - Separates strategy decision from execution
    - Enables strategy testing without side effects
    - Provides audit trail of strategy reasoning
    - Supports multi-strategy coordination
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, Iterable
from uuid import UUID, uuid4

from core.contracts.trade_intent import TradeIntent
from core.time.clock import Clock


@dataclass(frozen=True)
class StrategyResult:
    """
    Immutable representation of strategy evaluation output.

    StrategyResult is produced by a strategy after evaluating a MarketSnapshot.
    It contains zero or more TradeIntent objects and optional metadata.

    Attributes:
        result_id: Unique identifier for this evaluation result (auto-generated UUID4)
        strategy_id: Identifier of the strategy that produced this result
        symbol: Trading pair symbol (e.g., "BTCUSDT")
        timestamp: UTC timestamp of evaluation
        intents: Tuple of zero or more TradeIntent objects
        confidence: Optional confidence score (0-1 inclusive)
        metadata: Optional structured metadata for debugging/analytics

    Invariants:
        - Immutable (frozen dataclass)
        - UTC-aware timestamp
        - Non-empty strategy_id and symbol
        - All intents match strategy_id and symbol
        - Confidence in range [0, 1] if provided
        - Metadata is defensively copied

    Example:
        >>> from decimal import Decimal
        >>> from datetime import datetime, timezone
        >>>
        >>> # Result with no trade decision
        >>> result = StrategyResult(
        ...     strategy_id="sma_crossover",
        ...     symbol="BTCUSDT",
        ...     timestamp=datetime.now(timezone.utc),
        ...     intents=(),
        ... )
        >>>
        >>> # Result with trade intent
        >>> intent = TradeIntent(...)
        >>> result = StrategyResult(
        ...     strategy_id="grid_trading",
        ...     symbol="ETHUSDT",
        ...     timestamp=datetime.now(timezone.utc),
        ...     intents=(intent,),
        ...     confidence=Decimal("0.85"),
        ...     metadata={"signal": "buy", "sma_20": 2500.0},
        ... )
    """

    strategy_id: str = "unknown"
    symbol: str = "unknown"
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    intents: tuple[TradeIntent, ...] = field(default_factory=tuple)
    confidence: Decimal | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    result_id: UUID = field(default_factory=uuid4)

    def __post_init__(self) -> None:
        """
        Validate invariants after initialization.

        Raises:
            ValueError: If any invariant is violated
            TypeError: If field types are incorrect

        Invariants checked:
            - Non-empty strategy_id and symbol
            - UTC-aware timestamp
            - Intent consistency (symbol and strategy_id)
            - Confidence range [0, 1]
            - Metadata is dict
        """
        self._validate_non_empty_strings()
        self._validate_utc_timestamp()
        self._validate_intent_integrity()
        self._validate_confidence_range()
        self._validate_metadata_type()
        self._defensive_copy_metadata()

    def _validate_non_empty_strings(self) -> None:
        """
        Validate that strategy_id and symbol are non-empty.

        Raises:
            ValueError: If strategy_id or symbol is empty or whitespace-only
        """
        if not self.strategy_id or not self.strategy_id.strip():
            raise ValueError(
                "Strategy ID must be a non-empty string. "
                f"Got strategy_id='{self.strategy_id}'"
            )

        if not self.symbol or not self.symbol.strip():
            raise ValueError(
                "Symbol must be a non-empty string. "
                f"Got symbol='{self.symbol}'"
            )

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

    def _validate_intent_integrity(self) -> None:
        """
        Validate that all intents are consistent with this result.
        Auto-coerces lists to tuples for convenience.
        """
        # Auto-coerce list -> tuple for convenience (tests often pass lists)
        if isinstance(self.intents, list):
            object.__setattr__(self, 'intents', tuple(self.intents))
        if not isinstance(self.intents, (tuple, list)):
            raise TypeError(
                f"Intents must be a tuple or list. "
                f"Got type: {type(self.intents)}"
            )

        for i, intent in enumerate(self.intents):
            if not isinstance(intent, TradeIntent):
                raise TypeError(
                    f"All intents must be TradeIntent instances. "
                    f"Intent at index {i} has type: {type(intent)}"
                )

            if self.symbol != "unknown" and intent.symbol != self.symbol:
                raise ValueError(
                    f"Intent symbol mismatch at index {i}. "
                    f"StrategyResult symbol='{self.symbol}', "
                    f"Intent symbol='{intent.symbol}'"
                )

            if self.strategy_id != "unknown" and intent.strategy_id != self.strategy_id:
                raise ValueError(
                    f"Intent strategy_id mismatch at index {i}. "
                    f"StrategyResult strategy_id='{self.strategy_id}', "
                    f"Intent strategy_id='{intent.strategy_id}'"
                )

    def _validate_confidence_range(self) -> None:
        """
        Validate that confidence is in range [0, 1] if provided.

        Raises:
            ValueError: If confidence is outside [0, 1]
        """
        if self.confidence is not None:
            if self.confidence < 0 or self.confidence > 1:
                raise ValueError(
                    f"Confidence must be in range [0, 1]. "
                    f"Got confidence={self.confidence}"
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
        Convert StrategyResult to dictionary representation.

        Returns:
            Dictionary containing all result fields with serializable types

        Note:
            UUID and datetime are converted to strings.
            Decimal confidence is converted to string.
            TradeIntent objects are converted to dicts.
        """
        return {
            "result_id": str(self.result_id),
            "strategy_id": self.strategy_id,
            "symbol": self.symbol,
            "timestamp": self.timestamp.isoformat(),
            "intents": [intent.to_dict() for intent in self.intents],
            "confidence": str(self.confidence) if self.confidence is not None else None,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any], clock: Clock | None = None) -> "StrategyResult":
        """
        Reconstruct StrategyResult from dictionary representation.

        Args:
            data: Dictionary containing result fields
            clock: Optional Clock for timestamp (uses system time if None)

        Returns:
            StrategyResult instance

        Raises:
            KeyError: If required fields are missing
            ValueError: If field values are invalid
        """
        timestamp = None
        if "timestamp" in data:
            timestamp = datetime.fromisoformat(data["timestamp"])
        elif clock is not None:
            timestamp = clock.now()

        intents = tuple(
            TradeIntent.from_dict(intent_data)
            for intent_data in data.get("intents", [])
        )

        confidence = None
        if data.get("confidence") is not None:
            confidence = Decimal(data["confidence"])

        kwargs: Dict[str, Any] = {
            "strategy_id": data["strategy_id"],
            "symbol": data["symbol"],
            "intents": intents,
            "confidence": confidence,
            "metadata": data.get("metadata", {}),
        }

        if timestamp is not None:
            kwargs["timestamp"] = timestamp

        if "result_id" in data:
            kwargs["result_id"] = UUID(data["result_id"])

        return cls(**kwargs)

    @classmethod
    def create(
        cls,
        strategy_id: str,
        symbol: str,
        intents: Iterable[TradeIntent],
        confidence: Decimal | None = None,
        metadata: dict[str, Any] | None = None,
        clock: Clock | None = None,
    ) -> "StrategyResult":
        """
        Factory method to create StrategyResult with optional clock injection.

        This is the preferred way to create results when you need to control
        the timestamp (e.g., in testing with SimulatedClock).

        Args:
            strategy_id: Identifier of the strategy
            symbol: Trading pair symbol
            intents: Iterable of TradeIntent objects (converted to tuple)
            confidence: Optional confidence score [0, 1]
            metadata: Optional metadata dict (defaults to empty dict)
            clock: Optional Clock for deterministic timestamps

        Returns:
            StrategyResult instance

        Example:
            >>> from core.time.clock import SimulatedClock
            >>> clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
            >>> result = StrategyResult.create(
            ...     strategy_id="test_strategy",
            ...     symbol="BTCUSDT",
            ...     intents=[],
            ...     clock=clock,
            ... )
        """
        timestamp = clock.now() if clock is not None else datetime.now(timezone.utc)

        return cls(
            strategy_id=strategy_id,
            symbol=symbol,
            timestamp=timestamp,
            intents=tuple(intents),
            confidence=confidence,
            metadata=metadata if metadata is not None else {},
        )
