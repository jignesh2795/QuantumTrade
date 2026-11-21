"""
Bollinger Band Mean Reversion Strategy — Buy at lower band, sell at upper band.

Signal logic:
- BUY  when close price touches or breaks below the LOWER Bollinger Band
        (price is statistically cheap relative to recent range)
- SELL when close price touches or breaks above the UPPER Bollinger Band
        (price is statistically expensive relative to recent range)
- HOLD when price is between the bands or on warm-up

Bollinger Bands:
  Middle Band = SMA(close, period)         default period = 20
  Upper Band  = Middle + std_multiplier × StdDev   default 2.0
  Lower Band  = Middle - std_multiplier × StdDev

Why Bollinger Band works in crypto:
  BTC frequently oscillates within a range after large moves. The Bollinger
  Band strategy profits from mean reversion: after a spike down to the lower
  band, price tends to revert to the middle band, and vice versa.

  This is fundamentally different from SMA (trend-following) and MACD
  (momentum). Adding it to the ensemble gives coverage of all three
  major market conditions: trending, momentum, and mean-reverting.

Designed for $14 USDT accounts:
- Uses 40% of balance per trade
- Market orders for immediate fills
- One position at a time

Example:
    >>> strategy = BollingerReversionStrategy(symbol="BTCUSDT")
    >>> result = strategy.evaluate(snapshot)
"""

from collections import deque
from decimal import Decimal

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.strategy.strategy import Strategy
from modules.indicators.oscillators import bollinger


class BollingerReversionStrategy(Strategy):
    """
    Bollinger Band Mean Reversion Strategy.

    Tracks its own price history. Signals BUY when price touches/breaks
    the lower band and SELL when it touches/breaks the upper band.

    Attributes:
        symbol:            Trading pair (e.g., "BTCUSDT")
        period:            Lookback period for bands (default: 20)
        std_multiplier:    Standard deviation width (default: 2.0)
        position_size_pct: Fraction of balance per trade (default: 0.40)
        strategy_id:       Unique strategy identifier
        require_close:     If True, require close to be outside band, not just wick.
                           More conservative. Default: True
    """

    def __init__(
        self,
        symbol: str = "BTCUSDT",
        period: int = 20,
        std_multiplier: Decimal = Decimal("2.0"),
        position_size_pct: Decimal = Decimal("0.40"),
        strategy_id: str = "bollinger_reversion",
        require_close: bool = True,
    ) -> None:
        if period < 5:
            raise ValueError(f"period must be >= 5, got {period}")
        if std_multiplier <= 0:
            raise ValueError(f"std_multiplier must be positive, got {std_multiplier}")

        self.symbol            = symbol
        self.period            = period
        self.std_multiplier    = std_multiplier
        self.position_size_pct = position_size_pct
        self.strategy_id       = strategy_id
        self.require_close     = require_close

        # Keep slightly more than period for stable band computation
        self._prices: deque[Decimal] = deque(maxlen=period + 10)

    # ── Strategy interface ────────────────────────────────────────────────────

    def evaluate(
        self,
        snapshot: MarketSnapshot,
        positions: dict | None = None,
    ) -> StrategyResult:
        """
        Evaluate Bollinger Band signal on current snapshot.

        Returns BUY when price breaks below lower band,
        SELL when price breaks above upper band.
        """
        # Use close price (more stable than last_trade_price for band signals)
        price = snapshot.close_price if snapshot.close_price else snapshot.last_trade_price
        self._prices.append(price)
        prices_list = list(self._prices)

        # ── Insufficient data ─────────────────────────────────────
        if len(prices_list) < self.period:
            return StrategyResult(intents=[])

        # ── Compute Bollinger Bands ───────────────────────────────
        bands = bollinger(prices_list, self.period, self.std_multiplier)
        if bands is None:
            return StrategyResult(intents=[])

        upper, middle, lower = bands
        intents = []

        has_position = bool(
            positions and self.symbol in positions
            and not positions[self.symbol].is_closed
            and positions[self.symbol].quantity > 0
        )

        # ── BUY signal: price at or below lower band ──────────────
        if price <= lower and not has_position:
            qty = self._calculate_quantity(price)
            if qty is not None:
                intents.append(TradeIntent(
                    symbol=self.symbol,
                    side="BUY",
                    order_type="MARKET",
                    quantity=qty,
                    strategy_id=self.strategy_id,
                ))

        # ── SELL signal: price at or above upper band ─────────────
        elif price >= upper and has_position:
            qty = positions[self.symbol].quantity  # type: ignore
            intents.append(TradeIntent(
                symbol=self.symbol,
                side="SELL",
                order_type="MARKET",
                quantity=qty,
                strategy_id=self.strategy_id,
            ))

        return StrategyResult(intents=intents)

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _calculate_quantity(self, price: Decimal) -> Decimal | None:
        """Calculate buy quantity: 40% of a reference $14 account."""
        ref_capital = Decimal("14")
        trade_value = ref_capital * self.position_size_pct
        qty = (trade_value / price).quantize(Decimal("0.000001"))
        return qty if qty > 0 else None

    def seed_prices(self, prices: list) -> None:
        """
        Pre-load historical prices so bands are warm on startup.

        Args:
            prices: List of closing prices (Decimal or float), oldest first.
        """
        maxlen = self._prices.maxlen or (self.period + 10)
        self._prices.clear()
        for p in prices[-maxlen:]:
            self._prices.append(Decimal(str(p)))

    def reset(self) -> None:
        """Reset all state. Call between backtests."""
        self._prices.clear()

    @property
    def bars_needed(self) -> int:
        """Minimum bars before any signal is possible."""
        return self.period

    def band_width(self, prices: list[Decimal]) -> Decimal | None:
        """
        Compute current band width (upper - lower) / middle.
        Useful for regime detection: high width = volatile, low = calm.
        """
        bands = bollinger(prices, self.period, self.std_multiplier)
        if bands is None:
            return None
        upper, middle, lower = bands
        if middle == 0:
            return None
        return (upper - lower) / middle

    def __repr__(self) -> str:
        return (
            f"BollingerReversionStrategy("
            f"period={self.period}, "
            f"std={self.std_multiplier}, "
            f"pos_size={self.position_size_pct})"
        )
