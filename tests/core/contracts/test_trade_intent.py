"""
Unit tests for core.contracts.trade_intent module.

Tests cover:
    - Valid MARKET and LIMIT intent creation
    - Price/order_type consistency validation
    - Positive quantity and price validation
    - Non-empty string validation
    - UTC timestamp validation
    - Immutability enforcement
    - Clock integration (injected and default)
    - Serialization round-trip
    - Edge cases and boundary conditions
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from core.contracts.trade_intent import TradeIntent
from core.time.clock import SimulatedClock, SystemClock


class TestTradeIntentCreation:
    """Test basic TradeIntent creation for valid cases."""

    def test_create_valid_market_buy_intent(self) -> None:
        """Test creating a valid MARKET BUY intent."""
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            price=None,
            quantity=Decimal("0.001"),
            strategy_id="test_strategy",
        )

        assert intent.symbol == "BTCUSDT"
        assert intent.side == "BUY"
        assert intent.order_type == "MARKET"
        assert intent.price is None
        assert intent.quantity == Decimal("0.001")
        assert intent.time_in_force == "GTC"  # Default
        assert intent.strategy_id == "test_strategy"
        assert intent.intent_id is not None
        assert intent.created_at.tzinfo == timezone.utc

    def test_create_valid_limit_sell_intent(self) -> None:
        """Test creating a valid LIMIT SELL intent."""
        intent = TradeIntent(
            symbol="ETHUSDT",
            side="SELL",
            order_type="LIMIT",
            price=Decimal("2500.50"),
            quantity=Decimal("0.5"),
            strategy_id="grid_strategy",
        )

        assert intent.symbol == "ETHUSDT"
        assert intent.side == "SELL"
        assert intent.order_type == "LIMIT"
        assert intent.price == Decimal("2500.50")
        assert intent.quantity == Decimal("0.5")
        assert intent.strategy_id == "grid_strategy"

    def test_create_with_explicit_time_in_force(self) -> None:
        """Test creating intent with explicit time_in_force values."""
        for tif in ["GTC", "IOC", "FOK"]:
            intent = TradeIntent(
                symbol="BTCUSDT",
                side="BUY",
                order_type="MARKET",
                price=None,
                quantity=Decimal("0.1"),
                time_in_force=tif,  # type: ignore
                strategy_id="test",
            )
            assert intent.time_in_force == tif

    def test_intent_id_is_unique(self) -> None:
        """Test that each intent gets a unique ID."""
        intent1 = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            price=None,
            quantity=Decimal("0.1"),
            strategy_id="test",
        )
        intent2 = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            price=None,
            quantity=Decimal("0.1"),
            strategy_id="test",
        )

        assert intent1.intent_id != intent2.intent_id


class TestPriceOrderTypeConsistency:
    """Test INV-2: Price/OrderType consistency validation."""

    def test_limit_order_requires_price(self) -> None:
        """Test that LIMIT orders require a price."""
        with pytest.raises(ValueError, match="LIMIT orders require a price"):
            TradeIntent(
                symbol="BTCUSDT",
                side="BUY",
                order_type="LIMIT",
                price=None,  # Invalid for LIMIT
                quantity=Decimal("0.1"),
                strategy_id="test",
            )

    def test_market_order_must_not_have_price(self) -> None:
        """Test that MARKET orders must not have a price."""
        with pytest.raises(ValueError, match="MARKET orders must not have a price"):
            TradeIntent(
                symbol="BTCUSDT",
                side="BUY",
                order_type="MARKET",
                price=Decimal("50000"),  # Invalid for MARKET
                quantity=Decimal("0.1"),
                strategy_id="test",
            )

    def test_limit_order_with_valid_price(self) -> None:
        """Test that LIMIT orders accept valid prices."""
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("50000.00"),
            quantity=Decimal("0.1"),
            strategy_id="test",
        )
        assert intent.price == Decimal("50000.00")


class TestPositiveQuantityValidation:
    """Test INV-3: Positive quantity validation."""

    def test_reject_zero_quantity(self) -> None:
        """Test that zero quantity is rejected."""
        with pytest.raises(ValueError, match="Quantity must be positive"):
            TradeIntent(
                symbol="BTCUSDT",
                side="BUY",
                order_type="MARKET",
                price=None,
                quantity=Decimal("0"),
                strategy_id="test",
            )

    def test_reject_negative_quantity(self) -> None:
        """Test that negative quantity is rejected."""
        with pytest.raises(ValueError, match="Quantity must be positive"):
            TradeIntent(
                symbol="BTCUSDT",
                side="BUY",
                order_type="MARKET",
                price=None,
                quantity=Decimal("-0.5"),
                strategy_id="test",
            )

    def test_accept_very_small_positive_quantity(self) -> None:
        """Test that very small positive quantities are accepted."""
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            price=None,
            quantity=Decimal("0.00000001"),
            strategy_id="test",
        )
        assert intent.quantity == Decimal("0.00000001")

    def test_accept_large_quantity(self) -> None:
        """Test that large quantities are accepted."""
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            price=None,
            quantity=Decimal("1000000.0"),
            strategy_id="test",
        )
        assert intent.quantity == Decimal("1000000.0")


class TestPositivePriceValidation:
    """Test INV-4: Positive price validation."""

    def test_reject_zero_price(self) -> None:
        """Test that zero price is rejected."""
        with pytest.raises(ValueError, match="Price must be positive"):
            TradeIntent(
                symbol="BTCUSDT",
                side="BUY",
                order_type="LIMIT",
                price=Decimal("0"),
                quantity=Decimal("0.1"),
                strategy_id="test",
            )

    def test_reject_negative_price(self) -> None:
        """Test that negative price is rejected."""
        with pytest.raises(ValueError, match="Price must be positive"):
            TradeIntent(
                symbol="BTCUSDT",
                side="BUY",
                order_type="LIMIT",
                price=Decimal("-100.0"),
                quantity=Decimal("0.1"),
                strategy_id="test",
            )

    def test_accept_very_small_positive_price(self) -> None:
        """Test that very small positive prices are accepted."""
        intent = TradeIntent(
            symbol="SOMETOKEN",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("0.00000001"),
            quantity=Decimal("1000"),
            strategy_id="test",
        )
        assert intent.price == Decimal("0.00000001")


class TestNonEmptyStringValidation:
    """Test INV-5: Non-empty string validation."""

    def test_reject_empty_symbol(self) -> None:
        """Test that empty symbol is rejected."""
        with pytest.raises(ValueError, match="Symbol must be a non-empty string"):
            TradeIntent(
                symbol="",
                side="BUY",
                order_type="MARKET",
                price=None,
                quantity=Decimal("0.1"),
                strategy_id="test",
            )

    def test_reject_whitespace_only_symbol(self) -> None:
        """Test that whitespace-only symbol is rejected."""
        with pytest.raises(ValueError, match="Symbol must be a non-empty string"):
            TradeIntent(
                symbol="   ",
                side="BUY",
                order_type="MARKET",
                price=None,
                quantity=Decimal("0.1"),
                strategy_id="test",
            )

    def test_reject_empty_strategy_id(self) -> None:
        """Test that empty strategy_id is rejected."""
        with pytest.raises(ValueError, match="Strategy ID must be a non-empty string"):
            TradeIntent(
                symbol="BTCUSDT",
                side="BUY",
                order_type="MARKET",
                price=None,
                quantity=Decimal("0.1"),
                strategy_id="",
            )

    def test_reject_whitespace_only_strategy_id(self) -> None:
        """Test that whitespace-only strategy_id is rejected."""
        with pytest.raises(ValueError, match="Strategy ID must be a non-empty string"):
            TradeIntent(
                symbol="BTCUSDT",
                side="BUY",
                order_type="MARKET",
                price=None,
                quantity=Decimal("0.1"),
                strategy_id="   ",
            )


class TestUTCTimestampValidation:
    """Test INV-6: UTC timestamp validation."""

    def test_reject_naive_timestamp(self) -> None:
        """Test that naive datetime is rejected."""
        naive_time = datetime(2024, 1, 1, 12, 0, 0)  # No tzinfo

        with pytest.raises(ValueError, match="must be UTC-aware"):
            TradeIntent(
                symbol="BTCUSDT",
                side="BUY",
                order_type="MARKET",
                price=None,
                quantity=Decimal("0.1"),
                strategy_id="test",
                created_at=naive_time,
            )

    def test_reject_non_utc_timezone(self) -> None:
        """Test that non-UTC timezone is rejected."""
        non_utc_time = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone(timedelta(hours=5)))

        with pytest.raises(ValueError, match="must be in UTC timezone"):
            TradeIntent(
                symbol="BTCUSDT",
                side="BUY",
                order_type="MARKET",
                price=None,
                quantity=Decimal("0.1"),
                strategy_id="test",
                created_at=non_utc_time,
            )

    def test_accept_utc_timestamp(self) -> None:
        """Test that UTC timestamp is accepted."""
        utc_time = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            price=None,
            quantity=Decimal("0.1"),
            strategy_id="test",
            created_at=utc_time,
        )
        assert intent.created_at == utc_time


class TestImmutability:
    """Test INV-1: Immutability enforcement."""

    def test_cannot_modify_symbol(self) -> None:
        """Test that symbol cannot be modified after creation."""
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            price=None,
            quantity=Decimal("0.1"),
            strategy_id="test",
        )

        with pytest.raises(Exception):  # FrozenInstanceError
            intent.symbol = "ETHUSDT"  # type: ignore

    def test_cannot_modify_quantity(self) -> None:
        """Test that quantity cannot be modified after creation."""
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            price=None,
            quantity=Decimal("0.1"),
            strategy_id="test",
        )

        with pytest.raises(Exception):  # FrozenInstanceError
            intent.quantity = Decimal("0.2")  # type: ignore

    def test_cannot_modify_price(self) -> None:
        """Test that price cannot be modified after creation."""
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("50000"),
            quantity=Decimal("0.1"),
            strategy_id="test",
        )

        with pytest.raises(Exception):  # FrozenInstanceError
            intent.price = Decimal("51000")  # type: ignore


class TestClockIntegration:
    """Test clock integration for deterministic timestamps."""

    def test_created_at_uses_injected_clock(self) -> None:
        """Test that create() uses injected clock for timestamp."""
        fixed_time = datetime(2024, 6, 15, 10, 30, 0, tzinfo=timezone.utc)
        clock = SimulatedClock(fixed_time)

        intent = TradeIntent.create(
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("0.1"),
            strategy_id="test",
            clock=clock,
        )

        assert intent.created_at == fixed_time

    def test_created_at_defaults_to_system_time_if_no_clock(self) -> None:
        """Test that create() defaults to system time if no clock provided."""
        before = datetime.now(timezone.utc)

        intent = TradeIntent.create(
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("0.1"),
            strategy_id="test",
        )

        after = datetime.now(timezone.utc)

        assert before <= intent.created_at <= after

    def test_multiple_intents_with_same_clock_have_same_timestamp(self) -> None:
        """Test deterministic timestamps with simulated clock."""
        fixed_time = datetime(2024, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
        clock = SimulatedClock(fixed_time)

        intent1 = TradeIntent.create(
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("0.1"),
            strategy_id="test",
            clock=clock,
        )

        intent2 = TradeIntent.create(
            symbol="ETHUSDT",
            side="SELL",
            order_type="MARKET",
            quantity=Decimal("0.5"),
            strategy_id="test",
            clock=clock,
        )

        assert intent1.created_at == intent2.created_at == fixed_time


class TestSerialization:
    """Test serialization (to_dict) and deserialization (from_dict)."""

    def test_to_dict_contains_all_fields(self) -> None:
        """Test that to_dict includes all intent fields."""
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("50000.50"),
            quantity=Decimal("0.1"),
            time_in_force="IOC",
            strategy_id="test_strategy",
        )

        data = intent.to_dict()

        assert "intent_id" in data
        assert data["symbol"] == "BTCUSDT"
        assert data["side"] == "BUY"
        assert data["order_type"] == "LIMIT"
        assert data["price"] == "50000.50"
        assert data["quantity"] == "0.1"
        assert data["time_in_force"] == "IOC"
        assert data["strategy_id"] == "test_strategy"
        assert "created_at" in data

    def test_to_dict_handles_none_price(self) -> None:
        """Test that to_dict correctly handles None price."""
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            price=None,
            quantity=Decimal("0.1"),
            strategy_id="test",
        )

        data = intent.to_dict()
        assert data["price"] is None

    def test_from_dict_reconstructs_intent(self) -> None:
        """Test that from_dict reconstructs intent from dictionary."""
        data = {
            "intent_id": "550e8400-e29b-41d4-a716-446655440000",
            "symbol": "ETHUSDT",
            "side": "SELL",
            "order_type": "LIMIT",
            "price": "2500.00",
            "quantity": "0.5",
            "time_in_force": "GTC",
            "strategy_id": "grid",
            "created_at": "2024-01-01T12:00:00+00:00",
        }

        intent = TradeIntent.from_dict(data)

        assert str(intent.intent_id) == data["intent_id"]
        assert intent.symbol == "ETHUSDT"
        assert intent.side == "SELL"
        assert intent.order_type == "LIMIT"
        assert intent.price == Decimal("2500.00")
        assert intent.quantity == Decimal("0.5")
        assert intent.time_in_force == "GTC"
        assert intent.strategy_id == "grid"

    def test_round_trip_serialization(self) -> None:
        """Test that intent survives to_dict → from_dict round trip."""
        original = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("50000.123456"),
            quantity=Decimal("0.00012345"),
            time_in_force="FOK",
            strategy_id="precision_test",
        )

        data = original.to_dict()
        reconstructed = TradeIntent.from_dict(data)

        assert reconstructed.symbol == original.symbol
        assert reconstructed.side == original.side
        assert reconstructed.order_type == original.order_type
        assert reconstructed.price == original.price
        assert reconstructed.quantity == original.quantity
        assert reconstructed.time_in_force == original.time_in_force
        assert reconstructed.strategy_id == original.strategy_id

    def test_from_dict_with_clock(self) -> None:
        """Test that from_dict uses provided clock for timestamp."""
        fixed_time = datetime(2024, 6, 1, 10, 0, 0, tzinfo=timezone.utc)
        clock = SimulatedClock(fixed_time)

        data = {
            "symbol": "BTCUSDT",
            "side": "BUY",
            "order_type": "MARKET",
            "quantity": "0.1",
            "strategy_id": "test",
        }

        intent = TradeIntent.from_dict(data, clock=clock)
        assert intent.created_at == fixed_time


class TestFactoryMethod:
    """Test TradeIntent.create() factory method."""

    def test_create_market_order(self) -> None:
        """Test creating MARKET order via factory method."""
        intent = TradeIntent.create(
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("0.1"),
            strategy_id="test",
        )

        assert intent.symbol == "BTCUSDT"
        assert intent.side == "BUY"
        assert intent.order_type == "MARKET"
        assert intent.price is None
        assert intent.quantity == Decimal("0.1")

    def test_create_limit_order(self) -> None:
        """Test creating LIMIT order via factory method."""
        intent = TradeIntent.create(
            symbol="ETHUSDT",
            side="SELL",
            order_type="LIMIT",
            price=Decimal("2500"),
            quantity=Decimal("0.5"),
            strategy_id="test",
        )

        assert intent.order_type == "LIMIT"
        assert intent.price == Decimal("2500")

    def test_create_with_all_parameters(self) -> None:
        """Test creating intent with all optional parameters."""
        fixed_time = datetime(2024, 1, 1, tzinfo=timezone.utc)
        clock = SimulatedClock(fixed_time)

        intent = TradeIntent.create(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("50000"),
            quantity=Decimal("0.1"),
            time_in_force="IOC",
            strategy_id="test",
            clock=clock,
        )

        assert intent.time_in_force == "IOC"
        assert intent.created_at == fixed_time


class TestEdgeCases:
    """Test edge cases and boundary conditions."""

    def test_decimal_precision_preserved(self) -> None:
        """Test that Decimal precision is preserved."""
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("50000.12345678"),
            quantity=Decimal("0.12345678"),
            strategy_id="test",
        )

        assert intent.price == Decimal("50000.12345678")
        assert intent.quantity == Decimal("0.12345678")

    def test_all_valid_sides(self) -> None:
        """Test that both BUY and SELL sides work."""
        buy_intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            price=None,
            quantity=Decimal("0.1"),
            strategy_id="test",
        )
        assert buy_intent.side == "BUY"

        sell_intent = TradeIntent(
            symbol="BTCUSDT",
            side="SELL",
            order_type="MARKET",
            price=None,
            quantity=Decimal("0.1"),
            strategy_id="test",
        )
        assert sell_intent.side == "SELL"

    def test_symbol_case_sensitivity(self) -> None:
        """Test that symbol is case-sensitive."""
        intent = TradeIntent(
            symbol="btcusdt",  # Lowercase
            side="BUY",
            order_type="MARKET",
            price=None,
            quantity=Decimal("0.1"),
            strategy_id="test",
        )
        assert intent.symbol == "btcusdt"  # Preserved as-is
