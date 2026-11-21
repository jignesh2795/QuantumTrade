"""
PerformanceMetrics - Pure analytics module for performance calculation.

This module provides functions to calculate industry-standard trading
performance metrics from backtest results.

Functions:
    calculate_metrics: Main entry point for metrics calculation

Architectural rationale:
    - Pure functions (no side effects)
    - Deterministic calculations
    - Decimal precision throughout
    - No external dependencies
    - Reusable for backtests, optimization, and live monitoring
"""

from decimal import Decimal
from typing import List, Tuple

from core.analytics.metrics_result import MetricsResult
from core.backtest.backtest_result import BacktestResult


def calculate_metrics(backtest_result: BacktestResult) -> MetricsResult:
    """
    Calculate comprehensive performance metrics from backtest result.

    Args:
        backtest_result: Backtest result containing equity curve and trade data

    Returns:
        MetricsResult with calculated performance metrics

    Note:
        This is a pure function with no side effects. Same input
        always produces same output (deterministic).

    Example:
        >>> result = BacktestResult(...)
        >>> metrics = calculate_metrics(result)
        >>> print(f"Sharpe: {metrics.sharpe_ratio}")
    """
    # Extract equity curve
    equity_curve = backtest_result.equity_curve

    # Calculate drawdown metrics
    max_dd_pct, max_dd_abs = _calculate_drawdown(equity_curve)

    # Extract individual trade P&Ls from equity curve changes
    trade_pnls = _extract_trade_pnls(equity_curve)

    # Calculate win/loss metrics
    win_rate, loss_rate, avg_win, avg_loss, profit_factor = _calculate_win_loss_metrics(
        trade_pnls
    )

    # Calculate Sharpe ratio
    sharpe = _calculate_sharpe_ratio(equity_curve, backtest_result.start_balance)

    return MetricsResult(
        start_balance=backtest_result.start_balance,
        end_balance=backtest_result.end_balance,
        total_pnl=backtest_result.total_pnl,
        return_pct=backtest_result.return_pct,
        max_drawdown_pct=max_dd_pct,
        max_drawdown_abs=max_dd_abs,
        win_rate_pct=win_rate,
        loss_rate_pct=loss_rate,
        avg_win=avg_win,
        avg_loss=avg_loss,
        profit_factor=profit_factor,
        sharpe_ratio=sharpe,
        trades=backtest_result.trades,
        equity_curve=backtest_result.equity_curve.copy(),
    )


def _calculate_drawdown(equity_curve: List[Decimal]) -> Tuple[Decimal, Decimal]:
    """
    Calculate maximum drawdown from equity curve.

    Args:
        equity_curve: List of equity values over time

    Returns:
        Tuple of (max_drawdown_pct, max_drawdown_abs)

    Note:
        Drawdown is calculated as the maximum peak-to-trough decline.
        Returns (0, 0) if equity curve is empty or always increasing.
    """
    if not equity_curve:
        return Decimal("0"), Decimal("0")

    max_drawdown_pct = Decimal("0")
    max_drawdown_abs = Decimal("0")
    running_peak = equity_curve[0]

    for equity in equity_curve:
        # Update peak
        if equity > running_peak:
            running_peak = equity

        # Calculate drawdown from peak
        drawdown_abs = running_peak - equity

        if drawdown_abs > max_drawdown_abs:
            max_drawdown_abs = drawdown_abs

            # Calculate percentage drawdown (avoid division by zero)
            if running_peak > 0:
                max_drawdown_pct = (drawdown_abs / running_peak) * Decimal("100")

    return max_drawdown_pct, max_drawdown_abs


def _extract_trade_pnls(equity_curve: List[Decimal]) -> List[Decimal]:
    """
    Extract individual trade P&Ls from equity curve changes.

    Args:
        equity_curve: List of equity values over time

    Returns:
        List of P&L changes (positive for wins, negative for losses)

    Note:
        This assumes each change in equity represents a completed trade.
        Zero changes are filtered out.
    """
    if len(equity_curve) < 2:
        return []

    trade_pnls = []
    for i in range(1, len(equity_curve)):
        pnl = equity_curve[i] - equity_curve[i - 1]
        # Only include non-zero changes (actual trades)
        if pnl != 0:
            trade_pnls.append(pnl)

    return trade_pnls


