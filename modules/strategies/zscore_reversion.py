"""
Z-Score Mean Reversion Strategy — Trade statistical extremes.

Signal logic:
- BUY  when z-score drops below -buy_threshold (price far below mean)
        Price is statistically cheap → expect reversion upward
- SELL when z-score rises above +sell_threshold (price far above mean)
        Price is statistically expensive → expect reversion downward
        OR when z-score reverts to zero from a long position

Z-score = (Price - Rolling Mean) / Rolling StdDev

Default thresholds:
  buy_threshold  = 2.0  (price is 2 std devs below rolling mean)
  sell_threshold = 2.0  (price is 2 std devs above rolling mean)

This is a pure mean reversion strategy — it assumes prices always
return to their rolling average. This works well in ranging markets
but fails during sustained trends. It is the mathematical basis
for pairs trading and statistical arbitrage.

Designed for $14 USDT accounts.
"""

from collections import deque
from decimal import Decimal

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.strategy.strategy import Strategy
from modules.indicators.oscillators import zscore


class ZScoreMeanReversionStrategy(Strategy):
    """
    Z-Score Mean Reversion Strategy.

    Statistical mean reversion: buy the dips below 2 std devs,
    sell the spikes above 2 std devs.

    Attributes:
        period:         Rolling window for mean and std (default: 20)
        buy_threshold:  Z-score below this triggers BUY (default: -2.0)
        sell_threshold: Z-score above this triggers SELL (default: +2.0)
        exit_threshold: Z-score returning toward 0 triggers exit (default: 0.5)
    """

    def __init__(
        self,
        symbol: str = "BTCUSDT",
        period: int = 20,
        buy_threshold: Decimal = Decimal("-2.0"),
        sell_threshold: Decimal = Decimal("2.0"),
        exit_threshold: Decimal = Decimal("0.5"),
        position_size_pct: Decimal = Decimal("0.30"),
        strategy_id: str = "zscore_reversion",
    ) -> None:
        self.symbol = symbol
        self.period = period
        self.buy_threshold = buy_threshold
        self.sell_threshold = sell_threshold
        self.exit_threshold = exit_threshold
        self.position_size_pct = position_size_pct
        self.strategy_id = strategy_id

        self._prices: deque[Decimal] = deque(maxlen=period + 5)
        self._in_position = False
        self._position_quantity = Decimal("0")
        self._entry_side: str | None = None  # track whether we're long or short

    def evaluate(self, snapshot: MarketSnapshot, positions: dict = None) -> StrategyResult:
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        self._prices.append(snapshot.close_price)

        if positions:
            pos = positions.get(self.symbol)
            if pos and not pos.is_closed:
                self._in_position = True
                self._position_quantity = pos.quantity
            elif pos and pos.is_closed:
                self._in_position = False

        z = zscore(list(self._prices), self.period)
        intents: list[TradeIntent] = []

        if z is not None:
            price = snapshot.last_trade_price

            if not self._in_position:
                # Price far below mean → BUY expecting reversion up
                if z <= self.buy_threshold:
                    qty = self._calc_qty(price)
                    if qty:
                        intents.append(TradeIntent(symbol=self.symbol, side="BUY",
                                                   order_type="MARKET", quantity=qty,
                                                   strategy_id=self.strategy_id))
                        self._in_position = True
                        self._position_quantity = qty
                        self._entry_side = "BUY"

            else:
                # Exit long when z-score reverts back toward zero
                if self._entry_side == "BUY" and z >= -self.exit_threshold:
                    intents.append(TradeIntent(symbol=self.symbol, side="SELL",
                                               order_type="MARKET",
                                               quantity=self._position_quantity,
                                               strategy_id=self.strategy_id))
                    self._in_position = False
                    self._position_quantity = Decimal("0")
                    self._entry_side = None

                # Emergency exit if price continues falling (z went even lower, stop out at -3)
                elif self._entry_side == "BUY" and z <= Decimal("-3.5"):
                    intents.append(TradeIntent(symbol=self.symbol, side="SELL",
                                               order_type="MARKET",
                                               quantity=self._position_quantity,
                                               strategy_id=self.strategy_id))
                    self._in_position = False
                    self._position_quantity = Decimal("0")
                    self._entry_side = None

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
            self._prices.append(Decimal(str(p)))

    def reset(self) -> None:
        self._prices.clear()
        self._in_position = False
        self._position_quantity = Decimal("0")
        self._entry_side = None
