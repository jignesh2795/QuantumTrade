"""
Unit tests for core.contracts.strategy_result module.

Tests cover:
    - Valid result creation (with and without intents)
    - UTC timestamp validation
    - Non-empty string validation
    - Intent consistency validation
    - Confidence range validation
    - Immutability enforcement
    - Clock integration
    - Serialization round-trip
    - Edge cases and boundary conditions
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.time.clock import SimulatedClock


class TestStrategyResultCreation:
    """Test basic StrategyResult creation for valid cases."""

    def test_create_result_with_no_intents(self) -> None:
        """Test creating a result with no trade intents."""
        result = StrategyResult(
            strategy_id="sma_crossover",
            symbol="BTCUSDT",
            timestamp=datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc),
            intents=(),
        )

        assert result.strategy_id == "sma_crossover"
        assert result.symbol == "BTCUSDT"
        assert len(result.intents) == 0
        assert result.confidence is None
        assert result.metadata == {}
        assert result.result_id is not None

    def test_create_result_with_multiple_intents(self) -> None:
        """Test creating a result with multiple trade intents."""
        intent1 = TradeIntent(
            symbol="ETHUSDT",
            side="BUY",
            order_type="MARKET",
            price=None,
            quantity=Decimal("0.1"),
            strategy_id="grid_strategy",
        )
        intent2 = TradeIntent(
            symbol="ETHUSDT",
            side="SELL",
            order_type="LIMIT",
            price=Decimal("2500"),
            quantity=Decimal("0.1"),
            strategy_id="grid_strategy",
        )

        result = StrategyResult(
            strategy_id="grid_strategy",
            symbol="ETHUSDT",
            timestamp=datetime.now(timezone.utc),
            intents=(intent1, intent2),
        )

        assert len(result.intents) == 2
        assert result.intents[0] == intent1
        assert result.intents[1] == intent2


class TestTimestampValidation:
    """Test UTC timestamp validation."""

    def test_reject_naive_timestamp(self) -> None:
        """Test that naive datetime is rejected."""
        naive_time = datetime(2024, 1, 1, 12, 0, 0)

        with pytest.raises(ValueError, match="must be UTC-aware"):
            StrategyResult(
                strategy_id="test",
                symbol="BTCUSDT",
                timestamp=naive_time,
            )

    def test_reject_non_utc_timestamp(self) -> None:
        """Test that non-UTC timezone is rejected."""
        non_utc_time = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone(timedelta(hours=5)))

        with pytest.raises(ValueError, match="must be in UTC timezone"):
            StrategyResult(
                strategy_id="test",
                symbol="BTCUSDT",
                timestamp=non_utc_time,
            )


class TestStringValidation:
    """Test non-empty string validation."""

    def test_reject_empty_strategy_id(self) -> None:
        """Test that empty strategy_id is rejected."""
        with pytest.raises(ValueError, match="Strategy ID must be a non-empty string"):
            StrategyResult(
                strategy_id="",
                symbol="BTCUSDT",
                timestamp=datetime.now(timezone.utc),
            )

    def test_reject_whitespace_strategy_id(self) -> None:
        """Test that whitespace-only strategy_id is rejected."""
        with pytest.raises(ValueError, match="Strategy ID must be a non-empty string"):
            StrategyResult(
                strategy_id="   ",
                symbol="BTCUSDT",
                timestamp=datetime.now(timezone.utc),
            )

    def test_reject_empty_symbol(self) -> None:
        """Test that empty symbol is rejected."""
        with pytest.raises(ValueError, match="Symbol must be a non-empty string"):
            StrategyResult(
                strategy_id="test",
                symbol="",
                timestamp=datetime.now(timezone.utc),
            )


class TestIntentConsistency:
    """Test intent consistency validation."""

    def test_reject_intent_with_mismatched_symbol(self) -> None:
        """Test that intent with different symbol is rejected."""
        intent = TradeIntent(
            symbol="ETHUSDT",  # Different from result
            side="BUY",
            order_type="MARKET",
            price=None,
            quantity=Decimal("0.1"),
            strategy_id="test",
        )

        with pytest.raises(ValueError, match="Intent symbol mismatch"):
            StrategyResult(
                strategy_id="test",
                symbol="BTCUSDT",
                timestamp=datetime.now(timezone.utc),
                intents=(intent,),
            )

    def test_reject_intent_with_mismatched_strategy_id(self) -> None:
        """Test that intent with different strategy_id is rejected."""
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            price=None,
            quantity=Decimal("0.1"),
            strategy_id="other_strategy",  # Different from result
        )

        with pytest.raises(ValueError, match="Intent strategy_id mismatch"):
            StrategyResult(
                strategy_id="test_strategy",
                symbol="BTCUSDT",
                timestamp=datetime.now(timezone.utc),
                intents=(intent,),
            )


class TestConfidenceValidation:
    """Test confidence range validation."""

    def test_accept_confidence_zero(self) -> None:
        """Test that confidence = 0 is accepted."""
        result = StrategyResult(
            strategy_id="test",
            symbol="BTCUSDT",
            timestamp=datetime.now(timezone.utc),
            confidence=Decimal("0"),
        )
        assert result.confidence == Decimal("0")

    def test_accept_confidence_one(self) -> None:
        """Test that confidence = 1 is accepted."""
        result = StrategyResult(
            strategy_id="test",
            symbol="BTCUSDT",
            timestamp=datetime.now(timezone.utc),
            confidence=Decimal("1"),
        )
        assert result.confidence == Decimal("1")

    def test_reject_confidence_below_zero(self) -> None:
        """Test that confidence < 0 is rejected."""
        with pytest.raises(ValueError, match="Confidence must be in range"):
            StrategyResult(
                strategy_id="test",
                symbol="BTCUSDT",
                timestamp=datetime.now(timezone.utc),
                confidence=Decimal("-0.1"),
            )

    def test_reject_confidence_above_one(self) -> None:
        """Test that confidence > 1 is rejected."""
        with pytest.raises(ValueError, match="Confidence must be in range"):
            StrategyResult(
                strategy_id="test",
                symbol="BTCUSDT",
                timestamp=datetime.now(timezone.utc),
                confidence=Decimal("1.1"),
            )


class TestImmutability:
    """Test immutability enforcement."""

    def test_cannot_modify_fields_after_creation(self) -> None:
        """Test that fields cannot be modified after creation."""
        result = StrategyResult(
            strategy_id="test",
            symbol="BTCUSDT",
            timestamp=datetime.now(timezone.utc),
        )

        with pytest.raises(Exception):  # FrozenInstanceError
            result.strategy_id = "modified"  # type: ignore

    def test_intents_tuple_cannot_be_mutated(self) -> None:
        """Test that intents tuple is immutable."""
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            price=None,
            quantity=Decimal("0.1"),
            strategy_id="test",
        )

        result = StrategyResult(
            strategy_id="test",
            symbol="BTCUSDT",
            timestamp=datetime.now(timezone.utc),
            intents=(intent,),
        )

        # Tuple is immutable by nature
        assert isinstance(result.intents, tuple)

    def test_metadata_mutation_does_not_affect_original(self) -> None:
        """Test that mutating passed metadata dict doesn't affect result."""
        metadata = {"indicator": "value"}

        result = StrategyResult(
            strategy_id="test",
            symbol="BTCUSDT",
            timestamp=datetime.now(timezone.utc),
            metadata=metadata,
        )

        # Mutate original dict
        metadata["new_key"] = "new_value"

        # Result should not be affected (defensive copy)
        assert "new_key" not in result.metadata


