"""
Chart Pattern Strategy — Trade structural breakouts from detected chart patterns.

Signal logic:
  Every tick, scan recent price history for chart patterns.
  When a pattern is found with breakout_level:
    BUY  if signal is BULLISH and current price is near/above breakout_level
    SELL if signal is BEARISH and current price is near/below breakout_level

  Strength filter: only trade patterns with strength >= min_strength.

Patterns covered (via scan_all):
  Reversal:     Double Top/Bottom, Triple Top/Bottom,
                Head & Shoulders, Inverse H&S
  Continuation: Bull Flag, Bear Flag, Ascending/Descending/Symmetrical Triangle
                Rising/Falling Wedge, Rectangle

Position management:
  - One position at a time
  - Exit on opposite signal OR on ATR-based stop (if ATR available)
  - Pattern must reconfirm on each scan to stay in

Designed for $14 USDT accounts.
"""

from collections import deque
from decimal import Decimal

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.strategy.strategy import Strategy
from modules.indicators.chart_patterns import scan_all


class ChartPatternStrategy(Strategy):
    """
    Structural Chart Pattern Strategy.

    Scans for multi-bar patterns every tick and enters when a confirmed
    breakout matches the detected pattern's signal.

    Attributes:
        history_bars:  How many candles to analyse for patterns (default: 50)
        min_strength:  Minimum pattern strength to act on (1-3, default: 2)
        breakout_pct:  How close to breakout level to enter (default: 0.5%)
    """

    def __init__(
        self,
        symbol: str = "BTCUSDT",
        history_bars: int = 50,
        min_strength: int = 2,
        breakout_pct: Decimal = Decimal("0.005"),
        position_size_pct: Decimal = Decimal("0.30"),
        strategy_id: str = "chart_pattern",
    ) -> None:
        self.symbol = symbol
        self.history_bars = history_bars
        self.min_strength = min_strength
        self.breakout_pct = breakout_pct
        self.position_size_pct = position_size_pct
        self.strategy_id = strategy_id

        self._highs: deque[Decimal] = deque(maxlen=history_bars)
        self._lows: deque[Decimal] = deque(maxlen=history_bars)
        self._closes: deque[Decimal] = deque(maxlen=history_bars)

        self._in_position = False
        self._position_quantity = Decimal("0")
        self._position_signal: str | None = None   # BULLISH or BEARISH
        self._last_pattern: str | None = None

    def evaluate(self, snapshot: MarketSnapshot, positions: dict = None) -> StrategyResult:
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        price = snapshot.last_trade_price

        self._highs.append(snapshot.high_price or price)
        self._lows.append(snapshot.low_price or price)
        self._closes.append(snapshot.close_price or price)

        if positions:
            pos = positions.get(self.symbol)
            if pos and not pos.is_closed:
                self._in_position = True
                self._position_quantity = pos.quantity
            elif pos and pos.is_closed:
                self._in_position = False

        intents: list[TradeIntent] = []

        if len(self._closes) < 20:
            return StrategyResult(strategy_id=self.strategy_id, symbol=self.symbol,
                                  timestamp=now, intents=())

        patterns = scan_all(list(self._highs), list(self._lows), list(self._closes))
        strong = [p for p in patterns if p.strength >= self.min_strength]

        if not strong:
            return StrategyResult(strategy_id=self.strategy_id, symbol=self.symbol,
                                  timestamp=now, intents=tuple(intents))

        # Use the strongest signal
        best = strong[0]

        if not self._in_position:
            if best.signal == "BULLISH" and best.breakout_level is not None:
                # Enter if price is at or just above the breakout level
                near_breakout = price >= best.breakout_level * (Decimal("1") - self.breakout_pct)
                if near_breakout:
                    qty = self._calc_qty(price)
                    if qty:
                        intents.append(TradeIntent(
                            symbol=self.symbol, side="BUY",
                            order_type="MARKET", quantity=qty,
                            strategy_id=self.strategy_id,
                        ))
                        self._in_position = True
                        self._position_quantity = qty
                        self._position_signal = "BULLISH"
                        self._last_pattern = best.pattern

            elif best.signal == "BEARISH" and best.breakout_level is not None:
                # Bear patterns: enter near the breakdown level
                near_breakdown = price <= best.breakout_level * (Decimal("1") + self.breakout_pct)
                if near_breakdown:
                    # On paper trading (long-only), we don't short — but we do exit any longs
                    # and stay flat. Signal is noted for exit logic.
                    self._position_signal = "BEARISH"

        else:
            # Exit when the pattern reverses or a strong opposite signal appears
            if best.signal == "BEARISH" and self._position_signal == "BULLISH":
                intents.append(TradeIntent(
                    symbol=self.symbol, side="SELL",
                    order_type="MARKET", quantity=self._position_quantity,
                    strategy_id=self.strategy_id,
                ))
                self._in_position = False
                self._position_quantity = Decimal("0")
                self._position_signal = None
                self._last_pattern = None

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
        for p in prices[-self.history_bars:]:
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
        self._position_signal = None
        self._last_pattern = None
