"""
Unit tests for core.analytics.performance_metrics module.

Tests cover:
    - Basic metrics passthrough
    - Drawdown calculation (peak-to-trough)
    - Win/loss rate calculation
    - Average win/loss calculation
    - Profit factor calculation
    - Sharpe ratio calculation
    - Edge cases (empty data, no trades, zero variance)
    - Deterministic behavior
"""

from decimal import Decimal

from core.analytics.performance_metrics import (
    calculate_metrics,
    _calculate_drawdown,
    _calculate_sharpe_ratio,
    _calculate_win_loss_metrics,
    _extract_trade_pnls,
)
from core.backtest.backtest_result import BacktestResult
from core.position.position import Position
from core.wallet.wallet import Wallet


class TestBasicMetrics:
    """Test basic metrics passthrough from BacktestResult."""

    def test_passthrough_from_backtest_result(self) -> None:
        """Test that basic metrics are passed through correctly."""
        # Create simple backtest result
        equity_curve = [
            Decimal("10000"),
            Decimal("10100"),
            Decimal("10200"),
        ]

        wallet = Wallet(balance=Decimal("10200"))
        result = BacktestResult(
            start_balance=Decimal("10000"),
            end_balance=Decimal("10200"),
            total_pnl=Decimal("200"),
            return_pct=Decimal("2.0"),
            trades=2,
            equity_curve=equity_curve,
            positions={},
            wallet=wallet,
        )

        # Calculate metrics
        metrics = calculate_metrics(result)

        # Verify passthrough
        assert metrics.start_balance == Decimal("10000")
        assert metrics.end_balance == Decimal("10200")
        assert metrics.total_pnl == Decimal("200")
        assert metrics.return_pct == Decimal("2.0")
        assert metrics.trades == 2
        assert metrics.equity_curve == equity_curve


class TestDrawdownCalculation:
    """Test maximum drawdown calculation."""

    def test_drawdown_with_decline(self) -> None:
        """Test drawdown calculation with actual decline."""
        # Equity goes up then down
        equity_curve = [
            Decimal("10000"),
            Decimal("12000"),  # Peak
            Decimal("11000"),  # Drawdown of 1000 (8.33%)
            Decimal("10500"),  # Drawdown of 1500 (12.5%)
        ]

        max_dd_pct, max_dd_abs = _calculate_drawdown(equity_curve)

        # Max drawdown is 1500 from peak of 12000 = 12.5%
        assert max_dd_abs == Decimal("1500")
        assert max_dd_pct == Decimal("12.5")

    def test_drawdown_always_increasing(self) -> None:
        """Test drawdown when equity always increases."""
        equity_curve = [
            Decimal("10000"),
            Decimal("11000"),
            Decimal("12000"),
            Decimal("13000"),
        ]

        max_dd_pct, max_dd_abs = _calculate_drawdown(equity_curve)

        # No drawdown
        assert max_dd_abs == Decimal("0")
        assert max_dd_pct == Decimal("0")

    def test_drawdown_multiple_peaks(self) -> None:
        """Test drawdown with multiple peaks."""
        equity_curve = [
            Decimal("10000"),
            Decimal("12000"),  # First peak
            Decimal("11000"),  # Drawdown 1000 (8.33%)
            Decimal("13000"),  # New peak
            Decimal("10000"),  # Drawdown 3000 (23.08%)
        ]

        max_dd_pct, max_dd_abs = _calculate_drawdown(equity_curve)

        # Max drawdown is 3000 from peak of 13000 = 23.08%
        assert max_dd_abs == Decimal("3000")
        # 3000 / 13000 * 100 = 23.076923...
        expected_pct = (Decimal("3000") / Decimal("13000")) * Decimal("100")
        assert abs(max_dd_pct - expected_pct) < Decimal("0.01")

    def test_drawdown_empty_curve(self) -> None:
        """Test drawdown with empty equity curve."""
        max_dd_pct, max_dd_abs = _calculate_drawdown([])

        assert max_dd_abs == Decimal("0")
        assert max_dd_pct == Decimal("0")


class TestTradePnLExtraction:
    """Test extraction of trade P&Ls from equity curve."""

    def test_extract_pnls_from_changes(self) -> None:
        """Test extraction of P&Ls from equity changes."""
        equity_curve = [
            Decimal("10000"),
            Decimal("10100"),  # +100
            Decimal("10050"),  # -50
            Decimal("10200"),  # +150
        ]

        pnls = _extract_trade_pnls(equity_curve)

        assert len(pnls) == 3
        assert pnls[0] == Decimal("100")
        assert pnls[1] == Decimal("-50")
        assert pnls[2] == Decimal("150")

    def test_extract_pnls_no_changes(self) -> None:
        """Test extraction when no trades (flat equity)."""
        equity_curve = [
            Decimal("10000"),
            Decimal("10000"),
            Decimal("10000"),
        ]

        pnls = _extract_trade_pnls(equity_curve)

        # Zero changes filtered out
        assert len(pnls) == 0

    def test_extract_pnls_single_point(self) -> None:
        """Test extraction with single data point."""
        equity_curve = [Decimal("10000")]

        pnls = _extract_trade_pnls(equity_curve)

        assert len(pnls) == 0