def _calculate_win_loss_metrics(
    trade_pnls: List[Decimal],
) -> Tuple[Decimal, Decimal, Decimal, Decimal, Decimal]:
    """
    Calculate win/loss statistics from trade P&Ls.

    Args:
        trade_pnls: List of individual trade P&Ls

    Returns:
        Tuple of (win_rate_pct, loss_rate_pct, avg_win, avg_loss, profit_factor)

    Note:
        Returns zeros if no trades or insufficient data.
    """
    if not trade_pnls:
        return (
            Decimal("0"),
            Decimal("0"),
            Decimal("0"),
            Decimal("0"),
            Decimal("0"),
        )

    # Separate wins and losses
    wins = [pnl for pnl in trade_pnls if pnl > 0]
    losses = [abs(pnl) for pnl in trade_pnls if pnl < 0]

    num_wins = len(wins)
    num_losses = len(losses)
    total_trades = len(trade_pnls)

    # Calculate win/loss rates
    if total_trades > 0:
        win_rate_pct = (Decimal(num_wins) / Decimal(total_trades)) * Decimal("100")
        loss_rate_pct = (Decimal(num_losses) / Decimal(total_trades)) * Decimal("100")
    else:
        win_rate_pct = Decimal("0")
        loss_rate_pct = Decimal("0")

    # Calculate average win
    if num_wins > 0:
        avg_win = sum(wins, Decimal("0")) / Decimal(num_wins)
    else:
        avg_win = Decimal("0")

    # Calculate average loss
    if num_losses > 0:
        avg_loss = sum(losses, Decimal("0")) / Decimal(num_losses)
    else:
        avg_loss = Decimal("0")

    # Calculate profit factor
    total_wins = sum(wins, Decimal("0"))
    total_losses = sum(losses, Decimal("0"))

    if total_losses > 0:
        profit_factor = total_wins / total_losses
    else:
        # No losses - undefined profit factor, use large number
        profit_factor = Decimal("999.99") if total_wins > 0 else Decimal("0")

    return win_rate_pct, loss_rate_pct, avg_win, avg_loss, profit_factor


def _calculate_sharpe_ratio(
    equity_curve: List[Decimal], start_balance: Decimal
) -> Decimal | None:
    """
    Calculate annualized Sharpe ratio from equity curve.

    Args:
        equity_curve: List of equity values over time
        start_balance: Initial balance for return calculation

    Returns:
        Annualized Sharpe ratio, or None if insufficient data

    Note:
        Assumes risk-free rate of 0 for simplicity.
        Returns None if fewer than 2 data points or zero standard deviation.
        Annualization factor assumes daily data (sqrt(252)).
    """
    if len(equity_curve) < 2 or start_balance == 0:
        return None

    # Calculate returns
    returns = []
    for i in range(1, len(equity_curve)):
        if equity_curve[i - 1] > 0:
            ret = (equity_curve[i] - equity_curve[i - 1]) / equity_curve[i - 1]
            returns.append(ret)

    if len(returns) < 2:
        return None

    # Calculate mean return
    mean_return = sum(returns, Decimal("0")) / Decimal(len(returns))

    # Calculate standard deviation
    variance = sum(
        (r - mean_return) ** 2 for r in returns
    ) / Decimal(len(returns))

    # Avoid division by zero
    if variance <= 0:
        return None

    std_dev = variance.sqrt()

    if std_dev == 0:
        return None

    # Calculate Sharpe ratio (assuming risk-free rate = 0)
    sharpe = mean_return / std_dev

    # Annualize (assuming daily data)
    annualization_factor = Decimal("252").sqrt()
    annualized_sharpe = sharpe * annualization_factor

    return annualized_sharpe
