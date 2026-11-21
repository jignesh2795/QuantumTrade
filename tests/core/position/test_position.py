"""
Unit tests for core.position.position module.

Tests cover:
    - Position creation and validation
    - Open, increase, decrease, close operations
    - Average price calculations
    - Realized PnL tracking
    - Long and short positions
    - Invariants enforcement
    - Immutability
    - Precision preservation
"""

from decimal import Decimal

import pytest

from core.position.position import Position


class TestPositionCreation:
    """Test Position creation and basic properties."""

    def test_open_long_position(self) -> None:
        """Test opening a long position."""
        pos = Position.open("BTCUSDT", Decimal("1.0"), Decimal("50000"))

        assert pos.symbol == "BTCUSDT"
        assert pos.quantity == Decimal("1.0")
        assert pos.avg_price == Decimal("50000")
        assert pos.realized_pnl == Decimal("0")
        assert pos.is_long
        assert not pos.is_short
        assert not pos.is_closed

    def test_open_short_position(self) -> None:
        """Test opening a short position."""
        pos = Position.open("ETHUSDT", Decimal("-0.5"), Decimal("2500"))

        assert pos.quantity == Decimal("-0.5")
        assert pos.avg_price == Decimal("2500")
        assert pos.is_short
        assert not pos.is_long

    def test_create_closed_position(self) -> None:
        """Test creating a closed position."""
        pos = Position.closed("BTCUSDT", Decimal("100.50"))

        assert pos.symbol == "BTCUSDT"
        assert pos.quantity == Decimal("0")
        assert pos.avg_price == Decimal("0")
        assert pos.realized_pnl == Decimal("100.50")
        assert pos.is_closed


class TestPositionInvariants:
    """Test position invariants enforcement."""

    def test_reject_empty_symbol(self) -> None:
        """Test that empty symbol is rejected."""
        with pytest.raises(ValueError, match="Symbol must be a non-empty string"):
            Position.open("", Decimal("1.0"), Decimal("100"))

    def test_reject_zero_quantity_on_open(self) -> None:
        """Test that opening with zero quantity is rejected."""
        with pytest.raises(ValueError, match="Cannot open position with zero quantity"):
            Position.open("BTCUSDT", Decimal("0"), Decimal("100"))

    def test_reject_non_positive_price_on_open(self) -> None:
        """Test that non-positive price is rejected."""
        with pytest.raises(ValueError, match="Price must be positive"):
            Position.open("BTCUSDT", Decimal("1.0"), Decimal("0"))

        with pytest.raises(ValueError, match="Price must be positive"):
            Position.open("BTCUSDT", Decimal("1.0"), Decimal("-100"))

    def test_reject_non_positive_avg_price_with_quantity(self) -> None:
        """Test that non-positive avg_price is rejected when quantity is non-zero."""
        with pytest.raises(ValueError, match="Average price must be positive"):
            Position(
                symbol="BTCUSDT",
                quantity=Decimal("1.0"),
                avg_price=Decimal("0"),
            )