class TestClockIntegration:
    """Test clock integration for deterministic timestamps."""

    def test_create_uses_simulated_clock(self) -> None:
        """Test that create() uses injected SimulatedClock."""
        fixed_time = datetime(2024, 6, 15, 10, 30, 0, tzinfo=timezone.utc)
        clock = SimulatedClock(fixed_time)

        result = StrategyResult.create(
            strategy_id="test",
            symbol="BTCUSDT",
            intents=[],
            clock=clock,
        )

        assert result.timestamp == fixed_time

    def test_create_defaults_to_system_time(self) -> None:
        """Test that create() defaults to system time if no clock provided."""
        before = datetime.now(timezone.utc)

        result = StrategyResult.create(
            strategy_id="test",
            symbol="BTCUSDT",
            intents=[],
        )

        after = datetime.now(timezone.utc)

        assert before <= result.timestamp <= after


class TestSerialization:
    """Test serialization and deserialization."""

    def test_to_dict_includes_all_fields(self) -> None:
        """Test that to_dict includes all fields."""
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            price=None,
            quantity=Decimal("0.1"),
            strategy_id="test",
        )

        result = StrategyResult(
            strategy_id="test",
            symbol="BTCUSDT",
            timestamp=datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc),
            intents=(intent,),
            confidence=Decimal("0.75"),
            metadata={"signal": "bullish"},
        )

        data = result.to_dict()

        assert "result_id" in data
        assert data["strategy_id"] == "test"
        assert data["symbol"] == "BTCUSDT"
        assert data["timestamp"] == "2024-01-01T12:00:00+00:00"
        assert len(data["intents"]) == 1
        assert data["confidence"] == "0.75"
        assert data["metadata"] == {"signal": "bullish"}

    def test_to_dict_handles_empty_intents(self) -> None:
        """Test that to_dict correctly handles empty intents."""
        result = StrategyResult(
            strategy_id="test",
            symbol="BTCUSDT",
            timestamp=datetime.now(timezone.utc),
            intents=(),
        )

        data = result.to_dict()

        assert data["intents"] == []
        assert data["confidence"] is None

    def test_round_trip_serialization(self) -> None:
        """Test that result survives to_dict → from_dict round trip."""
        intent = TradeIntent(
            symbol="ETHUSDT",
            side="SELL",
            order_type="LIMIT",
            price=Decimal("2500"),
            quantity=Decimal("0.5"),
            strategy_id="grid",
        )

        original = StrategyResult(
            strategy_id="grid",
            symbol="ETHUSDT",
            timestamp=datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc),
            intents=(intent,),
            confidence=Decimal("0.9"),
            metadata={"reason": "grid_level"},
        )

        data = original.to_dict()
        reconstructed = StrategyResult.from_dict(data)

        assert reconstructed.strategy_id == original.strategy_id
        assert reconstructed.symbol == original.symbol
        assert reconstructed.timestamp == original.timestamp
        assert len(reconstructed.intents) == len(original.intents)
        assert reconstructed.confidence == original.confidence
        assert reconstructed.metadata == original.metadata


