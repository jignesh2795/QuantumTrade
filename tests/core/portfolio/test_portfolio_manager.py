"""
Unit tests for portfolio manager.

Tests cover:
    - Portfolio rebalancing
    - Event emission
    - State management
    - Effective allocation calculation
    - Integration with CapitalManager
    - Edge cases
"""

from datetime import datetime, timezone
from decimal import Decimal

from core.capital.allocation_policy import CapitalAllocationPolicy
from core.capital.capital_manager import CapitalManager
from core.capital.kill_switch import KillSwitch, KillSwitchConfig
from core.events.event_bus import EventBus
from core.portfolio.events import (
    PortfolioAllocationReduced,
    PortfolioBlocked,
    PortfolioRebalanced,
)
from core.portfolio.portfolio_manager import PortfolioManager, get_effective_allocation
from core.portfolio.portfolio_policy import AllocationPolicy, PortfolioPolicy
from core.robustness.regime import MarketRegime
from core.time.clock import SimulatedClock


class TestPortfolioRebalancing:
    """Test portfolio rebalancing functionality."""

    def create_portfolio_manager(self) -> tuple[PortfolioManager, CapitalManager, EventBus, SimulatedClock]:
        """Create test portfolio manager with dependencies."""
        # Capital manager
        capital_policy = CapitalAllocationPolicy()
        kill_config = KillSwitchConfig(
            min_robustness_score=Decimal("50"),
            max_drawdown_pct=Decimal("30"),
            max_stress_degradation_pct=Decimal("50"),
            allowed_regimes={MarketRegime.TRENDING},
            max_consecutive_losses=3,
        )
        kill_switch = KillSwitch(kill_config)
        event_bus = EventBus()
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))

        capital_manager = CapitalManager(
            allocation_policy=capital_policy,
            kill_switch=kill_switch,
            event_bus=event_bus,
            clock=clock,
        )

        # Portfolio manager
        portfolio_policy = PortfolioPolicy()
        portfolio_manager = PortfolioManager(
            capital_manager=capital_manager,
            portfolio_policy=portfolio_policy,
            allocation_policy=AllocationPolicy.ROBUSTNESS_WEIGHTED,
            event_bus=event_bus,
            clock=clock,
        )

        return portfolio_manager, capital_manager, event_bus, clock

    def test_rebalance_two_strategies(self) -> None:
        """Test rebalancing with two strategies."""
        portfolio_manager, _, event_bus, _ = self.create_portfolio_manager()

        # Track events
        events = []
        event_bus.subscribe("PortfolioRebalanced", lambda e: events.append(e))

        strategies = {
            "Strategy_A": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("90"),  # 90/150 = 60%
            },
            "Strategy_B": {
                "allocation_pct": Decimal("75"),
                "robustness_score": Decimal("60"),  # 60/150 = 40%
            },
        }

        portfolio_manager.rebalance(strategies)

        # Check state
        state = portfolio_manager.get_current_state()
        assert state.num_active_strategies == 2
        assert abs(state.strategy_allocations["Strategy_A"] - Decimal("60")) < Decimal("0.1")
        assert abs(state.strategy_allocations["Strategy_B"] - Decimal("40")) < Decimal("0.1")
        assert abs(state.total_allocation_pct - Decimal("100")) < Decimal("0.1")

        # Check event
        assert len(events) == 1
        assert isinstance(events[0], PortfolioRebalanced)

    def test_rebalance_empty_portfolio(self) -> None:
        """Test rebalancing with no strategies."""
        portfolio_manager, _, event_bus, _ = self.create_portfolio_manager()

        # Track events
        events = []
        event_bus.subscribe("PortfolioBlocked", lambda e: events.append(e))

        portfolio_manager.rebalance({})

        # Check state
        state = portfolio_manager.get_current_state()
        assert state.num_active_strategies == 0
        assert state.total_allocation_pct == Decimal("0")

        # Check event
        assert len(events) == 1
        assert isinstance(events[0], PortfolioBlocked)

    def test_rebalance_allocation_reduced(self) -> None:
        """Test rebalancing when allocation is reduced."""
        portfolio_manager, _, event_bus, _ = self.create_portfolio_manager()

        # Track events
        reduced_events = []
        event_bus.subscribe("PortfolioAllocationReduced", lambda e: reduced_events.append(e))

        # First rebalance - 100%
        strategies_full = {
            "Strategy_A": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("85"),
            },
        }
        portfolio_manager.rebalance(strategies_full)

        # Second rebalance - 50%
        strategies_half = {
            "Strategy_A": {
                "allocation_pct": Decimal("50"),
                "robustness_score": Decimal("85"),
            },
        }
        portfolio_manager.rebalance(strategies_half)

        # Check reduction event
        assert len(reduced_events) == 1
        assert isinstance(reduced_events[0], PortfolioAllocationReduced)


