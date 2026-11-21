"""
Unit tests for core.wallet.wallet module.

Tests cover:
    - Wallet creation and validation
    - Reserve and release operations
    - Balance operations
    - Invariants enforcement
    - Immutability
    - Precision preservation
"""

from decimal import Decimal

import pytest

from core.wallet.wallet import Wallet


class TestWalletCreation:
    """Test Wallet creation and basic properties."""

    def test_create_wallet_with_balance(self) -> None:
        """Test creating a wallet with initial balance."""
        wallet = Wallet(balance=Decimal("1000.00"))

        assert wallet.balance == Decimal("1000.00")
        assert wallet.reserved == Decimal("0")
        assert wallet.available == Decimal("1000.00")

    def test_create_wallet_with_reserved(self) -> None:
        """Test creating a wallet with reserved amount."""
        wallet = Wallet(balance=Decimal("1000.00"), reserved=Decimal("200.00"))

        assert wallet.balance == Decimal("1000.00")
        assert wallet.reserved == Decimal("200.00")
        assert wallet.available == Decimal("800.00")


class TestWalletInvariants:
    """Test wallet invariants enforcement."""

    def test_reject_negative_balance(self) -> None:
        """Test that negative balance is rejected."""
        with pytest.raises(ValueError, match="Balance must be non-negative"):
            Wallet(balance=Decimal("-100.00"))

    def test_reject_negative_reserved(self) -> None:
        """Test that negative reserved is rejected."""
        with pytest.raises(ValueError, match="Reserved must be non-negative"):
            Wallet(balance=Decimal("1000.00"), reserved=Decimal("-50.00"))

    def test_reject_reserved_exceeding_balance(self) -> None:
        """Test that reserved cannot exceed balance."""
        with pytest.raises(ValueError, match="Reserved cannot exceed balance"):
            Wallet(balance=Decimal("100.00"), reserved=Decimal("150.00"))


class TestReserveOperation:
    """Test reserve operation."""

    def test_reserve_available_funds(self) -> None:
        """Test reserving available funds."""
        wallet = Wallet(balance=Decimal("1000.00"))

        wallet2 = wallet.reserve(Decimal("300.00"))

        assert wallet2.balance == Decimal("1000.00")
        assert wallet2.reserved == Decimal("300.00")
        assert wallet2.available == Decimal("700.00")

    def test_reserve_all_available(self) -> None:
        """Test reserving all available funds."""
        wallet = Wallet(balance=Decimal("1000.00"))

        wallet2 = wallet.reserve(Decimal("1000.00"))

        assert wallet2.reserved == Decimal("1000.00")
        assert wallet2.available == Decimal("0")

    def test_reserve_multiple_times(self) -> None:
        """Test multiple reserve operations."""
        wallet = Wallet(balance=Decimal("1000.00"))

        wallet2 = wallet.reserve(Decimal("200.00"))
        wallet3 = wallet2.reserve(Decimal("300.00"))

        assert wallet3.reserved == Decimal("500.00")
        assert wallet3.available == Decimal("500.00")

    def test_reject_reserve_more_than_available(self) -> None:
        """Test that reserving more than available is rejected."""
        wallet = Wallet(balance=Decimal("1000.00"), reserved=Decimal("700.00"))

        with pytest.raises(ValueError, match="Insufficient available capital"):
            wallet.reserve(Decimal("400.00"))

    def test_reject_reserve_negative_amount(self) -> None:
        """Test that reserving negative amount is rejected."""
        wallet = Wallet(balance=Decimal("1000.00"))

        with pytest.raises(ValueError, match="Cannot reserve negative amount"):
            wallet.reserve(Decimal("-100.00"))


class TestReleaseOperation:
    """Test release operation."""

    def test_release_reserved_funds(self) -> None:
        """Test releasing reserved funds."""
        wallet = Wallet(balance=Decimal("1000.00"), reserved=Decimal("300.00"))

        wallet2 = wallet.release(Decimal("100.00"))

        assert wallet2.balance == Decimal("1000.00")
        assert wallet2.reserved == Decimal("200.00")
        assert wallet2.available == Decimal("800.00")

    def test_release_all_reserved(self) -> None:
        """Test releasing all reserved funds."""
        wallet = Wallet(balance=Decimal("1000.00"), reserved=Decimal("300.00"))

        wallet2 = wallet.release(Decimal("300.00"))

        assert wallet2.reserved == Decimal("0")
        assert wallet2.available == Decimal("1000.00")

    def test_reserve_and_release_cycle(self) -> None:
        """Test reserve and release in sequence."""
        wallet = Wallet(balance=Decimal("1000.00"))

        wallet2 = wallet.reserve(Decimal("400.00"))
        wallet3 = wallet2.release(Decimal("400.00"))

        assert wallet3.balance == wallet.balance
        assert wallet3.reserved == wallet.reserved
        assert wallet3.available == wallet.available

    def test_reject_release_more_than_reserved(self) -> None:
        """Test that releasing more than reserved is rejected."""
        wallet = Wallet(balance=Decimal("1000.00"), reserved=Decimal("200.00"))

        with pytest.raises(ValueError, match="Cannot release more than reserved"):
            wallet.release(Decimal("300.00"))

    def test_reject_release_negative_amount(self) -> None:
        """Test that releasing negative amount is rejected."""
        wallet = Wallet(balance=Decimal("1000.00"), reserved=Decimal("200.00"))

        with pytest.raises(ValueError, match="Cannot release negative amount"):
            wallet.release(Decimal("-50.00"))


