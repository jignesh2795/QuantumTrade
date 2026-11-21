"""
Exchange Adapter - Abstract interface for exchange integration.

This adapter is a THIN BRIDGE only. It has ZERO business logic.
All it does is translate between exchange APIs and system contracts.

Classes:
    ExchangeAdapter: Abstract adapter interface

Architectural rationale:
    - Thin translation layer
    - No business logic
    - No state management
    - Just API calls and translations
    - Implementations: BinanceAdapter, CoinbaseAdapter, etc.
"""

from abc import ABC, abstractmethod
from decimal import Decimal

from core.contracts.market_snapshot import MarketSnapshot
from core.order.order import Order
from adapters.exchange.exchange_config import ExchangeConfig
from adapters.exchange.models import ExchangeOrder, ExchangePosition, ExchangeBalance


class ExchangeAdapter(ABC):
    """
    Abstract exchange adapter interface.
    
    This is a THIN TRANSLATOR between exchange APIs and our system.
    
    Design principle:
    - No business logic
    - No state management
    - Just API calls and translations
    
    Implementations should handle:
    - API authentication
    - Rate limiting
    - Error handling
    - Retries
    - Connection management
    
    Example:
        >>> config = ExchangeConfig(api_key="...", api_secret="...", testnet=True)
        >>> adapter = BinanceAdapter(config)
        >>> adapter.connect()
        >>> snapshot = adapter.get_market_snapshot("BTCUSDT")
    """
    
    def __init__(self, config: ExchangeConfig):
        """
        Initialize adapter with configuration.
        
        Args:
            config: Exchange configuration
        """
        self.config = config
        self._connected = False
    
    @abstractmethod
    def connect(self) -> bool:
        """
        Connect to exchange.
        
        Returns:
            True if connected successfully, False otherwise
            
        Note:
            Should handle authentication, test connection,
            and set up any required resources.
        """
        pass
    
    @abstractmethod
    def disconnect(self) -> None:
        """
        Disconnect from exchange.
        
        Should clean up any resources (connections, threads, etc.)
        """
        pass
    
    @abstractmethod
    def get_market_snapshot(self, symbol: str) -> MarketSnapshot:
        """
        Get current market snapshot from exchange.
        
        Translates exchange ticker data into our MarketSnapshot contract.
        
        Args:
            symbol: Trading pair (e.g., "BTCUSDT")
            
        Returns:
            MarketSnapshot with current market data
            
        Raises:
            Exception if unable to fetch data
        """
        pass
    
    @abstractmethod
    def submit_order(self, order: Order) -> ExchangeOrder:
        """
        Submit system order to exchange.
        
        Translates system Order → exchange API call → ExchangeOrder
        
        Args:
            order: System order to submit
            
        Returns:
            ExchangeOrder with exchange order details
            
        Raises:
            Exception if order submission fails
        """
        pass
    
    @abstractmethod
    def cancel_order(self, exchange_order_id: str, symbol: str) -> bool:
        """
        Cancel order on exchange.
        
        Args:
            exchange_order_id: Exchange's order ID
            symbol: Trading pair
            
        Returns:
            True if canceled successfully, False otherwise
        """
        pass
    
    @abstractmethod
    def get_order_status(self, exchange_order_id: str, symbol: str) -> ExchangeOrder:
        """
        Get current order status from exchange.
        
        Args:
            exchange_order_id: Exchange's order ID
            symbol: Trading pair
            
        Returns:
            ExchangeOrder with current status
            
        Raises:
            Exception if unable to fetch status
        """
        pass
    
    @abstractmethod
    def get_balance(self, asset: str) -> ExchangeBalance:
        """
        Get current balance for asset.
        
        Args:
            asset: Asset symbol (e.g., "USDT", "BTC")
            
        Returns:
            ExchangeBalance with current balance
        """
        pass
    
    @abstractmethod
    def get_position(self, symbol: str) -> ExchangePosition:
        """
        Get current position for symbol.
        
        Args:
            symbol: Trading pair
            
        Returns:
            ExchangePosition with current position data
        """
        pass
    
    @property
    def is_connected(self) -> bool:
        """Check if adapter is connected."""
        return self._connected