class TestWinLossMetrics:
    """Test win/loss statistics calculation."""

    def test_win_loss_with_mixed_trades(self) -> None:
        """Test win/loss calculation with wins and losses."""
        # 3 wins (+100, +200, +50) and 2 losses (-50, -100)
        trade_pnls = [
            Decimal("100"),
            Decimal("-50"),
            Decimal("200"),
            Decimal("-100"),
            Decimal("50"),
        ]

        win_rate, loss_rate, avg_win, avg_loss, profit_factor = (
            _calculate_win_loss_metrics(trade_pnls)
        )

        # Win rate: 3/5 = 60%
        assert win_rate == Decimal("60.0")
        # Loss rate: 2/5 = 40%
        assert loss_rate == Decimal("40.0")
        # Avg win: (100 + 200 + 50) / 3 = 116.67
        assert abs(avg_win - Decimal("116.666666666666666666666666667")) < Decimal(
            "0.01"
        )
        # Avg loss: (50 + 100) / 2 = 75
        assert avg_loss == Decimal("75")
        # Profit factor: 350 / 150 = 2.33
        assert abs(profit_factor - Decimal("2.333333333333333333333333333")) < Decimal(
            "0.01"
        )

    def test_win_loss_all_wins(self) -> None:
        """Test win/loss with only winning trades."""
        trade_pnls = [
            Decimal("100"),
            Decimal("200"),
            Decimal("150"),
        ]

        win_rate, loss_rate, avg_win, avg_loss, profit_factor = (
            _calculate_win_loss_metrics(trade_pnls)
        )

        assert win_rate == Decimal("100.0")
        assert loss_rate == Decimal("0")
        assert avg_win == Decimal("150")  # (100 + 200 + 150) / 3
        assert avg_loss == Decimal("0")
        assert profit_factor == Decimal("999.99")  # Special case: no losses

    def test_win_loss_all_losses(self) -> None:
        """Test win/loss with only losing trades."""
        trade_pnls = [
            Decimal("-100"),
            Decimal("-200"),
            Decimal("-50"),
        ]

        win_rate, loss_rate, avg_win, avg_loss, profit_factor = (
            _calculate_win_loss_metrics(trade_pnls)
        )

        assert win_rate == Decimal("0")
        assert loss_rate == Decimal("100.0")
        assert avg_win == Decimal("0")
        assert avg_loss == Decimal("116.6666666666666666666666667")
        assert profit_factor == Decimal("0")

    def test_win_loss_no_trades(self) -> None:
        """Test win/loss with no trades."""
        win_rate, loss_rate, avg_win, avg_loss, profit_factor = (
            _calculate_win_loss_metrics([])
        )

        assert win_rate == Decimal("0")
        assert loss_rate == Decimal("0")
        assert avg_win == Decimal("0")
        assert avg_loss == Decimal("0")
        assert profit_factor == Decimal("0")


class TestSharpeRatio:
    """Test Sharpe ratio calculation."""

    def test_sharpe_ratio_positive_returns(self) -> None:
        """Test Sharpe ratio with positive returns."""
        # Equity increasing consistently
        equity_curve = [
            Decimal("10000"),
            Decimal("10100"),
            Decimal("10200"),
            Decimal("10300"),
            Decimal("10400"),
        ]

        sharpe = _calculate_sharpe_ratio(equity_curve, Decimal("10000"))

        # Should have positive Sharpe ratio
        assert sharpe is not None
        assert sharpe > 0

    def test_sharpe_ratio_volatile_returns(self) -> None:
        """Test Sharpe ratio with volatile returns."""
        # Equity fluctuating
        equity_curve = [
            Decimal("10000"),
            Decimal("10500"),
            Decimal("10200"),
            Decimal("10800"),
            Decimal("10400"),
        ]

        sharpe = _calculate_sharpe_ratio(equity_curve, Decimal("10000"))

        # Should calculate despite volatility
        assert sharpe is not None

    def test_sharpe_ratio_insufficient_data(self) -> None:
        """Test Sharpe ratio with insufficient data points."""
        equity_curve = [Decimal("10000")]

        sharpe = _calculate_sharpe_ratio(equity_curve, Decimal("10000"))

        assert sharpe is None

    def test_sharpe_ratio_zero_variance(self) -> None:
        """Test Sharpe ratio with zero variance (flat returns)."""
        # All returns are zero
        equity_curve = [
            Decimal("10000"),
            Decimal("10000"),
            Decimal("10000"),
        ]

        sharpe = _calculate_sharpe_ratio(equity_curve, Decimal("10000"))

        # Cannot calculate with zero std dev
        assert sharpe is None

    def test_sharpe_ratio_zero_start_balance(self) -> None:
        """Test Sharpe ratio with zero start balance."""
        equity_curve = [
            Decimal("0"),
            Decimal("100"),
            Decimal("200"),
        ]

        sharpe = _calculate_sharpe_ratio(equity_curve, Decimal("0"))

        assert sharpe is None


