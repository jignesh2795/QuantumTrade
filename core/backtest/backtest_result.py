"""
BacktestResult - Immutable backtest performance summary.

This module defines the BacktestResult dataclass which contains
the final results and metrics from a backtest run.

Classes:
    BacktestResult: Immutable backtest results

Architectural rationale:
    - Immutable results
    - Complete performance snapshot
    - No calculation logic (pure data)
"""

from dataclasses import dataclass
from decimal import Decimal

from core.position.position import Position
from core.wallet.wallet import Wallet


@dataclass(frozen=True)
class BacktestResult:
    """
    Immutable backtest performance summary.

    Contains all metrics and final state from a backtest run.

    Attributes:
        start_balance: Initial wallet balance
        end_balance: Final wallet balance
        total_pnl: Total profit/loss (end_balance - start_balance)
        return_pct: Return percentage ((total_pnl / start_balance) * 100)
        trades: Number of filled orders
        equity_curve: Balance + unrealized PnL at each snapshot
        positions: Final positions by symbol
        wallet: Final wallet state

    Example:
        >>> result = BacktestResult(
        ...     start_balance=Decimal("10000"),
        ...     end_balance=Decimal("11000"),
        ...     total_pnl=Decimal("1000"),
        ...     return_pct=Decimal("10.0"),
        ...     trades=5,
        ...     equity_curve=[...],
        ...     positions={},
        ...     wallet=final_wallet,
        ... )
    """

    start_balance: Decimal
    end_balance: Decimal
    total_pnl: Decimal
    return_pct: Decimal
    trades: int
    equity_curve: list[Decimal]
    positions: dict[str, Position]
    wallet: Wallet