class TestEffectiveAllocation:
    """Test effective allocation calculation."""

    def test_effective_allocation_approved_strategy(self) -> None:
        """Test effective allocation for approved strategy."""
        portfolio_manager, capital_manager, _, _ = (
            TestPortfolioRebalancing().create_portfolio_manager()
        )

        # Approve strategy through capital manager
        capital_manager.evaluate_strategy(
            strategy_id="Strategy_A",
            robustness_score=Decimal("85"),
            current_drawdown_pct=Decimal("10"),
            stress_degradation_pct=Decimal("20"),
            current_regime=MarketRegime.TRENDING,
            consecutive_losses=0,
        )

        # Rebalance portfolio
        strategies = {
            "Strategy_A": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("85"),
            },
        }
        portfolio_manager.rebalance(strategies)

        # Get effective allocation
        effective = portfolio_manager.get_effective_allocation("Strategy_A")
        assert effective == Decimal("100")

    def test_effective_allocation_killed_strategy(self) -> None:
        """Test effective allocation for killed strategy."""
        portfolio_manager, capital_manager, _, _ = (
            TestPortfolioRebalancing().create_portfolio_manager()
        )

        # Kill strategy through capital manager
        capital_manager.evaluate_strategy(
            strategy_id="Strategy_A",
            robustness_score=Decimal("40"),  # Below kill threshold
            current_drawdown_pct=Decimal("10"),
            stress_degradation_pct=Decimal("20"),
            current_regime=MarketRegime.TRENDING,
            consecutive_losses=0,
        )

        # Try to rebalance portfolio (strategy won't be there)
        strategies = {}
        portfolio_manager.rebalance(strategies)

        # Get effective allocation (should be 0)
        effective = portfolio_manager.get_effective_allocation("Strategy_A")
        assert effective == Decimal("0")

    def test_get_effective_allocation_helper(self) -> None:
        """Test global get_effective_allocation helper."""
        portfolio_manager, capital_manager, _, _ = (
            TestPortfolioRebalancing().create_portfolio_manager()
        )

        # Approve strategy
        capital_manager.evaluate_strategy(
            strategy_id="Strategy_A",
            robustness_score=Decimal("85"),
            current_drawdown_pct=Decimal("10"),
            stress_degradation_pct=Decimal("20"),
            current_regime=MarketRegime.TRENDING,
            consecutive_losses=0,
        )

        # Rebalance
        strategies = {
            "Strategy_A": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("85"),
            },
            "Strategy_B": {
                "allocation_pct": Decimal("75"),
                "robustness_score": Decimal("75"),
            },
        }
        portfolio_manager.rebalance(strategies)

        # Use helper function
        effective_a = get_effective_allocation(
            "Strategy_A",
            capital_manager,
            portfolio_manager,
        )
        effective_b = get_effective_allocation(
            "Strategy_B",
            capital_manager,
            portfolio_manager,
        )

        # A should have allocation, B should be 0 (not approved by capital manager)
        assert effective_a > Decimal("0")
        assert effective_b == Decimal("0")


class TestPortfolioState:
    """Test portfolio state management."""

    def test_portfolio_state_properties(self) -> None:
        """Test portfolio state properties."""
        portfolio_manager, _, _, _ = (
            TestPortfolioRebalancing().create_portfolio_manager()
        )

        strategies = {
            "Strategy_A": {
                "allocation_pct": Decimal("60"),
                "robustness_score": Decimal("85"),
            },
            "Strategy_B": {
                "allocation_pct": Decimal("40"),
                "robustness_score": Decimal("75"),
            },
        }
        portfolio_manager.rebalance(strategies)

        state = portfolio_manager.get_current_state()

        # Check properties
        assert state.is_fully_allocated is True
        assert state.remaining_capacity == Decimal("0")
        assert state.is_allocated("Strategy_A") is True
        assert state.is_allocated("Strategy_B") is True
        assert state.is_allocated("Strategy_C") is False

    def test_portfolio_state_partial_allocation(self) -> None:
        """Test portfolio state with partial allocation."""
        portfolio_manager, _, _, _ = (
            TestPortfolioRebalancing().create_portfolio_manager()
        )

        strategies = {
            "Strategy_A": {
                "allocation_pct": Decimal("40"),
                "robustness_score": Decimal("85"),
            },
        }
        portfolio_manager.rebalance(strategies)

        state = portfolio_manager.get_current_state()

        # Check properties
        assert state.is_fully_allocated is False
        assert state.remaining_capacity == Decimal("60")
        assert state.total_allocation_pct == Decimal("40")


