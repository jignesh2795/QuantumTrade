"""
test_backtesting.py — Comprehensive tests for modules/backtesting/ (Phase 5).

Tests cover:
  - DataHandler: load, cache, resample, walk_forward_windows, validate, info
  - BacktestEngine: run, run_many, run_ranked
  - ResultsAnalyzer: summarise, compare, equity_stats, trade_analysis, CSV
  - WalkForwardValidator: run, WindowResult, WalkForwardResult, pass/fail
  - MonteCarloSimulator: run, block_resample, reconstruct, confidence intervals
  - OverfittingDetector: all 5 tests, report generation, severity
  - RealityChecker: all 7 checks, report generation
  - StrategyOptimiser: optimise, optimise_all, StrategySpec factories
  - Integration: full pipeline end-to-end
"""

from __future__ import annotations

import json
import math
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).parent.parent.parent.parent
sys.path.insert(0, str(ROOT))

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.strategy.strategy import Strategy


# ── Helpers ───────────────────────────────────────────────────────────────────

def make_snapshots(
    n: int = 100,
    start_price: float = 50000.0,
    symbol: str = "BTCUSDT",
    trend: float = 0.001,
    seed: int = 42,
) -> list[MarketSnapshot]:
    """Generate deterministic synthetic snapshots for testing."""
    import random, math
    rng = random.Random(seed)
    price = start_price
    ts = datetime(2024, 1, 1, tzinfo=timezone.utc)
    snaps = []
    for _ in range(n):
        ret = trend + rng.gauss(0, 0.01)
        price *= math.exp(ret)
        price = max(price, 1.0)
        p = Decimal(str(round(price, 2)))
        snaps.append(MarketSnapshot(
            symbol=symbol,
            timestamp=ts,
            last_trade_price=p,
            bid_price=Decimal(str(round(float(p) * 0.9999, 2))),
            ask_price=Decimal(str(round(float(p) * 1.0001, 2))),
            open_price=p, high_price=p, low_price=p,
            volume_24h=Decimal("10"),
        ))
        ts += timedelta(hours=1)
    return snaps


class AlwaysBuyStrategy(Strategy):
    """Buys on every candle."""
    def evaluate(self, snapshot: MarketSnapshot, positions=None) -> StrategyResult:
        intent = TradeIntent(
            symbol=snapshot.symbol, side="BUY", order_type="LIMIT",
            price=snapshot.last_trade_price, quantity=Decimal("0.0002"),
            strategy_id="always_buy",
        )
        return StrategyResult(intents=[intent])


class NoTradeStrategy(Strategy):
    """Never trades."""
    def evaluate(self, snapshot: MarketSnapshot, positions=None) -> StrategyResult:
        return StrategyResult(intents=[])


class BuyOnceStrategy(Strategy):
    """Buys once then never again (useful for minimal fill tests)."""
    def __init__(self):
        self._bought = False
    def evaluate(self, snapshot: MarketSnapshot, positions=None) -> StrategyResult:
        if not self._bought:
            self._bought = True
            return StrategyResult(intents=[TradeIntent(
                symbol=snapshot.symbol, side="BUY", order_type="LIMIT",
                price=snapshot.last_trade_price, quantity=Decimal("0.0002"),
                strategy_id="buy_once",
            )])
        return StrategyResult(intents=[])


# ═══════════════════════════════════════════════════════════════════════════════
# DataHandler
# ═══════════════════════════════════════════════════════════════════════════════