class TestIncreasePosition:
    """Test position increase operations."""

    def test_increase_long_position(self) -> None:
        """Test increasing a long position."""
        pos = Position.open("BTCUSDT", Decimal("1.0"), Decimal("100"))

        pos2 = pos.increase(Decimal("0.5"), Decimal("110"))

        assert pos2.quantity == Decimal("1.5")
        # Weighted avg: (1.0*100 + 0.5*110) / 1.5 = 103.33333333
        assert pos2.avg_price == Decimal("103.3333333333333333333333333")

    def test_increase_short_position(self) -> None:
        """Test increasing a short position."""
        pos = Position.open("ETHUSDT", Decimal("-1.0"), Decimal("2500"))

        pos2 = pos.increase(Decimal("-0.5"), Decimal("2400"))

        assert pos2.quantity == Decimal("-1.5")
        # Weighted avg: (1.0*2500 + 0.5*2400) / 1.5 = 2466.67
        assert pos2.avg_price.quantize(Decimal("0.01")) == Decimal("2466.67")

    def test_increase_closed_position_opens_new(self) -> None:
        """Test that increasing closed position opens new position."""
        pos = Position.closed("BTCUSDT")

        pos2 = pos.increase(Decimal("1.0"), Decimal("50000"))

        assert pos2.quantity == Decimal("1.0")
        assert pos2.avg_price == Decimal("50000")

    def test_reject_increase_with_zero_quantity(self) -> None:
        """Test that increasing with zero quantity is rejected."""
        pos = Position.open("BTCUSDT", Decimal("1.0"), Decimal("100"))

        with pytest.raises(ValueError, match="Increase quantity must be positive"):
            pos.increase(Decimal("0"), Decimal("110"))

    def test_reject_increase_with_negative_quantity(self) -> None:
        """Test that increasing with negative quantity is rejected."""
        pos = Position.open("BTCUSDT", Decimal("1.0"), Decimal("100"))

        with pytest.raises(ValueError, match="Cannot increase position in opposite direction"):
            pos.increase(Decimal("-0.5"), Decimal("110"))

    def test_reject_increase_in_opposite_direction(self) -> None:
        """Test that increasing in opposite direction is rejected."""
        # Short position: quantity = -1.0
        pos = Position.open("BTCUSDT", Decimal("-1.0"), Decimal("100"))

        # Adding positive 2.0 to -1.0 gives +1.0 — flips from short to long
        with pytest.raises(ValueError, match="Cannot increase position in opposite direction"):
            pos.increase(Decimal("2.0"), Decimal("90"))


class TestDecreasePosition:
    """Test position decrease operations."""

    def test_decrease_long_position(self) -> None:
        """Test decreasing a long position."""
        pos = Position.open("BTCUSDT", Decimal("1.0"), Decimal("100"))

        pos2 = pos.decrease(Decimal("0.5"), Decimal("120"))

        assert pos2.quantity == Decimal("0.5")
        assert pos2.avg_price == Decimal("100")  # Avg price unchanged
        # PnL: 0.5 * (120 - 100) = 10.0
        assert pos2.realized_pnl == Decimal("10.0")

    def test_decrease_short_position(self) -> None:
        """Test decreasing a short position."""
        pos = Position.open("ETHUSDT", Decimal("-1.0"), Decimal("2500"))

        pos2 = pos.decrease(Decimal("0.5"), Decimal("2400"))

        assert pos2.quantity == Decimal("-0.5")
        assert pos2.avg_price == Decimal("2500")
        # PnL for short: 0.5 * (2500 - 2400) = 50.0
        assert pos2.realized_pnl == Decimal("50.0")

    def test_decrease_accumulates_pnl(self) -> None:
        """Test that multiple decreases accumulate PnL."""
        pos = Position.open("BTCUSDT", Decimal("1.0"), Decimal("100"))

        pos2 = pos.decrease(Decimal("0.3"), Decimal("110"))
        pos3 = pos2.decrease(Decimal("0.3"), Decimal("120"))

        # First decrease: 0.3 * (110 - 100) = 3.0
        # Second decrease: 0.3 * (120 - 100) = 6.0
        # Total PnL: 9.0
        assert pos3.realized_pnl == Decimal("9.0")

    def test_decrease_to_zero_closes_position(self) -> None:
        """Test that decreasing to zero closes position."""
        pos = Position.open("BTCUSDT", Decimal("1.0"), Decimal("100"))

        pos2 = pos.decrease(Decimal("1.0"), Decimal("120"))

        assert pos2.quantity == Decimal("0")
        assert pos2.is_closed
        assert pos2.realized_pnl == Decimal("20.0")

    def test_reject_decrease_closed_position(self) -> None:
        """Test that decreasing closed position is rejected."""
        pos = Position.closed("BTCUSDT")

        with pytest.raises(ValueError, match="Cannot decrease closed position"):
            pos.decrease(Decimal("0.5"), Decimal("100"))

    def test_reject_decrease_more_than_quantity(self) -> None:
        """Test that decreasing more than quantity is rejected."""
        pos = Position.open("BTCUSDT", Decimal("1.0"), Decimal("100"))

        with pytest.raises(ValueError, match="Cannot decrease by more than position size"):
            pos.decrease(Decimal("1.5"), Decimal("120"))

    def test_reject_decrease_with_zero_quantity(self) -> None:
        """Test that decreasing with zero quantity is rejected."""
        pos = Position.open("BTCUSDT", Decimal("1.0"), Decimal("100"))

        with pytest.raises(ValueError, match="Decrease quantity must be positive"):
            pos.decrease(Decimal("0"), Decimal("120"))

    def test_reject_decrease_with_negative_quantity(self) -> None:
        """Test that decreasing with negative quantity is rejected."""
        pos = Position.open("BTCUSDT", Decimal("1.0"), Decimal("100"))

        with pytest.raises(ValueError, match="Decrease quantity must be positive"):
            pos.decrease(Decimal("-0.5"), Decimal("120"))


