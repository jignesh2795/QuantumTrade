"""
Unit tests for core.risk.risk_engine module.

Tests cover:
    - Risk decision creation
    - Balance checks
    - Position size limits
    - Trades per day limits
    - Integration with existing positions
    - Deterministic behavior
"""

from decimal import Decimal
from uuid import uuid4

import pytest

from core.contracts.trade_intent import TradeIntent
from core.position.position import Position
from core.risk.risk_engine import RiskConfig, RiskDecision, RiskEngine
from core.wallet.wallet import Wallet


class TestRiskDecision:
    """Test RiskDecision dataclass."""

    def test_create_approved_decision(self) -> None:
        """Test creating approved decision."""
        decision = RiskDecision.approve()

        assert decision.approved
        assert decision.reason == ""

    def test_create_rejected_decision(self) -> None:
        """Test creating rejected decision."""
        decision = RiskDecision.reject("Insufficient balance")

        assert not decision.approved
        assert decision.reason == "Insufficient balance"


class TestRiskConfig:
    """Test RiskConfig dataclass."""

    def test_create_default_config(self) -> None:
        """Test creating config with defaults."""
        config = RiskConfig()

        assert config.max_position_size_pct == Decimal("0.5")
        assert config.max_trades_per_day == 10
        assert config.require_sufficient_balance is True

    def test_create_custom_config(self) -> None:
        """Test creating config with custom values."""
        config = RiskConfig(
            max_position_size_pct=Decimal("0.3"),
            max_trades_per_day=5,
            require_sufficient_balance=False,
        )

        assert config.max_position_size_pct == Decimal("0.3")
        assert config.max_trades_per_day == 5
        assert config.require_sufficient_balance is False


class TestRiskEngineApproval:
    """Test risk engine approval cases."""

    def test_approve_valid_limit_buy(self) -> None:
        """Test approving valid LIMIT buy order."""
        config = RiskConfig(
            max_position_size_pct=Decimal("0.5"),
            max_trades_per_day=10,
        )
        engine = RiskEngine(config)

        wallet = Wallet(balance=Decimal("1000.00"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("5.0"),
            strategy_id="test",
        )

        decision = engine.evaluate(intent, wallet, positions={}, trades_today=0)

        assert decision.approved
        assert decision.reason == ""

    def test_approve_sell_order_no_balance_check(self) -> None:
        """Test that SELL orders don't require balance."""
        config = RiskConfig()
        engine = RiskEngine(config)

        wallet = Wallet(balance=Decimal("0"))  # Zero balance
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="SELL",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("1.0"),
            strategy_id="test",
        )

        decision = engine.evaluate(intent, wallet, positions={}, trades_today=0)

        assert decision.approved


