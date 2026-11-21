"""
Exchange Configuration - Connection and API configuration.

This module defines configuration for exchange connections.

Classes:
    ExchangeConfig: Exchange connection configuration

Architectural rationale:
    - Immutable configuration
    - Security-focused (API keys)
    - Testnet support (always start safe)
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ExchangeConfig:
    """
    Exchange connection configuration.
    
    Attributes:
        api_key: Exchange API key
        api_secret: Exchange API secret
        testnet: Use testnet (always True for initial deployment)
        rate_limit_per_second: Max requests per second
        timeout_seconds: Request timeout
        
    Security Notes:
        - Never commit API keys to git
        - Use environment variables
        - Start with testnet only
        - Use restricted API keys (no withdrawal)
    
    Example:
        >>> import os
        >>> config = ExchangeConfig(
        ...     api_key=os.getenv("BINANCE_API_KEY"),
        ...     api_secret=os.getenv("BINANCE_API_SECRET"),
        ...     testnet=True,  # Always start with testnet!
        ... )
    """
    
    api_key: str
    api_secret: str
    testnet: bool = True
    rate_limit_per_second: int = 10
    timeout_seconds: int = 30
