"""
Live Safety Monitor - Additional safety layer for live trading.

This module implements additional safety checks specific to live trading
that sit ABOVE the existing RiskEngine, Kill-Switch, and Portfolio layers.

Classes:
    LiveSafetyConfig: Safety configuration
    LiveSafetyMonitor: Safety monitoring coordinator

Architectural rationale:
    - Defense in depth (multiple safety layers)
    - Live-specific checks (daily loss, trade rate, spread, circuit breaker)
    - Can emergency stop everything
    - Stateful (tracks daily performance, trade counts)
"""

from dataclasses import dataclass
from decimal import Decimal
from datetime import datetime, timedelta

from core.contracts.market_snapshot import MarketSnapshot


@dataclass(frozen=True)
class LiveSafetyConfig:
    """
    Live trading safety configuration.
    
    Attributes:
        max_loss_per_day_pct: Maximum daily loss percentage
        max_trades_per_hour: Maximum trades per hour
        max_spread_pct: Maximum bid-ask spread percentage
        max_price_move_pct: Maximum price movement for circuit breaker
        position_check_interval_seconds: Position reconciliation interval
        
    Example:
        >>> config = LiveSafetyConfig(
        ...     max_loss_per_day_pct=Decimal("5"),  # 5% max daily loss
        ...     max_trades_per_hour=100,
        ...     max_spread_pct=Decimal("1"),  # 1% max spread
        ...     max_price_move_pct=Decimal("10"),  # 10% = circuit break
        ... )
    """
    
    max_loss_per_day_pct: Decimal = Decimal("5")
    max_trades_per_hour: int = 100
    max_spread_pct: Decimal = Decimal("1")
    max_price_move_pct: Decimal = Decimal("10")
    position_check_interval_seconds: int = 300  # 5 minutes


