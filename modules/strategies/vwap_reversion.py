"""
VWAP Reversion Strategy — Trade price deviations from Volume-Weighted Average Price.

Signal logic:
- BUY  when price drops more than `band_pct` below VWAP
        Price is below the fair value weighted by actual trading volume
- SELL when price returns to VWAP (profit target)
        OR when price rises `band_pct` above VWAP (overbought)

Why VWAP matters:
  VWAP is what institutional traders use as their execution benchmark.
  When price deviates significantly from VWAP, institutions tend to
  push it back. This makes VWAP reversion trades high-probability
  especially in the short term.

  On crypto hourly data, a 1.5% deviation from VWAP is meaningful.
  On 5-minute data, 0.5% works better.

VWAP here uses all candles in our price history — effectively a
session VWAP. Unlike intraday VWAP, this is cumulative which suits
the paper trading loop.

Designed for $14 USDT accounts.
"""

from collections import deque
from decimal import Decimal

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.strategy.strategy import Strategy
from modules.indicators.oscillators import vwap


class VWAPReversionStrategy(Strategy):
    """
    VWAP Reversion Strategy.

    Buys when price drops significantly below VWAP.
    Exits when price returns to VWAP.

    Attributes:
        band_pct: % deviation from VWAP to trigger signal (default: 1.5%)
        lookback: Number of candles for rolling VWAP (default: 50)
    """

    def __init__(
        self,
        symbol: str = "BTCUSDT",
        band_pct: Decimal = Decimal("0.015"),
        lookback: int = 50,
        position_size_pct: Decimal = Decimal("0.30"),
        strategy_id: str = "vwap_reversion",
    ) -> None:
        self.symbol = symbol
        self.band_pct = band_pct
        self.lookback = lookback
        self.position_size_pct = position_size_pct
        self.strategy_id = strategy_id

        self._highs: deque[Decimal] = deque(maxlen=lookback)
        self._lows: deque[Decimal] = deque(maxlen=lookback)
        self._closes: deque[Decimal] = deque(maxlen=lookback)
        self._volumes: deque[Decimal] = deque(maxlen=lookback)

        self._in_position = False
        self._position_quantity = Decimal("0")

    def evaluate(self, snapshot: MarketSnapshot, positions: dict = None) -> StrategyResult:
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        price = snapshot.last_trade_price

        self._highs.append(snapshot.high_price if snapshot.high_price else price)
        self._lows.append(snapshot.low_price if snapshot.low_price else price)
        self._closes.append(snapshot.close_price)
        # Use quote_volume if available, else estimate from price
        vol = getattr(snapshot, "quote_volume", None) or getattr(snapshot, "volume", None)
        self._volumes.append(Decimal(str(vol)) if vol else Decimal("1"))

        if positions:
            pos = positions.get(self.symbol)
            if pos and not pos.is_closed:
                self._in_position = True
                self._position_quantity = pos.quantity
            elif pos and pos.is_closed:
                self._in_position = False

        vwap_val = vwap(list(self._highs), list(self._lows),
                        list(self._closes), list(self._volumes))
        intents: list[TradeIntent] = []

        if vwap_val and vwap_val > 0:
            deviation = (price - vwap_val) / vwap_val

            if not self._in_position:
                # Price is band_pct below VWAP → buy the dip
                if deviation <= -self.band_pct:
                    qty = self._calc_qty(price)
                    if qty:
                        intents.append(TradeIntent(symbol=self.symbol, side="BUY",
                                                   order_type="MARKET", quantity=qty,
                                                   strategy_id=self.strategy_id))
                        self._in_position = True
                        self._position_quantity = qty

            else:
                # Exit when price returns to VWAP (deviation < 0.1%)
                if abs(deviation) < Decimal("0.001"):
                    intents.append(TradeIntent(symbol=self.symbol, side="SELL",
                                               order_type="MARKET",
                                               quantity=self._position_quantity,
                                               strategy_id=self.strategy_id))
                    self._in_position = False
                    self._position_quantity = Decimal("0")

                # Or exit if price blows through to above VWAP (bonus profit)
                elif deviation >= self.band_pct:
                    intents.append(TradeIntent(symbol=self.symbol, side="SELL",
                                               order_type="MARKET",
                                               quantity=self._position_quantity,
                                               strategy_id=self.strategy_id))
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
        needed = self.lookback
        for p in prices[-needed:]:
            d = Decimal(str(p))
            self._highs.append(d * Decimal("1.001"))
            self._lows.append(d * Decimal("0.999"))
            self._closes.append(d)
            self._volumes.append(Decimal("1"))

    def reset(self) -> None:
        self._highs.clear()
        self._lows.clear()
        self._closes.clear()
        self._volumes.clear()
        self._in_position = False
        self._position_quantity = Decimal("0")
