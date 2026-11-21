"""
Clock abstraction for deterministic time handling.

This module provides a uniform interface for obtaining timestamps in both
live trading and backtesting modes. By injecting different clock implementations,
the system achieves determinism without mode-specific conditionals.

Classes:
    Clock: Abstract base class defining the clock interface
    SystemClock: Real-time clock for live trading
    SimulatedClock: Controllable clock for backtesting

Architectural rationale:
    - Enables reproducible backtests (same inputs → same outputs)
    - Allows fast-forward simulation
    - Preserves architectural purity (strategies don't know mode)
    - Makes all timestamp-dependent code testable
"""

from abc import ABC, abstractmethod
from datetime import datetime, timedelta, timezone


class Clock(ABC):
    """
    Abstract base class for time sources.

    All clocks must provide a `now()` method that returns UTC-aware timestamps.
    This enables dependency injection and deterministic testing.

    Invariants:
        - All timestamps must be UTC-aware (tzinfo=timezone.utc)
        - Time must be monotonic (never goes backwards)
        - Return type must always be datetime.datetime
    """

    @abstractmethod
    def now(self) -> datetime:
        """
        Get the current timestamp.

        Returns:
            datetime: Current time as UTC-aware datetime

        Invariants:
            - Result must have tzinfo=timezone.utc
            - Result must be >= previous call (monotonic)
        """
        pass


class SystemClock(Clock):
    """
    Real-time clock using system time.

    Delegates to datetime.now(timezone.utc) to get the current system time.
    Used in live trading mode.

    Example:
        >>> clock = SystemClock()
        >>> timestamp = clock.now()
        >>> assert timestamp.tzinfo == timezone.utc
    """

    def now(self) -> datetime:
        """
        Get current system time.

        Returns:
            datetime: Current system time in UTC

        Implementation:
            Delegates to datetime.now(timezone.utc)
        """
        return datetime.now(timezone.utc)


class SimulatedClock(Clock):
    """
    Simulated clock with explicit time control.

    Maintains an internal timestamp that only advances when explicitly
    commanded via set_time() or advance(). Used in backtesting mode.

    This enables:
        - Deterministic backtests (reproducible results)
        - Fast-forward simulation (years in seconds)
        - Full control over time progression

    Attributes:
        _current_time: Internal timestamp (UTC-aware)

    Invariants:
        - _current_time must always be UTC-aware
        - Time must be monotonic (can only move forward)
        - Multiple calls to now() return identical value until advanced

    Example:
        >>> clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
        >>> t1 = clock.now()
        >>> t2 = clock.now()
        >>> assert t1 == t2  # Time doesn't auto-advance
        >>> clock.advance(timedelta(hours=1))
        >>> t3 = clock.now()
        >>> assert t3 == t1 + timedelta(hours=1)
    """

    def __init__(self, initial_time: datetime) -> None:
        """
        Initialize simulated clock with a starting time.

        Args:
            initial_time: Starting timestamp (must be UTC-aware)

        Raises:
            ValueError: If initial_time is not UTC-aware
        """
        self._validate_utc_timezone(initial_time)
        self._current_time = initial_time

    def now(self) -> datetime:
        """
        Get current simulated time.

        Returns:
            datetime: Current simulated time (UTC-aware)

        Note:
            Time does NOT auto-advance. Multiple calls return the same value
            until set_time() or advance() is called.
        """
        return self._current_time

    def set_time(self, timestamp: datetime) -> None:
        """
        Set the simulated time to a specific value.

        Args:
            timestamp: New time to set (must be UTC-aware)

        Raises:
            ValueError: If timestamp is not UTC-aware
            ValueError: If timestamp is before current time (violates monotonicity)

        Invariants enforced:
            - timestamp must be UTC-aware
            - timestamp must be >= current time (monotonic)
        """
        self._validate_utc_timezone(timestamp)
        self._validate_monotonicity(timestamp)
        self._current_time = timestamp

    def advance(self, delta: timedelta) -> None:
        """
        Advance simulated time by a specific duration.

        Args:
            delta: Amount of time to advance (must be non-negative)

        Raises:
            ValueError: If delta is negative (time cannot go backwards)

        Example:
            >>> clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
            >>> clock.advance(timedelta(hours=2))
            >>> assert clock.now() == datetime(2024, 1, 1, 2, tzinfo=timezone.utc)
        """
        if delta < timedelta(0):
            raise ValueError(
                f"Cannot advance time backwards. delta must be >= 0, got: {delta}"
            )

        self._current_time = self._current_time + delta

    def _validate_utc_timezone(self, timestamp: datetime) -> None:
        """
        Validate that a timestamp is UTC-aware.

        Args:
            timestamp: Timestamp to validate

        Raises:
            ValueError: If timestamp is naive (no tzinfo)
            ValueError: If timestamp has non-UTC timezone

        Rationale:
            Master Architecture v3.0 Section 10 mandates UTC-only timestamps.
            This prevents timezone conversion bugs and ensures database consistency.
        """
        if timestamp.tzinfo is None:
            raise ValueError(
                f"Timestamp must be UTC-aware (have tzinfo). "
                f"Got naive datetime: {timestamp}. "
                f"Use: datetime(..., tzinfo=timezone.utc)"
            )

        # Check if timezone is UTC (offset must be zero)
        if timestamp.tzinfo.utcoffset(timestamp) != timedelta(0):
            raise ValueError(
                f"Timestamp must be in UTC timezone. "
                f"Got timezone with offset: {timestamp.tzinfo.utcoffset(timestamp)}. "
                f"Use: datetime(..., tzinfo=timezone.utc)"
            )

    def _validate_monotonicity(self, new_time: datetime) -> None:
        """
        Validate that new time doesn't go backwards.

        Args:
            new_time: Proposed new timestamp

        Raises:
            ValueError: If new_time < current_time (violates monotonicity)

        Rationale:
            Time going backwards breaks event ordering and causes state corruption.
            This is a critical invariant that must never be violated.
        """
        if new_time < self._current_time:
            raise ValueError(
                f"Cannot move time backwards (violates monotonicity). "
                f"Current time: {self._current_time}, "
                f"Attempted new time: {new_time}"
            )