class LiveSafetyMonitor:
    """
    Live trading safety monitor.
    
    Sits ABOVE all other safety layers (RiskEngine, Kill-Switch, Portfolio).
    Provides additional live-specific safety checks.
    
    Safety Checks:
    1. Daily loss limit
    2. Trade rate limiting
    3. Price movement circuit breaker
    4. Spread validation
    
    Example:
        >>> config = LiveSafetyConfig(
        ...     max_loss_per_day_pct=Decimal("5"),
        ...     max_trades_per_hour=50,
        ... )
        >>> monitor = LiveSafetyMonitor(config, starting_balance=Decimal("10000"))
        >>>
        >>> # Check if safe to trade
        >>> if monitor.is_safe_to_trade(snapshot):
        ...     # Process trade
        ...     monitor.record_trade()
    """
    
    def __init__(self, config: LiveSafetyConfig, starting_balance: Decimal):
        """
        Initialize safety monitor.
        
        Args:
            config: Safety configuration
            starting_balance: Starting balance for daily loss calculation
        """
        self.config = config
        self.starting_balance = starting_balance
        self.daily_starting_balance = starting_balance
        
        # Track state
        self._trade_count_by_hour: dict[datetime, int] = {}
        self._last_price: Decimal | None = None
        self._circuit_breaker_active = False
        self._last_position_check = datetime.now()
        self._daily_reset_time = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    
    def is_safe_to_trade(self, snapshot: MarketSnapshot) -> bool:
        """
        Check if safe to trade.
        
        Runs all safety checks. Returns False to BLOCK trading.
        
        Args:
            snapshot: Current market snapshot
            
        Returns:
            True if safe to trade, False to block
        """
        # Check 1: Circuit breaker
        if self._circuit_breaker_active:
            return False
        
        # Check 2: Price movement
        if not self._check_price_movement(snapshot):
            self._circuit_breaker_active = True
            return False
        
        # Check 3: Spread (does NOT trip the circuit breaker)
        if not self._check_spread(snapshot):
            return False
        
        # Check 4: Trade rate limiting
        if not self._check_trade_rate():
            return False
        
        # All checks passed
        return True
    
    def record_trade(self) -> None:
        """
        Record that a trade occurred.
        
        Updates trade count for rate limiting.
        """
        current_hour = datetime.now().replace(minute=0, second=0, microsecond=0)
        self._trade_count_by_hour[current_hour] = (
            self._trade_count_by_hour.get(current_hour, 0) + 1
        )
    
    def check_daily_loss(self, current_balance: Decimal,
                         current_equity: Decimal | None = None) -> bool:
        """
        Check if daily loss limit exceeded.

        Loss is measured against equity (balance + open position value) when
        current_equity is provided, otherwise against the wallet balance.
        Equity-based checking prevents buying a position from being mistaken
        for a daily loss (the balance drop is converted to position value).

        Args:
            current_balance: Current account balance
            current_equity: Optional equity including open position value

        Returns:
            True if daily loss limit exceeded (should STOP trading)
        """
        # Check if new day - reset daily starting balance
        now = datetime.now()
        if now.date() > self._daily_reset_time.date():
            self.daily_starting_balance = current_equity or current_balance
            self._daily_reset_time = now.replace(hour=0, minute=0, second=0, microsecond=0)
            return False
        
        # Calculate daily loss
        if self.daily_starting_balance == 0:
            return False

        reference = current_equity or current_balance
        loss_pct = (
            (self.daily_starting_balance - reference) 
            / self.daily_starting_balance 
            * Decimal("100")
        )
        
        if loss_pct > self.config.max_loss_per_day_pct:
            return True
        
        return False
    
    def reset_circuit_breaker(self) -> None:
        """
        Manually reset circuit breaker.
        
        USE WITH CAUTION - only reset after understanding why it triggered.
        """
        self._circuit_breaker_active = False
        self._last_price = None
    
    def is_circuit_breaker_active(self) -> bool:
        """Check if circuit breaker is currently active."""
        return self._circuit_breaker_active
    
    def _check_price_movement(self, snapshot: MarketSnapshot) -> bool:
        """
        Check for excessive price movement.
        
        Args:
            snapshot: Market snapshot with current price
            
        Returns:
            False if price moved too much (circuit breaker should trigger)
        """
        current_price = snapshot.last_trade_price
        
        if self._last_price is None:
            self._last_price = current_price
            return True
        
        # Calculate price movement percentage
        price_move_pct = abs(
            (current_price - self._last_price) / self._last_price * Decimal("100")
        )
        
        self._last_price = current_price
        
        if price_move_pct > self.config.max_price_move_pct:
            return False
        
        return True

    def _check_spread(self, snapshot: MarketSnapshot) -> bool:
        """
        Check bid-ask spread is within configured tolerance.

        A snapshot without bid/ask quotes cannot be validated — the check is
        skipped (returns True). Spread violations block trading WITHOUT
        tripping the circuit breaker (spread can be transient).

        Args:
            snapshot: Market snapshot with current quotes

        Returns:
            False if the relative spread exceeds max_spread_pct
        """
        if snapshot.bid_price is None or snapshot.ask_price is None:
            return True

        mid = (snapshot.bid_price + snapshot.ask_price) / Decimal("2")
        if mid <= 0:
            return True

        spread_pct = (snapshot.ask_price - snapshot.bid_price) / mid * Decimal("100")
        return spread_pct <= self.config.max_spread_pct
    
    def _check_trade_rate(self) -> bool:
        """
        Check if trade rate limit exceeded.
        
        Returns:
            False if too many trades this hour
        """
        current_hour = datetime.now().replace(minute=0, second=0, microsecond=0)
        
        # Clean up old hours (keep only last 24 hours)
        cutoff = current_hour - timedelta(hours=24)
        self._trade_count_by_hour = {
            hour: count
            for hour, count in self._trade_count_by_hour.items()
            if hour >= cutoff
        }
        
        # Check current hour
        hourly_trades = self._trade_count_by_hour.get(current_hour, 0)
        
        if hourly_trades >= self.config.max_trades_per_hour:
            return False
        
        return True