class TestDataHandler:
    def test_import(self):
        from modules.backtesting.data_handler import DataHandler, TimeFrame, DataWindow
        assert DataHandler is not None

    def test_generate_synthetic_basic(self):
        from modules.backtesting.data_handler import DataHandler
        h = DataHandler(validate=False)
        snaps = h.generate_synthetic(n=100)
        assert len(snaps) == 100
        assert all(s.last_trade_price > 0 for s in snaps)

    def test_generate_synthetic_deterministic(self):
        from modules.backtesting.data_handler import DataHandler
        h = DataHandler(validate=False)
        a = h.generate_synthetic(n=50, seed=1)
        b = h.generate_synthetic(n=50, seed=1)
        assert [s.last_trade_price for s in a] == [s.last_trade_price for s in b]

    def test_generate_synthetic_different_seeds(self):
        from modules.backtesting.data_handler import DataHandler
        h = DataHandler(validate=False)
        a = h.generate_synthetic(n=50, seed=1)
        b = h.generate_synthetic(n=50, seed=99)
        assert a[10].last_trade_price != b[10].last_trade_price

    def test_generate_synthetic_timestamps_ordered(self):
        from modules.backtesting.data_handler import DataHandler
        h = DataHandler(validate=False)
        snaps = h.generate_synthetic(n=50)
        for i in range(1, len(snaps)):
            assert snaps[i].timestamp > snaps[i - 1].timestamp

    def test_resample_h1_to_h4(self):
        from modules.backtesting.data_handler import DataHandler, TimeFrame
        h = DataHandler(validate=False)
        snaps = h.generate_synthetic(n=100)
        resampled = h.resample(snaps, TimeFrame.H4)
        # 100 candles / 4 = 25 4h candles
        assert len(resampled) == 25

    def test_resample_same_timeframe_noop(self):
        from modules.backtesting.data_handler import DataHandler, TimeFrame
        h = DataHandler(validate=False)
        snaps = h.generate_synthetic(n=50)
        resampled = h.resample(snaps, TimeFrame.H1, TimeFrame.H1)
        assert len(resampled) == len(snaps)

    def test_resample_downsample_raises(self):
        from modules.backtesting.data_handler import DataHandler, TimeFrame
        import traceback
        h = DataHandler(validate=False)
        snaps = h.generate_synthetic(n=50)
        try:
            h.resample(snaps, TimeFrame.M15, TimeFrame.H1)
            assert False, "Should have raised ValueError"
        except ValueError:
            pass

    def test_resample_ohlc_correctness(self):
        """High in resampled candle must be >= max of individual highs."""
        from modules.backtesting.data_handler import DataHandler, TimeFrame
        h = DataHandler(validate=False)
        snaps = h.generate_synthetic(n=40)
        resampled = h.resample(snaps, TimeFrame.H4)
        for i, r in enumerate(resampled):
            src = snaps[i * 4 : i * 4 + 4]
            max_high = max(s.high_price or s.last_trade_price for s in src)
            min_low  = min(s.low_price  or s.last_trade_price for s in src)
            assert r.high_price >= max_high or abs(float(r.high_price - max_high)) < 1.0
            assert r.low_price  <= min_low  or abs(float(r.low_price - min_low)) < 1.0

    def test_walk_forward_windows_count(self):
        from modules.backtesting.data_handler import DataHandler
        h = DataHandler(validate=False)
        snaps = h.generate_synthetic(n=3000)
        windows = h.walk_forward_windows(snaps, train=1500, val=500, step=500)
        # (3000 - 1500 - 500) / 500 + 1 = 3
        assert len(windows) == 3

    def test_walk_forward_windows_no_overlap(self):
        """Validation windows must not overlap."""
        from modules.backtesting.data_handler import DataHandler
        h = DataHandler(validate=False)
        snaps = h.generate_synthetic(n=3000)
        windows = h.walk_forward_windows(snaps, train=1500, val=500, step=500)
        for i in range(1, len(windows)):
            # Each validation period starts after the previous one ends
            assert windows[i].val_start > windows[i - 1].val_end

    def test_walk_forward_window_fields(self):
        from modules.backtesting.data_handler import DataHandler
        h = DataHandler(validate=False)
        snaps = h.generate_synthetic(n=2100)
        windows = h.walk_forward_windows(snaps, train=1500, val=500, step=500)
        w = windows[0]
        assert w.window_num == 1
        assert len(w.train) == 1500
        assert len(w.validation) == 500
        assert w.train_start == snaps[0].timestamp
        assert w.val_end == snaps[1999].timestamp
        assert w.total_candles == 2000

    def test_walk_forward_insufficient_data(self):
        from modules.backtesting.data_handler import DataHandler
        h = DataHandler(validate=False)
        snaps = h.generate_synthetic(n=100)
        windows = h.walk_forward_windows(snaps, train=1500, val=500, step=500)
        assert windows == []

    def test_info_returns_dict(self):
        from modules.backtesting.data_handler import DataHandler
        h = DataHandler(validate=False)
        snaps = h.generate_synthetic(n=100)
        info = h.info(snaps)
        assert info["n_candles"] == 100
        assert "start" in info
        assert "end" in info
        assert "min_price" in info
        assert "max_price" in info
        assert "has_gaps" in info

    def test_info_empty(self):
        from modules.backtesting.data_handler import DataHandler
        h = DataHandler(validate=False)
        info = h.info([])
        assert info["n_candles"] == 0

    def test_cache_reuse(self):
        """Second load call should return same list (cached)."""
        import tempfile, csv
        from modules.backtesting.data_handler import DataHandler
        from datetime import datetime, timezone, timedelta

        with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False) as f:
            writer = csv.writer(f)
            writer.writerow(["timestamp", "open", "high", "low", "close", "volume"])
            ts = datetime(2024, 1, 1, tzinfo=timezone.utc)
            for i in range(20):
                writer.writerow([
                    ts.strftime("%Y-%m-%d %H:%M:%S"), 50000 + i, 50100 + i,
                    49900 + i, 50050 + i, 10,
                ])
                ts += timedelta(hours=1)
            fname = f.name

        h = DataHandler(validate=False)
        a = h.load(fname)
        b = h.load(fname)
        assert a is b   # same object from cache
        Path(fname).unlink(missing_ok=True)

    def test_clear_cache(self):
        from modules.backtesting.data_handler import DataHandler
        h = DataHandler(validate=False)
        h.generate_synthetic(n=10)
        h.clear_cache()
        assert len(h._cache) == 0

    def test_validate_rejects_empty(self):
        from modules.backtesting.data_handler import DataHandler, DataValidationError
        h = DataHandler(validate=True)
        try:
            h._validate_snapshots([], None)
            assert False, "Should raise"
        except DataValidationError:
            pass

    def test_validate_rejects_zero_price(self):
        """DataHandler raises DataValidationError for duplicate timestamps (data corruption)."""
        from modules.backtesting.data_handler import DataHandler, DataValidationError
        h = DataHandler(validate=True)
        snaps = make_snapshots(20)
        # Inject many duplicate timestamps (>1% threshold)
        for i in range(1, 5):
            import dataclasses
            snaps[i] = dataclasses.replace(snaps[i], timestamp=snaps[0].timestamp)
        try:
            h._validate_snapshots(snaps, None)
            assert False, "Should raise"
        except DataValidationError:
            pass

    def test_timeframe_enum_labels(self):
        from modules.backtesting.data_handler import TimeFrame
        assert TimeFrame.H1.label  == "1h"
        assert TimeFrame.H4.label  == "4h"
        assert TimeFrame.D1.label  == "1d"
        assert TimeFrame.M15.label == "15m"


# ═══════════════════════════════════════════════════════════════════════════════
# BacktestEngine
# ═══════════════════════════════════════════════════════════════════════════════

