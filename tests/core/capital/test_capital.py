"""
Unit tests for core.capital module.

Tests cover:
    - Capital allocation policy
    - Kill-switch rules
    - Capital manager coordination
    - Event emission
    - Trade guard
    - Deterministic behavior
    - Edge cases
"""

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from core.capital.allocation_policy import (
    CapitalAllocationDecision,
    CapitalAllocationPolicy,
)
from core.capital.capital_manager import CapitalManager
from core.capital.events import (
    StrategyCapitalApproved,
    StrategyCapitalScaled,
    StrategyKilled,
)
from core.capital.kill_switch import KillSwitch, KillSwitchConfig, KillSwitchDecision
from core.capital.trade_guard import is_trade_allowed
from core.events.event_bus import EventBus
from core.robustness.regime import MarketRegime
from core.time.clock import SimulatedClock


class TestCapitalAllocationPolicy:
    """Test capital allocation policy decisions."""

    def test_fully_approved_high_score(self) -> None:
        """Test fully approved allocation for high robustness score."""
        policy = CapitalAllocationPolicy()

        decision = policy.decide(
            strategy_id="Test_Strategy",
            robustness_score=Decimal("90"),
        )

        assert decision.strategy_id == "Test_Strategy"
        assert decision.allocation_pct == Decimal("100")
        assert decision.max_position_pct == Decimal("20")
        assert decision.approved is True
        assert "Fully approved" in decision.reason

    def test_scaled_allocation_good_score(self) -> None:
        """Test scaled allocation for good robustness score."""
        policy = CapitalAllocationPolicy()

        # Score of 77 should give interpolated allocation
        decision = policy.decide(
            strategy_id="Test_Strategy",
            robustness_score=Decimal("77"),
        )

        assert decision.strategy_id == "Test_Strategy"
        assert Decimal("50") <= decision.allocation_pct <= Decimal("75")
        assert decision.max_position_pct == Decimal("15")
        assert decision.approved is True
        assert "Scaled" in decision.reason

    def test_caution_allocation_marginal_score(self) -> None:
        """Test caution allocation for marginal robustness score."""
        policy = CapitalAllocationPolicy()

        decision = policy.decide(
            strategy_id="Test_Strategy",
            robustness_score=Decimal("65"),
        )

        assert decision.strategy_id == "Test_Strategy"
        assert decision.allocation_pct == Decimal("25")
        assert decision.max_position_pct == Decimal("10")
        assert decision.approved is True
        assert "Caution" in decision.reason

    def test_rejected_low_score(self) -> None:
        """Test rejection for low robustness score."""
        policy = CapitalAllocationPolicy()

        decision = policy.decide(
            strategy_id="Test_Strategy",
            robustness_score=Decimal("45"),
        )

        assert decision.strategy_id == "Test_Strategy"
        assert decision.allocation_pct == Decimal("0")
        assert decision.max_position_pct == Decimal("0")
        assert decision.approved is False
        assert "REJECTED" in decision.reason

    def test_allocation_boundary_85(self) -> None:
        """Test allocation at boundary score of 85."""
        policy = CapitalAllocationPolicy()

        decision = policy.decide(
            strategy_id="Test_Strategy",
            robustness_score=Decimal("85"),
        )

        assert decision.allocation_pct == Decimal("100")
        assert decision.approved is True

    def test_allocation_boundary_70(self) -> None:
        """Test allocation at boundary score of 70."""
        policy = CapitalAllocationPolicy()

        decision = policy.decide(
            strategy_id="Test_Strategy",
            robustness_score=Decimal("70"),
        )

        assert decision.allocation_pct == Decimal("50")
        assert decision.approved is True

    def test_allocation_boundary_60(self) -> None:
        """Test allocation at boundary score of 60."""
        policy = CapitalAllocationPolicy()

        decision = policy.decide(
            strategy_id="Test_Strategy",
            robustness_score=Decimal("60"),
        )

        assert decision.allocation_pct == Decimal("25")
        assert decision.approved is True


