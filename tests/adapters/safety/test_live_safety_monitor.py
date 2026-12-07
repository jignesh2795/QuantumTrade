"""
Tests for LiveSafetyMonitor.

Covers:
    - Safety checks
    - Circuit breaker
    - Daily loss limits
    - Trade rate limiting
    - Price movement detection
"""

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from core.contracts.market_snapshot import MarketSnapshot
from adapters.safety.live_safety_monitor import LiveSafetyMonitor, LiveSafetyConfig


class TestLiveSafetyMonitor:
    """Test live safety monitor functionality."""
    
    def create_monitor(self) -> LiveSafetyMonitor:
        """Create test safety monitor."""
        config = LiveSafetyConfig(
            max_loss_per_day_pct=Decimal("5"),
            max_trades_per_hour=10,
            max_spread_pct=Decimal("1"),
            max_price_move_pct=Decimal("10"),
        )
        return LiveSafetyMonitor(config, starting_balance=Decimal("10000"))
    
    def create_snapshot(self, price: Decimal) -> MarketSnapshot:
        """Create test market snapshot."""
        return MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=datetime.now(timezone.utc),
            last_trade_price=price,
        )
    
    def test_initial_state_safe(self) -> None:
        """Test that initial state is safe to trade."""
        monitor = self.create_monitor()
        snapshot = self.create_snapshot(Decimal("50000"))
        
        assert monitor.is_safe_to_trade(snapshot) is True
        assert monitor.is_circuit_breaker_active() is False
    
    def test_price_movement_circuit_breaker(self) -> None:
        """Test circuit breaker triggers on large price movement."""
        monitor = self.create_monitor()
        
        # First snapshot
        snapshot1 = self.create_snapshot(Decimal("50000"))
        assert monitor.is_safe_to_trade(snapshot1) is True
        
        # Large price jump (>10%)
        snapshot2 = self.create_snapshot(Decimal("56000"))  # 12% jump
        assert monitor.is_safe_to_trade(snapshot2) is False
        assert monitor.is_circuit_breaker_active() is True
    
    def test_normal_price_movement_ok(self) -> None:
        """Test that normal price movements are allowed."""
        monitor = self.create_monitor()
        
        # First snapshot
        snapshot1 = self.create_snapshot(Decimal("50000"))
        assert monitor.is_safe_to_trade(snapshot1) is True
        
        # Small price change (5%)
        snapshot2 = self.create_snapshot(Decimal("52500"))
        assert monitor.is_safe_to_trade(snapshot2) is True
        assert monitor.is_circuit_breaker_active() is False
    
    def test_circuit_breaker_reset(self) -> None:
        """Test circuit breaker can be manually reset."""
        monitor = self.create_monitor()
        
        # Trigger circuit breaker
        snapshot1 = self.create_snapshot(Decimal("50000"))
        monitor.is_safe_to_trade(snapshot1)
        
        snapshot2 = self.create_snapshot(Decimal("60000"))  # 20% jump
        assert monitor.is_safe_to_trade(snapshot2) is False
        assert monitor.is_circuit_breaker_active() is True
        
        # Reset
        monitor.reset_circuit_breaker()
        assert monitor.is_circuit_breaker_active() is False
    
    def test_trade_rate_limiting(self) -> None:
        """Test trade rate limiting works."""
        monitor = self.create_monitor()
        snapshot = self.create_snapshot(Decimal("50000"))
        
        # Record trades up to limit
        for i in range(10):
            assert monitor.is_safe_to_trade(snapshot) is True
            monitor.record_trade()
        
        # 11th trade should be blocked
        assert monitor.is_safe_to_trade(snapshot) is False
    
    def test_daily_loss_limit_not_exceeded(self) -> None:
        """Test daily loss limit when under threshold."""
        monitor = self.create_monitor()
        
        # 3% loss (under 5% limit)
        current_balance = Decimal("9700")
        assert monitor.check_daily_loss(current_balance) is False
    
    def test_daily_loss_limit_exceeded(self) -> None:
        """Test daily loss limit when exceeded."""
        monitor = self.create_monitor()
        
        # 6% loss (over 5% limit)
        current_balance = Decimal("9400")
        assert monitor.check_daily_loss(current_balance) is True
    
    def test_daily_loss_limit_at_threshold(self) -> None:
        """Test daily loss limit exactly at threshold."""
        monitor = self.create_monitor()
        
        # Exactly 5% loss
        current_balance = Decimal("9500")
        assert monitor.check_daily_loss(current_balance) is False


    def test_submission_evaluation_is_read_only_for_price_baseline(self) -> None:
        monitor = self.create_monitor()
        now = datetime.now(timezone.utc)
        first = MarketSnapshot(
            symbol="BTCUSDT", timestamp=now, last_trade_price=Decimal("50000")
        )
        second = MarketSnapshot(
            symbol="BTCUSDT", timestamp=now, last_trade_price=Decimal("50500")
        )

        assert monitor.observe_snapshot(first, now_utc=now) is True
        assert monitor._last_price == Decimal("50000")

        allowed, reason = monitor.evaluate_submission(
            second, current_balance=Decimal("10000"), now_utc=now
        )
        assert allowed is True
        assert reason is None
        assert monitor._last_price == Decimal("50000")

        assert monitor.observe_snapshot(second, now_utc=now) is True
        assert monitor._last_price == Decimal("50500")
        # Reusing the same snapshot ID must not advance the baseline again.
        assert monitor.observe_snapshot(second, now_utc=now) is True
        assert monitor._last_price == Decimal("50500")

    def test_zero_equity_is_not_replaced_by_balance(self) -> None:
        monitor = self.create_monitor()
        assert monitor.check_daily_loss(
            Decimal("10000"), current_equity=Decimal("0"),
            now_utc=monitor.clock.now(),
        ) is True