class TestIntegratedMetrics:
    """Test integrated metrics calculation."""

    def test_profitable_backtest_metrics(self) -> None:
        """Test metrics for profitable backtest."""
        # Profitable equity curve with drawdown
        equity_curve = [
            Decimal("10000"),
            Decimal("10500"),  # +500
            Decimal("10200"),  # -300 (drawdown)
            Decimal("11000"),  # +800
            Decimal("11500"),  # +500
        ]

        wallet = Wallet(balance=Decimal("11500"))
        result = BacktestResult(
            start_balance=Decimal("10000"),
            end_balance=Decimal("11500"),
            total_pnl=Decimal("1500"),
            return_pct=Decimal("15.0"),
            trades=4,
            equity_curve=equity_curve,
            positions={},
            wallet=wallet,
        )

        metrics = calculate_metrics(result)

        # Basic metrics
        assert metrics.start_balance == Decimal("10000")
        assert metrics.end_balance == Decimal("11500")
        assert metrics.total_pnl == Decimal("1500")
        assert metrics.return_pct == Decimal("15.0")
        assert metrics.trades == 4

        # Drawdown: from 10500 to 10200 = 300 (2.86%)
        assert metrics.max_drawdown_abs == Decimal("300")
        expected_dd_pct = (Decimal("300") / Decimal("10500")) * Decimal("100")
        assert abs(metrics.max_drawdown_pct - expected_dd_pct) < Decimal("0.01")

        # Win/loss metrics: 3 wins, 1 loss
        assert metrics.win_rate_pct == Decimal("75.0")
        assert metrics.loss_rate_pct == Decimal("25.0")

        # Sharpe should be positive
        assert metrics.sharpe_ratio is not None
        assert metrics.sharpe_ratio > 0

    def test_losing_backtest_metrics(self) -> None:
        """Test metrics for losing backtest."""
        equity_curve = [
            Decimal("10000"),
            Decimal("9500"),   # -500
            Decimal("9000"),   # -500
            Decimal("8500"),   # -500
        ]

        wallet = Wallet(balance=Decimal("8500"))
        result = BacktestResult(
            start_balance=Decimal("10000"),
            end_balance=Decimal("8500"),
            total_pnl=Decimal("-1500"),
            return_pct=Decimal("-15.0"),
            trades=3,
            equity_curve=equity_curve,
            positions={},
            wallet=wallet,
        )

        metrics = calculate_metrics(result)

        # Total loss
        assert metrics.total_pnl == Decimal("-1500")
        assert metrics.return_pct == Decimal("-15.0")

        # All losses
        assert metrics.win_rate_pct == Decimal("0")
        assert metrics.loss_rate_pct == Decimal("100.0")

        # Large drawdown
        assert metrics.max_drawdown_abs == Decimal("1500")
        assert metrics.max_drawdown_pct == Decimal("15.0")

    def test_flat_backtest_metrics(self) -> None:
        """Test metrics for flat (no trade) backtest."""
        equity_curve = [
            Decimal("10000"),
            Decimal("10000"),
            Decimal("10000"),
        ]

        wallet = Wallet(balance=Decimal("10000"))
        result = BacktestResult(
            start_balance=Decimal("10000"),
            end_balance=Decimal("10000"),
            total_pnl=Decimal("0"),
            return_pct=Decimal("0"),
            trades=0,
            equity_curve=equity_curve,
            positions={},
            wallet=wallet,
        )

        metrics = calculate_metrics(result)

        # No change
        assert metrics.total_pnl == Decimal("0")
        assert metrics.return_pct == Decimal("0")

        # No drawdown
        assert metrics.max_drawdown_abs == Decimal("0")
        assert metrics.max_drawdown_pct == Decimal("0")

        # No trades
        assert metrics.win_rate_pct == Decimal("0")
        assert metrics.loss_rate_pct == Decimal("0")
        assert metrics.avg_win == Decimal("0")
        assert metrics.avg_loss == Decimal("0")

        # Cannot calculate Sharpe with flat returns
        assert metrics.sharpe_ratio is None