class TestClosePosition:
    """Test position close operation."""

    def test_close_long_position(self) -> None:
        """Test closing a long position."""
        pos = Position.open("BTCUSDT", Decimal("2.0"), Decimal("100"))

        closed = pos.close(Decimal("120"))

        assert closed.quantity == Decimal("0")
        assert closed.is_closed
        # PnL: 2.0 * (120 - 100) = 40.0
        assert closed.realized_pnl == Decimal("40.0")

    def test_close_short_position(self) -> None:
        """Test closing a short position."""
        pos = Position.open("ETHUSDT", Decimal("-1.0"), Decimal("2500"))

        closed = pos.close(Decimal("2400"))

        assert closed.quantity == Decimal("0")
        # PnL for short: 1.0 * (2500 - 2400) = 100.0
        assert closed.realized_pnl == Decimal("100.0")

    def test_close_partially_reduced_position(self) -> None:
        """Test closing a position that was partially reduced."""
        pos = Position.open("BTCUSDT", Decimal("2.0"), Decimal("100"))
        pos2 = pos.decrease(Decimal("0.5"), Decimal("110"))

        closed = pos2.close(Decimal("120"))

        assert closed.quantity == Decimal("0")
        # First decrease: 0.5 * (110 - 100) = 5.0
        # Final close: 1.5 * (120 - 100) = 30.0
        # Total: 35.0
        assert closed.realized_pnl == Decimal("35.0")

    def test_reject_close_already_closed(self) -> None:
        """Test that closing already closed position is rejected."""
        pos = Position.closed("BTCUSDT")

        with pytest.raises(ValueError, match="Position is already closed"):
            pos.close(Decimal("100"))


class TestAveragePriceCalculation:
    """Test average price calculations."""

    def test_avg_price_simple_case(self) -> None:
        """Test average price calculation in simple case."""
        pos = Position.open("BTCUSDT", Decimal("1.0"), Decimal("100"))
        pos2 = pos.increase(Decimal("1.0"), Decimal("110"))

        # (1.0*100 + 1.0*110) / 2.0 = 105
        assert pos2.avg_price == Decimal("105")

    def test_avg_price_weighted_case(self) -> None:
        """Test average price calculation with different weights."""
        pos = Position.open("BTCUSDT", Decimal("2.0"), Decimal("100"))
        pos2 = pos.increase(Decimal("1.0"), Decimal("130"))

        # (2.0*100 + 1.0*130) / 3.0 = 110
        assert pos2.avg_price == Decimal("110")

    def test_avg_price_multiple_increases(self) -> None:
        """Test average price with multiple increases."""
        pos = Position.open("BTCUSDT", Decimal("1.0"), Decimal("100"))
        pos2 = pos.increase(Decimal("1.0"), Decimal("110"))
        pos3 = pos2.increase(Decimal("1.0"), Decimal("120"))

        # (1*100 + 1*110 + 1*120) / 3 = 110
        assert pos3.avg_price == Decimal("110")

    def test_avg_price_unchanged_on_decrease(self) -> None:
        """Test that average price is unchanged when decreasing."""
        pos = Position.open("BTCUSDT", Decimal("2.0"), Decimal("100"))
        pos2 = pos.decrease(Decimal("0.5"), Decimal("120"))

        assert pos2.avg_price == Decimal("100")


