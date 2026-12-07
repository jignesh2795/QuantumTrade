"""
Tests for exchange models.

These tests verify the exchange-specific data structures
used for integrating with real exchanges.
"""

import pytest
from decimal import Decimal

from adapters.exchange.models import (
    ExchangeOrder,
    ExchangeBalance,
    ExchangePosition,
)


class TestExchangeOrder:
    """Tests for ExchangeOrder model."""
    
    def test_create_valid_limit_order(self):
        """Test creating a valid limit order."""
        order = ExchangeOrder(
            exchange_order_id="12345",
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            quantity=Decimal("0.1"),
            price=Decimal("50000"),
            status="NEW",
            filled_quantity=Decimal("0"),
            average_fill_price=None,
        )
        
        assert order.exchange_order_id == "12345"
        assert order.symbol == "BTCUSDT"
        assert order.side == "BUY"
        assert order.quantity == Decimal("0.1")
        assert order.price == Decimal("50000")
        assert order.status == "NEW"
    
    def test_create_valid_market_order(self):
        """Test creating a valid market order."""
        order = ExchangeOrder(
            exchange_order_id="12346",
            symbol="ETHUSDT",
            side="SELL",
            order_type="MARKET",
            quantity=Decimal("1.0"),
            price=None,  # Market orders don't have price
            status="NEW",
            filled_quantity=Decimal("0"),
            average_fill_price=None,
        )
        
        assert order.order_type == "MARKET"
        assert order.price is None
    
    def test_is_filled(self):
        """Test is_filled property."""
        order = ExchangeOrder(
            exchange_order_id="12347",
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            quantity=Decimal("0.1"),
            price=Decimal("50000"),
            status="FILLED",
            filled_quantity=Decimal("0.1"),
            average_fill_price=Decimal("50000"),
        )
        
        assert order.is_filled
        assert not order.is_partially_filled
        assert not order.is_active
    
    def test_is_partially_filled(self):
        """Test is_partially_filled property."""
        order = ExchangeOrder(
            exchange_order_id="12348",
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            quantity=Decimal("0.1"),
            price=Decimal("50000"),
            status="PARTIALLY_FILLED",
            filled_quantity=Decimal("0.05"),
            average_fill_price=Decimal("50000"),
        )
        
        assert not order.is_filled
        assert order.is_partially_filled
        assert order.is_active
    
    def test_is_active(self):
        """Test is_active property."""
        # NEW order is active
        new_order = ExchangeOrder(
            exchange_order_id="12349",
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            quantity=Decimal("0.1"),
            price=Decimal("50000"),
            status="NEW",
            filled_quantity=Decimal("0"),
            average_fill_price=None,
        )
        assert new_order.is_active
        
        # FILLED order is not active
        filled_order = ExchangeOrder(
            exchange_order_id="12350",
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            quantity=Decimal("0.1"),
            price=Decimal("50000"),
            status="FILLED",
            filled_quantity=Decimal("0.1"),
            average_fill_price=Decimal("50000"),
        )
        assert not filled_order.is_active
        
        # CANCELED order is not active
        canceled_order = ExchangeOrder(
            exchange_order_id="12351",
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            quantity=Decimal("0.1"),
            price=Decimal("50000"),
            status="CANCELED",
            filled_quantity=Decimal("0"),
            average_fill_price=None,
        )
        assert not canceled_order.is_active
    
    def test_remaining_quantity(self):
        """Test remaining_quantity property."""
        order = ExchangeOrder(
            exchange_order_id="12352",
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            quantity=Decimal("1.0"),
            price=Decimal("50000"),
            status="PARTIALLY_FILLED",
            filled_quantity=Decimal("0.6"),
            average_fill_price=Decimal("50000"),
        )
        
        assert order.remaining_quantity == Decimal("0.4")
    
    def test_invalid_side(self):
        """Test validation for invalid side."""
        with pytest.raises(ValueError, match="Invalid side"):
            ExchangeOrder(
                exchange_order_id="12353",
                symbol="BTCUSDT",
                side="INVALID",
                order_type="LIMIT",
                quantity=Decimal("0.1"),
                price=Decimal("50000"),
                status="NEW",
                filled_quantity=Decimal("0"),
                average_fill_price=None,
            )
    
    def test_invalid_order_type(self):
        """Test validation for invalid order type."""
        with pytest.raises(ValueError, match="Invalid order_type"):
            ExchangeOrder(
                exchange_order_id="12354",
                symbol="BTCUSDT",
                side="BUY",
                order_type="INVALID",
                quantity=Decimal("0.1"),
                price=Decimal("50000"),
                status="NEW",
                filled_quantity=Decimal("0"),
                average_fill_price=None,
            )
    
    def test_invalid_quantity(self):
        """Test validation for invalid quantity."""
        with pytest.raises(ValueError, match="quantity must be positive"):
            ExchangeOrder(
                exchange_order_id="12355",
                symbol="BTCUSDT",
                side="BUY",
                order_type="LIMIT",
                quantity=Decimal("-0.1"),
                price=Decimal("50000"),
                status="NEW",
                filled_quantity=Decimal("0"),
                average_fill_price=None,
            )
    
    def test_filled_exceeds_quantity(self):
        """Test validation when filled exceeds quantity."""
        with pytest.raises(ValueError, match="filled_quantity cannot exceed quantity"):
            ExchangeOrder(
                exchange_order_id="12356",
                symbol="BTCUSDT",
                side="BUY",
                order_type="LIMIT",
                quantity=Decimal("0.1"),
                price=Decimal("50000"),
                status="FILLED",
                filled_quantity=Decimal("0.2"),  # More than quantity!
                average_fill_price=Decimal("50000"),
            )


