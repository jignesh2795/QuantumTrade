"""
Unit tests for portfolio allocation policies.

Tests cover:
    - Equal weight allocation
    - Robustness weighted allocation
    - Capital preserving allocation
    - Priority based allocation
    - Deterministic behavior
    - Edge cases
    - Decimal precision
"""

from decimal import Decimal

import pytest

from core.portfolio.portfolio_policy import (
    AllocationPolicy,
    PortfolioAllocationDecision,
    PortfolioPolicy,
)


class TestEqualWeightPolicy:
    """Test equal weight allocation policy."""

    def test_equal_weight_two_strategies(self) -> None:
        """Test equal weight with two strategies."""
        policy = PortfolioPolicy()

        strategies = {
            "Strategy_A": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("85"),
            },
            "Strategy_B": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("75"),
            },
        }

        decision = policy.allocate(strategies, AllocationPolicy.EQUAL_WEIGHT)

        # Each strategy should get 50%
        assert decision.strategy_allocations["Strategy_A"] == Decimal("50")
        assert decision.strategy_allocations["Strategy_B"] == Decimal("50")
        assert decision.total_allocation_pct == Decimal("100")
        assert decision.scaled is False

    def test_equal_weight_three_strategies(self) -> None:
        """Test equal weight with three strategies."""
        policy = PortfolioPolicy()

        strategies = {
            "Strategy_A": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("85"),
            },
            "Strategy_B": {
                "allocation_pct": Decimal("75"),
                "robustness_score": Decimal("75"),
            },
            "Strategy_C": {
                "allocation_pct": Decimal("50"),
                "robustness_score": Decimal("65"),
            },
        }

        decision = policy.allocate(strategies, AllocationPolicy.EQUAL_WEIGHT)

        # Each strategy should get ~33.33%
        expected = Decimal("100") / Decimal("3")
        assert abs(decision.strategy_allocations["Strategy_A"] - expected) < Decimal("0.01")
        assert abs(decision.strategy_allocations["Strategy_B"] - expected) < Decimal("0.01")
        assert abs(decision.strategy_allocations["Strategy_C"] - expected) < Decimal("0.01")
        assert abs(decision.total_allocation_pct - Decimal("100")) < Decimal("0.01")

    def test_equal_weight_single_strategy(self) -> None:
        """Test equal weight with single strategy."""
        policy = PortfolioPolicy()

        strategies = {
            "Strategy_A": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("85"),
            },
        }

        decision = policy.allocate(strategies, AllocationPolicy.EQUAL_WEIGHT)

        assert decision.strategy_allocations["Strategy_A"] == Decimal("100")
        assert decision.total_allocation_pct == Decimal("100")


class TestRobustnessWeightedPolicy:
    """Test robustness weighted allocation policy."""

    def test_robustness_weighted_equal_scores(self) -> None:
        """Test robustness weighted with equal robustness scores."""
        policy = PortfolioPolicy()

        strategies = {
            "Strategy_A": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("80"),
            },
            "Strategy_B": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("80"),
            },
        }

        decision = policy.allocate(strategies, AllocationPolicy.ROBUSTNESS_WEIGHTED)

        # Equal robustness → equal allocation
        assert decision.strategy_allocations["Strategy_A"] == Decimal("50")
        assert decision.strategy_allocations["Strategy_B"] == Decimal("50")
        assert decision.total_allocation_pct == Decimal("100")

    def test_robustness_weighted_different_scores(self) -> None:
        """Test robustness weighted with different robustness scores."""
        policy = PortfolioPolicy()

        strategies = {
            "Strategy_A": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("90"),  # 90/(90+60) = 60%
            },
            "Strategy_B": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("60"),  # 60/(90+60) = 40%
            },
        }

        decision = policy.allocate(strategies, AllocationPolicy.ROBUSTNESS_WEIGHTED)

        # Strategy A should get 60%, B should get 40%
        assert decision.strategy_allocations["Strategy_A"] == Decimal("60")
        assert decision.strategy_allocations["Strategy_B"] == Decimal("40")
        assert decision.total_allocation_pct == Decimal("100")

    def test_robustness_weighted_zero_robustness(self) -> None:
        """Test robustness weighted with zero total robustness."""
        policy = PortfolioPolicy()

        strategies = {
            "Strategy_A": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("0"),
            },
            "Strategy_B": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("0"),
            },
        }

        decision = policy.allocate(strategies, AllocationPolicy.ROBUSTNESS_WEIGHTED)

        # Should fall back to equal weight
        assert decision.strategy_allocations["Strategy_A"] == Decimal("50")
        assert decision.strategy_allocations["Strategy_B"] == Decimal("50")


