"""
OrderState - Enumeration of valid order states.

This module defines all possible states an order can be in during its lifecycle.

Enums:
    OrderState: Valid order states

State descriptions:
    NEW: Order created but not yet validated
    APPROVED: Passed risk checks, ready for submission
    REJECTED: Failed validation or risk checks
    SUBMITTED: Sent to exchange/execution system
    PARTIALLY_FILLED: Some quantity filled, order still open
    FILLED: Entire quantity filled
    CANCELLED: Order cancelled (by user or system)
    FAILED: Execution failed (technical/exchange error)
"""

from enum import Enum, auto


class OrderState(Enum):
    """
    Valid states for an order during its lifecycle.

    State transitions are enforced by OrderLifecycle.
    """

    NEW = auto()
    APPROVED = auto()
    REJECTED = auto()
    SUBMITTED = auto()
    PARTIALLY_FILLED = auto()
    FILLED = auto()
    CANCELLED = auto()
    FAILED = auto()
