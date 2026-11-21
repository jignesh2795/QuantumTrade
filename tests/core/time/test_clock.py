"""
Unit tests for core.time.clock module.

Tests cover:
    - SystemClock UTC-aware timestamp behavior
    - SystemClock monotonicity
    - SimulatedClock initialization and time control
    - SimulatedClock invariant enforcement (UTC, monotonicity)
    - All failure modes from design specification
    - Deterministic behavior validation
"""

import time
from datetime import datetime, timedelta, timezone

import pytest

from core.time.clock import Clock, SimulatedClock, SystemClock


class TestSystemClock:
    """Test SystemClock implementation (live trading clock)."""

    def test_returns_utc_aware_datetime(self) -> None:
        """Test that SystemClock returns UTC-aware datetime."""
        clock = SystemClock()
        timestamp = clock.now()

        assert timestamp.tzinfo is not None, "Timestamp should have timezone info"
        assert timestamp.tzinfo == timezone.utc, "Timestamp should be in UTC"

    def test_returns_current_time(self) -> None:
        """Test that SystemClock returns approximately current time."""
        clock = SystemClock()

        # Get timestamp from clock
        clock_time = clock.now()

        # Get direct system time
        system_time = datetime.now(timezone.utc)

        # Should be within 1 second of each other
        difference = abs((clock_time - system_time).total_seconds())
        assert difference < 1.0, "Clock time should be close to system time"

    def test_time_advances(self) -> None:
        """Test that SystemClock time advances between calls."""
        clock = SystemClock()

        time1 = clock.now()
        time.sleep(0.01)  # Sleep 10ms
        time2 = clock.now()

        assert time2 > time1, "Time should advance between calls"

    def test_monotonicity(self) -> None:
        """Test that SystemClock is monotonic (never goes backwards)."""
        clock = SystemClock()

        timestamps = [clock.now() for _ in range(100)]

        # Verify each timestamp is >= previous
        for i in range(1, len(timestamps)):
            assert (
                timestamps[i] >= timestamps[i - 1]
            ), f"Time went backwards at index {i}"

    def test_implements_clock_interface(self) -> None:
        """Test that SystemClock properly implements Clock interface."""
        clock = SystemClock()

        assert isinstance(clock, Clock), "SystemClock should be instance of Clock"
        assert hasattr(clock, "now"), "SystemClock should have now() method"
        assert callable(clock.now), "now() should be callable"


class TestSimulatedClockInitialization:
    """Test SimulatedClock initialization and basic behavior."""

    def test_initialization_with_utc_time(self) -> None:
        """Test that SimulatedClock initializes with UTC time."""
        initial_time = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        clock = SimulatedClock(initial_time)

        assert clock.now() == initial_time, "Should return exact initial time"

    def test_reject_naive_timestamp_on_init(self) -> None:
        """Test that SimulatedClock rejects naive datetime on initialization."""
        naive_time = datetime(2024, 1, 1, 12, 0, 0)  # No tzinfo

        with pytest.raises(ValueError, match="must be UTC-aware"):
            SimulatedClock(naive_time)

    def test_reject_non_utc_timezone_on_init(self) -> None:
        """Test that SimulatedClock rejects non-UTC timezone on initialization."""
        # Create datetime with UTC+5 timezone
        non_utc_time = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone(timedelta(hours=5)))

        with pytest.raises(ValueError, match="must be in UTC timezone"):
            SimulatedClock(non_utc_time)

    def test_implements_clock_interface(self) -> None:
        """Test that SimulatedClock properly implements Clock interface."""
        initial_time = datetime(2024, 1, 1, tzinfo=timezone.utc)
        clock = SimulatedClock(initial_time)

        assert isinstance(clock, Clock), "SimulatedClock should be instance of Clock"
        assert hasattr(clock, "now"), "SimulatedClock should have now() method"
        assert callable(clock.now), "now() should be callable"


