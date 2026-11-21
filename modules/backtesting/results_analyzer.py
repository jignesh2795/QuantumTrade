"""
results_analyzer.py — Backtest results analysis and reporting.

Provides rich analysis of BacktestEngineResult(s): formatted summaries,
comparative ranking tables, equity-curve statistics, and trade analytics.

Classes:
    ResultsAnalyzer: Main analyzer with report generation methods

Usage:
    from modules.backtesting.results_analyzer import ResultsAnalyzer

    analyzer = ResultsAnalyzer()
    report = analyzer.summarise(result)
    print(report)

    # Compare multiple strategies
    comparison = analyzer.compare([result_a, result_b, result_c])
    print(comparison)
"""

from __future__ import annotations

import math
import statistics
from decimal import Decimal
from typing import Any

from modules.backtesting.engine import BacktestEngineResult


class ResultsAnalyzer:
    """
    Backtest results analyzer and reporter.

    Computes additional statistics beyond the core MetricsResult and
    formats output for terminal display and structured export.

    Methods:
        summarise(result)         → formatted single-strategy report
        compare(results)          → ranked comparison table
        equity_stats(result)      → equity curve statistics
        trade_analysis(result)    → per-trade statistics
        to_dict(result)           → serialisable dict

    Example:
        >>> analyzer = ResultsAnalyzer(initial_balance=14.0)
        >>> print(analyzer.summarise(result))
    """

    def __init__(self, initial_balance: float = 14.0) -> None:
        self._initial_balance = initial_balance

    # ── Single result ─────────────────────────────────────────────────────────

    def summarise(self, result: BacktestEngineResult) -> str:
        """
        Format a single backtest result as a human-readable report.

        Returns multi-line string suitable for terminal printing.
        """
        r = result
        m = result.metrics
        eq = result.equity_curve

        sharpe_str  = f"{float(m.sharpe_ratio):.3f}" if m.sharpe_ratio is not None else "N/A"
        wr_str      = f"{float(m.win_rate_pct):.1f}%" if m.win_rate_pct is not None else "N/A"
        pf_str      = f"{float(m.profit_factor):.2f}" if m.profit_factor is not None else "N/A"
        avg_w_str   = f"${float(m.avg_win):.4f}" if m.avg_win is not None else "N/A"
        avg_l_str   = f"${float(m.avg_loss):.4f}" if m.avg_loss is not None else "N/A"

        sign = "+" if r.total_pnl >= 0 else ""

        lines = [
            "=" * 62,
            f"  Backtest Results  —  {r.strategy_id}",
            "=" * 62,
            f"  Candles:         {r.n_snapshots:,}",
            f"  Start Balance:   ${float(r.backtest.start_balance):.4f}",
            f"  End Balance:     ${float(r.backtest.end_balance):.4f}",
            f"  Net P&L:         {sign}${float(r.total_pnl):.4f}  ({sign}{float(r.return_pct):.2f}%)",
            "-" * 62,
            f"  Trades:          {r.trades}",
            f"  Win Rate:        {wr_str}",
            f"  Avg Win:         {avg_w_str}",
            f"  Avg Loss:        {avg_l_str}",
            f"  Profit Factor:   {pf_str}",
            "-" * 62,
            f"  Sharpe Ratio:    {sharpe_str}",
            f"  Max Drawdown:    {float(m.max_drawdown_pct):.2f}%  (${float(m.max_drawdown_abs):.4f})",
        ]

        # Equity curve stats
        if eq:
            eq_stats = self.equity_stats(result)
            lines += [
                "-" * 62,
                f"  Equity Min:      ${eq_stats['min']:.4f}",
                f"  Equity Max:      ${eq_stats['max']:.4f}",
                f"  Equity Std Dev:  ${eq_stats['std_dev']:.4f}",
                f"  Calmar Ratio:    {eq_stats['calmar']:.3f}" if eq_stats.get('calmar') else "",
            ]
            lines = [l for l in lines if l]   # Remove empty

        lines.append("=" * 62)
        return "\n".join(lines)

    def compare(
        self,
        results: list[BacktestEngineResult],
        rank_by: str = "sharpe",
    ) -> str:
        """
        Format a ranked comparison table for multiple strategies.

        Args:
            results: List of BacktestEngineResult to compare.
            rank_by: Sort column ("sharpe", "return_pct", "max_drawdown_pct").

        Returns:
            Multi-line comparison table string.
        """
        if not results:
            return "  No results to compare."

        # Sort
        reverse = rank_by != "max_drawdown_pct"
        def _key(r: BacktestEngineResult) -> float:
            val = getattr(r, rank_by, None) or getattr(r.metrics, rank_by, None)
            if val is None:
                return -1e9 if reverse else 1e9
            return float(val)

        ranked = sorted(results, key=_key, reverse=reverse)

        # Column widths
        id_w  = max(len(r.strategy_id) for r in ranked)
        id_w  = max(id_w, 12)

        header = (
            f"  {'Strategy':<{id_w}}  {'Return%':>8}  {'Sharpe':>7}  "
            f"{'MaxDD%':>7}  {'Trades':>7}  {'WinRate':>8}"
        )
        sep = f"  {'─'*id_w}  {'─'*8}  {'─'*7}  {'─'*7}  {'─'*7}  {'─'*8}"

        lines = [
            "=" * (len(header) - 2),
            f"  Strategy Comparison  (ranked by {rank_by})",
            "=" * (len(header) - 2),
            header,
            sep,
        ]

        for i, r in enumerate(ranked):
            m = r.metrics
            ret  = f"{'+' if r.return_pct >= 0 else ''}{float(r.return_pct):.2f}%"
            sh   = f"{float(m.sharpe_ratio):.3f}" if m.sharpe_ratio is not None else "N/A"
            dd   = f"{float(m.max_drawdown_pct):.2f}%"
            wr   = f"{float(m.win_rate_pct):.1f}%" if m.win_rate_pct is not None else "N/A"
            rank = f"{'▶ ' if i == 0 else '  '}"
            lines.append(
                f"  {rank}{r.strategy_id:<{id_w - 2}}  {ret:>8}  {sh:>7}  "
                f"{dd:>7}  {r.trades:>7}  {wr:>8}"
            )

        lines.append("=" * (len(header) - 2))
        if ranked:
            lines.append(f"  Best: {ranked[0].strategy_id}")
        return "\n".join(lines)

    # ── Equity curve analysis ─────────────────────────────────────────────────

    def equity_stats(self, result: BacktestEngineResult) -> dict:
        """
        Compute statistics on the equity curve.

        Returns:
            Dict with: min, max, std_dev, calmar, recovery_factor,
            longest_drawdown_candles, avg_equity, final_equity.
        """
        eq = result.equity_curve
        if not eq:
            return {}

        eq_f = [float(e) for e in eq]

        # Longest drawdown duration
        peak = eq_f[0]
        in_dd = False
        dd_start = 0
        max_dd_len = 0
        cur_dd_len = 0
        for i, v in enumerate(eq_f):
            if v >= peak:
                peak = v
                if in_dd:
                    max_dd_len = max(max_dd_len, cur_dd_len)
                    cur_dd_len = 0
                    in_dd = False
            else:
                if not in_dd:
                    in_dd = True
                    dd_start = i
                cur_dd_len += 1
        if in_dd:
            max_dd_len = max(max_dd_len, cur_dd_len)

        # Calmar = annualised return / max drawdown
        max_dd = float(result.metrics.max_drawdown_pct)
        annual_ret = float(result.return_pct) * (8760 / max(result.n_snapshots, 1))
        calmar = annual_ret / max_dd if max_dd > 0 else None

        # Recovery factor = total return / max drawdown
        recovery = float(result.return_pct) / max_dd if max_dd > 0 else None

        std = statistics.stdev(eq_f) if len(eq_f) > 1 else 0.0

        return {
            "min":                    min(eq_f),
            "max":                    max(eq_f),
            "std_dev":                std,
            "avg_equity":             sum(eq_f) / len(eq_f),
            "final_equity":           eq_f[-1],
            "calmar":                 calmar,
            "recovery_factor":        recovery,
            "longest_drawdown_candles": max_dd_len,
        }

    # ── Trade analysis ────────────────────────────────────────────────────────

    def trade_analysis(self, result: BacktestEngineResult) -> dict:
        """
        Per-trade analysis from fill events.

        Pairs BUY→SELL fills to compute individual trade P&Ls.

        Returns:
            Dict with: n_pairs, wins, losses, avg_pnl, median_pnl,
            best_trade, worst_trade, avg_hold_candles.
        """
        fills = result.fills
        buys  = [f for f in fills if str(f.get("side", "")).upper() == "BUY"]
        sells = [f for f in fills if str(f.get("side", "")).upper() == "SELL"]
        n_pairs = min(len(buys), len(sells))

        pnls: list[float] = []
        for i in range(n_pairs):
            b, s = buys[i], sells[i]
            try:
                qty_b  = float(b.get("filled_quantity", 0))
                qty_s  = float(s.get("filled_quantity", 0))
                price_b = float(b.get("price", 0))
                price_s = float(s.get("price", 0))
                if qty_b > 0 and price_b > 0:
                    pnl = qty_s * price_s - qty_b * price_b
                    pnls.append(pnl)
            except (TypeError, ValueError):
                continue

        if not pnls:
            return {"n_pairs": 0}

        wins   = [p for p in pnls if p > 0]
        losses = [p for p in pnls if p <= 0]

        return {
            "n_pairs":         n_pairs,
            "wins":            len(wins),
            "losses":          len(losses),
            "avg_pnl":         sum(pnls) / len(pnls),
            "median_pnl":      statistics.median(pnls),
            "std_pnl":         statistics.stdev(pnls) if len(pnls) > 1 else 0,
            "best_trade":      max(pnls),
            "worst_trade":     min(pnls),
            "avg_win":         sum(wins) / len(wins) if wins else 0,
            "avg_loss":        sum(losses) / len(losses) if losses else 0,
            "total_pnl":       sum(pnls),
        }

    # ── Export ────────────────────────────────────────────────────────────────

    def to_dict(self, result: BacktestEngineResult) -> dict[str, Any]:
        """Full serialisable dict including equity stats and trade analysis."""
        d = result.to_dict()
        d["equity_stats"]  = self.equity_stats(result)
        d["trade_analysis"] = self.trade_analysis(result)
        return d

    def to_csv_row(self, result: BacktestEngineResult) -> str:
        """Single CSV line for batch export. Header: see _csv_header."""
        m = result.metrics
        return (
            f"{result.strategy_id},"
            f"{float(result.return_pct):.4f},"
            f"{float(m.sharpe_ratio) if m.sharpe_ratio else ''},"
            f"{float(m.max_drawdown_pct):.4f},"
            f"{result.trades},"
            f"{float(m.win_rate_pct) if m.win_rate_pct else ''},"
            f"{float(m.profit_factor) if m.profit_factor else ''},"
            f"{result.n_snapshots}"
        )

    @staticmethod
    def csv_header() -> str:
        return "strategy_id,return_pct,sharpe,max_dd_pct,trades,win_rate_pct,profit_factor,n_snapshots"
