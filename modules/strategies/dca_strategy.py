"""
Dollar Cost Averaging (DCA) Strategy — Time-based accumulation with profit exits.

Signal logic:
  - BUY   every N candles (time-based, regardless of price)
           Accumulates position over time to average out price
  - SELL  when current position shows >= profit_pct gain
           Exits the entire accumulated position at profit target
  - HOLD  otherwise

Why DCA is fundamentally different from trend strategies:
  - No price prediction: always buying on schedule
  - Reduces timing risk: bad luck on entry is averaged out over N buys
  - Works in any market condition as long as asset recovers eventually
  - For BTC: historically recovers from drawdowns within weeks/months

DCA parameters for $14 accounts:
  buy_interval:   24 = daily buys    (24 × 1h candles)
                  12 = twice daily
                   8 = three times daily
                   4 = every 4 hours (very aggressive)
  profit_pct:     2.0 = exit at +2% gain (after fees: ~+1.8% net)
                  3.0 = exit at +3% (more conservative, fewer exits)
                  1.5 = exit at +1.5% (frequent small profits, fee risk)
  max_buys:       Cap on how many DCA entries before forcing an exit
                  (prevents holding indefinitely in a bear market)

Example:
    >>> strategy = DCAStrategy(symbol="BTCUSDT", buy_interval=24, profit_pct=Decimal("2.0"))
    >>> result = strategy.evaluate(snapshot)
"""

from decimal import Decimal

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.strategy.strategy import Strategy


