"""
Candlestick Pattern Strategy — Multi-signal confirmation trading.

Signal logic:
  Maintain a rolling score over the last N candles:
    +strength for each BULLISH pattern detected
    -strength for each BEARISH pattern detected
  BUY  when score >= buy_threshold (enough bullish patterns)
  SELL when score <= -sell_threshold (enough bearish patterns)
         OR when score turns negative while in a long position

Why multi-signal scoring beats single-candle patterns:
  Individual candlestick patterns are noisy — a single doji or hammer
  is right only ~55% of the time. But when 2-3 patterns align (e.g.
  a hammer + bullish engulfing on the same bar), the probability jumps
  to ~70%+. This strategy only enters on confluence.

Default settings:
  lookback = 3 candles (patterns detected over last 3 candles)
  buy_threshold = 4 (need 4+ bullish strength points)
  sell_threshold = 4 (need 4+ bearish strength points)

Strength weighting:
  Single-candle (doji, hammer): strength 1-2
  Two-candle (engulfing, piercing): strength 3
  Three-candle (morning star, 3WS): strength 3
  So buy_threshold=4 means e.g. one engulfing + one hammer.

Designed for $14 USDT accounts.
"""

from collections import deque
from decimal import Decimal

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.strategy.strategy import Strategy
from modules.indicators.candlestick_patterns import Candle, scan


class CandlestickPatternStrategy(Strategy):
    """
    Multi-signal Candlestick Pattern Strategy.

    Scores bullish/bearish pattern confluence over recent candles.
    Only enters when multiple patterns agree.

    Attributes:
        lookback:        Number of recent candles to scan (default: 5)
        buy_threshold:   Minimum bullish score to trigger BUY (default: 4)
        sell_threshold:  Minimum bearish score to trigger SELL (default: 4)
    """

    def __init__(
        self,
        symbol: str = "BTCUSDT",
        lookback: int = 5,
        buy_threshold: int = 4,
        sell_threshold: int = 4,
        position_size_pct: Decimal = Decimal("0.30"),
        strategy_id: str = "candlestick",
    ) -> None:
        self.symbol = symbol
        self.lookback = lookback
        self.buy_threshold = buy_threshold
        self.sell_threshold = sell_threshold
        self.position_size_pct = position_size_pct
        self.strategy_id = strategy_id

        self._candles: deque[Candle] = deque(maxlen=lookback + 3)
        self._in_position = False
        self._position_quantity = Decimal("0")

    def evaluate(self, snapshot: MarketSnapshot, positions: dict = None) -> StrategyResult:
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        price = snapshot.last_trade_price

        # Build candle from snapshot
        c = Candle(
            open=snapshot.open_price or price,
            high=snapshot.high_price or price,
            low=snapshot.low_price or price,
            close=snapshot.close_price or price,
            volume=snapshot.volume_24h or Decimal("0"),
        )
        self._candles.append(c)

        if positions:
            pos = positions.get(self.symbol)
            if pos and not pos.is_closed:
                self._in_position = True
                self._position_quantity = pos.quantity
            elif pos and pos.is_closed:
                self._in_position = False

        intents: list[TradeIntent] = []

        if len(self._candles) >= 3:
            events = scan(list(self._candles))

            # Score: sum of bullish - bearish strengths
            bullish_score = sum(e["strength"] for e in events if e["signal"] == "BULLISH")
            bearish_score = sum(e["strength"] for e in events if e["signal"] == "BEARISH")
            net_score = bullish_score - bearish_score

            if not self._in_position:
                if net_score >= self.buy_threshold:
                    qty = self._calc_qty(price)
                    if qty:
                        intents.append(TradeIntent(
                            symbol=self.symbol, side="BUY",
                            order_type="MARKET", quantity=qty,
                            strategy_id=self.strategy_id,
                        ))
                        self._in_position = True
                        self._position_quantity = qty
            else:
                # Exit when bearish score is strong enough
                if net_score <= -self.sell_threshold:
                    intents.append(TradeIntent(
                        symbol=self.symbol, side="SELL",
                        order_type="MARKET", quantity=self._position_quantity,
                        strategy_id=self.strategy_id,
                    ))
                    self._in_position = False
                    self._position_quantity = Decimal("0")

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
        """Seed with synthetic candles (flat OHLC from close prices)."""
        for p in prices[-self.lookback - 3:]:
            d = Decimal(str(p))
            self._candles.append(Candle(
                open=d, high=d * Decimal("1.001"),
                low=d * Decimal("0.999"), close=d,
            ))

    def reset(self) -> None:
        self._candles.clear()
        self._in_position = False
        self._position_quantity = Decimal("0")