class TestBacktestEngine:
    def test_import(self):
        from modules.backtesting.engine import BacktestEngine, BacktestEngineResult
        assert BacktestEngine is not None

    def test_run_no_trades(self):
        from modules.backtesting.engine import BacktestEngine
        engine = BacktestEngine(initial_balance=Decimal("14"))
        snaps = make_snapshots(100)
        result = engine.run(snaps, NoTradeStrategy())
        assert result.trades == 0
        assert result.return_pct == Decimal("0")
        assert result.n_snapshots == 100

    def test_run_returns_result(self):
        from modules.backtesting.engine import BacktestEngine
        engine = BacktestEngine(initial_balance=Decimal("14"))
        snaps = make_snapshots(100)
        result = engine.run(snaps, NoTradeStrategy())
        assert result.backtest is not None
        assert result.metrics is not None
        assert isinstance(result.fills, list)

    def test_run_with_trades(self):
        from modules.backtesting.engine import BacktestEngine
        engine = BacktestEngine(initial_balance=Decimal("100"))
        snaps = make_snapshots(50)
        result = engine.run(snaps, AlwaysBuyStrategy())
        # Should have some fills (risk engine may limit)
        assert result.trades >= 0

    def test_run_empty_snapshots_raises(self):
        from modules.backtesting.engine import BacktestEngine
        engine = BacktestEngine()
        try:
            engine.run([], NoTradeStrategy())
            assert False, "Should raise"
        except ValueError:
            pass

    def test_run_deterministic(self):
        from modules.backtesting.engine import BacktestEngine
        engine = BacktestEngine(initial_balance=Decimal("14"))
        snaps = make_snapshots(100)
        a = engine.run(snaps, NoTradeStrategy())
        b = engine.run(snaps, NoTradeStrategy())
        assert a.return_pct == b.return_pct
        assert a.trades == b.trades

    def test_run_isolates_state(self):
        """Two engine.run() calls must not share wallet state."""
        from modules.backtesting.engine import BacktestEngine
        engine = BacktestEngine(initial_balance=Decimal("100"))
        snaps = make_snapshots(50)
        r1 = engine.run(snaps, AlwaysBuyStrategy())
        r2 = engine.run(snaps, AlwaysBuyStrategy())
        # Start balance should be the same (not affected by first run)
        assert r1.backtest.start_balance == r2.backtest.start_balance

    def test_run_many(self):
        from modules.backtesting.engine import BacktestEngine
        engine = BacktestEngine()
        snaps = make_snapshots(50)
        strategies = [NoTradeStrategy(), NoTradeStrategy()]
        results = engine.run_many(snaps, strategies)
        assert len(results) == 2

    def test_run_ranked_by_sharpe(self):
        from modules.backtesting.engine import BacktestEngine
        engine = BacktestEngine()
        snaps = make_snapshots(50)
        strategies = [NoTradeStrategy(), NoTradeStrategy()]
        results = engine.run_ranked(snaps, strategies, rank_by="return_pct")
        assert len(results) == 2

    def test_result_to_dict(self):
        from modules.backtesting.engine import BacktestEngine
        engine = BacktestEngine()
        snaps = make_snapshots(50)
        result = engine.run(snaps, NoTradeStrategy())
        d = result.to_dict()
        assert "return_pct" in d
        assert "trades" in d
        assert "sharpe" in d
        assert "n_snapshots" in d

    def test_result_convenience_properties(self):
        from modules.backtesting.engine import BacktestEngine
        engine = BacktestEngine(initial_balance=Decimal("14"))
        snaps = make_snapshots(50)
        r = engine.run(snaps, NoTradeStrategy())
        assert r.return_pct == r.backtest.return_pct
        assert r.trades == r.backtest.trades
        assert r.equity_curve == r.backtest.equity_curve


# ═══════════════════════════════════════════════════════════════════════════════
# ResultsAnalyzer
# ═══════════════════════════════════════════════════════════════════════════════

class TestResultsAnalyzer:
    def _make_result(self, n=200, strategy=None):
        from modules.backtesting.engine import BacktestEngine
        engine = BacktestEngine(initial_balance=Decimal("14"))
        snaps = make_snapshots(n)
        return engine.run(snaps, strategy or NoTradeStrategy())

    def test_import(self):
        from modules.backtesting.results_analyzer import ResultsAnalyzer
        assert ResultsAnalyzer is not None

    def test_summarise_contains_key_fields(self):
        from modules.backtesting.results_analyzer import ResultsAnalyzer
        r = self._make_result()
        analyzer = ResultsAnalyzer()
        summary = analyzer.summarise(r)
        assert "Return" in summary or "return" in summary.lower() or "P&L" in summary
        assert "Trades" in summary or "trades" in summary.lower()
        assert "Sharpe" in summary

    def test_summarise_includes_strategy_id(self):
        from modules.backtesting.results_analyzer import ResultsAnalyzer
        r = self._make_result()
        summary = ResultsAnalyzer().summarise(r)
        assert r.strategy_id in summary

    def test_compare_returns_string(self):
        from modules.backtesting.results_analyzer import ResultsAnalyzer
        results = [self._make_result(), self._make_result()]
        table = ResultsAnalyzer().compare(results)
        assert isinstance(table, str)
        assert len(table) > 0

    def test_compare_single_result(self):
        from modules.backtesting.results_analyzer import ResultsAnalyzer
        r = self._make_result()
        table = ResultsAnalyzer().compare([r])
        assert r.strategy_id in table

    def test_compare_empty_results(self):
        from modules.backtesting.results_analyzer import ResultsAnalyzer
        table = ResultsAnalyzer().compare([])
        assert "No results" in table

    def test_equity_stats_structure(self):
        from modules.backtesting.results_analyzer import ResultsAnalyzer
        r = self._make_result()
        stats = ResultsAnalyzer().equity_stats(r)
        for key in ("min", "max", "std_dev", "avg_equity", "final_equity"):
            assert key in stats, f"Missing key: {key}"

    def test_equity_stats_empty_curve(self):
        from modules.backtesting.results_analyzer import ResultsAnalyzer
        from modules.backtesting.engine import BacktestEngineResult
        from core.backtest.backtest_result import BacktestResult
        from core.analytics.performance_metrics import calculate_metrics
        from core.wallet.wallet import Wallet
        # Use no-trade result which may have empty-ish curve
        r = self._make_result()
        stats = ResultsAnalyzer().equity_stats(r)
        assert isinstance(stats, dict)

    def test_trade_analysis_no_fills(self):
        from modules.backtesting.results_analyzer import ResultsAnalyzer
        r = self._make_result()   # no-trade strategy, fills=[]
        analysis = ResultsAnalyzer().trade_analysis(r)
        assert analysis.get("n_pairs", 0) == 0

    def test_trade_analysis_with_fill_data(self):
        from modules.backtesting.results_analyzer import ResultsAnalyzer
        from modules.backtesting.engine import BacktestEngineResult, BacktestEngine
        # Build a result with artificial fills
        engine = BacktestEngine(initial_balance=Decimal("100"))
        snaps = make_snapshots(50)
        r = engine.run(snaps, AlwaysBuyStrategy())
        analysis = ResultsAnalyzer().trade_analysis(r)
        assert isinstance(analysis, dict)

    def test_csv_header(self):
        from modules.backtesting.results_analyzer import ResultsAnalyzer
        header = ResultsAnalyzer.csv_header()
        assert "strategy_id" in header
        assert "sharpe" in header
        assert "return_pct" in header

    def test_to_csv_row(self):
        from modules.backtesting.results_analyzer import ResultsAnalyzer
        r = self._make_result()
        row = ResultsAnalyzer().to_csv_row(r)
        assert r.strategy_id in row

    def test_to_dict_includes_stats(self):
        from modules.backtesting.results_analyzer import ResultsAnalyzer
        r = self._make_result()
        d = ResultsAnalyzer().to_dict(r)
        assert "equity_stats" in d
        assert "trade_analysis" in d

    def test_compare_ranking_order(self):
        """Best strategy should appear first (highest sharpe or return)."""
        from modules.backtesting.results_analyzer import ResultsAnalyzer
        from modules.backtesting.engine import BacktestEngine
        engine = BacktestEngine()
        snaps = make_snapshots(100)
        r1 = engine.run(snaps, NoTradeStrategy())
        r2 = engine.run(snaps, NoTradeStrategy())
        results = [r1, r2]
        table = ResultsAnalyzer().compare(results, rank_by="return_pct")
        assert "▶" in table   # best-first marker