class TestKillSwitch:
    """Test kill-switch rules engine."""

    def create_config(self) -> KillSwitchConfig:
        """Create test kill-switch configuration."""
        return KillSwitchConfig(
            min_robustness_score=Decimal("50"),
            max_drawdown_pct=Decimal("30"),
            max_stress_degradation_pct=Decimal("50"),
            allowed_regimes={MarketRegime.TRENDING, MarketRegime.RANGING},
            max_consecutive_losses=3,
        )

    def test_kill_low_robustness(self) -> None:
        """Test kill triggered by low robustness score."""
        config = self.create_config()
        kill_switch = KillSwitch(config)

        decision = kill_switch.evaluate(
            strategy_id="Test_Strategy",
            robustness_score=Decimal("40"),  # Below 50
            current_drawdown_pct=Decimal("10"),
            stress_degradation_pct=Decimal("20"),
            current_regime=MarketRegime.TRENDING,
            consecutive_losses=0,
        )

        assert decision.killed is True
        assert "Robustness score too low" in decision.reason

    def test_kill_high_drawdown(self) -> None:
        """Test kill triggered by high drawdown."""
        config = self.create_config()
        kill_switch = KillSwitch(config)

        decision = kill_switch.evaluate(
            strategy_id="Test_Strategy",
            robustness_score=Decimal("70"),
            current_drawdown_pct=Decimal("35"),  # Above 30
            stress_degradation_pct=Decimal("20"),
            current_regime=MarketRegime.TRENDING,
            consecutive_losses=0,
        )

        assert decision.killed is True
        assert "Max drawdown exceeded" in decision.reason

    def test_kill_high_stress_degradation(self) -> None:
        """Test kill triggered by stress degradation."""
        config = self.create_config()
        kill_switch = KillSwitch(config)

        decision = kill_switch.evaluate(
            strategy_id="Test_Strategy",
            robustness_score=Decimal("70"),
            current_drawdown_pct=Decimal("20"),
            stress_degradation_pct=Decimal("60"),  # Above 50
            current_regime=MarketRegime.TRENDING,
            consecutive_losses=0,
        )

        assert decision.killed is True
        assert "Stress degradation too high" in decision.reason

    def test_kill_incompatible_regime(self) -> None:
        """Test kill triggered by incompatible market regime."""
        config = self.create_config()
        kill_switch = KillSwitch(config)

        decision = kill_switch.evaluate(
            strategy_id="Test_Strategy",
            robustness_score=Decimal("70"),
            current_drawdown_pct=Decimal("20"),
            stress_degradation_pct=Decimal("30"),
            current_regime=MarketRegime.VOLATILE,  # Not in allowed regimes
            consecutive_losses=0,
        )

        assert decision.killed is True
        assert "Incompatible market regime" in decision.reason

    def test_kill_consecutive_losses(self) -> None:
        """Test kill triggered by consecutive losses."""
        config = self.create_config()
        kill_switch = KillSwitch(config)

        decision = kill_switch.evaluate(
            strategy_id="Test_Strategy",
            robustness_score=Decimal("70"),
            current_drawdown_pct=Decimal("20"),
            stress_degradation_pct=Decimal("30"),
            current_regime=MarketRegime.TRENDING,
            consecutive_losses=3,  # Equals threshold
        )

        assert decision.killed is True
        assert "Too many consecutive losses" in decision.reason

    def test_no_kill_all_checks_pass(self) -> None:
        """Test no kill when all checks pass."""
        config = self.create_config()
        kill_switch = KillSwitch(config)

        decision = kill_switch.evaluate(
            strategy_id="Test_Strategy",
            robustness_score=Decimal("70"),
            current_drawdown_pct=Decimal("20"),
            stress_degradation_pct=Decimal("30"),
            current_regime=MarketRegime.TRENDING,
            consecutive_losses=1,
        )

        assert decision.killed is False
        assert "All safety checks passed" in decision.reason


