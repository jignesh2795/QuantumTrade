"""
Stochastic Strategy — Mean reversion using %K/%D crossovers in extreme zones.

Signal logic:
- BUY  when %K crosses ABOVE %D while both are in oversold zone (< 20)
        Price is statistically cheap and momentum is turning up.
- SELL when %K crosses BELOW %D while both are in overbought zone (> 80)
        Price is statistically expensive and momentum is turning down.
- HOLD otherwise (including when crossover happens in neutral zone)

Stochastic works well in ranging/sideways markets. Combine with a trend
filter (ADX < 25) for best results. In strong trends it will give false
signals as price stays overbought/oversold for extended periods.

Designed for $14 USDT accounts.
"""

from collections import deque
from decimal import Decimal

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.strategy.strategy import Strategy
from modules.indicators.oscillators import stochastic


class StochasticStrategy(Strategy):
    """
    Stochastic Oscillator Strategy.

    Uses %K/%D crossovers inside overbought/oversold zones for signals.
    Best for ranging markets.

    Attributes:
        k_period:    %K lookback (default: 14)
        d_period:    %D smoothing (default: 3)
        oversold:    %K/%D threshold for buy signal (default: 20)
        overbought:  %K/%D threshold for sell signal (default: 80)
    """

    def __init__(
        self,
        symbol: str = "BTCUSDT",
        k_period: int = 14,
        d_period: int = 3,
        oversold: Decimal = Decimal("20"),
        overbought: Decimal = Decimal("80"),
        position_size_pct: Decimal = Decimal("0.30"),
        strategy_id: str = "stochastic",
    ) -> None:
        self.symbol = symbol
        self.k_period = k_period
        self.d_period = d_period
        self.oversold = oversold
        self.overbought = overbought
        self.position_size_pct = position_size_pct
        self.strategy_id = strategy_id

        needed = k_period + d_period + 5
        self._highs: deque[Decimal] = deque(maxlen=needed)
        self._lows: deque[Decimal] = deque(maxlen=needed)
        self._closes: deque[Decimal] = deque(maxlen=needed)

        self._prev_k: Decimal | None = None
        self._prev_d: Decimal | None = None
        self._in_position = False
        self._position_quantity = Decimal("0")

    def evaluate(self, snapshot: MarketSnapshot, positions: dict = None) -> StrategyResult:
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        self._highs.append(snapshot.high_price if snapshot.high_price else snapshot.last_trade_price)
        self._lows.append(snapshot.low_price if snapshot.low_price else snapshot.last_trade_price)
        self._closes.append(snapshot.close_price)

        if positions:
            pos = positions.get(self.symbol)
            if pos and not pos.is_closed:
                self._in_position = True
                self._position_quantity = pos.quantity
            elif pos and pos.is_closed:
                self._in_position = False

        result = stochastic(list(self._highs), list(self._lows), list(self._closes),
                            self.k_period, self.d_period)
        intents: list[TradeIntent] = []

        if result and self._prev_k is not None and self._prev_d is not None:
            curr_k, curr_d = result

            # %K crosses above %D in oversold zone → BUY
            if (self._prev_k <= self._prev_d and curr_k > curr_d
                    and curr_k < self.oversold and not self._in_position):
                qty = self._calc_qty(snapshot.last_trade_price)
                if qty:
                    intents.append(TradeIntent(symbol=self.symbol, side="BUY",
                                               order_type="MARKET", quantity=qty,
                                               strategy_id=self.strategy_id))
                    self._in_position = True
                    self._position_quantity = qty

            # %K crosses below %D in overbought zone → SELL
            elif (self._prev_k >= self._prev_d and curr_k < curr_d
                  and curr_k > self.overbought and self._in_position):
                intents.append(TradeIntent(symbol=self.symbol, side="SELL",
                                           order_type="MARKET",
                                           quantity=self._position_quantity,
                                           strategy_id=self.strategy_id))
                self._in_position = False
                self._position_quantity = Decimal("0")

        if result:
            self._prev_k, self._prev_d = result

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
        needed = self.k_period + self.d_period + 5
        for p in prices[-needed:]:
            d = Decimal(str(p))
            self._highs.append(d * Decimal("1.001"))
            self._lows.append(d * Decimal("0.999"))
            self._closes.append(d)
        closes = list(self._closes)
        highs = list(self._highs)
        lows = list(self._lows)
        result = stochastic(highs, lows, closes, self.k_period, self.d_period)
        if result:
            self._prev_k, self._prev_d = result

    def reset(self) -> None:
        self._highs.clear()
        self._lows.clear()
        self._closes.clear()
        self._prev_k = None
        self._prev_d = None
        self._in_position = False
        self._position_quantity = Decimal("0")
