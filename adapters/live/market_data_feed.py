"""
Market Data Feed - Real-time market data provider.

    DEPRECATED (v1.5.1): superseded by TradingEngineService + LiveBrokerAdapter.
    Kept for reference and regression coverage; no new callers should be introduced.

This component continuously fetches market data from the exchange
and delivers it to the strategy via callback.

Classes:
    MarketDataFeed: Real-time market data coordinator

Architectural rationale:
    - Continuous market data delivery
    - Callback-based (push model)
    - Runs in background thread
    - Translates exchange data to MarketSnapshot
"""

import threading
import time
from typing import Callable, Optional

from core.contracts.market_snapshot import MarketSnapshot
from adapters.exchange.exchange_adapter import ExchangeAdapter


class MarketDataFeed:
    """
    Real-time market data feed.
    
    Continuously fetches market data from exchange and delivers
    it via callback.
    
    This runs in a background thread to continuously fetch data
    without blocking the main application.
    
    Example:
        >>> def on_market_update(snapshot: MarketSnapshot) -> None:
        ...     print(f"Price: {snapshot.last_trade_price}")
        >>>
        >>> feed = MarketDataFeed(exchange_adapter)
        >>> feed.start("BTCUSDT", on_market_update, interval_seconds=1.0)
        >>>
        >>> # Market data now flowing to callback
        >>>
        >>> feed.stop()
    """
    
    def __init__(self, exchange: ExchangeAdapter):
        """
        Initialize market data feed.
        
        Args:
            exchange: Exchange adapter for fetching data
        """
        self.exchange = exchange
        
        # Threading
        self._running = False
        self._thread: Optional[threading.Thread] = None
        
        # Configuration
        self._symbol: Optional[str] = None
        self._callback: Optional[Callable[[MarketSnapshot], None]] = None
        self._interval: float = 1.0
    
    def start(
        self,
        symbol: str,
        callback: Callable[[MarketSnapshot], None],
        interval_seconds: float = 1.0,
    ) -> None:
        """
        Start market data feed.
        
        Args:
            symbol: Trading pair to monitor
            callback: Function to call with each market update
            interval_seconds: How often to fetch data
        """
        if self._running:
            return
        
        self._symbol = symbol
        self._callback = callback
        self._interval = interval_seconds
        
        self._running = True
        self._thread = threading.Thread(target=self._feed_loop, daemon=True)
        self._thread.start()
    
    def stop(self) -> None:
        """Stop market data feed."""
        self._running = False
        if self._thread:
            self._thread.join(timeout=5.0)
    
    def _feed_loop(self) -> None:
        """
        Background feed loop.
        
        Continuously fetches market data and delivers via callback.
        """
        while self._running:
            try:
                # Fetch market snapshot
                snapshot = self.exchange.get_market_snapshot(self._symbol)
                
                # Deliver via callback
                if self._callback:
                    self._callback(snapshot)
                    
            except Exception as e:
                print(f"❌ Market data error: {e}")
            
            time.sleep(self._interval)
