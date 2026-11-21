"""
StrategyFactory - Abstract factory for creating parameterized strategies.

This module defines the StrategyFactory interface that implementations
must provide to create strategy instances from parameter dictionaries.

Classes:
    StrategyFactory: Abstract factory interface

Architectural rationale:
    - Dependency inversion (Optimizer depends on interface)
    - Strategy creation isolation
    - No optimizer knowledge of strategy internals
"""

from abc import ABC, abstractmethod
from typing import Any

from core.strategy.strategy import Strategy


class StrategyFactory(ABC):
    """
    Abstract factory for creating parameterized strategies.

    Implementations must provide a way to create Strategy instances
    from parameter dictionaries.

    Example:
        >>> class MySMAFactory(StrategyFactory):
        ...     def create(self, parameters: dict) -> Strategy:
        ...         return SMAStrategy(
        ...             fast_period=parameters["fast"],
        ...             slow_period=parameters["slow"],
        ...         )
        ...
        ...     def strategy_name(self) -> str:
        ...         return "SMAStrategy"
    """

    @abstractmethod
    def create(self, parameters: dict[str, Any]) -> Strategy:
        """
        Create strategy instance from parameters.

        Args:
            parameters: Dictionary of parameter names to values

        Returns:
            Strategy instance configured with parameters

        Example:
            >>> params = {"fast": 10, "slow": 20}
            >>> strategy = factory.create(params)
        """
        pass

    @abstractmethod
    def strategy_name(self) -> str:
        """
        Get name of strategy this factory creates.

        Returns:
            Strategy name

        Example:
            >>> factory.strategy_name()
            'SMAStrategy'
        """
        pass