class TestIsStrategyActive:
    """Test strategy active status."""

    def test_is_strategy_active_true(self) -> None:
        """Test is_strategy_active returns True for active strategy."""
        portfolio_manager, _, _, _ = (
            TestPortfolioRebalancing().create_portfolio_manager()
        )

        strategies = {
            "Strategy_A": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("85"),
            },
        }
        portfolio_manager.rebalance(strategies)

        assert portfolio_manager.is_strategy_active("Strategy_A") is True

    def test_is_strategy_active_false(self) -> None:
        """Test is_strategy_active returns False for inactive strategy."""
        portfolio_manager, _, _, _ = (
            TestPortfolioRebalancing().create_portfolio_manager()
        )

        strategies = {}
        portfolio_manager.rebalance(strategies)

        assert portfolio_manager.is_strategy_active("Strategy_A") is False


class TestPolicyTypes:
    """Test different allocation policy types."""

    def test_equal_weight_policy(self) -> None:
        """Test equal weight policy."""
        _, capital_manager, event_bus, clock = (
            TestPortfolioRebalancing().create_portfolio_manager()
        )

        portfolio_policy = PortfolioPolicy()
        portfolio_manager = PortfolioManager(
            capital_manager=capital_manager,
            portfolio_policy=portfolio_policy,
            allocation_policy=AllocationPolicy.EQUAL_WEIGHT,
            event_bus=event_bus,
            clock=clock,
        )

        strategies = {
            "Strategy_A": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("90"),
            },
            "Strategy_B": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("60"),
            },
        }
        portfolio_manager.rebalance(strategies)

        state = portfolio_manager.get_current_state()
        assert state.strategy_allocations["Strategy_A"] == Decimal("50")
        assert state.strategy_allocations["Strategy_B"] == Decimal("50")

    def test_capital_preserving_policy(self) -> None:
        """Test capital preserving policy."""
        _, capital_manager, event_bus, clock = (
            TestPortfolioRebalancing().create_portfolio_manager()
        )

        portfolio_policy = PortfolioPolicy()
        portfolio_manager = PortfolioManager(
            capital_manager=capital_manager,
            portfolio_policy=portfolio_policy,
            allocation_policy=AllocationPolicy.CAPITAL_PRESERVING,
            event_bus=event_bus,
            clock=clock,
        )

        strategies = {
            "Strategy_A": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("85"),
            },
            "Strategy_B": {
                "allocation_pct": Decimal("75"),
                "robustness_score": Decimal("75"),
            },
        }
        portfolio_manager.rebalance(strategies)

        state = portfolio_manager.get_current_state()
        # Total is 175%, should scale to 100%
        assert abs(state.total_allocation_pct - Decimal("100")) < Decimal("0.1")


class TestEdgeCases:
    """Test edge cases."""

    def test_single_strategy(self) -> None:
        """Test with single strategy."""
        portfolio_manager, _, _, _ = (
            TestPortfolioRebalancing().create_portfolio_manager()
        )

        strategies = {
            "Strategy_A": {
                "allocation_pct": Decimal("75"),
                "robustness_score": Decimal("85"),
            },
        }
        portfolio_manager.rebalance(strategies)

        state = portfolio_manager.get_current_state()
        assert state.num_active_strategies == 1
        assert state.total_allocation_pct <= Decimal("100")

    def test_ten_strategies(self) -> None:
        """Test with ten strategies."""
        portfolio_manager, _, _, _ = (
            TestPortfolioRebalancing().create_portfolio_manager()
        )

        strategies = {
            f"Strategy_{i}": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal(str(90 - i * 5)),
            }
            for i in range(10)
        }
        portfolio_manager.rebalance(strategies)

        state = portfolio_manager.get_current_state()
        assert state.num_active_strategies == 10
        assert state.total_allocation_pct <= Decimal("100")

    def test_decimal_precision_maintained(self) -> None:
        """Test Decimal precision is maintained."""
        portfolio_manager, _, _, _ = (
            TestPortfolioRebalancing().create_portfolio_manager()
        )

        strategies = {
            "Strategy_A": {
                "allocation_pct": Decimal("75.5"),
                "robustness_score": Decimal("85.7"),
            },
        }
        portfolio_manager.rebalance(strategies)

        state = portfolio_manager.get_current_state()
        for allocation in state.strategy_allocations.values():
            assert isinstance(allocation, Decimal)
        assert isinstance(state.total_allocation_pct, Decimal)
