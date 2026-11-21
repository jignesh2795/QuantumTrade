"""
ParameterGrid - Deterministic parameter combination generator.

This module provides the ParameterGrid class which generates all possible
combinations of parameters in a deterministic order.

Classes:
    ParameterGrid: Deterministic cartesian product of parameters

Architectural rationale:
    - Deterministic ordering (same input → same order)
    - No randomness
    - Efficient iteration
    - Immutable parameter space
"""

from decimal import Decimal
from itertools import product
from typing import Any, Iterator


class ParameterGrid:
    """
    Deterministic parameter combination generator.

    Generates all possible parameter combinations using cartesian product.
    Results are always in the same deterministic order.

    Example:
        >>> grid = ParameterGrid({
        ...     "lookback": [10, 20, 30],
        ...     "threshold": [Decimal("0.01"), Decimal("0.02")],
        ... })
        >>>
        >>> for params in grid:
        ...     print(params)
        {'lookback': 10, 'threshold': Decimal('0.01')}
        {'lookback': 10, 'threshold': Decimal('0.02')}
        {'lookback': 20, 'threshold': Decimal('0.01')}
        {'lookback': 20, 'threshold': Decimal('0.02')}
        {'lookback': 30, 'threshold': Decimal('0.01')}
        {'lookback': 30, 'threshold': Decimal('0.02')}
    """

    def __init__(
        self,
        parameter_space: dict[str, list[Decimal | int | float | str]],
    ):
        """
        Initialize parameter grid.

        Args:
            parameter_space: Dictionary mapping parameter names to lists of values

        Example:
            >>> grid = ParameterGrid({
            ...     "fast_period": [10, 20, 30],
            ...     "slow_period": [50, 100],
            ...     "threshold": [Decimal("0.01"), Decimal("0.02")],
            ... })
        """
        if not parameter_space:
            raise ValueError("Parameter space cannot be empty")

        # Validate all values are lists
        for key, values in parameter_space.items():
            if not isinstance(values, list):
                raise ValueError(
                    f"Parameter '{key}' must be a list, got {type(values).__name__}"
                )
            if not values:
                raise ValueError(f"Parameter '{key}' cannot have empty value list")

        self._parameter_space = parameter_space

        # Sort keys for deterministic ordering
        self._sorted_keys = sorted(parameter_space.keys())

        # Calculate total combinations
        self._total_combinations = 1
        for key in self._sorted_keys:
            self._total_combinations *= len(parameter_space[key])

    def __iter__(self) -> Iterator[dict[str, Any]]:
        """
        Iterate over all parameter combinations in deterministic order.

        Yields:
            Dictionary of parameter name to value for each combination

        Note:
            Combinations are generated in lexicographic order by sorted
            parameter names, ensuring determinism.
        """
        # Get value lists in sorted key order
        value_lists = [self._parameter_space[key] for key in self._sorted_keys]

        # Generate cartesian product
        for combination in product(*value_lists):
            # Zip keys with values
            params = dict(zip(self._sorted_keys, combination))
            yield params

    def __len__(self) -> int:
        """
        Get total number of parameter combinations.

        Returns:
            Number of combinations
        """
        return self._total_combinations

    @property
    def parameter_names(self) -> list[str]:
        """
        Get sorted list of parameter names.

        Returns:
            Sorted list of parameter names
        """
        return self._sorted_keys.copy()

    @property
    def parameter_space(self) -> dict[str, list[Any]]:
        """
        Get copy of parameter space.

        Returns:
            Dictionary mapping parameter names to value lists
        """
        return self._parameter_space.copy()
