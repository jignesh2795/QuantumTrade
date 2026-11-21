"""
EMA Crossover Strategy — Faster trend-following than SMA.

Signal logic:
- BUY  when fast EMA crosses ABOVE slow EMA (golden cross)
- SELL when fast EMA crosses BELOW slow EMA (death cross)

Why EMA over SMA:
  EMA gives exponentially more weight to recent prices. This means it
  responds faster to price changes — catching trends earlier and exiting
  sooner. On volatile crypto markets this is usually an advantage.
  Default periods: fast=9, slow=21 (shorter than SMA defaults because
  EMA is already faster).

Designed for $14 USDT accounts:
- 30% of balance per trade
- Market orders only
- One position at a time
"""

from collections import deque
from decimal import Decimal

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.strategy.strategy import Strategy
from modules.indicators.moving_averages import ema


class EMACrossoverStrategy(Strategy):
    """
    EMA Crossover Strategy.

    Faster signals than SMA Crossover. Better suited for 1h crypto data
    where trends move quickly.
    """

    def __init__(
        self,
        symbol: str = "BTCUSDT",
        fast_period: int = 9,
        slow_period: int = 21,
        position_size_pct: Decimal = Decimal("0.30"),
        strategy_id: str = "ema_crossover",
    ) -> None:
        if fast_period >= slow_period:
            raise ValueError(f"fast_period ({fast_period}) must be < slow_period ({slow_period})")
        self.symbol = symbol
        self.fast_period = fast_period
        self.slow_period = slow_period
        self.position_size_pct = position_size_pct
        self.strategy_id = strategy_id

        self._prices: deque[Decimal] = deque(maxlen=slow_period + 5)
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

        current_fast = ema(prices, self.fast_period)
        current_slow = ema(prices, self.slow_period)
        intents: list[TradeIntent] = []

        if (current_fast is not None and current_slow is not None
                and self._prev_fast is not None and self._prev_slow is not None):

            was_below = self._prev_fast <= self._prev_slow
            is_above = current_fast > current_slow
            was_above = self._prev_fast >= self._prev_slow
            is_below = current_fast < current_slow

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

        self._prev_fast = current_fast
        self._prev_slow = current_slow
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
        needed = self.slow_period + 5
        seed = [Decimal(str(p)) for p in prices[-needed:]]
        self._prices.clear()
        self._prices.extend(seed)
        if len(seed) >= self.slow_period:
            self._prev_fast = ema(seed, self.fast_period)
            self._prev_slow = ema(seed, self.slow_period)

    def reset(self) -> None:
        self._prices.clear()
        self._prev_fast = None
        self._prev_slow = None
        self._in_position = False
        self._position_quantity = Decimal("0")