class TestDeterminism:
    """Test deterministic behavior of metrics calculation."""

    def test_deterministic_calculation(self) -> None:
        """Test that same input produces same output."""
        equity_curve = [
            Decimal("10000"),
            Decimal("10500"),
            Decimal("10200"),
            Decimal("11000"),
        ]

        wallet = Wallet(balance=Decimal("11000"))
        result = BacktestResult(
            start_balance=Decimal("10000"),
            end_balance=Decimal("11000"),
            total_pnl=Decimal("1000"),
            return_pct=Decimal("10.0"),
            trades=3,
            equity_curve=equity_curve,
            positions={},
            wallet=wallet,
        )

        # Calculate twice
        metrics1 = calculate_metrics(result)
        metrics2 = calculate_metrics(result)

        # Verify identical results
        assert metrics1.start_balance == metrics2.start_balance
        assert metrics1.end_balance == metrics2.end_balance
        assert metrics1.total_pnl == metrics2.total_pnl
        assert metrics1.return_pct == metrics2.return_pct
        assert metrics1.max_drawdown_pct == metrics2.max_drawdown_pct
        assert metrics1.max_drawdown_abs == metrics2.max_drawdown_abs
        assert metrics1.win_rate_pct == metrics2.win_rate_pct
        assert metrics1.loss_rate_pct == metrics2.loss_rate_pct
        assert metrics1.avg_win == metrics2.avg_win
        assert metrics1.avg_loss == metrics2.avg_loss
        assert metrics1.profit_factor == metrics2.profit_factor
        assert metrics1.sharpe_ratio == metrics2.sharpe_ratio
        assert metrics1.trades == metrics2.trades


class TestEdgeCases:
    """Test edge cases and boundary conditions."""

    def test_single_snapshot_equity_curve(self) -> None:
        """Test with single point in equity curve."""
        equity_curve = [Decimal("10000")]

        wallet = Wallet(balance=Decimal("10000"))
        result = BacktestResult(
            start_balance=Decimal("10000"),
            end_balance=Decimal("10000"),
            total_pnl=Decimal("0"),
            return_pct=Decimal("0"),
            trades=0,
            equity_curve=equity_curve,
            positions={},
            wallet=wallet,
        )

        metrics = calculate_metrics(result)

        # Should handle gracefully
        assert metrics.max_drawdown_abs == Decimal("0")
        assert metrics.sharpe_ratio is None

    def test_very_large_numbers(self) -> None:
        """Test with very large equity values."""
        equity_curve = [
            Decimal("1000000"),
            Decimal("1500000"),
            Decimal("2000000"),
        ]

        wallet = Wallet(balance=Decimal("2000000"))
        result = BacktestResult(
            start_balance=Decimal("1000000"),
            end_balance=Decimal("2000000"),
            total_pnl=Decimal("1000000"),
            return_pct=Decimal("100.0"),
            trades=2,
            equity_curve=equity_curve,
            positions={},
            wallet=wallet,
        )

        metrics = calculate_metrics(result)

        # Should calculate correctly with large numbers
        assert metrics.total_pnl == Decimal("1000000")
        assert metrics.return_pct == Decimal("100.0")

    def test_very_small_changes(self) -> None:
        """Test with very small equity changes."""
        equity_curve = [
            Decimal("10000.00"),
            Decimal("10000.01"),
            Decimal("10000.02"),
        ]

        wallet = Wallet(balance=Decimal("10000.02"))
        result = BacktestResult(
            start_balance=Decimal("10000.00"),
            end_balance=Decimal("10000.02"),
            total_pnl=Decimal("0.02"),
            return_pct=Decimal("0.0002"),
            trades=2,
            equity_curve=equity_curve,
            positions={},
            wallet=wallet,
        )

        metrics = calculate_metrics(result)

        # Should handle small changes precisely
        assert metrics.total_pnl == Decimal("0.02")


class TestProfitFactor:
    """Test profit factor calculation edge cases."""

    def test_profit_factor_equal_wins_losses(self) -> None:
        """Test profit factor when wins equal losses."""
        trade_pnls = [
            Decimal("100"),
            Decimal("-100"),
        ]

        _, _, _, _, profit_factor = _calculate_win_loss_metrics(trade_pnls)

        # Profit factor should be 1.0
        assert profit_factor == Decimal("1.0")

    def test_profit_factor_high_value(self) -> None:
        """Test profit factor with much higher wins than losses."""
        trade_pnls = [
            Decimal("1000"),
            Decimal("1000"),
            Decimal("-10"),
        ]

        _, _, _, _, profit_factor = _calculate_win_loss_metrics(trade_pnls)

        # 2000 / 10 = 200
        assert profit_factor == Decimal("200")
