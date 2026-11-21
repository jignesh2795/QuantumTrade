"""
Unit tests for regime analysis.

Tests cover:
    - Regime classification correctness
    - Deterministic behavior
    - Edge cases
    - Confidence scoring
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from core.contracts.market_snapshot import MarketSnapshot
from core.robustness.regime import MarketRegime
from core.robustness.regime_analyzer import RegimeAnalyzer


def create_snapshot(timestamp: datetime, price: Decimal) -> MarketSnapshot:
    """Create test market snapshot."""
    return MarketSnapshot(
        symbol="BTCUSDT",
        timestamp=timestamp,
        last_trade_price=price,
    )


def create_trending_snapshots(count: int = 50) -> list[MarketSnapshot]:
    """Create snapshots with strong upward trend."""
    base_time = datetime(2024, 1, 1, tzinfo=timezone.utc)
    base_price = Decimal("50000")

    snapshots = []
    for i in range(count):
        price = base_price + Decimal(i * 100)  # Steady increase
        snapshot = create_snapshot(
            timestamp=base_time + timedelta(days=i),
            price=price,
        )
        snapshots.append(snapshot)

    return snapshots


def create_ranging_snapshots(count: int = 50) -> list[MarketSnapshot]:
    """Create snapshots oscillating in range."""
    base_time = datetime(2024, 1, 1, tzinfo=timezone.utc)
    base_price = Decimal("50000")
    range_size = Decimal("1000")

    snapshots = []
    for i in range(count):
        # Oscillate between range bounds
        offset = (Decimal(i % 10) - Decimal("5")) * (range_size / Decimal("5"))
        price = base_price + offset

        snapshot = create_snapshot(
            timestamp=base_time + timedelta(days=i),
            price=price,
        )
        snapshots.append(snapshot)

    return snapshots


def create_volatile_snapshots(count: int = 50) -> list[MarketSnapshot]:
    """Create snapshots with high volatility."""
    base_time = datetime(2024, 1, 1, tzinfo=timezone.utc)
    base_price = Decimal("50000")

    snapshots = []
    for i in range(count):
        # Large swings
        swing = Decimal((i % 2) * 2 - 1) * Decimal("2000")
        price = base_price + swing

        snapshot = create_snapshot(
            timestamp=base_time + timedelta(days=i),
            price=price,
        )
        snapshots.append(snapshot)

    return snapshots


def create_calm_snapshots(count: int = 50) -> list[MarketSnapshot]:
    """Create snapshots with minimal movement."""
    base_time = datetime(2024, 1, 1, tzinfo=timezone.utc)
    base_price = Decimal("50000")

    snapshots = []
    for i in range(count):
        # Very small changes
        price = base_price + Decimal(i % 3) * Decimal("10")

        snapshot = create_snapshot(
            timestamp=base_time + timedelta(days=i),
            price=price,
        )
        snapshots.append(snapshot)

    return snapshots


class TestRegimeAnalyzerBasic:
    """Test basic regime analyzer functionality."""

    def test_analyze_empty_snapshots(self) -> None:
        """Test analyzer with empty snapshots."""
        analyzer = RegimeAnalyzer()
        results = analyzer.analyze([], window_size=50)

        assert len(results) == 0

    def test_analyze_insufficient_snapshots(self) -> None:
        """Test analyzer with too few snapshots."""
        analyzer = RegimeAnalyzer()
        snapshots = create_trending_snapshots(30)
        results = analyzer.analyze(snapshots, window_size=50)

        assert len(results) == 0

    def test_analyze_single_window(self) -> None:
        """Test analyzer with exactly one window."""
        analyzer = RegimeAnalyzer()
        snapshots = create_trending_snapshots(50)
        results = analyzer.analyze(snapshots, window_size=50)

        assert len(results) >= 1
        assert results[0].start_index == 0
        assert results[0].end_index == 50


class TestRegimeClassification:
    """Test regime classification correctness."""

    def test_trending_classification(self) -> None:
        """Test classification of trending market."""
        analyzer = RegimeAnalyzer()
        snapshots = create_trending_snapshots(50)
        results = analyzer.analyze(snapshots, window_size=50)

        assert len(results) >= 1
        # Should detect trending regime
        assert results[0].regime == MarketRegime.TRENDING
        # Should have reasonable confidence
        assert results[0].confidence > Decimal("50")

    def test_ranging_classification(self) -> None:
        """Test classification of ranging market."""
        analyzer = RegimeAnalyzer()
        snapshots = create_ranging_snapshots(50)
        results = analyzer.analyze(snapshots, window_size=50)

        assert len(results) >= 1
        # Should detect ranging regime
        assert results[0].regime in [MarketRegime.RANGING, MarketRegime.CALM]

    def test_volatile_classification(self) -> None:
        """Test classification of volatile market."""
        analyzer = RegimeAnalyzer()
        snapshots = create_volatile_snapshots(50)
        results = analyzer.analyze(snapshots, window_size=50)

        assert len(results) >= 1
        # Should detect volatile regime
        assert results[0].regime == MarketRegime.VOLATILE

    def test_calm_classification(self) -> None:
        """Test classification of calm market."""
        analyzer = RegimeAnalyzer()
        snapshots = create_calm_snapshots(50)
        results = analyzer.analyze(snapshots, window_size=50)

        assert len(results) >= 1
        # Should detect calm regime
        assert results[0].regime == MarketRegime.CALM


class TestConfidenceScoring:
    """Test confidence score bounds and correctness."""

    def test_confidence_bounds(self) -> None:
        """Test that confidence is always 0-100."""
        analyzer = RegimeAnalyzer()
        snapshots = create_trending_snapshots(50)
        results = analyzer.analyze(snapshots, window_size=50)

        for result in results:
            assert result.confidence >= Decimal("0")
            assert result.confidence <= Decimal("100")

    def test_strong_trend_high_confidence(self) -> None:
        """Test that strong trend has high confidence."""
        analyzer = RegimeAnalyzer()
        snapshots = create_trending_snapshots(50)
        results = analyzer.analyze(snapshots, window_size=50)

        assert len(results) >= 1
        # Strong trend should have high confidence
        assert results[0].confidence > Decimal("60")


class TestDeterminism:
    """Test deterministic behavior."""

    def test_deterministic_output(self) -> None:
        """Test that same input produces same output."""
        analyzer1 = RegimeAnalyzer()
        analyzer2 = RegimeAnalyzer()

        snapshots = create_trending_snapshots(100)

        results1 = analyzer1.analyze(snapshots, window_size=50)
        results2 = analyzer2.analyze(snapshots, window_size=50)

        # Should produce identical results
        assert len(results1) == len(results2)

        for r1, r2 in zip(results1, results2):
            assert r1.regime == r2.regime
            assert r1.start_index == r2.start_index
            assert r1.end_index == r2.end_index
            assert r1.confidence == r2.confidence


class TestWindowOverlap:
    """Test sliding window behavior."""

    def test_overlapping_windows(self) -> None:
        """Test that windows overlap correctly."""
        analyzer = RegimeAnalyzer()
        snapshots = create_trending_snapshots(100)
        results = analyzer.analyze(snapshots, window_size=50)

        # Should have multiple overlapping windows
        assert len(results) > 1

        # Check overlap
        for i in range(len(results) - 1):
            assert results[i].end_index > results[i + 1].start_index


class TestDecimalPrecision:
    """Test Decimal precision maintained."""

    def test_confidence_is_decimal(self) -> None:
        """Test that confidence scores are Decimal."""
        analyzer = RegimeAnalyzer()
        snapshots = create_trending_snapshots(50)
        results = analyzer.analyze(snapshots, window_size=50)

        for result in results:
            assert isinstance(result.confidence, Decimal)