class TestSimulatedClockTimeControl:
    """Test SimulatedClock time control methods (set_time, advance)."""

    def test_time_does_not_auto_advance(self) -> None:
        """Test that SimulatedClock time does NOT auto-advance."""
        initial_time = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        clock = SimulatedClock(initial_time)

        # Call now() multiple times
        time1 = clock.now()
        time.sleep(0.01)  # Sleep to ensure system time advances
        time2 = clock.now()
        time.sleep(0.01)
        time3 = clock.now()

        # All should return identical timestamp
        assert time1 == time2 == time3, "Time should not auto-advance"
        assert time1 == initial_time, "Should still be at initial time"

    def test_set_time_updates_current_time(self) -> None:
        """Test that set_time() updates the current time."""
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))

        new_time = datetime(2024, 1, 2, 15, 30, 0, tzinfo=timezone.utc)
        clock.set_time(new_time)

        assert clock.now() == new_time, "Time should be updated to new_time"

    def test_advance_increases_time(self) -> None:
        """Test that advance() increases time by specified delta."""
        initial_time = datetime(2024, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
        clock = SimulatedClock(initial_time)

        clock.advance(timedelta(hours=2))

        expected_time = datetime(2024, 1, 1, 2, 0, 0, tzinfo=timezone.utc)
        assert clock.now() == expected_time, "Time should advance by 2 hours"

    def test_advance_multiple_times(self) -> None:
        """Test advancing time multiple times sequentially."""
        initial_time = datetime(2024, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
        clock = SimulatedClock(initial_time)

        clock.advance(timedelta(hours=1))
        clock.advance(timedelta(minutes=30))
        clock.advance(timedelta(seconds=45))

        expected_time = datetime(2024, 1, 1, 1, 30, 45, tzinfo=timezone.utc)
        assert clock.now() == expected_time, "Multiple advances should accumulate"

    def test_advance_with_zero_delta(self) -> None:
        """Test that advancing by zero is allowed."""
        initial_time = datetime(2024, 1, 1, tzinfo=timezone.utc)
        clock = SimulatedClock(initial_time)

        clock.advance(timedelta(0))

        assert clock.now() == initial_time, "Time should remain unchanged"


class TestSimulatedClockMonotonicity:
    """Test SimulatedClock monotonicity enforcement."""

    def test_reject_negative_advance(self) -> None:
        """Test that negative advance() is rejected."""
        clock = SimulatedClock(datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc))

        with pytest.raises(ValueError, match="Cannot advance time backwards"):
            clock.advance(timedelta(seconds=-100))

    def test_reject_time_going_backwards_via_set_time(self) -> None:
        """Test that set_time() rejects timestamps before current time."""
        current_time = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        clock = SimulatedClock(current_time)

        # Attempt to set time to earlier timestamp
        earlier_time = datetime(2024, 1, 1, 10, 0, 0, tzinfo=timezone.utc)

        with pytest.raises(ValueError, match="Cannot move time backwards"):
            clock.set_time(earlier_time)

    def test_allow_setting_same_time(self) -> None:
        """Test that set_time() allows setting to current time (edge case)."""
        current_time = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        clock = SimulatedClock(current_time)

        # Setting to same time should be allowed (monotonic: >=)
        clock.set_time(current_time)

        assert clock.now() == current_time, "Setting same time should be allowed"

    def test_monotonicity_after_multiple_operations(self) -> None:
        """Test monotonicity is preserved across multiple operations."""
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))

        timestamps = [clock.now()]

        # Perform various operations
        clock.advance(timedelta(hours=1))
        timestamps.append(clock.now())

        clock.set_time(datetime(2024, 1, 2, tzinfo=timezone.utc))
        timestamps.append(clock.now())

        clock.advance(timedelta(minutes=30))
        timestamps.append(clock.now())

        # Verify all timestamps are monotonically increasing
        for i in range(1, len(timestamps)):
            assert (
                timestamps[i] >= timestamps[i - 1]
            ), f"Monotonicity violated at step {i}"


class TestSimulatedClockUTCValidation:
    """Test SimulatedClock UTC timezone enforcement."""

    def test_reject_naive_timestamp_in_set_time(self) -> None:
        """Test that set_time() rejects naive datetime."""
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))

        naive_time = datetime(2024, 1, 2, 12, 0, 0)  # No tzinfo

        with pytest.raises(ValueError, match="must be UTC-aware"):
            clock.set_time(naive_time)

    def test_reject_non_utc_in_set_time(self) -> None:
        """Test that set_time() rejects non-UTC timezone."""
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))

        # Create datetime with EST (UTC-5)
        non_utc_time = datetime(
            2024, 1, 2, 12, 0, 0, tzinfo=timezone(timedelta(hours=-5))
        )

        with pytest.raises(ValueError, match="must be in UTC timezone"):
            clock.set_time(non_utc_time)

    def test_utc_validation_error_message_clarity(self) -> None:
        """Test that UTC validation errors provide helpful messages."""
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))

        # Test naive timestamp error message
        try:
            clock.set_time(datetime(2024, 1, 2))
        except ValueError as e:
            assert "UTC-aware" in str(e)
            assert "tzinfo" in str(e)
            assert "timezone.utc" in str(e)
        else:
            pytest.fail("Should have raised ValueError")