class TestEdgeCases:
    """Test edge cases and boundary conditions."""

    def test_empty_metadata_allowed(self) -> None:
        """Test that empty metadata dict is allowed."""
        result = StrategyResult(
            strategy_id="test",
            symbol="BTCUSDT",
            timestamp=datetime.now(timezone.utc),
            metadata={},
        )
        assert result.metadata == {}

    def test_large_metadata_preserved(self) -> None:
        """Test that large metadata is preserved."""
        large_metadata = {f"key_{i}": f"value_{i}" for i in range(100)}

        result = StrategyResult(
            strategy_id="test",
            symbol="BTCUSDT",
            timestamp=datetime.now(timezone.utc),
            metadata=large_metadata,
        )

        assert len(result.metadata) == 100
        assert result.metadata == large_metadata

    def test_zero_intent_result_is_valid_and_serializable(self) -> None:
        """Test that result with zero intents is valid and serializable."""
        result = StrategyResult(
            strategy_id="test",
            symbol="BTCUSDT",
            timestamp=datetime.now(timezone.utc),
            intents=(),
        )

        assert len(result.intents) == 0

        # Should serialize successfully
        data = result.to_dict()
        assert data["intents"] == []

        # Should deserialize successfully
        reconstructed = StrategyResult.from_dict(data)
        assert len(reconstructed.intents) == 0
