"""
CCI Strategy — Momentum-based entries using Commodity Channel Index.

Signal logic:
- BUY  when CCI crosses ABOVE +100 (strong bullish momentum breakout)
- SELL when CCI crosses BELOW -100 (strong bearish momentum breakout)
       OR when CCI crosses back below +100 from above (momentum exhaustion)

CCI > +100: Price is significantly above recent average → bullish momentum
CCI < -100: Price is significantly below recent average → bearish or mean-revert

Two modes:
  momentum  — BUY when CCI crosses above +100 (trade the trend)
  reversion — BUY when CCI crosses below -100 (bet on bounce)

Default: momentum mode — works better in trending crypto markets.

Designed for $14 USDT accounts.
"""

from collections import deque
from decimal import Decimal

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.strategy.strategy import Strategy
from modules.indicators.oscillators import cci


class CCIStrategy(Strategy):
    """
    Commodity Channel Index Strategy.

    Attributes:
        period:       CCI lookback period (default: 20)
        threshold:    Level for overbought/oversold (default: 100)
        mode:         'momentum' or 'reversion' (default: 'momentum')
    """

    def __init__(
        self,
        symbol: str = "BTCUSDT",
        period: int = 20,
        threshold: Decimal = Decimal("100"),
        mode: str = "momentum",
        position_size_pct: Decimal = Decimal("0.30"),
        strategy_id: str = "cci",
    ) -> None:
        self.symbol = symbol
        self.period = period
        self.threshold = threshold
        self.mode = mode
        self.position_size_pct = position_size_pct
        self.strategy_id = strategy_id

        needed = period + 5
        self._highs: deque[Decimal] = deque(maxlen=needed)
        self._lows: deque[Decimal] = deque(maxlen=needed)
        self._closes: deque[Decimal] = deque(maxlen=needed)

        self._prev_cci: Decimal | None = None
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

        curr_cci = cci(list(self._highs), list(self._lows), list(self._closes), self.period)
        intents: list[TradeIntent] = []

        if curr_cci is not None and self._prev_cci is not None:
            if self.mode == "momentum":
                # BUY when CCI crosses above +threshold
                if self._prev_cci <= self.threshold and curr_cci > self.threshold and not self._in_position:
                    qty = self._calc_qty(price)
                    if qty:
                        intents.append(TradeIntent(symbol=self.symbol, side="BUY",
                                                   order_type="MARKET", quantity=qty,
                                                   strategy_id=self.strategy_id))
                        self._in_position = True
                        self._position_quantity = qty
                # SELL when CCI crosses back below +threshold
                elif self._prev_cci >= self.threshold and curr_cci < self.threshold and self._in_position:
                    intents.append(TradeIntent(symbol=self.symbol, side="SELL",
                                               order_type="MARKET",
                                               quantity=self._position_quantity,
                                               strategy_id=self.strategy_id))
                    self._in_position = False
                    self._position_quantity = Decimal("0")

            else:  # reversion
                # BUY when CCI bounces back up from below -threshold
                if self._prev_cci <= -self.threshold and curr_cci > -self.threshold and not self._in_position:
                    qty = self._calc_qty(price)
                    if qty:
                        intents.append(TradeIntent(symbol=self.symbol, side="BUY",
                                                   order_type="MARKET", quantity=qty,
                                                   strategy_id=self.strategy_id))
                        self._in_position = True
                        self._position_quantity = qty
                # SELL when CCI crosses above +threshold (overbought after reversion)
                elif curr_cci > self.threshold and self._in_position:
                    intents.append(TradeIntent(symbol=self.symbol, side="SELL",
                                               order_type="MARKET",
                                               quantity=self._position_quantity,
                                               strategy_id=self.strategy_id))
                    self._in_position = False
                    self._position_quantity = Decimal("0")

        self._prev_cci = curr_cci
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
        needed = self.period + 5
        for p in prices[-needed:]:
            d = Decimal(str(p))
            self._highs.append(d * Decimal("1.001"))
            self._lows.append(d * Decimal("0.999"))
            self._closes.append(d)
        self._prev_cci = cci(list(self._highs), list(self._lows),
                             list(self._closes), self.period)

    def reset(self) -> None:
        self._highs.clear()
        self._lows.clear()
        self._closes.clear()
        self._prev_cci = None
        self._in_position = False
        self._position_quantity = Decimal("0")
