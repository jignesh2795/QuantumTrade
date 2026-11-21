"""
Hull MA Crossover Strategy — Fastest moving average crossover.

Signal logic:
- BUY  when fast HMA crosses ABOVE slow HMA
- SELL when fast HMA crosses BELOW slow HMA

Hull Moving Average (HMA) eliminates lag almost entirely while keeping
price action smooth. Crossovers between two HMAs are much faster to
respond than SMA or EMA crossovers of the same period.

Alan Hull's formula:
  WMA(2 * WMA(n/2) - WMA(n), sqrt(n))

Why HMA is better for crypto:
  - SMA crossovers lag badly on fast-moving crypto
  - EMA is faster but still lags
  - HMA is fast AND smooth — it's the best of both
  - Less whipsawing than short EMA periods

Default: fast=9, slow=21 (faster than SMA 5/20 but with less noise)

Designed for $14 USDT accounts.
"""

from collections import deque
from decimal import Decimal

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.strategy.strategy import Strategy
from modules.indicators.moving_averages import hma


class HMACrossoverStrategy(Strategy):
    """
    Hull Moving Average Crossover Strategy.

    Faster and smoother than SMA or EMA crossovers.
    Excellent all-around trend follower for crypto.

    Attributes:
        fast_period: Fast HMA period (default: 9)
        slow_period: Slow HMA period (default: 21)
    """

    def __init__(
        self,
        symbol: str = "BTCUSDT",
        fast_period: int = 9,
        slow_period: int = 21,
        position_size_pct: Decimal = Decimal("0.30"),
        strategy_id: str = "hma_crossover",
    ) -> None:
        if fast_period >= slow_period:
            raise ValueError(f"fast_period ({fast_period}) must be < slow_period ({slow_period})")
        self.symbol = symbol
        self.fast_period = fast_period
        self.slow_period = slow_period
        self.position_size_pct = position_size_pct
        self.strategy_id = strategy_id

        # HMA needs more lookback than its period due to sqrt(n) final WMA
        import math
        needed = slow_period + int(math.sqrt(slow_period)) + 10
        self._prices: deque[Decimal] = deque(maxlen=needed)

        self._prev_fast: Decimal | None = None
        self._prev_slow: Decimal | None = None
        self._in_position = False
        self._position_quantity = Decimal("0")

    def evaluate(self, snapshot: MarketSnapshot, positions: dict = None) -> StrategyResult:
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        self._prices.append(snapshot.close_price)
        prices = list(self._prices)

        if positions:
            pos = positions.get(self.symbol)
            if pos and not pos.is_closed:
                self._in_position = True
                self._position_quantity = pos.quantity
            elif pos and pos.is_closed:
                self._in_position = False

        curr_fast = hma(prices, self.fast_period)
        curr_slow = hma(prices, self.slow_period)
        intents: list[TradeIntent] = []

        if (curr_fast is not None and curr_slow is not None
                and self._prev_fast is not None and self._prev_slow is not None):

            was_below = self._prev_fast <= self._prev_slow
            is_above = curr_fast > curr_slow
            was_above = self._prev_fast >= self._prev_slow
            is_below = curr_fast < curr_slow

            if was_below and is_above and not self._in_position:
                qty = self._calc_qty(snapshot.last_trade_price)
                if qty:
                    intents.append(TradeIntent(symbol=self.symbol, side="BUY",
                                               order_type="MARKET", quantity=qty,
                                               strategy_id=self.strategy_id))
                    self._in_position = True
                    self._position_quantity = qty

            elif was_above and is_below and self._in_position and self._position_quantity > 0:
                intents.append(TradeIntent(symbol=self.symbol, side="SELL",
                                           order_type="MARKET",
                                           quantity=self._position_quantity,
                                           strategy_id=self.strategy_id))
                self._in_position = False
                self._position_quantity = Decimal("0")

        self._prev_fast = curr_fast
        self._prev_slow = curr_slow
        return StrategyResult(strategy_id=self.strategy_id, symbol=self.symbol,
                              timestamp=now, intents=tuple(intents))

    def _calc_qty(self, price: Decimal) -> Decimal | None:
        if price <= 0:
            return None
        notional = max(Decimal("14") * self.position_size_pct, Decimal("6"))
        notional = min(notional, Decimal("14"))
        qty = (notional / price).quantize(Decimal("0.000001"))
        return qty if qty * price >= Decimal("5.50") else None

    def seed_prices(self, prices: list) -> None:
        import math
        needed = self.slow_period + int(math.sqrt(self.slow_period)) + 10
        for p in prices[-needed:]:
            self._prices.append(Decimal(str(p)))
        ps = list(self._prices)
        self._prev_fast = hma(ps, self.fast_period)
        self._prev_slow = hma(ps, self.slow_period)

    def reset(self) -> None:
        self._prices.clear()
        self._prev_fast = None
        self._prev_slow = None
        self._in_position = False
        self._position_quantity = Decimal("0")
