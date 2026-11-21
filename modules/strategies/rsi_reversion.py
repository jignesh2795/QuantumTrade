"""
RSI Mean Reversion Strategy — Buy oversold, sell overbought.

Signal logic:
- BUY  when RSI drops below oversold_level (default 30) — price likely to bounce
- SELL when RSI rises above overbought_level (default 70) — price likely to pull back

Works best in ranging/calm markets. Complements SMA Crossover which works
best in trending markets. Running both lets you cover more market conditions.

Designed for $14 USDT accounts:
- Uses 45% of balance (ensures Binance $5 min notional is met at all prices)
- Always uses MARKET orders for immediate execution
- Only one position at a time
- Requires RSI to confirm reversal (not just touch threshold)

Example:
    >>> strategy = RSIReversionStrategy(
    ...     symbol="BTCUSDT",
    ...     rsi_period=14,
    ...     oversold=30,
    ...     overbought=70,
    ... )
    >>> result = strategy.evaluate(snapshot)
"""

from collections import deque
from decimal import Decimal

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.strategy.strategy import Strategy
from modules.indicators.oscillators import rsi


class RSIReversionStrategy(Strategy):
    """
    RSI Mean Reversion Strategy.

    Buys when RSI signals oversold conditions, sells when overbought.
    Tracks its own price history via a sliding window deque.

    Attributes:
        symbol:           Trading pair (e.g., "BTCUSDT")
        rsi_period:       RSI lookback period (default: 14)
        oversold:         RSI level to trigger BUY (default: 30)
        overbought:       RSI level to trigger SELL (default: 70)
        position_size_pct: Fraction of reference capital per trade (default: 0.45)
        strategy_id:      Unique strategy identifier
        confirmation_bars: How many consecutive bars RSI must stay below/above
                           threshold before signalling (default: 1 = immediate)
    """

    def __init__(
        self,
        symbol: str = "BTCUSDT",
        rsi_period: int = 14,
        oversold: Decimal = Decimal("30"),
        overbought: Decimal = Decimal("70"),
        position_size_pct: Decimal = Decimal("0.45"),
        strategy_id: str = "rsi_reversion",
        confirmation_bars: int = 1,
    ) -> None:
        if oversold >= overbought:
            raise ValueError(
                f"oversold ({oversold}) must be less than overbought ({overbought})"
            )
        if rsi_period < 2:
            raise ValueError(f"rsi_period must be >= 2, got {rsi_period}")

        self.symbol = symbol
        self.rsi_period = rsi_period
        self.oversold = oversold
        self.overbought = overbought
        self.position_size_pct = position_size_pct
        self.strategy_id = strategy_id
        self.confirmation_bars = confirmation_bars

        # Need rsi_period + 1 changes to compute first RSI value
        # Keep a bit extra for confirmation bar history
        maxlen = rsi_period + confirmation_bars + 5
        self._prices: deque[Decimal] = deque(maxlen=maxlen)

        # Consecutive bar counters for confirmation
        self._bars_oversold: int = 0
        self._bars_overbought: int = 0

        # Position state
        self._in_position: bool = False
        self._position_quantity: Decimal = Decimal("0")

    def evaluate(
        self,
        snapshot: MarketSnapshot,
        positions: "dict | None" = None,
    ) -> StrategyResult:
        """
        Evaluate market snapshot and return trade intents.

        Args:
            snapshot:  Current market state
            positions: Live positions from PositionManager (source of truth)

        Returns:
            StrategyResult with 0 or 1 TradeIntent
        """
        # Sync state from real positions to avoid drift after order rejections
        if positions is not None:
            pos = positions.get(self.symbol)
            actually_in_position = (
                pos is not None
                and not pos.is_closed
                and pos.quantity > 0
            )
            if actually_in_position != self._in_position:
                self._in_position = actually_in_position
                self._position_quantity = (
                    pos.quantity if actually_in_position else Decimal("0")  # type: ignore
                )

        price = snapshot.close_price or snapshot.last_trade_price
        self._prices.append(price)

        prices_list = list(self._prices)
        now = snapshot.timestamp

        def _empty() -> StrategyResult:
            return StrategyResult(
                strategy_id=self.strategy_id,
                symbol=self.symbol,
                timestamp=now,
                intents=(),
            )

        # Need rsi_period + 1 prices to compute first RSI value
        if len(prices_list) < self.rsi_period + 1:
            return _empty()

        current_rsi = rsi(prices_list, self.rsi_period)
        if current_rsi is None:
            return _empty()

        intents: list[TradeIntent] = []

        # Update confirmation counters
        if current_rsi < self.oversold:
            self._bars_oversold += 1
            self._bars_overbought = 0
        elif current_rsi > self.overbought:
            self._bars_overbought += 1
            self._bars_oversold = 0
        else:
            self._bars_oversold = 0
            self._bars_overbought = 0

        # BUY signal: RSI oversold for confirmation_bars consecutive bars
        if (
            self._bars_oversold >= self.confirmation_bars
            and not self._in_position
        ):
            quantity = self._calculate_quantity(snapshot.last_trade_price)
            if quantity is not None:
                intents.append(TradeIntent(
                    symbol=self.symbol,
                    side="BUY",
                    order_type="MARKET",
                    quantity=quantity,
                    strategy_id=self.strategy_id,
                ))
                self._in_position = True
                self._position_quantity = quantity
                self._bars_oversold = 0  # Reset to avoid repeated signals

        # SELL signal: RSI overbought for confirmation_bars consecutive bars
        elif (
            self._bars_overbought >= self.confirmation_bars
            and self._in_position
            and self._position_quantity > 0
        ):
            intents.append(TradeIntent(
                symbol=self.symbol,
                side="SELL",
                order_type="MARKET",
                quantity=self._position_quantity,
                strategy_id=self.strategy_id,
            ))
            self._in_position = False
            self._position_quantity = Decimal("0")
            self._bars_overbought = 0  # Reset to avoid repeated signals

        return StrategyResult(
            strategy_id=self.strategy_id,
            symbol=self.symbol,
            timestamp=now,
            intents=tuple(intents),
        )

    def _calculate_quantity(self, current_price: Decimal) -> Decimal | None:
        """
        Calculate trade quantity ensuring Binance minimum notional is met.

        Returns:
            Quantity in base asset, or None if conditions can't be met
        """
        BINANCE_MIN_NOTIONAL = Decimal("6.00")   # $5.50 min + buffer
        REFERENCE_CAPITAL = Decimal("14")

        if current_price <= Decimal("0"):
            return None

        ideal_notional = REFERENCE_CAPITAL * self.position_size_pct
        notional = max(ideal_notional, BINANCE_MIN_NOTIONAL)
        notional = min(notional, REFERENCE_CAPITAL)

        quantity = notional / current_price
        quantity = quantity.quantize(Decimal("0.000001"))

        if quantity * current_price < Decimal("5.50"):
            return None

        return quantity

    def seed_prices(self, prices: list) -> None:
        """
        Pre-load historical prices so RSI is warm before live trading.

        Call with the last (rsi_period * 2 + 1) closing prices, oldest first.
        Without seeding, RSI returns None for the first rsi_period ticks.

        Args:
            prices: List of closing prices (Decimal or float), oldest first.
        """
        from decimal import Decimal
        maxlen = self._prices.maxlen or (self.rsi_period * 3)
        self._prices.clear()
        for p in prices[-maxlen:]:
            self._prices.append(Decimal(str(p)))

    def reset(self) -> None:
        """Reset strategy state. Call between independent backtests."""
        self._prices.clear()
        self._bars_oversold = 0
        self._bars_overbought = 0
        self._in_position = False
        self._position_quantity = Decimal("0")

    def __repr__(self) -> str:
        return (
            f"RSIReversionStrategy("
            f"symbol={self.symbol!r}, "
            f"period={self.rsi_period}, "
            f"oversold={self.oversold}, "
            f"overbought={self.overbought})"
        )
