"""
Strategy - Abstract base class for trading strategies.

This module defines the Strategy interface that all trading strategies
must implement.

Classes:
    Strategy: Abstract strategy interface

Architectural rationale:
    - Dependency inversion (BacktestRunner depends on interface)
    - Strategy isolation
    - Testability
"""

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult

if TYPE_CHECKING:
    from core.position.position import Position


class Strategy(ABC):
    """
    Abstract base class for trading strategies.

    All trading strategies must inherit from this class and implement
    the evaluate method.

    Example:
        >>> class MyStrategy(Strategy):
        ...     def evaluate(self, snapshot: MarketSnapshot) -> StrategyResult:
        ...         # Strategy logic here
        ...         return StrategyResult(intents=[])
    """

    @abstractmethod
    def evaluate(
        self,
        snapshot: MarketSnapshot,
        positions: "dict[str, Position] | None" = None,
    ) -> StrategyResult:
        """
        Evaluate market snapshot and produce trading decision.

        Args:
            snapshot:  Current market state
            positions: Current open positions by symbol (optional).
                       When provided, strategies should use this as the
                       source of truth for position state rather than
                       maintaining their own internal tracking.

        Returns:
            StrategyResult containing zero or more TradeIntents

        Note:
            This method is called for each market snapshot during backtesting
            or live trading. It should be deterministic for reproducibility.
        """
        pass