class TestAddBalance:
    """Test add_balance operation."""

    def test_add_balance(self) -> None:
        """Test adding balance to wallet."""
        wallet = Wallet(balance=Decimal("1000.00"), reserved=Decimal("200.00"))

        wallet2 = wallet.add_balance(Decimal("500.00"))

        assert wallet2.balance == Decimal("1500.00")
        assert wallet2.reserved == Decimal("200.00")
        assert wallet2.available == Decimal("1300.00")

    def test_reject_add_negative_balance(self) -> None:
        """Test that adding negative balance is rejected."""
        wallet = Wallet(balance=Decimal("1000.00"))

        with pytest.raises(ValueError, match="Cannot add negative amount"):
            wallet.add_balance(Decimal("-100.00"))


class TestSubtractBalance:
    """Test subtract_balance operation."""

    def test_subtract_balance(self) -> None:
        """Test subtracting balance from wallet."""
        wallet = Wallet(balance=Decimal("1000.00"), reserved=Decimal("200.00"))

        wallet2 = wallet.subtract_balance(Decimal("300.00"))

        assert wallet2.balance == Decimal("700.00")
        assert wallet2.reserved == Decimal("200.00")
        assert wallet2.available == Decimal("500.00")

    def test_subtract_balance_adjusts_reserved(self) -> None:
        """Test that subtracting balance adjusts reserved if needed."""
        wallet = Wallet(balance=Decimal("1000.00"), reserved=Decimal("800.00"))

        # Subtract 500, leaving balance of 500
        # Reserved should be adjusted down to 500
        wallet2 = wallet.subtract_balance(Decimal("500.00"))

        assert wallet2.balance == Decimal("500.00")
        assert wallet2.reserved == Decimal("500.00")
        assert wallet2.available == Decimal("0")

    def test_reject_subtract_more_than_balance(self) -> None:
        """Test that subtracting more than balance is rejected."""
        wallet = Wallet(balance=Decimal("1000.00"))

        with pytest.raises(ValueError, match="Insufficient balance"):
            wallet.subtract_balance(Decimal("1500.00"))

    def test_reject_subtract_negative_amount(self) -> None:
        """Test that subtracting negative amount is rejected."""
        wallet = Wallet(balance=Decimal("1000.00"))

        with pytest.raises(ValueError, match="Cannot subtract negative amount"):
            wallet.subtract_balance(Decimal("-100.00"))


class TestPrecision:
    """Test precision preservation."""

    def test_decimal_precision_preserved(self) -> None:
        """Test that Decimal precision is preserved."""
        wallet = Wallet(balance=Decimal("1000.12345678"))

        wallet2 = wallet.reserve(Decimal("100.98765432"))

        assert wallet2.balance == Decimal("1000.12345678")
        assert wallet2.reserved == Decimal("100.98765432")
        assert wallet2.available == Decimal("899.13580246")

    def test_available_calculation_precise(self) -> None:
        """Test that available calculation is precise."""
        wallet = Wallet(
            balance=Decimal("999.99999999"),
            reserved=Decimal("333.33333333")
        )

        assert wallet.available == Decimal("666.66666666")


class TestImmutability:
    """Test wallet immutability."""

    def test_wallet_is_immutable(self) -> None:
        """Test that wallet fields cannot be modified."""
        wallet = Wallet(balance=Decimal("1000.00"))

        with pytest.raises(Exception):  # FrozenInstanceError
            wallet.balance = Decimal("2000.00")  # type: ignore

    def test_operations_create_new_instances(self) -> None:
        """Test that operations create new wallet instances."""
        wallet1 = Wallet(balance=Decimal("1000.00"))
        wallet2 = wallet1.reserve(Decimal("100.00"))

        assert wallet1 is not wallet2
        assert wallet1.reserved == Decimal("0")
        assert wallet2.reserved == Decimal("100.00")


class TestEdgeCases:
    """Test edge cases."""

    def test_zero_balance_wallet(self) -> None:
        """Test wallet with zero balance."""
        wallet = Wallet(balance=Decimal("0"))

        assert wallet.balance == Decimal("0")
        assert wallet.reserved == Decimal("0")
        assert wallet.available == Decimal("0")

    def test_reserve_zero_amount(self) -> None:
        """Test reserving zero amount."""
        wallet = Wallet(balance=Decimal("1000.00"))

        wallet2 = wallet.reserve(Decimal("0"))

        assert wallet2.balance == wallet.balance
        assert wallet2.reserved == wallet.reserved

    def test_release_zero_amount(self) -> None:
        """Test releasing zero amount."""
        wallet = Wallet(balance=Decimal("1000.00"), reserved=Decimal("100.00"))

        wallet2 = wallet.release(Decimal("0"))

        assert wallet2.balance == wallet.balance
        assert wallet2.reserved == wallet.reserved