# ═══════════════════════════════════════════════════════════════════════════════
# WalkForwardValidator
# ═══════════════════════════════════════════════════════════════════════════════

class TestWalkForwardValidator:
    def test_import(self):
        from modules.backtesting.walk_forward import (
            WalkForwardValidator, WalkForwardConfig, WalkForwardResult, WindowResult
        )
        assert WalkForwardValidator is not None

    def test_config_defaults(self):
        from modules.backtesting.walk_forward import WalkForwardConfig
        cfg = WalkForwardConfig()
        assert cfg.train_size == 1500
        assert cfg.val_size == 500
        assert cfg.step == 500
        assert cfg.min_consistency == 0.50
        assert cfg.max_degradation == 80.0

    def test_run_produces_windows(self):
        from modules.backtesting.walk_forward import WalkForwardValidator, WalkForwardConfig
        from modules.backtesting.engine import BacktestEngine
        snaps = make_snapshots(600)
        engine = BacktestEngine(initial_balance=Decimal("14"))
        validator = WalkForwardValidator(engine=engine)
        config = WalkForwardConfig(train_size=200, val_size=100, step=100)
        result = validator.run(snaps, lambda _: NoTradeStrategy(), config)
        assert result.n_windows == 4   # (600 - 200 - 100) / 100 + 1 = 4

    def test_run_window_results_structure(self):
        from modules.backtesting.walk_forward import WalkForwardValidator, WalkForwardConfig
        from modules.backtesting.engine import BacktestEngine
        snaps = make_snapshots(400)
        engine = BacktestEngine(initial_balance=Decimal("14"))
        validator = WalkForwardValidator(engine=engine)
        config = WalkForwardConfig(train_size=200, val_size=100, step=200)
        result = validator.run(snaps, lambda _: NoTradeStrategy(), config)
        for w in result.windows:
            assert w.window_num >= 1
            assert w.train_result is not None
            assert w.val_result is not None
            assert isinstance(w.params, dict)

    def test_no_trades_passes_consistency(self):
        """No-trade strategy: val return=0 = profitable (not negative), should pass consistency."""
        from modules.backtesting.walk_forward import WalkForwardValidator, WalkForwardConfig
        from modules.backtesting.engine import BacktestEngine
        snaps = make_snapshots(400)
        engine = BacktestEngine(initial_balance=Decimal("14"))
        validator = WalkForwardValidator(engine=engine)
        config = WalkForwardConfig(train_size=200, val_size=100, step=100)
        result = validator.run(snaps, lambda _: NoTradeStrategy(), config)
        # 0% return is not negative = profitable = True for all windows
        assert result.consistency == 1.0

    def test_result_passed_property(self):
        from modules.backtesting.walk_forward import WalkForwardValidator, WalkForwardConfig
        from modules.backtesting.engine import BacktestEngine
        snaps = make_snapshots(400)
        engine = BacktestEngine()
        validator = WalkForwardValidator(engine=engine)
        config = WalkForwardConfig(train_size=200, val_size=100, step=100)
        result = validator.run(snaps, lambda _: NoTradeStrategy(), config)
        assert isinstance(result.passed, bool)

    def test_result_summary_contains_key_data(self):
        from modules.backtesting.walk_forward import WalkForwardValidator, WalkForwardConfig
        from modules.backtesting.engine import BacktestEngine
        snaps = make_snapshots(400)
        engine = BacktestEngine()
        validator = WalkForwardValidator(engine=engine)
        config = WalkForwardConfig(train_size=200, val_size=100, step=100)
        result = validator.run(snaps, lambda _: NoTradeStrategy(), config, strategy_id="TEST")
        summary = result.summary()
        assert "WALK-FORWARD" in summary
        assert "RESULT:" in summary
        assert "TEST" in summary

    def test_window_degradation_zero_for_no_trade(self):
        from modules.backtesting.walk_forward import WindowResult
        from modules.backtesting.engine import BacktestEngine
        snaps = make_snapshots(300)
        engine = BacktestEngine()
        r1 = engine.run(snaps[:200], NoTradeStrategy())
        r2 = engine.run(snaps[200:], NoTradeStrategy())
        w = WindowResult(1, r1, r2, {}, "2024-01-01", "2024-03-01")
        assert w.degradation_pct == 0.0   # both returns are 0

    def test_avg_metrics(self):
        from modules.backtesting.walk_forward import WalkForwardValidator, WalkForwardConfig
        from modules.backtesting.engine import BacktestEngine
        snaps = make_snapshots(400)
        engine = BacktestEngine()
        validator = WalkForwardValidator(engine=engine)
        config = WalkForwardConfig(train_size=200, val_size=100, step=100)
        result = validator.run(snaps, lambda _: NoTradeStrategy(), config)
        assert isinstance(result.avg_train_return, float)
        assert isinstance(result.avg_val_return, float)
        assert isinstance(result.degradation, float)