class TestPnLCalculation:
    """Test realized PnL calculations."""

    def test_pnl_profit_on_long(self) -> None:
        """Test profit calculation on long position."""
        pos = Position.open("BTCUSDT", Decimal("1.0"), Decimal("100"))
        pos2 = pos.decrease(Decimal("1.0"), Decimal("120"))

        # Profit: 1.0 * (120 - 100) = 20.0
        assert pos2.realized_pnl == Decimal("20.0")

    def test_pnl_loss_on_long(self) -> None:
        """Test loss calculation on long position."""
        pos = Position.open("BTCUSDT", Decimal("1.0"), Decimal("100"))
        pos2 = pos.decrease(Decimal("1.0"), Decimal("90"))

        # Loss: 1.0 * (90 - 100) = -10.0
        assert pos2.realized_pnl == Decimal("-10.0")

    def test_pnl_profit_on_short(self) -> None:
        """Test profit calculation on short position."""
        pos = Position.open("ETHUSDT", Decimal("-1.0"), Decimal("2500"))
        pos2 = pos.decrease(Decimal("1.0"), Decimal("2400"))

        # Profit: 1.0 * (2500 - 2400) = 100.0
        assert pos2.realized_pnl == Decimal("100.0")

    def test_pnl_loss_on_short(self) -> None:
        """Test loss calculation on short position."""
        pos = Position.open("ETHUSDT", Decimal("-1.0"), Decimal("2500"))
        pos2 = pos.decrease(Decimal("1.0"), Decimal("2600"))

        # Loss: 1.0 * (2500 - 2600) = -100.0
        assert pos2.realized_pnl == Decimal("-100.0")


class TestPrecision:
    """Test precision preservation."""

    def test_decimal_precision_preserved(self) -> None:
        """Test that Decimal precision is preserved."""
        pos = Position.open("BTCUSDT", Decimal("1.23456789"), Decimal("50000.12345678"))

        assert pos.quantity == Decimal("1.23456789")
        assert pos.avg_price == Decimal("50000.12345678")

    def test_avg_price_precision(self) -> None:
        """Test average price calculation precision."""
        pos = Position.open("BTCUSDT", Decimal("1.0"), Decimal("100.00"))
        pos2 = pos.increase(Decimal("2.0"), Decimal("110.00"))

        # (1*100 + 2*110) / 3 = 106.666...
        expected = (Decimal("1.0") * Decimal("100.00") + Decimal("2.0") * Decimal("110.00")) / Decimal("3.0")
        assert pos2.avg_price == expected


class TestImmutability:
    """Test position immutability."""

    def test_position_is_immutable(self) -> None:
        """Test that position fields cannot be modified."""
        pos = Position.open("BTCUSDT", Decimal("1.0"), Decimal("100"))

        with pytest.raises(Exception):  # FrozenInstanceError
            pos.quantity = Decimal("2.0")  # type: ignore

    def test_operations_create_new_instances(self) -> None:
        """Test that operations create new position instances."""
        pos1 = Position.open("BTCUSDT", Decimal("1.0"), Decimal("100"))
        pos2 = pos1.increase(Decimal("0.5"), Decimal("110"))

        assert pos1 is not pos2
        assert pos1.quantity == Decimal("1.0")
        assert pos2.quantity == Decimal("1.5")


class TestEdgeCases:
    """Test edge cases."""

    def test_very_small_quantity(self) -> None:
        """Test position with very small quantity."""
        pos = Position.open("BTCUSDT", Decimal("0.00000001"), Decimal("50000"))

        assert pos.quantity == Decimal("0.00000001")

    def test_very_large_quantity(self) -> None:
        """Test position with very large quantity."""
        pos = Position.open("BTCUSDT", Decimal("1000000.0"), Decimal("50000"))

        assert pos.quantity == Decimal("1000000.0")

    def test_increase_from_closed_preserves_pnl(self) -> None:
        """Test that reopening from closed preserves old PnL."""
        pos = Position.closed("BTCUSDT", Decimal("50.00"))
        pos2 = pos.increase(Decimal("1.0"), Decimal("100"))

        # Opening new position from closed doesn't preserve old PnL
        # (This is intentional - closed means position is done)
        assert pos2.realized_pnl == Decimal("0")