class DCAStrategy(Strategy):
    """
    Dollar Cost Averaging strategy with time-based buys and profit-target sells.

    Attributes:
        symbol:          Trading pair
        buy_interval:    Candles between each buy (24 = hourly → daily)
        profit_pct:      Profit threshold to trigger a sell (e.g., 2.0 = 2%)
        position_size_pct: Fraction of balance per DCA buy
        strategy_id:     Unique identifier
        max_buys:        Max consecutive buys before forcing an exit check
    """

    def __init__(
        self,
        symbol: str = "BTCUSDT",
        buy_interval: int = 24,
        profit_pct: Decimal = Decimal("2.0"),
        position_size_pct: Decimal = Decimal("0.40"),
        strategy_id: str = "dca",
        max_buys: int = 5,
    ) -> None:
        if buy_interval < 1:
            raise ValueError(f"buy_interval must be >= 1, got {buy_interval}")
        if profit_pct <= 0:
            raise ValueError(f"profit_pct must be > 0, got {profit_pct}")

        self.symbol            = symbol
        self.buy_interval      = buy_interval
        self.profit_pct        = profit_pct
        self.position_size_pct = position_size_pct
        self.strategy_id       = strategy_id
        self.max_buys          = max_buys

        # DCA state
        self._candle_count:    int = 0
        self._in_position:     bool = False
        self._position_quantity: Decimal = Decimal("0")
        self._avg_cost:        Decimal = Decimal("0")   # weighted avg entry price
        self._buy_count:       int = 0                  # # of DCA entries so far
        self._total_cost:      Decimal = Decimal("0")   # total USDT spent

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _update_avg_cost(self, new_price: Decimal, new_qty: Decimal) -> None:
        """Update weighted average cost after a new DCA buy."""
        total_qty  = self._position_quantity + new_qty
        if total_qty > 0:
            total_cost = self._avg_cost * self._position_quantity + new_price * new_qty
            self._avg_cost = total_cost / total_qty

    def _profit_pct_now(self, current_price: Decimal) -> Decimal:
        """Return current P&L % on the accumulated position."""
        if self._avg_cost <= 0:
            return Decimal("0")
        return (current_price - self._avg_cost) / self._avg_cost * Decimal("100")

    # ── Strategy interface ────────────────────────────────────────────────────

    def evaluate(
        self,
        snapshot: MarketSnapshot,
        positions: "dict | None" = None,
    ) -> StrategyResult:
        """
        Evaluate market snapshot: time-based buy or profit-target sell.

        Args:
            snapshot:  Current OHLCV snapshot
            positions: Live positions from PositionManager (source of truth)

        Returns:
            StrategyResult with 0 or 1 TradeIntent
        """
        price = snapshot.last_trade_price
        self._candle_count += 1

        # Sync position state from real positions
        if positions is not None:
            pos = positions.get(self.symbol)
            if pos and not pos.is_closed and pos.quantity > 0:
                if not self._in_position:
                    # Newly filled — track state
                    self._in_position = True
                    self._position_quantity = pos.quantity
                    self._avg_cost = pos.avg_price
                else:
                    # Update quantity (may have grown from additional DCA buys)
                    self._position_quantity = pos.quantity
                    self._avg_cost = pos.avg_price
            else:
                # Position was closed (sell executed)
                if self._in_position:
                    self._in_position = False
                    self._position_quantity = Decimal("0")
                    self._avg_cost = Decimal("0")
                    self._buy_count = 0
                    self._total_cost = Decimal("0")

        # --- SELL check: exit at profit target or after max_buys ---
        if self._in_position and self._position_quantity > 0:
            current_profit = self._profit_pct_now(price)
            forced_exit = (self._buy_count >= self.max_buys)

            if current_profit >= self.profit_pct or forced_exit:
                reason = (
                    f"DCA sell: profit {float(current_profit):.2f}% >= target {float(self.profit_pct):.1f}%"
                    if not forced_exit
                    else f"DCA forced exit after {self._buy_count} buys"
                )
                intent = TradeIntent(
                    strategy_id=self.strategy_id,
                    symbol=self.symbol,
                    side="SELL",
                    order_type="MARKET",
                    quantity=self._position_quantity,
                )
                return StrategyResult(strategy_id=self.strategy_id, intents=[intent])

            # Holding — check if it's time for another DCA buy
            if self._candle_count % self.buy_interval == 0 and self._buy_count < self.max_buys:
                # Additional DCA buy into existing position
                qty = self._calculate_quantity(price)
                if qty is None:
                    return StrategyResult(strategy_id=self.strategy_id, intents=[])
                intent = TradeIntent(
                    strategy_id=self.strategy_id,
                    symbol=self.symbol,
                    side="BUY",
                    order_type="MARKET",
                    quantity=qty,
                )
                self._buy_count += 1
                return StrategyResult(strategy_id=self.strategy_id, intents=[intent])

            return StrategyResult(strategy_id=self.strategy_id, intents=[])

        # --- BUY check: time to start/add to position ---
        if self._candle_count % self.buy_interval == 0:
            qty = self._calculate_quantity(price)
            if qty is None:
                return StrategyResult(strategy_id=self.strategy_id, intents=[])
            self._buy_count = 1
            intent = TradeIntent(
                strategy_id=self.strategy_id,
                symbol=self.symbol,
                side="BUY",
                order_type="MARKET",
                quantity=qty,
            )
            return StrategyResult(strategy_id=self.strategy_id, intents=[intent])

        return StrategyResult(strategy_id=self.strategy_id, intents=[])

    def _calculate_quantity(self, price: Decimal) -> Decimal | None:
        """Calculate buy quantity ensuring Binance $5.50 minimum notional."""
        BINANCE_MIN_NOTIONAL = Decimal("6.00")
        reference_capital = Decimal("14")
        if price <= 0:
            return None
        ideal_notional = reference_capital * self.position_size_pct
        notional = max(ideal_notional, BINANCE_MIN_NOTIONAL)
        notional = min(notional, reference_capital)
        qty = (notional / price).quantize(Decimal("0.000001"))
        if qty * price < Decimal("5.50"):
            return None
        return qty

    def seed_prices(self, prices: list) -> None:
        """
        Pre-seed candle count so DCA buy schedule aligns with live data.

        Args:
            prices: Historical prices (oldest first) — only used for count.
        """
        self._candle_count = len(prices)
