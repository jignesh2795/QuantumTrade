"""
MetricsResult - Immutable performance metrics summary.

This module defines the MetricsResult dataclass which contains
calculated performance metrics from a backtest or trading session.

Classes:
    MetricsResult: Immutable metrics summary

Architectural rationale:
    - Immutable results
    - Complete metrics snapshot
    - No calculation logic (pure data)
    - Reusable for analysis and comparison
"""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class MetricsResult:
    """
    Immutable performance metrics summary.

    Contains industry-standard performance metrics calculated from
    backtest or live trading results.

    Attributes:
        start_balance: Initial capital
        end_balance: Final capital
        total_pnl: Total profit/loss
        return_pct: Return percentage
        max_drawdown_pct: Maximum percentage drawdown from peak
        max_drawdown_abs: Maximum absolute drawdown from peak
        win_rate_pct: Percentage of winning trades
        loss_rate_pct: Percentage of losing trades
        avg_win: Average profit of winning trades
        avg_loss: Average loss of losing trades
        profit_factor: Ratio of gross profits to gross losses
        sharpe_ratio: Risk-adjusted return (annualized)
        trades: Total number of trades
        equity_curve: Balance at each time point

    Note:
        Some metrics may be None if insufficient data is available
        for calculation (e.g., Sharpe ratio with < 2 data points).

    Example:
        >>> metrics = MetricsResult(
        ...     start_balance=Decimal("10000"),
        ...     end_balance=Decimal("12000"),
        ...     total_pnl=Decimal("2000"),
        ...     return_pct=Decimal("20.0"),
        ...     max_drawdown_pct=Decimal("5.5"),
        ...     max_drawdown_abs=Decimal("550"),
        ...     win_rate_pct=Decimal("60.0"),
        ...     loss_rate_pct=Decimal("40.0"),
        ...     avg_win=Decimal("150"),
        ...     avg_loss=Decimal("100"),
        ...     profit_factor=Decimal("2.25"),
        ...     sharpe_ratio=Decimal("1.85"),
        ...     trades=20,
        ...     equity_curve=[...],
        ... )
    """

    start_balance: Decimal
    end_balance: Decimal
    total_pnl: Decimal
    return_pct: Decimal
    max_drawdown_pct: Decimal
    max_drawdown_abs: Decimal
    win_rate_pct: Decimal
    loss_rate_pct: Decimal
    avg_win: Decimal
    avg_loss: Decimal
    profit_factor: Decimal
    sharpe_ratio: Decimal | None
    trades: int
    equity_curve: list[Decimal]
