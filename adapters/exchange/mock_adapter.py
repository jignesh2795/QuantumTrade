"""
Mock Exchange Adapter for testing.

This is a fake exchange adapter that can be used for testing
the live trading engine without connecting to a real exchange.
"""

from decimal import Decimal
from datetime import datetime, timezone
from typing import Dict

from core.contracts.market_snapshot import MarketSnapshot
from core.order.order import Order
from adapters.exchange.exchange_adapter import ExchangeAdapter
from adapters.exchange.exchange_config import ExchangeConfig
from adapters.exchange.models import (
    ExchangeOrder,
    ExchangeBalance,
    ExchangePosition,
)


class MockExchangeAdapter(ExchangeAdapter):
    """
    Mock exchange adapter for testing.
    
    Simulates exchange behavior without making real API calls.
    Useful for testing live trading engine logic.
    """
    
    def __init__(self, config: ExchangeConfig):
        """Initialize mock adapter."""
        super().__init__(config)
        
        # Mock state
        self._balances: Dict[str, ExchangeBalance] = {
            "USDT": ExchangeBalance(
                asset="USDT",
                free=Decimal("10000"),
                locked=Decimal("0"),
            ),
            "BTC": ExchangeBalance(
                asset="BTC",
                free=Decimal("0"),
                locked=Decimal("0"),
            ),
        }
        
        self._positions: Dict[str, ExchangePosition] = {}
        
        self._orders: Dict[str, ExchangeOrder] = {}
        
        self._next_order_id = 1
        
        # Mock market data
        self._current_prices: Dict[str, Decimal] = {
            "BTCUSDT": Decimal("50000"),
            "ETHUSDT": Decimal("3000"),
        }
    
    def connect(self) -> bool:
        """Connect to mock exchange (always succeeds)."""
        self._connected = True
        return True
    
    def disconnect(self) -> None:
        """Disconnect from mock exchange."""
        self._connected = False
    
    def get_market_snapshot(self, symbol: str) -> MarketSnapshot:
        """Get mock market snapshot."""
        if not self._connected:
            raise RuntimeError("Not connected to exchange")
        
        price = self._current_prices.get(symbol, Decimal("50000"))
        
        return MarketSnapshot(
            symbol=symbol,
            timestamp=datetime.now(timezone.utc),
            last_trade_price=price,
            bid_price=price * Decimal("0.9999"),
            ask_price=price * Decimal("1.0001"),
            volume_24h=Decimal("1000000"),
        )
    
    def submit_order(self, order: Order) -> ExchangeOrder:
        """Submit mock order (instantly filled for testing)."""
        if not self._connected:
            raise RuntimeError("Not connected to exchange")
        
        exchange_order_id = f"MOCK{self._next_order_id}"
        self._next_order_id += 1
        
        # Create exchange order (instantly filled for testing)
        exchange_order = ExchangeOrder(
            exchange_order_id=exchange_order_id,
            symbol=order.symbol,
            side=order.side,
            order_type=order.order_type,
            quantity=order.quantity,
            price=order.price,
            status="FILLED",  # Instant fill for testing
            filled_quantity=order.quantity,
            average_fill_price=order.price,
        )
        
        self._orders[exchange_order_id] = exchange_order
        
        return exchange_order
    
    def cancel_order(self, exchange_order_id: str, symbol: str) -> bool:
        """Cancel mock order."""
        if not self._connected:
            raise RuntimeError("Not connected to exchange")
        
        if exchange_order_id not in self._orders:
            return False
        
        # Create canceled version
        original = self._orders[exchange_order_id]
        canceled = ExchangeOrder(
            exchange_order_id=original.exchange_order_id,
            symbol=original.symbol,
            side=original.side,
            order_type=original.order_type,
            quantity=original.quantity,
            price=original.price,
            status="CANCELED",
            filled_quantity=original.filled_quantity,
            average_fill_price=original.average_fill_price,
        )
        
        self._orders[exchange_order_id] = canceled
        return True
    
    def get_order_status(self, exchange_order_id: str, symbol: str) -> ExchangeOrder:
        """Get mock order status."""
        if not self._connected:
            raise RuntimeError("Not connected to exchange")
        
        if exchange_order_id not in self._orders:
            raise KeyError(f"Order {exchange_order_id} not found")
        
        return self._orders[exchange_order_id]
    
    def get_balance(self, asset: str) -> ExchangeBalance:
        """Get mock balance."""
        if not self._connected:
            raise RuntimeError("Not connected to exchange")
        
        if asset not in self._balances:
            return ExchangeBalance(
                asset=asset,
                free=Decimal("0"),
                locked=Decimal("0"),
            )
        
        return self._balances[asset]
    
    def get_position(self, symbol: str) -> ExchangePosition:
        """Get mock position."""
        if not self._connected:
            raise RuntimeError("Not connected to exchange")
        
        if symbol not in self._positions:
            return ExchangePosition(
                symbol=symbol,
                quantity=Decimal("0"),
                average_entry_price=Decimal("0"),
                unrealized_pnl=Decimal("0"),
            )
        
        return self._positions[symbol]
    
    # Helper methods for testing
    
    def set_price(self, symbol: str, price: Decimal) -> None:
        """Set mock price for testing."""
        self._current_prices[symbol] = price
    
    def set_balance(self, asset: str, free: Decimal, locked: Decimal = Decimal("0")) -> None:
        """Set mock balance for testing."""
        self._balances[asset] = ExchangeBalance(
            asset=asset,
            free=free,
            locked=locked,
        )
    
    def set_position(
        self,
        symbol: str,
        quantity: Decimal,
        average_entry_price: Decimal,
        unrealized_pnl: Decimal = Decimal("0"),
    ) -> None:
        """Set mock position for testing."""
        self._positions[symbol] = ExchangePosition(
            symbol=symbol,
            quantity=quantity,
            average_entry_price=average_entry_price,
            unrealized_pnl=unrealized_pnl,
        )