class TestCapitalPreservingPolicy:
    """Test capital preserving allocation policy."""

    def test_capital_preserving_no_scaling_needed(self) -> None:
        """Test capital preserving when total < 100%."""
        policy = PortfolioPolicy()

        strategies = {
            "Strategy_A": {
                "allocation_pct": Decimal("40"),
                "robustness_score": Decimal("85"),
            },
            "Strategy_B": {
                "allocation_pct": Decimal("30"),
                "robustness_score": Decimal("75"),
            },
        }

        decision = policy.allocate(strategies, AllocationPolicy.CAPITAL_PRESERVING)

        # No scaling needed - use as-is
        assert decision.strategy_allocations["Strategy_A"] == Decimal("40")
        assert decision.strategy_allocations["Strategy_B"] == Decimal("30")
        assert decision.total_allocation_pct == Decimal("70")
        assert decision.scaled is False

    def test_capital_preserving_scaling_needed(self) -> None:
        """Test capital preserving when total > 100%."""
        policy = PortfolioPolicy()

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

        decision = policy.allocate(strategies, AllocationPolicy.CAPITAL_PRESERVING)

        # Total is 175%, should scale to 100%
        # A: 100/175 * 100 = 57.14%
        # B: 75/175 * 100 = 42.86%
        assert abs(decision.strategy_allocations["Strategy_A"] - Decimal("57.14")) < Decimal("0.01")
        assert abs(decision.strategy_allocations["Strategy_B"] - Decimal("42.86")) < Decimal("0.01")
        assert abs(decision.total_allocation_pct - Decimal("100")) < Decimal("0.01")
        assert decision.scaled is True

    def test_capital_preserving_exactly_100(self) -> None:
        """Test capital preserving when total = 100%."""
        policy = PortfolioPolicy()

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

        decision = policy.allocate(strategies, AllocationPolicy.CAPITAL_PRESERVING)

        # Exactly 100% - no scaling
        assert decision.strategy_allocations["Strategy_A"] == Decimal("60")
        assert decision.strategy_allocations["Strategy_B"] == Decimal("40")
        assert decision.total_allocation_pct == Decimal("100")
        assert decision.scaled is False


class TestPriorityBasedPolicy:
    """Test priority based allocation policy."""

    def test_priority_based_all_fit(self) -> None:
        """Test priority based when all requests fit."""
        policy = PortfolioPolicy()

        strategies = {
            "Strategy_A": {
                "allocation_pct": Decimal("40"),
                "robustness_score": Decimal("85"),
            },
            "Strategy_B": {
                "allocation_pct": Decimal("30"),
                "robustness_score": Decimal("75"),
            },
        }

        decision = policy.allocate(strategies, AllocationPolicy.PRIORITY_BASED)

        # All fit - use requested allocations
        assert decision.strategy_allocations["Strategy_A"] == Decimal("40")
        assert decision.strategy_allocations["Strategy_B"] == Decimal("30")
        assert decision.total_allocation_pct == Decimal("70")
        assert decision.scaled is False

    def test_priority_based_high_priority_wins(self) -> None:
        """Test priority based when capital is exhausted."""
        policy = PortfolioPolicy()

        strategies = {
            "Strategy_A": {
                "allocation_pct": Decimal("70"),
                "robustness_score": Decimal("85"),  # High priority
            },
            "Strategy_B": {
                "allocation_pct": Decimal("50"),
                "robustness_score": Decimal("75"),  # Medium priority
            },
            "Strategy_C": {
                "allocation_pct": Decimal("40"),
                "robustness_score": Decimal("65"),  # Low priority
            },
        }

        decision = policy.allocate(strategies, AllocationPolicy.PRIORITY_BASED)

        # A gets 70%, B gets 30% (partial), C gets 0%
        assert decision.strategy_allocations["Strategy_A"] == Decimal("70")
        assert decision.strategy_allocations["Strategy_B"] == Decimal("30")
        assert decision.strategy_allocations["Strategy_C"] == Decimal("0")
        assert decision.total_allocation_pct == Decimal("100")
        assert decision.scaled is True

    def test_priority_based_first_takes_all(self) -> None:
        """Test priority based when first strategy takes all capital."""
        policy = PortfolioPolicy()

        strategies = {
            "Strategy_A": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("90"),  # Highest
            },
            "Strategy_B": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("80"),
            },
            "Strategy_C": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("70"),
            },
        }

        decision = policy.allocate(strategies, AllocationPolicy.PRIORITY_BASED)

        # A takes all, B and C get nothing
        assert decision.strategy_allocations["Strategy_A"] == Decimal("100")
        assert decision.strategy_allocations["Strategy_B"] == Decimal("0")
        assert decision.strategy_allocations["Strategy_C"] == Decimal("0")
        assert decision.total_allocation_pct == Decimal("100")


class TestEmptyStrategies:
    """Test handling of empty strategy sets."""

    def test_empty_strategies_all_policies(self) -> None:
        """Test all policies with empty strategy set."""
        policy = PortfolioPolicy()

        strategies = {}

        for allocation_policy in AllocationPolicy:
            decision = policy.allocate(strategies, allocation_policy)

            assert decision.strategy_allocations == {}
            assert decision.total_allocation_pct == Decimal("0")
            assert decision.scaled is False
            assert decision.policy_used == allocation_policy.value


