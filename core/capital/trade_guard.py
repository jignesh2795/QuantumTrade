"""
Trade Guard - Pure guard function for trade approval.

This module provides a simple guard function that can be used by
OrderManager or StrategyRouter to check if a trade is allowed.

Functions:
    is_trade_allowed: Check if trade is permitted for strategy

Architectural rationale:
    - Pure function (no side effects)
    - Simple boolean check
    - Integration point for capital management
"""

from core.capital.capital_manager import CapitalManager


def is_trade_allowed(
    strategy_id: str,
    capital_manager: CapitalManager,
) -> bool:
    """
    Check if trade is allowed for strategy.

    Returns False if:
    - Strategy is killed
    - Allocation is 0%
    - Strategy not approved

    Args:
        strategy_id: Strategy identifier
        capital_manager: Capital manager instance

    Returns:
        True if trade is permitted, False otherwise

    Note:
        This is a pure function that queries capital manager state
        but does not mutate anything.

    Example:
        >>> manager = CapitalManager(...)
        >>>
        >>> if is_trade_allowed("SMA_Strategy", manager):
        ...     # Process trade
        ...     order_manager.process_intent(intent, ...)
        >>> else:
        ...     # Reject trade
        ...     print("Trade rejected - strategy not approved")
    """
    # Check if strategy is approved
    if not capital_manager.is_strategy_approved(strategy_id):
        return False

    # Check if allocation is non-zero
    allocation = capital_manager.get_allocation(strategy_id)
    if allocation == 0:
        return False

    return True