class TestLiveSafetyMonitorSpread:
    """Test max_spread_pct enforcement."""

    def create_monitor(self, spread_pct: str = "1") -> LiveSafetyMonitor:
        config = LiveSafetyConfig(
            max_loss_per_day_pct=Decimal("5"),
            max_trades_per_hour=100,
            max_spread_pct=Decimal(spread_pct),
            max_price_move_pct=Decimal("10"),
        )
        return LiveSafetyMonitor(config, starting_balance=Decimal("10000"))

    def create_snapshot(self, bid: str, ask: str, price: str = "50000") -> MarketSnapshot:
        return MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=datetime.now(timezone.utc),
            last_trade_price=Decimal(price),
            bid_price=Decimal(bid),
            ask_price=Decimal(ask),
        )

    def test_spread_within_tolerance_allowed(self) -> None:
        """0.2% spread under the 1% limit is allowed."""
        monitor = self.create_monitor()
        snapshot = self.create_snapshot("49950", "50050")  # 100/50000 = 0.2%
        assert monitor.is_safe_to_trade(snapshot) is True

    def test_spread_over_tolerance_blocks_trading(self) -> None:
        """2% spread over the 1% limit blocks trading."""
        monitor = self.create_monitor()
        snapshot = self.create_snapshot("49500", "50500")  # 1000/50000 = 2%
        assert monitor.is_safe_to_trade(snapshot) is False

    def test_spread_block_does_not_trip_circuit_breaker(self) -> None:
        """Spread violation must not activate the circuit breaker."""
        monitor = self.create_monitor()
        snapshot = self.create_snapshot("49500", "50500")
        assert monitor.is_safe_to_trade(snapshot) is False
        assert monitor.is_circuit_breaker_active() is False
        # Next snapshot recovers immediately
        ok_snapshot = self.create_snapshot("49950", "50050")
        assert monitor.is_safe_to_trade(ok_snapshot) is True

    def test_missing_quotes_skip_spread_check(self) -> None:
        """Snapshots without bid/ask are not blocked by the spread gate."""
        monitor = self.create_monitor()
        snapshot = MarketSnapshot(
            symbol="BTCUSDT",
            timestamp=datetime.now(timezone.utc),
            last_trade_price=Decimal("50000"),
        )
        assert monitor.is_safe_to_trade(snapshot) is True

    def test_daily_loss_equity_based_not_balance_based(self) -> None:
        """Balance drop from buying a position is not a daily loss (v1.5.1)."""
        monitor = self.create_monitor()
        # Balance halved (position bought) but equity flat → safe
        assert monitor.check_daily_loss(
            Decimal("5000"), current_equity=Decimal("10000")
        ) is False
        # Genuine equity loss over 5% → halt
        assert monitor.check_daily_loss(
            Decimal("5000"), current_equity=Decimal("9000")
        ) is True