class TestExchangeBalance:
    """Tests for ExchangeBalance model."""
    
    def test_create_valid_balance(self):
        """Test creating a valid balance."""
        balance = ExchangeBalance(
            asset="USDT",
            free=Decimal("1000"),
            locked=Decimal("500"),
        )
        
        assert balance.asset == "USDT"
        assert balance.free == Decimal("1000")
        assert balance.locked == Decimal("500")
        assert balance.total == Decimal("1500")
    
    def test_total_calculation(self):
        """Test total balance calculation."""
        balance = ExchangeBalance(
            asset="BTC",
            free=Decimal("0.5"),
            locked=Decimal("0.3"),
        )
        
        assert balance.total == Decimal("0.8")
    
    def test_zero_locked(self):
        """Test balance with zero locked."""
        balance = ExchangeBalance(
            asset="ETH",
            free=Decimal("10"),
            locked=Decimal("0"),
        )
        
        assert balance.total == Decimal("10")


class TestExchangePosition:
    """Tests for ExchangePosition model."""
    
    def test_create_long_position(self):
        """Test creating a long position."""
        position = ExchangePosition(
            symbol="BTCUSDT",
            quantity=Decimal("0.5"),
            average_entry_price=Decimal("50000"),
            unrealized_pnl=Decimal("500"),
        )
        
        assert position.symbol == "BTCUSDT"
        assert position.quantity == Decimal("0.5")
        assert position.is_long
        assert not position.is_short
        assert not position.is_flat
    
    def test_create_short_position(self):
        """Test creating a short position."""
        position = ExchangePosition(
            symbol="ETHUSDT",
            quantity=Decimal("-2.0"),
            average_entry_price=Decimal("3000"),
            unrealized_pnl=Decimal("-100"),
        )
        
        assert position.quantity == Decimal("-2.0")
        assert not position.is_long
        assert position.is_short
        assert not position.is_flat
    
    def test_create_flat_position(self):
        """Test creating a flat position."""
        position = ExchangePosition(
            symbol="ADAUSDT",
            quantity=Decimal("0"),
            average_entry_price=Decimal("0"),
            unrealized_pnl=Decimal("0"),
        )
        
        assert position.quantity == Decimal("0")
        assert not position.is_long
        assert not position.is_short
        assert position.is_flat
    
    def test_free_quantity_is_preserved_for_reduce_only_checks(self):
        position = ExchangePosition(
            symbol="BTCUSDT",
            quantity=Decimal("0.5"),
            average_entry_price=Decimal("50000"),
            unrealized_pnl=Decimal("0"),
            free_quantity=Decimal("0.3"),
        )
        assert position.free_quantity == Decimal("0.3")

    def test_free_quantity_must_be_non_negative_and_not_exceed_total(self):
        with pytest.raises(ValueError, match="finite and non-negative"):
            ExchangePosition(
                symbol="BTCUSDT", quantity=Decimal("0.5"),
                average_entry_price=Decimal("50000"),
                unrealized_pnl=Decimal("0"), free_quantity=Decimal("-0.1"),
            )
        with pytest.raises(ValueError, match="cannot exceed total"):
            ExchangePosition(
                symbol="BTCUSDT", quantity=Decimal("0.5"),
                average_entry_price=Decimal("50000"),
                unrealized_pnl=Decimal("0"), free_quantity=Decimal("0.6"),
            )

    def test_unrealized_pnl(self):
        """Test unrealized PnL tracking."""
        position = ExchangePosition(
            symbol="BTCUSDT",
            quantity=Decimal("1.0"),
            average_entry_price=Decimal("50000"),
            unrealized_pnl=Decimal("5000"),
        )
        
        assert position.unrealized_pnl == Decimal("5000")


class TestExchangeOrderImmutability:
    """Test that exchange models are immutable."""
    
    def test_exchange_order_immutable(self):
        """Test that ExchangeOrder is immutable."""
        order = ExchangeOrder(
            exchange_order_id="12357",
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            quantity=Decimal("0.1"),
            price=Decimal("50000"),
            status="NEW",
            filled_quantity=Decimal("0"),
            average_fill_price=None,
        )
        
        with pytest.raises(AttributeError):
            order.status = "FILLED"
    
    def test_exchange_balance_immutable(self):
        """Test that ExchangeBalance is immutable."""
        balance = ExchangeBalance(
            asset="USDT",
            free=Decimal("1000"),
            locked=Decimal("0"),
        )
        
        with pytest.raises(AttributeError):
            balance.free = Decimal("2000")
    
    def test_exchange_position_immutable(self):
        """Test that ExchangePosition is immutable."""
        position = ExchangePosition(
            symbol="BTCUSDT",
            quantity=Decimal("1.0"),
            average_entry_price=Decimal("50000"),
            unrealized_pnl=Decimal("0"),
        )
        
        with pytest.raises(AttributeError):
            position.quantity = Decimal("2.0")