class TestCapitalManager:
    """Test capital manager coordination."""

    def create_manager(self) -> tuple[CapitalManager, EventBus, SimulatedClock]:
        """Create test capital manager with dependencies."""
        policy = CapitalAllocationPolicy()
        config = KillSwitchConfig(
            min_robustness_score=Decimal("50"),
            max_drawdown_pct=Decimal("30"),
            max_stress_degradation_pct=Decimal("50"),
            allowed_regimes={MarketRegime.TRENDING, MarketRegime.RANGING},
            max_consecutive_losses=3,
        )
        kill_switch = KillSwitch(config)
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))

        manager = CapitalManager(
            allocation_policy=policy,
            kill_switch=kill_switch,
            event_bus=event_bus,
            clock=clock,
        )

        return manager, event_bus, clock

    def test_evaluate_strategy_approval(self) -> None:
        """Test strategy evaluation and approval."""
        manager, event_bus, clock = self.create_manager()

        # Track events
        events = []
        event_bus.subscribe("StrategyCapitalApproved", lambda e: events.append(e))

        # Evaluate strategy
        manager.evaluate_strategy(
            strategy_id="Test_Strategy",
            robustness_score=Decimal("85"),
            current_drawdown_pct=Decimal("10"),
            stress_degradation_pct=Decimal("20"),
            current_regime=MarketRegime.TRENDING,
            consecutive_losses=0,
        )

        # Check approval
        assert manager.is_strategy_approved("Test_Strategy")
        assert manager.get_allocation("Test_Strategy") == Decimal("100")

        # Check event
        assert len(events) == 1
        assert isinstance(events[0], StrategyCapitalApproved)

    def test_evaluate_strategy_kill(self) -> None:
        """Test strategy evaluation and kill."""
        manager, event_bus, clock = self.create_manager()

        # Track events
        events = []
        event_bus.subscribe("StrategyKilled", lambda e: events.append(e))

        # Evaluate strategy (will be killed due to low score)
        manager.evaluate_strategy(
            strategy_id="Test_Strategy",
            robustness_score=Decimal("40"),  # Below kill threshold
            current_drawdown_pct=Decimal("10"),
            stress_degradation_pct=Decimal("20"),
            current_regime=MarketRegime.TRENDING,
            consecutive_losses=0,
        )

        # Check kill
        assert not manager.is_strategy_approved("Test_Strategy")
        assert manager.get_allocation("Test_Strategy") == Decimal("0")

        # Check event
        assert len(events) == 1
        assert isinstance(events[0], StrategyKilled)

    def test_evaluate_strategy_scaling(self) -> None:
        """Test strategy allocation scaling."""
        manager, event_bus, clock = self.create_manager()

        # Track events
        approved_events = []
        scaled_events = []
        event_bus.subscribe("StrategyCapitalApproved", lambda e: approved_events.append(e))
        event_bus.subscribe("StrategyCapitalScaled", lambda e: scaled_events.append(e))

        # First evaluation - high score
        manager.evaluate_strategy(
            strategy_id="Test_Strategy",
            robustness_score=Decimal("90"),
            current_drawdown_pct=Decimal("5"),
            stress_degradation_pct=Decimal("10"),
            current_regime=MarketRegime.TRENDING,
            consecutive_losses=0,
        )

        assert len(approved_events) == 1
        assert manager.get_allocation("Test_Strategy") == Decimal("100")

        # Second evaluation - lower score
        manager.evaluate_strategy(
            strategy_id="Test_Strategy",
            robustness_score=Decimal("75"),
            current_drawdown_pct=Decimal("15"),
            stress_degradation_pct=Decimal("25"),
            current_regime=MarketRegime.TRENDING,
            consecutive_losses=0,
        )

        assert len(scaled_events) == 1
        # Allocation should be scaled down
        new_allocation = manager.get_allocation("Test_Strategy")
        assert Decimal("50") <= new_allocation < Decimal("100")


class TestTradeGuard:
    """Test trade guard utility."""

    def test_trade_allowed_approved_strategy(self) -> None:
        """Test trade allowed for approved strategy."""
        manager, _, _ = TestCapitalManager().create_manager()

        # Approve strategy
        manager.evaluate_strategy(
            strategy_id="Test_Strategy",
            robustness_score=Decimal("85"),
            current_drawdown_pct=Decimal("10"),
            stress_degradation_pct=Decimal("20"),
            current_regime=MarketRegime.TRENDING,
            consecutive_losses=0,
        )

        # Check guard
        assert is_trade_allowed("Test_Strategy", manager) is True

    def test_trade_not_allowed_killed_strategy(self) -> None:
        """Test trade not allowed for killed strategy."""
        manager, _, _ = TestCapitalManager().create_manager()

        # Kill strategy
        manager.evaluate_strategy(
            strategy_id="Test_Strategy",
            robustness_score=Decimal("40"),  # Below kill threshold
            current_drawdown_pct=Decimal("10"),
            stress_degradation_pct=Decimal("20"),
            current_regime=MarketRegime.TRENDING,
            consecutive_losses=0,
        )

        # Check guard
        assert is_trade_allowed("Test_Strategy", manager) is False

    def test_trade_not_allowed_unapproved_strategy(self) -> None:
        """Test trade not allowed for unapproved strategy."""
        manager, _, _ = TestCapitalManager().create_manager()

        # Don't evaluate strategy - it remains unapproved

        # Check guard
        assert is_trade_allowed("Test_Strategy", manager) is False