class TestRiskEngineBalanceCheck:
    """Test insufficient balance rejection."""

    def test_reject_insufficient_balance(self) -> None:
        """Test rejecting order with insufficient balance."""
        config = RiskConfig()
        engine = RiskEngine(config)

        wallet = Wallet(balance=Decimal("100.00"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("50.00"),
            quantity=Decimal("5.0"),  # Requires 250, have 100
            strategy_id="test",
        )

        decision = engine.evaluate(intent, wallet, positions={}, trades_today=0)

        assert not decision.approved
        assert "Insufficient available balance" in decision.reason

    def test_approve_with_exact_balance(self) -> None:
        """Test approving order with exact required balance."""
        # Use max_position_size_pct=1.0 to isolate balance-check behavior
        config = RiskConfig(max_position_size_pct=Decimal("1.0"))
        engine = RiskEngine(config)

        wallet = Wallet(balance=Decimal("500.00"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("5.0"),  # Requires exactly 500
            strategy_id="test",
        )

        decision = engine.evaluate(intent, wallet, positions={}, trades_today=0)

        assert decision.approved

    def test_reject_with_reserved_balance(self) -> None:
        """Test rejecting when balance is reserved."""
        config = RiskConfig()
        engine = RiskEngine(config)

        wallet = Wallet(balance=Decimal("1000.00"), reserved=Decimal("600.00"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("5.0"),  # Requires 500, available 400
            strategy_id="test",
        )

        decision = engine.evaluate(intent, wallet, positions={}, trades_today=0)

        assert not decision.approved
        assert "Insufficient available balance" in decision.reason

    def test_reject_market_buy_without_price(self) -> None:
        """Test rejecting MARKET buy without price information."""
        config = RiskConfig()
        engine = RiskEngine(config)

        wallet = Wallet(balance=Decimal("1000.00"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            price=None,  # MARKET orders have no price
            quantity=Decimal("1.0"),
            strategy_id="test",
        )

        decision = engine.evaluate(intent, wallet, positions={}, trades_today=0)

        assert not decision.approved
        assert "Cannot validate MARKET buy order" in decision.reason


class TestRiskEnginePositionSizeLimit:
    """Test position size limit enforcement."""

    def test_reject_exceeding_position_size_limit(self) -> None:
        """Test rejecting order that exceeds position size limit."""
        config = RiskConfig(max_position_size_pct=Decimal("0.5"))
        engine = RiskEngine(config)

        wallet = Wallet(balance=Decimal("1000.00"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("6.0"),  # Value: 600, limit: 500 (50%)
            strategy_id="test",
        )

        decision = engine.evaluate(intent, wallet, positions={}, trades_today=0)

        assert not decision.approved
        assert "Position size limit exceeded" in decision.reason

    def test_approve_at_position_size_limit(self) -> None:
        """Test approving order exactly at position size limit."""
        config = RiskConfig(max_position_size_pct=Decimal("0.5"))
        engine = RiskEngine(config)

        wallet = Wallet(balance=Decimal("1000.00"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("5.0"),  # Value: 500, limit: 500 (50%)
            strategy_id="test",
        )

        decision = engine.evaluate(intent, wallet, positions={}, trades_today=0)

        assert decision.approved

    def test_position_size_with_existing_position(self) -> None:
        """Test position size calculation with existing position."""
        config = RiskConfig(max_position_size_pct=Decimal("0.5"))
        engine = RiskEngine(config)

        wallet = Wallet(balance=Decimal("1000.00"))

        # Existing position: 2.0 @ 100 = 200 value
        existing_position = Position.open("BTCUSDT", Decimal("2.0"), Decimal("100.00"))
        positions = {"BTCUSDT": existing_position}

        # Try to add 4.0 @ 100 = 400 more
        # Total would be 6.0 @ 100 = 600 value (exceeds 50% limit of 500)
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("4.0"),
            strategy_id="test",
        )

        decision = engine.evaluate(intent, wallet, positions, trades_today=0)

        assert not decision.approved
        assert "Position size limit exceeded" in decision.reason

    def test_position_size_reducing_position(self) -> None:
        """Test position size when reducing existing position."""
        config = RiskConfig(max_position_size_pct=Decimal("0.5"))
        engine = RiskEngine(config)

        wallet = Wallet(balance=Decimal("1000.00"))

        # Existing position: 6.0 @ 100 (over limit, but already exists)
        existing_position = Position.open("BTCUSDT", Decimal("6.0"), Decimal("100.00"))
        positions = {"BTCUSDT": existing_position}

        # Selling 1.0 reduces position to 5.0
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="SELL",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("1.0"),
            strategy_id="test",
        )

        decision = engine.evaluate(intent, wallet, positions, trades_today=0)

        assert decision.approved


class TestRiskEngineTradesPerDay:
    """Test trades per day limit."""

    def test_reject_exceeding_trades_per_day(self) -> None:
        """Test rejecting when trades per day limit is exceeded."""
        config = RiskConfig(max_trades_per_day=5)
        engine = RiskEngine(config)

        wallet = Wallet(balance=Decimal("1000.00"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("1.0"),
            strategy_id="test",
        )

        decision = engine.evaluate(intent, wallet, positions={}, trades_today=5)

        assert not decision.approved
        assert "Daily trade limit exceeded" in decision.reason

    def test_approve_below_trades_per_day_limit(self) -> None:
        """Test approving when below trades per day limit."""
        config = RiskConfig(max_trades_per_day=10)
        engine = RiskEngine(config)

        wallet = Wallet(balance=Decimal("1000.00"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("1.0"),
            strategy_id="test",
        )

        decision = engine.evaluate(intent, wallet, positions={}, trades_today=9)

        assert decision.approved


class TestRiskEngineStateless:
    """Test that RiskEngine is stateless."""

    def test_multiple_evaluations_independent(self) -> None:
        """Test that multiple evaluations don't affect each other."""
        config = RiskConfig()
        engine = RiskEngine(config)

        wallet = Wallet(balance=Decimal("1000.00"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("1.0"),
            strategy_id="test",
        )

        # First evaluation
        decision1 = engine.evaluate(intent, wallet, positions={}, trades_today=0)

        # Second evaluation with same inputs
        decision2 = engine.evaluate(intent, wallet, positions={}, trades_today=0)

        # Both should be identical (stateless)
        assert decision1.approved == decision2.approved
        assert decision1.reason == decision2.reason


class TestRiskEngineDeterminism:
    """Test deterministic behavior."""

    def test_same_inputs_same_output(self) -> None:
        """Test that same inputs produce same output."""
        config = RiskConfig(
            max_position_size_pct=Decimal("0.5"),
            max_trades_per_day=10,
        )
        engine = RiskEngine(config)

        wallet = Wallet(balance=Decimal("1000.00"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("3.0"),
            strategy_id="test",
        )
        positions = {}

        # Evaluate multiple times
        results = [
            engine.evaluate(intent, wallet, positions, trades_today=5)
            for _ in range(10)
        ]

        # All results should be identical
        first_result = results[0]
        for result in results[1:]:
            assert result.approved == first_result.approved
            assert result.reason == first_result.reason


class TestRiskEngineEdgeCases:
    """Test edge cases."""

    def test_zero_balance_wallet(self) -> None:
        """Test with zero balance wallet."""
        config = RiskConfig()
        engine = RiskEngine(config)

        wallet = Wallet(balance=Decimal("0"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("1.0"),
            strategy_id="test",
        )

        decision = engine.evaluate(intent, wallet, positions={}, trades_today=0)

        assert not decision.approved
        assert "Insufficient available balance" in decision.reason

    def test_very_small_order(self) -> None:
        """Test with very small order."""
        config = RiskConfig()
        engine = RiskEngine(config)

        wallet = Wallet(balance=Decimal("1000.00"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("0.00000001"),
            strategy_id="test",
        )

        decision = engine.evaluate(intent, wallet, positions={}, trades_today=0)

        assert decision.approved

    def test_market_sell_approved_without_price(self) -> None:
        """Test that MARKET sell orders are approved without price."""
        config = RiskConfig()
        engine = RiskEngine(config)

        wallet = Wallet(balance=Decimal("1000.00"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="SELL",
            order_type="MARKET",
            price=None,
            quantity=Decimal("1.0"),
            strategy_id="test",
        )

        decision = engine.evaluate(intent, wallet, positions={}, trades_today=0)

        assert decision.approved

    def test_config_disable_balance_check(self) -> None:
        """Test disabling balance check via config."""
        config = RiskConfig(require_sufficient_balance=False)
        engine = RiskEngine(config)

        wallet = Wallet(balance=Decimal("10.00"))
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("1000.0"),  # Requires way more than available
            strategy_id="test",
        )

        decision = engine.evaluate(intent, wallet, positions={}, trades_today=0)

        # Should still fail on position size limit, but not balance
        # (if quantity*price > wallet.balance * max_position_pct)
        # 1000*100 = 100,000 vs 10*0.5 = 5
        assert not decision.approved


class TestRiskEngineMinNotional:
    """Binance $5.50 minimum notional enforcement."""

    def _engine(self):
        return RiskEngine(
            RiskConfig(
                max_position_size_pct=Decimal("0.5"),
                max_trades_per_day=10,
                min_notional=Decimal("5.50"),
            )
        )

    def test_below_min_notional_rejected(self) -> None:
        """$2.00 order value is rejected (below $5.50)."""
        engine = self._engine()
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("0.02"),   # $2.00
            strategy_id="test",
        )

        decision = engine.evaluate(
            intent, Wallet(balance=Decimal("1000")), positions={}, trades_today=0
        )

        assert not decision.approved
        assert "MIN_NOTIONAL" in decision.reason

    def test_at_min_notional_approved(self) -> None:
        """Exactly $5.50 order value is approved."""
        engine = self._engine()
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("0.055"),  # exactly $5.50
            strategy_id="test",
        )

        decision = engine.evaluate(
            intent, Wallet(balance=Decimal("1000")), positions={}, trades_today=0
        )

        assert decision.approved

    def test_above_min_notional_approved(self) -> None:
        """$50.00 order value is approved."""
        engine = self._engine()
        intent = TradeIntent(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            price=Decimal("100.00"),
            quantity=Decimal("0.5"),    # $50.00
            strategy_id="test",
        )

        decision = engine.evaluate(
            intent, Wallet(balance=Decimal("1000")), positions={}, trades_today=0
        )

        assert decision.approved