class TestDeterminism:
    """Test deterministic behavior."""

    def test_equal_weight_deterministic(self) -> None:
        """Test equal weight is deterministic."""
        policy1 = PortfolioPolicy()
        policy2 = PortfolioPolicy()

        strategies = {
            "Strategy_B": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("75"),
            },
            "Strategy_A": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("85"),
            },
        }

        decision1 = policy1.allocate(strategies, AllocationPolicy.EQUAL_WEIGHT)
        decision2 = policy2.allocate(strategies, AllocationPolicy.EQUAL_WEIGHT)

        assert decision1.strategy_allocations == decision2.strategy_allocations
        assert decision1.total_allocation_pct == decision2.total_allocation_pct

    def test_robustness_weighted_deterministic(self) -> None:
        """Test robustness weighted is deterministic."""
        policy1 = PortfolioPolicy()
        policy2 = PortfolioPolicy()

        strategies = {
            "Strategy_C": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("65"),
            },
            "Strategy_A": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("85"),
            },
            "Strategy_B": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("75"),
            },
        }

        decision1 = policy1.allocate(strategies, AllocationPolicy.ROBUSTNESS_WEIGHTED)
        decision2 = policy2.allocate(strategies, AllocationPolicy.ROBUSTNESS_WEIGHTED)

        assert decision1.strategy_allocations == decision2.strategy_allocations
        assert decision1.total_allocation_pct == decision2.total_allocation_pct


class TestEdgeCases:
    """Test edge cases and boundary conditions."""

    def test_single_strategy_all_policies(self) -> None:
        """Test all policies with single strategy."""
        policy = PortfolioPolicy()

        strategies = {
            "Strategy_A": {
                "allocation_pct": Decimal("75"),
                "robustness_score": Decimal("85"),
            },
        }

        for allocation_policy in AllocationPolicy:
            decision = policy.allocate(strategies, allocation_policy)

            # Single strategy should always get its full allocation
            # (or be scaled appropriately)
            assert "Strategy_A" in decision.strategy_allocations
            assert decision.total_allocation_pct <= Decimal("100")

    def test_ten_strategies(self) -> None:
        """Test with 10 strategies."""
        policy = PortfolioPolicy()

        strategies = {
            f"Strategy_{i}": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal(str(90 - i * 5)),
            }
            for i in range(10)
        }

        decision = policy.allocate(strategies, AllocationPolicy.EQUAL_WEIGHT)

        # Each should get 10%
        expected = Decimal("10")
        for strategy_id in strategies:
            assert abs(decision.strategy_allocations[strategy_id] - expected) < Decimal("0.01")
        assert abs(decision.total_allocation_pct - Decimal("100")) < Decimal("0.01")

    def test_total_never_exceeds_100(self) -> None:
        """Test that total allocation never exceeds 100%."""
        policy = PortfolioPolicy()

        strategies = {
            f"Strategy_{i}": {
                "allocation_pct": Decimal("100"),
                "robustness_score": Decimal("85"),
            }
            for i in range(20)
        }

        for allocation_policy in AllocationPolicy:
            decision = policy.allocate(strategies, allocation_policy)

            # Total must never exceed 100%
            assert decision.total_allocation_pct <= Decimal("100")

    def test_decimal_precision_maintained(self) -> None:
        """Test that Decimal precision is maintained."""
        policy = PortfolioPolicy()

        strategies = {
            "Strategy_A": {
                "allocation_pct": Decimal("75.5"),
                "robustness_score": Decimal("85.7"),
            },
            "Strategy_B": {
                "allocation_pct": Decimal("50.3"),
                "robustness_score": Decimal("72.1"),
            },
        }

        decision = policy.allocate(strategies, AllocationPolicy.ROBUSTNESS_WEIGHTED)

        # All values should be Decimal
        for allocation in decision.strategy_allocations.values():
            assert isinstance(allocation, Decimal)
        assert isinstance(decision.total_allocation_pct, Decimal)

    def test_sorted_output(self) -> None:
        """Test that strategy allocations are sorted by name."""
        policy = PortfolioPolicy()

        strategies = {
            "Strategy_C": {
                "allocation_pct": Decimal("30"),
                "robustness_score": Decimal("75"),
            },
            "Strategy_A": {
                "allocation_pct": Decimal("40"),
                "robustness_score": Decimal("85"),
            },
            "Strategy_B": {
                "allocation_pct": Decimal("20"),
                "robustness_score": Decimal("65"),
            },
        }

        decision = policy.allocate(strategies, AllocationPolicy.CAPITAL_PRESERVING)

        # Keys should be sorted
        keys = list(decision.strategy_allocations.keys())
        assert keys == sorted(keys)