class TestSimulatedClockDeterminism:
    """Test SimulatedClock deterministic behavior."""

    def test_identical_clocks_return_identical_times(self) -> None:
        """Test that clocks with same initial time return identical values."""
        initial_time = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

        clock1 = SimulatedClock(initial_time)
        clock2 = SimulatedClock(initial_time)

        assert clock1.now() == clock2.now(), "Identical clocks should return same time"

    def test_identical_operations_produce_identical_results(self) -> None:
        """Test that identical operations produce identical results (determinism)."""
        initial_time = datetime(2024, 1, 1, tzinfo=timezone.utc)

        clock1 = SimulatedClock(initial_time)
        clock2 = SimulatedClock(initial_time)

        # Perform identical operations
        operations = [
            timedelta(hours=1),
            timedelta(minutes=30),
            timedelta(seconds=45),
        ]

        for delta in operations:
            clock1.advance(delta)
            clock2.advance(delta)

        # Both clocks should show identical time
        assert (
            clock1.now() == clock2.now()
        ), "Identical operations should produce identical results"

    def test_reproducible_sequence(self) -> None:
        """Test that time sequence is reproducible."""
        initial_time = datetime(2024, 1, 1, tzinfo=timezone.utc)

        # First run
        clock1 = SimulatedClock(initial_time)
        sequence1 = []
        for i in range(10):
            clock1.advance(timedelta(hours=i))
            sequence1.append(clock1.now())

        # Second run
        clock2 = SimulatedClock(initial_time)
        sequence2 = []
        for i in range(10):
            clock2.advance(timedelta(hours=i))
            sequence2.append(clock2.now())

        # Sequences should be identical
        assert sequence1 == sequence2, "Time sequences should be reproducible"


class TestClockIntegration:
    """Integration tests for Clock abstraction."""

    def test_clock_interface_allows_polymorphism(self) -> None:
        """Test that both implementations can be used polymorphically."""

        def get_timestamp(clock: Clock) -> datetime:
            """Function that accepts any Clock implementation."""
            return clock.now()

        # Should work with SystemClock
        system_clock = SystemClock()
        system_timestamp = get_timestamp(system_clock)
        assert isinstance(system_timestamp, datetime)
        assert system_timestamp.tzinfo == timezone.utc

        # Should work with SimulatedClock
        simulated_clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        simulated_timestamp = get_timestamp(simulated_clock)
        assert isinstance(simulated_timestamp, datetime)
        assert simulated_timestamp.tzinfo == timezone.utc

    def test_strategy_pattern_usage(self) -> None:
        """Test that Clock can be injected as dependency (strategy pattern)."""

        class TimeAwareComponent:
            """Example component that depends on Clock."""

            def __init__(self, clock: Clock) -> None:
                self.clock = clock

            def get_current_time(self) -> datetime:
                return self.clock.now()

        # With SystemClock
        component1 = TimeAwareComponent(SystemClock())
        time1 = component1.get_current_time()
        assert time1.tzinfo == timezone.utc

        # With SimulatedClock
        fixed_time = datetime(2024, 6, 15, 10, 30, 0, tzinfo=timezone.utc)
        component2 = TimeAwareComponent(SimulatedClock(fixed_time))
        time2 = component2.get_current_time()
        assert time2 == fixed_time


class TestEdgeCases:
    """Test edge cases and boundary conditions."""

    def test_advance_by_microseconds(self) -> None:
        """Test advancing by very small time delta."""
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))

        clock.advance(timedelta(microseconds=1))

        expected = datetime(2024, 1, 1, 0, 0, 0, 1, tzinfo=timezone.utc)
        assert clock.now() == expected

    def test_advance_by_large_duration(self) -> None:
        """Test advancing by very large time delta."""
        clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))

        # Advance by 10 years
        clock.advance(timedelta(days=365 * 10))

        assert clock.now().year == 2033  # 3 leap years between 2024-2033 shift expected year

    def test_leap_year_handling(self) -> None:
        """Test that datetime handles leap years correctly."""
        # 2024 is a leap year
        clock = SimulatedClock(datetime(2024, 2, 28, tzinfo=timezone.utc))

        clock.advance(timedelta(days=1))

        # Should be Feb 29 (leap day)
        assert clock.now().day == 29
        assert clock.now().month == 2

    def test_year_boundary_crossing(self) -> None:
        """Test advancing across year boundary."""
        clock = SimulatedClock(datetime(2024, 12, 31, 23, 59, 59, tzinfo=timezone.utc))

        clock.advance(timedelta(seconds=2))

        # Should be in new year
        assert clock.now().year == 2025
        assert clock.now().month == 1
        assert clock.now().day == 1