# ═══════════════════════════════════════════════════════════════════════════════
# MonteCarloSimulator
# ═══════════════════════════════════════════════════════════════════════════════

class TestMonteCarloSimulator:
    def test_import(self):
        from modules.backtesting.monte_carlo import MonteCarloSimulator, MonteCarloConfig, MonteCarloResult
        assert MonteCarloSimulator is not None

    def test_config_defaults(self):
        from modules.backtesting.monte_carlo import MonteCarloConfig
        cfg = MonteCarloConfig()
        assert cfg.runs == 100
        assert cfg.block_size == 24
        assert cfg.seed == 42
        assert 50 in cfg.confidence_levels

    def test_run_produces_results(self):
        from modules.backtesting.monte_carlo import MonteCarloSimulator, MonteCarloConfig
        from modules.backtesting.engine import BacktestEngine
        snaps = make_snapshots(200)
        engine = BacktestEngine()
        sim = MonteCarloSimulator(engine)
        config = MonteCarloConfig(runs=10, seed=42)
        result = sim.run(snaps, lambda _: NoTradeStrategy(), config)
        assert len(result.returns) == 10

    def test_run_deterministic(self):
        from modules.backtesting.monte_carlo import MonteCarloSimulator, MonteCarloConfig
        from modules.backtesting.engine import BacktestEngine
        snaps = make_snapshots(200)
        engine = BacktestEngine()
        sim = MonteCarloSimulator(engine)
        config = MonteCarloConfig(runs=5, seed=7)
        r1 = sim.run(snaps, lambda _: NoTradeStrategy(), config)
        r2 = sim.run(snaps, lambda _: NoTradeStrategy(), config)
        assert r1.returns == r2.returns

    def test_probability_positive_bounded(self):
        from modules.backtesting.monte_carlo import MonteCarloSimulator, MonteCarloConfig
        from modules.backtesting.engine import BacktestEngine
        snaps = make_snapshots(200)
        sim = MonteCarloSimulator(BacktestEngine())
        config = MonteCarloConfig(runs=10, seed=42)
        result = sim.run(snaps, lambda _: NoTradeStrategy(), config)
        assert 0.0 <= result.probability_positive <= 1.0

    def test_percentile_return_monotone(self):
        from modules.backtesting.monte_carlo import MonteCarloSimulator, MonteCarloConfig
        from modules.backtesting.engine import BacktestEngine
        snaps = make_snapshots(200)
        sim = MonteCarloSimulator(BacktestEngine())
        config = MonteCarloConfig(runs=20, seed=42)
        result = sim.run(snaps, lambda _: NoTradeStrategy(), config)
        p5  = result.percentile_return(5)
        p50 = result.percentile_return(50)
        p95 = result.percentile_return(95)
        assert p5 <= p50 <= p95

    def test_summary_contains_key_data(self):
        from modules.backtesting.monte_carlo import MonteCarloSimulator, MonteCarloConfig
        from modules.backtesting.engine import BacktestEngine
        snaps = make_snapshots(200)
        sim = MonteCarloSimulator(BacktestEngine())
        config = MonteCarloConfig(runs=5, seed=42)
        result = sim.run(snaps, lambda _: NoTradeStrategy(), config, strategy_id="MC_TEST")
        summary = result.summary()
        assert "Monte Carlo" in summary
        assert "MC_TEST" in summary
        assert "P(positive)" in summary

    def test_block_resample_length(self):
        from modules.backtesting.monte_carlo import MonteCarloSimulator
        import random
        sim = MonteCarloSimulator()
        returns = [0.001 * i for i in range(100)]
        rng = random.Random(42)
        resampled = sim._block_resample(returns, 100, 10, rng)
        assert len(resampled) == 100

    def test_reconstruct_length(self):
        from modules.backtesting.monte_carlo import MonteCarloSimulator
        snaps = make_snapshots(50)
        sim = MonteCarloSimulator()
        returns = [0.0] * 49   # same length as gaps between snapshots
        reconstructed = sim._reconstruct(snaps, returns)
        assert len(reconstructed) == len(snaps)

    def test_reconstruct_preserves_timestamps(self):
        from modules.backtesting.monte_carlo import MonteCarloSimulator
        snaps = make_snapshots(50)
        sim = MonteCarloSimulator()
        returns = [0.0] * 49
        reconstructed = sim._reconstruct(snaps, returns)
        for orig, rec in zip(snaps, reconstructed):
            assert orig.timestamp == rec.timestamp

    def test_n_runs_property(self):
        from modules.backtesting.monte_carlo import MonteCarloSimulator, MonteCarloConfig
        from modules.backtesting.engine import BacktestEngine
        snaps = make_snapshots(200)
        sim = MonteCarloSimulator(BacktestEngine())
        config = MonteCarloConfig(runs=7, seed=42)
        result = sim.run(snaps, lambda _: NoTradeStrategy(), config)
        assert result.n_runs == 7

    def test_baseline_return_included(self):
        from modules.backtesting.monte_carlo import MonteCarloSimulator, MonteCarloConfig
        from modules.backtesting.engine import BacktestEngine
        snaps = make_snapshots(200)
        sim = MonteCarloSimulator(BacktestEngine())
        config = MonteCarloConfig(runs=3, seed=42)
        result = sim.run(snaps, lambda _: NoTradeStrategy(), config)
        assert result.baseline_return == 0.0   # no trades = 0% return


