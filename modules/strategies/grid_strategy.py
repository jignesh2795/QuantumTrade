"""
Micro-Grid Trading Strategy — Buy low, sell high in a dynamic grid.

Signal logic (simplified micro-grid for $14 accounts):
  - On startup, set the "center price" to the first observed price
  - BUY  when current price drops >= grid_spacing_pct below center
           (price is cheap relative to recent baseline)
  - SELL when current price rises >= grid_spacing_pct above center
           (price is expensive relative to recent baseline)
  - After each completed round-trip (buy followed by sell), update
    center price to current price (adapts to new market levels)

Why this generates far more trades than SMA/RSI:
  BTC typically moves 2-5% per day on 1h candles. With a 2% grid,
  a 4% daily range might trigger 2+ round-trips per day. Over a
  21-day validation window this generates 40-100 trades vs 0-2 for
  SMA crossover. More trades means more statistical confidence in
  the walk-forward result.

Capital efficiency for $14:
  Position size is fixed at 40-50% of balance. This ensures each
  trade is above Binance's $5 minimum notional value even as the
  balance shrinks from fees.

Grid spacing guidance:
  - 1.0%: very active (3-6 trades/day), high fees exposure
  - 2.0%: balanced (1-3 trades/day), sweet spot for $14 accounts
  - 3.0%: conservative (0.5-1 trade/day), low fees, fewer signals
  - 5.0%: rare signals, similar to RSI reversion

Example:
    >>> strategy = MicroGridStrategy(symbol="BTCUSDT", grid_pct=Decimal("2.0"))
    >>> result = strategy.evaluate(snapshot)
"""

from decimal import Decimal
from collections import deque

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.strategy.strategy import Strategy


class MicroGridStrategy(Strategy):
    """
    Dynamic micro-grid strategy optimized for small-capital crypto accounts.

    Places virtual buy orders below center price and sell orders above.
    After each completed round-trip the center adapts to current price,
    so the strategy follows the market without being trend-blind.

    Attributes:
        symbol:            Trading pair (e.g., "BTCUSDT")
        grid_pct:          Grid level spacing as % (e.g., 2.0 = 2%)
        position_size_pct: Fraction of wallet per trade (0.40 = 40%)
        strategy_id:       Unique identifier
        ema_period:        Period for center price EMA smoothing (0 = no smoothing)
    """

    def __init__(
        self,
        symbol: str = "BTCUSDT",
        grid_pct: Decimal = Decimal("2.0"),
        position_size_pct: Decimal = Decimal("0.40"),
        strategy_id: str = "micro_grid",
        ema_period: int = 0,
    ) -> None:
        if grid_pct <= 0:
            raise ValueError(f"grid_pct must be > 0, got {grid_pct}")
        if not 0 < position_size_pct <= 1:
            raise ValueError(f"position_size_pct must be (0,1], got {position_size_pct}")

        self.symbol           = symbol
        self.grid_pct         = grid_pct
        self.position_size_pct = position_size_pct
        self.strategy_id      = strategy_id
        self.ema_period       = ema_period

        # Grid state
        self._center_price: Decimal | None = None   # current grid center
        self._in_position: bool = False              # holding a position?
        self._position_quantity: Decimal = Decimal("0")
        self._buy_price: Decimal | None = None       # price we bought at

        # EMA smoothing for center price (optional)
        self._ema: Decimal | None = None
        self._ema_k: Decimal = Decimal(str(2 / (ema_period + 1))) if ema_period > 0 else Decimal("1")

        # Price history for center initialization
        self._prices: deque[Decimal] = deque(maxlen=max(ema_period + 5, 10))
        self._candle_count: int = 0

    # ── Internal helpers ──────────────────────────────────────────────────────

    def _update_center(self, price: Decimal) -> None:
        """Update the EMA-smoothed center price."""
        if self.ema_period <= 0:
            # No smoothing: use raw price
            self._center_price = price
        else:
            if self._ema is None:
                self._ema = price
            else:
                self._ema = self._ema_k * price + (Decimal("1") - self._ema_k) * self._ema
            self._center_price = self._ema

    def _buy_threshold(self) -> Decimal:
        """Price below which we want to buy."""
        if self._center_price is None:
            return Decimal("0")
        return self._center_price * (Decimal("1") - self.grid_pct / Decimal("100"))

    def _sell_threshold(self) -> Decimal:
        """Price above which we want to sell."""
        if self._center_price is None:
            return Decimal("0")
        return self._center_price * (Decimal("1") + self.grid_pct / Decimal("100"))

    # ── Strategy interface ────────────────────────────────────────────────────

    def evaluate(
        self,
        snapshot: MarketSnapshot,
        positions: "dict | None" = None,
    ) -> StrategyResult:
        """
        Evaluate market snapshot and return a TradeIntent or hold.

        Args:
            snapshot:  Current OHLCV snapshot
            positions: Live positions from PositionManager (source of truth)

        Returns:
            StrategyResult with 0 or 1 TradeIntent
        """
        price = snapshot.last_trade_price
        self._prices.append(price)
        self._candle_count += 1

        # Sync position state from real positions to avoid drift
        if positions is not None:
            pos = positions.get(self.symbol)
            if pos and not pos.is_closed and pos.quantity > 0:
                self._in_position = True
                self._position_quantity = pos.quantity
                if self._buy_price is None:
                    self._buy_price = pos.avg_price
            else:
                self._in_position = False
                self._position_quantity = Decimal("0")

        # Need at least a few candles to initialize center
        warmup = max(self.ema_period, 3) if self.ema_period > 0 else 3
        if self._candle_count < warmup:
            # During warmup, set center to current price
            self._update_center(price)
            return StrategyResult(strategy_id=self.strategy_id, intents=[])

        # --- SELL signal: price has risen above the upper grid level ---
        if self._in_position and self._position_quantity > 0:
            if price >= self._sell_threshold():
                intent = TradeIntent(
                    strategy_id=self.strategy_id,
                    symbol=self.symbol,
                    side="SELL",
                    order_type="MARKET",
                    quantity=self._position_quantity,
                )
                # After sell, update center to current price
                self._update_center(price)
                self._in_position = False
                self._position_quantity = Decimal("0")
                self._buy_price = None
                return StrategyResult(strategy_id=self.strategy_id, intents=[intent])

            # Still holding — don't update center while in position
            return StrategyResult(strategy_id=self.strategy_id, intents=[])

        # --- BUY signal: price has dropped below the lower grid level ---
        if not self._in_position:
            if price <= self._buy_threshold():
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
                self._buy_price = price
                self._in_position = True
                return StrategyResult(strategy_id=self.strategy_id, intents=[intent])

            # Price between bands — update center slowly
            self._update_center(price)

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
        Pre-load historical prices to initialize the grid center before live trading.

        Args:
            prices: List of closing prices, oldest first.
        """
        self._prices.clear()
        self._candle_count = 0
        self._center_price = None
        self._ema = None

        for p in prices:
            dp = Decimal(str(p))
            self._prices.append(dp)
            self._candle_count += 1
            self._update_center(dp)
