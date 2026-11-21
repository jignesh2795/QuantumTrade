"""
RegimeAnalyzer - Deterministic market regime classifier.

This module implements regime detection using pure price-based analysis
without external indicators or libraries.

Classes:
    RegimeAnalyzer: Sliding window regime classifier

Architectural rationale:
    - Pure functions (no side effects)
    - Deterministic classification
    - No external dependencies
    - Manual implementation of all logic
"""

from decimal import Decimal

from core.contracts.market_snapshot import MarketSnapshot
from core.robustness.regime import MarketRegime, RegimeResult


class RegimeAnalyzer:
    """
    Deterministic market regime classifier.

    Classifies market conditions using sliding window analysis
    of price movements. No external indicators or randomness.

    Classification Rules:
        TRENDING: Strong directional movement (linear regression fit)
        RANGING: Price bounded within range (mean reversion)
        VOLATILE: High price variance relative to mean
        CALM: Low price variance, minimal movement

    Example:
        >>> analyzer = RegimeAnalyzer()
        >>> snapshots = [...]  # Historical data
        >>> regimes = analyzer.analyze(snapshots, window_size=50)
        >>>
        >>> for regime in regimes:
        ...     print(f"{regime.regime.value}: {regime.confidence}%")
    """

    def analyze(
        self,
        snapshots: list[MarketSnapshot],
        window_size: int = 50,
    ) -> list[RegimeResult]:
        """
        Classify market regimes using sliding window.

        Args:
            snapshots: Historical market snapshots
            window_size: Size of analysis window

        Returns:
            List of RegimeResult for each window

        Note:
            This is deterministic. Same inputs produce same outputs.

        Example:
            >>> snapshots = load_historical_data()
            >>> regimes = analyzer.analyze(snapshots, window_size=30)
        """
        if len(snapshots) < window_size:
            return []

        results: list[RegimeResult] = []
        
        # Slide window across snapshots
        for start_idx in range(0, len(snapshots) - window_size + 1, window_size // 2):
            end_idx = start_idx + window_size

            # Extract window
            window = snapshots[start_idx:end_idx]

            # Classify regime
            regime, confidence = self._classify_window(window)

            result = RegimeResult(
                regime=regime,
                start_index=start_idx,
                end_index=end_idx,
                confidence=confidence,
            )
            results.append(result)

        return results

    def _classify_window(
        self,
        window: list[MarketSnapshot],
    ) -> tuple[MarketRegime, Decimal]:
        """
        Classify regime for single window.

        Args:
            window: Market snapshots for this window

        Returns:
            Tuple of (regime, confidence)
        """
        # Extract prices
        prices = [snap.last_trade_price for snap in window]

        # Calculate metrics
        trend_strength = self._calculate_trend_strength(prices)
        range_strength = self._calculate_range_strength(prices)
        volatility = self._calculate_volatility(prices)

        # Classify based on metrics
        # Order matters: volatile and calm take priority over trending/ranging
        if volatility > Decimal("0.03"):  # >3% CV = volatile
            return MarketRegime.VOLATILE, self._calculate_confidence(volatility * Decimal("10"))
        elif volatility < Decimal("0.005"):  # <0.5% CV = calm (near-flat)
            return MarketRegime.CALM, self._calculate_confidence(Decimal("1") - volatility * Decimal("10"))
        elif trend_strength > Decimal("0.7"):
            return MarketRegime.TRENDING, self._calculate_confidence(trend_strength)
        elif range_strength > Decimal("0.6"):
            return MarketRegime.RANGING, self._calculate_confidence(range_strength)
        else:
            return MarketRegime.CALM, self._calculate_confidence(Decimal("1") - volatility * Decimal("10"))

    def _calculate_trend_strength(self, prices: list[Decimal]) -> Decimal:
        """
        Calculate trend strength using linear regression R-squared.

        Args:
            prices: Price series

        Returns:
            Trend strength (0-1)
        """
        if len(prices) < 2:
            return Decimal("0")

        n = Decimal(len(prices))

        # Calculate means
        x_mean = (n - Decimal("1")) / Decimal("2")  # 0, 1, 2, ... n-1 mean
        y_mean = sum(prices, Decimal("0")) / n

        # Calculate sums for regression
        ss_xy = Decimal("0")
        ss_xx = Decimal("0")
        ss_yy = Decimal("0")

        for i, price in enumerate(prices):
            x_diff = Decimal(i) - x_mean
            y_diff = price - y_mean

            ss_xy += x_diff * y_diff
            ss_xx += x_diff * x_diff
            ss_yy += y_diff * y_diff

        # Avoid division by zero
        if ss_xx == 0 or ss_yy == 0:
            return Decimal("0")

        # R-squared
        r_squared = (ss_xy * ss_xy) / (ss_xx * ss_yy)

        # Clamp to [0, 1]
        return max(Decimal("0"), min(Decimal("1"), r_squared))

    def _calculate_range_strength(self, prices: list[Decimal]) -> Decimal:
        """
        Calculate range-bound strength.

        Measures how well price stays within a range (mean reversion).

        Args:
            prices: Price series

        Returns:
            Range strength (0-1)
        """
        if len(prices) < 2:
            return Decimal("0")

        # Find max and min
        price_max = max(prices)
        price_min = min(prices)
        price_range = price_max - price_min

        if price_range == 0:
            return Decimal("1")  # Perfect range (flat)

        # Calculate mean
        price_mean = sum(prices, Decimal("0")) / Decimal(len(prices))

        # Count how many prices are near the boundaries
        boundary_threshold = price_range * Decimal("0.2")  # 20% from edges
        near_boundary = 0

        for price in prices:
            distance_from_top = abs(price - price_max)
            distance_from_bottom = abs(price - price_min)

            if distance_from_top < boundary_threshold or distance_from_bottom < boundary_threshold:
                near_boundary += 1

        # Higher ratio = stronger ranging behavior
        ratio = Decimal(near_boundary) / Decimal(len(prices))

        return ratio

    def _calculate_volatility(self, prices: list[Decimal]) -> Decimal:
        """
        Calculate price volatility (coefficient of variation).

        Args:
            prices: Price series

        Returns:
            Volatility measure (0+)
        """
        if len(prices) < 2:
            return Decimal("0")

        # Calculate mean
        mean = sum(prices, Decimal("0")) / Decimal(len(prices))

        if mean == 0:
            return Decimal("0")

        # Calculate standard deviation
        variance = sum(
            (price - mean) ** 2 for price in prices
        ) / Decimal(len(prices))

        std_dev = variance.sqrt()

        # Coefficient of variation (normalized volatility)
        cv = std_dev / mean

        return cv

    def _calculate_confidence(self, strength: Decimal) -> Decimal:
        """
        Convert strength metric to confidence score (0-100).

        Args:
            strength: Strength metric (0-1+)

        Returns:
            Confidence score (0-100)
        """
        # Clamp to [0, 1]
        strength = max(Decimal("0"), min(Decimal("1"), strength))

        # Scale to 0-100
        confidence = strength * Decimal("100")

        return confidence