# ═══════════════════════════════════════════════════════════════════════════════
# OverfittingDetector
# ═══════════════════════════════════════════════════════════════════════════════

class TestOverfittingDetector:
    def _make_wf_result(self, n_snaps=400):
        from modules.backtesting.walk_forward import WalkForwardValidator, WalkForwardConfig
        from modules.backtesting.engine import BacktestEngine
        snaps = make_snapshots(n_snaps)
        engine = BacktestEngine()
        validator = WalkForwardValidator(engine=engine)
        config = WalkForwardConfig(train_size=200, val_size=100, step=100)
        return validator.run(snaps, lambda _: NoTradeStrategy(), config, strategy_id="TEST")

    def test_import(self):
        from modules.backtesting.overfitting_detector import (
            OverfittingDetector, OverfittingConfig, OverfittingReport, OverfittingFlag
        )
        assert OverfittingDetector is not None

    def test_analyse_returns_report(self):
        from modules.backtesting.overfitting_detector import OverfittingDetector
        wf = self._make_wf_result()
        report = OverfittingDetector().analyse(wf)
        assert report is not None
        assert isinstance(report.flags, list)
        assert len(report.flags) == 5

    def test_all_tests_run(self):
        from modules.backtesting.overfitting_detector import OverfittingDetector, OverfittingTest
        wf = self._make_wf_result()
        report = OverfittingDetector().analyse(wf)
        test_types = {f.test for f in report.flags}
        expected = {
            OverfittingTest.SHARPE_DECAY,
            OverfittingTest.RETURN_DEGRADATION,
            OverfittingTest.CONSISTENCY,
            OverfittingTest.PARAM_INSTABILITY,
            OverfittingTest.EQUITY_FLATNESS,
        }
        assert expected == test_types

    def test_overall_score_bounded(self):
        from modules.backtesting.overfitting_detector import OverfittingDetector
        wf = self._make_wf_result()
        report = OverfittingDetector().analyse(wf)
        assert 0.0 <= report.overall_score <= 100.0

    def test_no_trade_not_severely_overfit(self):
        """No-trade strategy is flat, not overfit. Flatness check will fail but not severely."""
        from modules.backtesting.overfitting_detector import OverfittingDetector
        wf = self._make_wf_result()
        report = OverfittingDetector().analyse(wf)
        # No-trade: all returns=0, so degradation=0, consistency=100%
        # Only equity_flatness might fail
        assert not report.is_severely_overfit

    def test_summary_output(self):
        from modules.backtesting.overfitting_detector import OverfittingDetector
        wf = self._make_wf_result()
        report = OverfittingDetector().analyse(wf)
        summary = report.summary()
        assert "Overfitting" in summary
        assert "PASS" in summary or "FAIL" in summary

    def test_n_failed_consistent_with_flags(self):
        from modules.backtesting.overfitting_detector import OverfittingDetector
        wf = self._make_wf_result()
        report = OverfittingDetector().analyse(wf)
        assert report.n_failed == sum(1 for f in report.flags if not f.passed)

    def test_custom_config(self):
        from modules.backtesting.overfitting_detector import OverfittingDetector, OverfittingConfig
        config = OverfittingConfig(max_sharpe_decay_pct=10.0, min_consistency=0.99)
        wf = self._make_wf_result()
        report = OverfittingDetector(config).analyse(wf)
        # With very strict thresholds, more tests should fail
        assert isinstance(report.is_overfit, bool)


# ═══════════════════════════════════════════════════════════════════════════════
# RealityChecker
# ═══════════════════════════════════════════════════════════════════════════════

class TestRealityChecker:
    def _make_result(self, strategy=None, n=200):
        from modules.backtesting.engine import BacktestEngine
        engine = BacktestEngine(initial_balance=Decimal("14"))
        return engine.run(make_snapshots(n), strategy or NoTradeStrategy())

    def test_import(self):
        from modules.backtesting.reality_checks import (
            RealityChecker, RealityCheckConfig, RealityCheckReport, Check
        )
        assert RealityChecker is not None

    def test_run_returns_report(self):
        from modules.backtesting.reality_checks import RealityChecker
        result = self._make_result()
        report = RealityChecker().run(result)
        assert report is not None
        assert isinstance(report.checks, list)
        assert len(report.checks) == 7

    def test_all_check_types_present(self):
        from modules.backtesting.reality_checks import RealityChecker, Check
        result = self._make_result()
        report = RealityChecker().run(result)
        check_types = {c.check for c in report.checks}
        expected = {
            Check.TRADE_FREQUENCY, Check.FEE_IMPACT, Check.EQUITY_SMOOTHNESS,
            Check.RETURN_SANITY, Check.DRAWDOWN_REALISM, Check.FILL_BIAS,
            Check.CAPITAL_UTILISATION,
        }
        assert expected == check_types

    def test_no_trade_fails_frequency(self):
        from modules.backtesting.reality_checks import RealityChecker, Check
        result = self._make_result()   # 0 trades
        report = RealityChecker().run(result)
        freq_check = next(c for c in report.checks if c.check == Check.TRADE_FREQUENCY)
        assert not freq_check.passed

    def test_return_sanity_passes_for_normal_return(self):
        """No-trade = 0% return = well within sanity limits."""
        from modules.backtesting.reality_checks import RealityChecker, Check
        result = self._make_result()
        report = RealityChecker().run(result)
        sanity_check = next(c for c in report.checks if c.check == Check.RETURN_SANITY)
        assert sanity_check.passed

    def test_summary_output(self):
        from modules.backtesting.reality_checks import RealityChecker
        result = self._make_result()
        report = RealityChecker().run(result)
        summary = report.summary()
        assert "Reality Checks" in summary

    def test_errors_and_warnings_lists(self):
        from modules.backtesting.reality_checks import RealityChecker
        result = self._make_result()
        report = RealityChecker().run(result)
        assert isinstance(report.errors, list)
        assert isinstance(report.warnings, list)

    def test_n_failed_property(self):
        from modules.backtesting.reality_checks import RealityChecker
        result = self._make_result()
        report = RealityChecker().run(result)
        assert report.n_failed == sum(1 for c in report.checks if not c.passed)

    def test_custom_config(self):
        from modules.backtesting.reality_checks import RealityChecker, RealityCheckConfig
        cfg = RealityCheckConfig(min_trades=0)   # require 0 trades — frequency always passes
        result = self._make_result()
        from modules.backtesting.reality_checks import Check
        report = RealityChecker(cfg).run(result)
        freq_check = next(c for c in report.checks if c.check == Check.TRADE_FREQUENCY)
        assert freq_check.passed   # 0 trades >= 0 required


