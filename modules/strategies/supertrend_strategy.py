"""
Supertrend Strategy — ATR-based trailing stop trend follower.

Signal logic:
- BUY  when Supertrend flips to uptrend direction (+1)
        Price closes above the Supertrend line → bullish
- SELL when Supertrend flips to downtrend direction (-1)
        Price closes below the Supertrend line → bearish

Why Supertrend works on crypto:
  Unlike SMA crossovers which use two arbitrary MA periods, Supertrend
  uses volatility (ATR) to set its band. In volatile markets the band
  widens (fewer, higher-quality signals). In calm markets it tightens
  (more signals). This automatic adaptation makes it very effective on
  crypto which cycles through both regimes.

  Default: period=10, multiplier=3 (from the original Supertrend paper).
  Lower multiplier → more sensitive, more trades, smaller moves captured.
  Higher multiplier → less sensitive, fewer trades, larger moves captured.

Designed for $14 USDT accounts.
"""

from collections import deque
from decimal import Decimal

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.strategy.strategy import Strategy
from modules.indicators.oscillators import supertrend


class SupertrendStrategy(Strategy):
    """
    Supertrend Strategy.

    One of the most reliable trend-following indicators for crypto.
    Provides clear BUY/SELL signals with built-in volatility adjustment.

    Attributes:
        period:     ATR period (default: 10)
        multiplier: ATR multiplier for bands (default: 3)
    """

    def __init__(
        self,
        symbol: str = "BTCUSDT",
        period: int = 10,
        multiplier: Decimal = Decimal("3"),
        position_size_pct: Decimal = Decimal("0.30"),
        strategy_id: str = "supertrend",
    ) -> None:
        self.symbol = symbol
        self.period = period
        self.multiplier = multiplier
        self.position_size_pct = position_size_pct
        self.strategy_id = strategy_id

        needed = period * 3 + 5
        self._highs: deque[Decimal] = deque(maxlen=needed)
        self._lows: deque[Decimal] = deque(maxlen=needed)
        self._closes: deque[Decimal] = deque(maxlen=needed)

        self._prev_direction: int | None = None
        self._in_position = False
        self._position_quantity = Decimal("0")

    def evaluate(self, snapshot: MarketSnapshot, positions: dict = None) -> StrategyResult:
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        price = snapshot.last_trade_price
        self._highs.append(snapshot.high_price if snapshot.high_price else price)
        self._lows.append(snapshot.low_price if snapshot.low_price else price)
        self._closes.append(snapshot.close_price)

        if positions:
            pos = positions.get(self.symbol)
            if pos and not pos.is_closed:
                self._in_position = True
                self._position_quantity = pos.quantity
            elif pos and pos.is_closed:
                self._in_position = False

        result = supertrend(list(self._highs), list(self._lows), list(self._closes),
                            self.period, self.multiplier)
        intents: list[TradeIntent] = []

        if result is not None and self._prev_direction is not None:
            _, curr_direction = result

            # Flipped to uptrend → BUY
            if self._prev_direction == -1 and curr_direction == 1 and not self._in_position:
                qty = self._calc_qty(price)
                if qty:
                    intents.append(TradeIntent(symbol=self.symbol, side="BUY",
                                               order_type="MARKET", quantity=qty,
                                               strategy_id=self.strategy_id))
                    self._in_position = True
                    self._position_quantity = qty

            # Flipped to downtrend → SELL
            elif self._prev_direction == 1 and curr_direction == -1 and self._in_position:
                intents.append(TradeIntent(symbol=self.symbol, side="SELL",
                                           order_type="MARKET",
                                           quantity=self._position_quantity,
                                           strategy_id=self.strategy_id))
                self._in_position = False
                self._position_quantity = Decimal("0")

        if result is not None:
            _, self._prev_direction = result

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
        needed = self.period * 3 + 5
        for p in prices[-needed:]:
            d = Decimal(str(p))
            self._highs.append(d * Decimal("1.001"))
            self._lows.append(d * Decimal("0.999"))
            self._closes.append(d)
        result = supertrend(list(self._highs), list(self._lows),
                            list(self._closes), self.period, self.multiplier)
        if result:
            _, self._prev_direction = result

    def reset(self) -> None:
        self._highs.clear()
        self._lows.clear()
        self._closes.clear()
        self._prev_direction = None
        self._in_position = False
        self._position_quantity = Decimal("0")