class TestDeterminism:
    """Test deterministic behavior."""

    def test_allocation_policy_deterministic(self) -> None:
        """Test that allocation policy is deterministic."""
        policy1 = CapitalAllocationPolicy()
        policy2 = CapitalAllocationPolicy()

        decision1 = policy1.decide("Test_Strategy", Decimal("75"))
        decision2 = policy2.decide("Test_Strategy", Decimal("75"))

        assert decision1.allocation_pct == decision2.allocation_pct
        assert decision1.max_position_pct == decision2.max_position_pct
        assert decision1.approved == decision2.approved

    def test_kill_switch_deterministic(self) -> None:
        """Test that kill-switch is deterministic."""
        config = KillSwitchConfig(
            min_robustness_score=Decimal("50"),
            max_drawdown_pct=Decimal("30"),
            max_stress_degradation_pct=Decimal("50"),
            allowed_regimes={MarketRegime.TRENDING},
            max_consecutive_losses=3,
        )

        kill_switch1 = KillSwitch(config)
        kill_switch2 = KillSwitch(config)

        decision1 = kill_switch1.evaluate(
            strategy_id="Test_Strategy",
            robustness_score=Decimal("40"),
            current_drawdown_pct=Decimal("20"),
            stress_degradation_pct=Decimal("30"),
            current_regime=MarketRegime.TRENDING,
            consecutive_losses=1,
        )

        decision2 = kill_switch2.evaluate(
            strategy_id="Test_Strategy",
            robustness_score=Decimal("40"),
            current_drawdown_pct=Decimal("20"),
            stress_degradation_pct=Decimal("30"),
            current_regime=MarketRegime.TRENDING,
            consecutive_losses=1,
        )

        assert decision1.killed == decision2.killed
        assert decision1.reason == decision2.reason


class TestEdgeCases:
    """Test edge cases and boundary conditions."""

    def test_allocation_at_exact_boundaries(self) -> None:
        """Test allocation at exact threshold boundaries."""
        policy = CapitalAllocationPolicy()

        # Test each boundary
        boundaries = [
            (Decimal("85"), Decimal("100")),
            (Decimal("70"), Decimal("50")),
            (Decimal("60"), Decimal("25")),
            (Decimal("59.99"), Decimal("0")),
        ]

        for score, expected_min in boundaries:
            decision = policy.decide("Test_Strategy", score)
            assert decision.allocation_pct >= expected_min

    def test_kill_switch_multiple_violations(self) -> None:
        """Test kill-switch with multiple simultaneous violations."""
        config = KillSwitchConfig(
            min_robustness_score=Decimal("50"),
            max_drawdown_pct=Decimal("30"),
            max_stress_degradation_pct=Decimal("50"),
            allowed_regimes={MarketRegime.TRENDING},
            max_consecutive_losses=3,
        )

        kill_switch = KillSwitch(config)

        # Multiple violations at once
        decision = kill_switch.evaluate(
            strategy_id="Test_Strategy",
            robustness_score=Decimal("30"),  # Violation 1
            current_drawdown_pct=Decimal("40"),  # Violation 2
            stress_degradation_pct=Decimal("60"),  # Violation 3
            current_regime=MarketRegime.VOLATILE,  # Violation 4
            consecutive_losses=5,  # Violation 5
        )

        # Should kill (first violation triggers it)
        assert decision.killed is True

    def test_decimal_precision_maintained(self) -> None:
        """Test that Decimal precision is maintained."""
        policy = CapitalAllocationPolicy()

        decision = policy.decide("Test_Strategy", Decimal("77.5"))

        # All fields should be Decimal
        assert isinstance(decision.allocation_pct, Decimal)
        assert isinstance(decision.max_position_pct, Decimal)