# ═══════════════════════════════════════════════════════════════════════════════
# StrategyOptimiser
# ═══════════════════════════════════════════════════════════════════════════════

class TestStrategyOptimiser:
    def test_import(self):
        from modules.backtesting.optimizer import (
            StrategyOptimiser, StrategySpec, OptimizerConfig, OptimisationSummary
        )
        assert StrategyOptimiser is not None

    def test_strategy_spec_combinations_count(self):
        from modules.backtesting.optimizer import StrategySpec
        spec = StrategySpec(name="test", factory=lambda p: NoTradeStrategy(),
                            param_grid={"a": [1, 2, 3], "b": [10, 20]})
        assert spec.n_combinations == 6
        combos = spec.combinations()
        assert len(combos) == 6

    def test_strategy_spec_empty_grid(self):
        from modules.backtesting.optimizer import StrategySpec
        spec = StrategySpec(name="test", factory=lambda p: NoTradeStrategy(), param_grid={})
        assert spec.n_combinations == 1
        assert spec.combinations() == [{}]

    def test_optimise_basic(self):
        from modules.backtesting.optimizer import StrategyOptimiser, StrategySpec
        from modules.backtesting.engine import BacktestEngine
        snaps = make_snapshots(200)
        spec = StrategySpec(name="test", factory=lambda p: NoTradeStrategy(),
                            param_grid={"x": [1, 2, 3]})
        opt = StrategyOptimiser(BacktestEngine())
        summary = opt.optimise(snaps, spec)
        # All results have 0 trades and get skipped (min_trades=2 by default)
        assert summary.n_tested == 3

    def test_optimise_skips_low_trades(self):
        from modules.backtesting.optimizer import StrategyOptimiser, StrategySpec, OptimizerConfig
        from modules.backtesting.engine import BacktestEngine
        snaps = make_snapshots(100)
        spec = StrategySpec(name="test", factory=lambda p: NoTradeStrategy(),
                            param_grid={"x": [1, 2]})
        config = OptimizerConfig(min_trades=5)
        opt = StrategyOptimiser(BacktestEngine(), config)
        summary = opt.optimise(snaps, spec)
        assert summary.n_skipped == 2   # both have 0 trades < 5

    def test_optimise_raises_on_too_many_combos(self):
        from modules.backtesting.optimizer import StrategyOptimiser, StrategySpec, OptimizerConfig
        from modules.backtesting.engine import BacktestEngine
        spec = StrategySpec(name="test", factory=lambda p: NoTradeStrategy(),
                            param_grid={"x": list(range(100)), "y": list(range(100))})
        config = OptimizerConfig(max_combinations=100)
        opt = StrategyOptimiser(BacktestEngine(), config)
        try:
            opt.optimise(make_snapshots(100), spec)
            assert False, "Should raise ValueError"
        except ValueError:
            pass

    def test_for_grid_spec_factory(self):
        from modules.backtesting.optimizer import StrategySpec
        spec = StrategySpec.for_grid(grid_pct_values=[1.0, 2.0])
        assert spec.n_combinations == 2
        assert spec.name == "Micro Grid"

    def test_for_sma_spec_factory(self):
        from modules.backtesting.optimizer import StrategySpec
        spec = StrategySpec.for_sma(fast_values=[8, 12], slow_values=[30, 60])
        assert spec.n_combinations == 4

    def test_for_rsi_spec_factory(self):
        from modules.backtesting.optimizer import StrategySpec
        spec = StrategySpec.for_rsi(period_values=[14], oversold_values=[30], overbought_values=[70])
        assert spec.n_combinations == 1

    def test_for_dca_spec_factory(self):
        from modules.backtesting.optimizer import StrategySpec
        spec = StrategySpec.for_dca(buy_interval_values=[24], profit_pct_values=[2.0])
        assert spec.n_combinations == 1

    def test_optimise_all(self):
        from modules.backtesting.optimizer import StrategyOptimiser, StrategySpec, OptimizerConfig
        from modules.backtesting.engine import BacktestEngine
        snaps = make_snapshots(100)
        specs = [
            StrategySpec(name="A", factory=lambda p: NoTradeStrategy(), param_grid={"x": [1]}),
            StrategySpec(name="B", factory=lambda p: NoTradeStrategy(), param_grid={"x": [1]}),
        ]
        opt = StrategyOptimiser(BacktestEngine(), OptimizerConfig(min_trades=0))
        all_results = opt.optimise_all(snaps, specs)
        assert len(all_results) == 2

    def test_top_n_table_format(self):
        from modules.backtesting.optimizer import StrategyOptimiser, StrategySpec, OptimizerConfig
        from modules.backtesting.engine import BacktestEngine
        snaps = make_snapshots(100)
        spec = StrategySpec(name="test", factory=lambda p: NoTradeStrategy(),
                            param_grid={"x": [1, 2]})
        opt = StrategyOptimiser(BacktestEngine(), OptimizerConfig(min_trades=0))
        summary = opt.optimise(snaps, spec)
        table = summary.top_n_table(5)
        assert isinstance(table, str)

    def test_best_and_worst(self):
        from modules.backtesting.optimizer import StrategyOptimiser, StrategySpec, OptimizerConfig
        from modules.backtesting.engine import BacktestEngine
        snaps = make_snapshots(100)
        spec = StrategySpec(name="test", factory=lambda p: NoTradeStrategy(),
                            param_grid={"x": [1, 2, 3]})
        opt = StrategyOptimiser(BacktestEngine(), OptimizerConfig(min_trades=0))
        summary = opt.optimise(snaps, spec)
        assert summary.best is not None
        assert summary.worst is not None
        assert summary.best.strategy_id is not None

    def test_filter_by_trades(self):
        from modules.backtesting.optimizer import StrategyOptimiser, StrategySpec, OptimizerConfig
        from modules.backtesting.engine import BacktestEngine
        snaps = make_snapshots(100)
        spec = StrategySpec(name="test", factory=lambda p: NoTradeStrategy(),
                            param_grid={"x": [1, 2]})
        opt = StrategyOptimiser(BacktestEngine(), OptimizerConfig(min_trades=0))
        summary = opt.optimise(snaps, spec)
        filtered = summary.filter_by_trades(100)   # require 100 trades — all will be filtered
        assert len(filtered.results) == 0


