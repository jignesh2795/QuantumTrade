"""
Donchian Channel Breakout Strategy — Trade price breakouts of N-period range.

Signal logic:
- BUY  when current price breaks ABOVE the highest high of last N periods
        Classic turtle trading entry: price is making a new N-period high
- SELL when current price breaks BELOW the lowest low of last N periods
        OR when price retraces to the middle band (take-profit)

Why Donchian Breakout works:
  Richard Dennis and Bill Eckhardt (the Turtle Traders) proved this
  approach works across markets. The idea: if price breaks to a new
  high, something fundamental has changed — trend is starting.
  On crypto, where news can trigger sudden regime changes, Donchian
  catches the early part of big moves.

  Breakout period: 20 (4 weeks of daily or 20 hours on hourly data)
  Exit: when price breaks the opposite channel (different period)
  or falls back through the middle band.

Designed for $14 USDT accounts.
"""

from collections import deque
from decimal import Decimal

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.strategy.strategy import Strategy
from modules.indicators.oscillators import donchian


class DonchianBreakoutStrategy(Strategy):
    """
    Donchian Channel Breakout Strategy.

    Enters on new N-period highs/lows. Exits when price retraces
    to the middle band.

    Attributes:
        entry_period: Lookback for entry breakout (default: 20)
        exit_period:  Lookback for exit signal (default: 10)
    """

    def __init__(
        self,
        symbol: str = "BTCUSDT",
        entry_period: int = 20,
        exit_period: int = 10,
        position_size_pct: Decimal = Decimal("0.30"),
        strategy_id: str = "donchian_breakout",
    ) -> None:
        self.symbol = symbol
        self.entry_period = entry_period
        self.exit_period = exit_period
        self.position_size_pct = position_size_pct
        self.strategy_id = strategy_id

        needed = entry_period + 5
        self._highs: deque[Decimal] = deque(maxlen=needed)
        self._lows: deque[Decimal] = deque(maxlen=needed)
        self._closes: deque[Decimal] = deque(maxlen=needed)

        self._in_position = False
        self._position_quantity = Decimal("0")
        self._prev_high: Decimal | None = None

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

        entry_ch = donchian(list(self._highs), list(self._lows), self.entry_period)
        exit_ch = donchian(list(self._highs), list(self._lows), self.exit_period)
        intents: list[TradeIntent] = []

        if entry_ch and exit_ch:
            entry_upper, entry_mid, entry_lower = entry_ch
            exit_upper, exit_mid, exit_lower = exit_ch

            # Breakout above entry upper band (new N-period high)
            if (price >= entry_upper and not self._in_position
                    and self._prev_high is not None and price > self._prev_high):
                qty = self._calc_qty(price)
                if qty:
                    intents.append(TradeIntent(symbol=self.symbol, side="BUY",
                                               order_type="MARKET", quantity=qty,
                                               strategy_id=self.strategy_id))
                    self._in_position = True
                    self._position_quantity = qty

            # Exit: price falls back to exit middle band
            elif self._in_position and price <= exit_mid:
                intents.append(TradeIntent(symbol=self.symbol, side="SELL",
                                           order_type="MARKET",
                                           quantity=self._position_quantity,
                                           strategy_id=self.strategy_id))
                self._in_position = False
                self._position_quantity = Decimal("0")

        self._prev_high = self._highs[-1] if self._highs else None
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
        needed = self.entry_period + 5
        for p in prices[-needed:]:
            d = Decimal(str(p))
            self._highs.append(d * Decimal("1.001"))
            self._lows.append(d * Decimal("0.999"))
            self._closes.append(d)

    def reset(self) -> None:
        self._highs.clear()
        self._lows.clear()
        self._closes.clear()
        self._in_position = False
        self._position_quantity = Decimal("0")
        self._prev_high = None
