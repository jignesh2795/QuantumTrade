"""
MACD Crossover Strategy — Momentum-based trend-following.

Signal logic:
- BUY  when MACD line crosses ABOVE signal line (bullish momentum)
- SELL when MACD line crosses BELOW signal line (bearish momentum)
- HOLD otherwise

MACD = EMA(12) - EMA(26)   (default periods)
Signal = EMA(9) of MACD line

Why MACD is a strong complement to SMA and RSI:
  - SMA Crossover: catches trends on slow timescales, many false signals
  - RSI Reversion: works in ranging markets, misses trends
  - MACD Crossover: momentum-sensitive, faster than SMA, more reliable than RSI
                    in trending markets. Historically strong on crypto hourly data.

Designed for $14 USDT accounts:
- Uses 40% of balance per trade (ensures Binance $5 min notional)
- Market orders only for immediate fills
- Only one position at a time
- Requires strict crossover (previous bar on one side, current on other)

Example:
    >>> strategy = MACDCrossoverStrategy(symbol="BTCUSDT")
    >>> result = strategy.evaluate(snapshot)
"""

from collections import deque
from decimal import Decimal

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.strategy.strategy import Strategy
from modules.indicators.oscillators import macd


class MACDCrossoverStrategy(Strategy):
    """
    MACD Crossover Strategy.

    Tracks its own OHLCV history internally. Generates BUY/SELL signals
    on MACD/signal line crossovers only (not just level touches).

    Attributes:
        symbol:            Trading pair (e.g., "BTCUSDT")
        fast_period:       Fast EMA period (default: 12)
        slow_period:       Slow EMA period (default: 26)
        signal_period:     Signal EMA period (default: 9)
        position_size_pct: Fraction of balance per trade (default: 0.40)
        strategy_id:       Unique strategy identifier
    """

    def __init__(
        self,
        symbol: str = "BTCUSDT",
        fast_period: int = 12,
        slow_period: int = 26,
        signal_period: int = 9,
        position_size_pct: Decimal = Decimal("0.40"),
        strategy_id: str = "macd_crossover",
    ) -> None:
        if fast_period >= slow_period:
            raise ValueError(
                f"fast_period ({fast_period}) must be less than slow_period ({slow_period})"
            )
        if fast_period < 2 or slow_period < 2 or signal_period < 2:
            raise ValueError("All periods must be >= 2")

        self.symbol           = symbol
        self.fast_period      = fast_period
        self.slow_period      = slow_period
        self.signal_period    = signal_period
        self.position_size_pct = position_size_pct
        self.strategy_id      = strategy_id

        # We need slow_period + signal_period prices for a valid MACD signal
        maxlen = slow_period + signal_period + 5
        self._prices: deque[Decimal] = deque(maxlen=maxlen)

        # Previous MACD - signal difference (for crossover detection)
        self._prev_diff: Decimal | None = None

    # ── Strategy interface ────────────────────────────────────────────────────

    def evaluate(
        self,
        snapshot: MarketSnapshot,
        positions: dict | None = None,
    ) -> StrategyResult:
        """
        Evaluate MACD crossover signal on current snapshot.

        Returns BUY on bullish crossover, SELL on bearish crossover.
        Returns HOLD while warming up or when no crossover detected.
        """
        price = snapshot.last_trade_price
        self._prices.append(price)
        prices_list = list(self._prices)

        # ── Insufficient data ─────────────────────────────────────
        min_required = self.slow_period + self.signal_period
        if len(prices_list) < min_required:
            self._prev_diff = None
            return StrategyResult(intents=[])

        # ── Compute MACD ──────────────────────────────────────────
        result = macd(
            prices_list,
            fast_period=self.fast_period,
            slow_period=self.slow_period,
            signal_period=self.signal_period,
        )
        if result is None:
            return StrategyResult(intents=[])

        macd_line, signal_line, _ = result
        current_diff = macd_line - signal_line

        # ── Detect crossover ──────────────────────────────────────
        intents = []
        if self._prev_diff is not None:
            has_position = bool(positions and self.symbol in positions
                                and not positions[self.symbol].is_closed
                                and positions[self.symbol].quantity > 0)

            # Bullish crossover: MACD line crossed above signal line
            if self._prev_diff < 0 and current_diff >= 0 and not has_position:
                qty = self._calculate_quantity(price)
                if qty is not None:
                    intents.append(TradeIntent(
                        symbol=self.symbol,
                        side="BUY",
                        order_type="MARKET",
                        quantity=qty,
                        strategy_id=self.strategy_id,
                    ))

            # Bearish crossover: MACD line crossed below signal line
            elif self._prev_diff > 0 and current_diff <= 0 and has_position:
                qty = positions[self.symbol].quantity  # type: ignore
                intents.append(TradeIntent(
                    symbol=self.symbol,
                    side="SELL",
                    order_type="MARKET",
                    quantity=qty,
                    strategy_id=self.strategy_id,
                ))

        self._prev_diff = current_diff
        return StrategyResult(intents=intents)

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _calculate_quantity(self, price: Decimal) -> Decimal | None:
        """Calculate buy quantity: 40% of a reference $14 account."""
        ref_capital  = Decimal("14")
        trade_value  = ref_capital * self.position_size_pct
        qty = trade_value / price
        # Round to 6 decimal places (Binance BTC precision)
        qty = qty.quantize(Decimal("0.000001"))
        if qty <= 0:
            return None
        return qty

    def seed_prices(self, prices: list) -> None:
        """
        Pre-load historical prices so MACD indicators are warm on startup.

        Call with the last (slow_period + signal_period + 5) closing prices,
        oldest first, before starting the live loop.

        Args:
            prices: List of closing prices (Decimal or float), oldest first.
        """
        maxlen = self._prices.maxlen or (self.slow_period + self.signal_period + 5)
        self._prices.clear()
        for p in prices[-maxlen:]:
            self._prices.append(Decimal(str(p)))
        # Recompute prev_diff from seeded data
        prices_list = list(self._prices)
        if len(prices_list) >= self.slow_period + self.signal_period:
            result = macd(prices_list, self.fast_period, self.slow_period, self.signal_period)
            if result:
                self._prev_diff = result[0] - result[1]

    def reset(self) -> None:
        """Reset all state. Call between backtests."""
        self._prices.clear()
        self._prev_diff = None

    @property
    def bars_needed(self) -> int:
        """Minimum number of bars before any signal is possible."""
        return self.slow_period + self.signal_period

    def __repr__(self) -> str:
        return (
            f"MACDCrossoverStrategy("
            f"fast={self.fast_period}, "
            f"slow={self.slow_period}, "
            f"signal={self.signal_period}, "
            f"pos_size={self.position_size_pct})"
        )