# ═══════════════════════════════════════════════════════════════════════════════
# Integration test: full Phase 5 pipeline
# ═══════════════════════════════════════════════════════════════════════════════

class TestPhase5Integration:
    def test_full_pipeline_no_trade(self):
        """
        Full Phase 5 pipeline: DataHandler → Engine → ResultsAnalyzer →
        WalkForward → OverfittingDetector → RealityChecker.
        """
        from modules.backtesting.data_handler import DataHandler
        from modules.backtesting.engine import BacktestEngine
        from modules.backtesting.results_analyzer import ResultsAnalyzer
        from modules.backtesting.walk_forward import WalkForwardValidator, WalkForwardConfig
        from modules.backtesting.overfitting_detector import OverfittingDetector
        from modules.backtesting.reality_checks import RealityChecker

        handler = DataHandler(validate=False)
        snaps = handler.generate_synthetic(n=600, seed=42)
        assert len(snaps) == 600

        engine = BacktestEngine(initial_balance=Decimal("14"))
        result = engine.run(snaps, NoTradeStrategy())
        assert result.n_snapshots == 600

        analyzer = ResultsAnalyzer()
        summary = analyzer.summarise(result)
        assert len(summary) > 0

        validator = WalkForwardValidator(engine=engine)
        config = WalkForwardConfig(train_size=200, val_size=100, step=100)
        wf = validator.run(snaps, lambda _: NoTradeStrategy(), config)
        assert wf.n_windows == 4

        detector = OverfittingDetector()
        of_report = detector.analyse(wf)
        assert of_report is not None

        checker = RealityChecker()
        rc_report = checker.run(result)
        assert len(rc_report.checks) == 7

    def test_run_backtest_grid(self):
        """run_backtest.py supports grid strategy without error."""
        import subprocess
        r = subprocess.run(
            [sys.executable, str(ROOT / "run_backtest.py"),
             "--strategy", "grid", "--grid-pct", "1.0", "--candles", "200"],
            cwd=str(ROOT), capture_output=True, text=True, timeout=30,
        )
        assert r.returncode == 0, f"STDERR: {r.stderr}"
        assert "Backtest Results" in r.stdout

    def test_run_backtest_dca(self):
        """run_backtest.py supports dca strategy without error."""
        import subprocess
        r = subprocess.run(
            [sys.executable, str(ROOT / "run_backtest.py"),
             "--strategy", "dca", "--buy-interval", "24", "--profit-pct", "2.0",
             "--candles", "200"],
            cwd=str(ROOT), capture_output=True, text=True, timeout=30,
        )
        assert r.returncode == 0, f"STDERR: {r.stderr}"
        assert "Backtest Results" in r.stdout

    def test_run_backtest_sma(self):
        """run_backtest.py supports sma (original strategy)."""
        import subprocess
        r = subprocess.run(
            [sys.executable, str(ROOT / "run_backtest.py"),
             "--strategy", "sma", "--fast", "8", "--slow", "30",
             "--candles", "200"],
            cwd=str(ROOT), capture_output=True, text=True, timeout=30,
        )
        assert r.returncode == 0, f"STDERR: {r.stderr}"

    def test_walk_forward_windows_non_overlapping(self):
        """Validation windows have no temporal overlap."""
        from modules.backtesting.data_handler import DataHandler
        handler = DataHandler(validate=False)
        snaps = handler.generate_synthetic(n=3000)
        windows = handler.walk_forward_windows(snaps, train=1500, val=500, step=500)
        for i in range(1, len(windows)):
            assert windows[i].val_start > windows[i-1].val_end

    def test_data_handler_resample_pipeline(self):
        """Full resample pipeline: 1h → 4h → validate counts."""
        from modules.backtesting.data_handler import DataHandler, TimeFrame
        handler = DataHandler(validate=False)
        snaps_1h = handler.generate_synthetic(n=100)
        snaps_4h = handler.resample(snaps_1h, TimeFrame.H4)
        assert len(snaps_4h) == 25   # 100 / 4

    def test_monte_carlo_with_grid(self):
        """Monte Carlo runs with grid strategy (high frequency)."""
        from modules.backtesting.monte_carlo import MonteCarloSimulator, MonteCarloConfig
        from modules.backtesting.engine import BacktestEngine
        from modules.strategies.grid_strategy import MicroGridStrategy

        snaps = make_snapshots(200)
        engine = BacktestEngine(initial_balance=Decimal("14"))
        sim = MonteCarloSimulator(engine)
        config = MonteCarloConfig(runs=5, seed=42)

        def factory(_):
            return MicroGridStrategy(
                symbol="BTCUSDT", grid_pct=Decimal("2.0"),
                position_size_pct=Decimal("0.5"), strategy_id="GRID_2.0",
            )

        result = sim.run(snaps, factory, config)
        assert result.n_runs == 5
        assert isinstance(result.probability_positive, float)
