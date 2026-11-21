"""
SMA Crossover Strategy — First real trading strategy.

Signal logic:
- BUY  when fast SMA crosses ABOVE slow SMA (bullish momentum)
- SELL when fast SMA crosses BELOW slow SMA (bearish momentum)
- HOLD otherwise

Designed for $14 USDT accounts:
- Uses 25% of available balance per trade
- Always uses MARKET orders for immediate fills
- Only one position at a time
- Requires volume confirmation (optional)

Example:
    >>> from decimal import Decimal
    >>> strategy = SMACrossoverStrategy(
    ...     symbol="BTCUSDT",
    ...     fast_period=10,
    ...     slow_period=30,
    ...     position_size_pct=Decimal("0.25"),
    ... )
    >>> result = strategy.evaluate(snapshot)
"""

from collections import deque
from datetime import datetime, timezone
from decimal import Decimal

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.contracts.trade_intent import TradeIntent
from core.strategy.strategy import Strategy
from modules.indicators.moving_averages import sma


class SMACrossoverStrategy(Strategy):
    """
    Simple Moving Average Crossover Strategy.

    Generates BUY/SELL signals based on two SMA lines crossing.
    Tracks its own price history via a sliding window deque.

    Attributes:
        symbol:             Trading pair (e.g., "BTCUSDT")
        fast_period:        Fast SMA period (default: 10)
        slow_period:        Slow SMA period (default: 30)
        position_size_pct:  Fraction of wallet balance per trade (default: 0.25)
        strategy_id:        Unique identifier for this strategy instance
    """

    def __init__(
        self,
        symbol: str = "BTCUSDT",
        fast_period: int = 10,
        slow_period: int = 30,
        position_size_pct: Decimal = Decimal("0.25"),
        strategy_id: str = "sma_crossover",
    ) -> None:
        if fast_period >= slow_period:
            raise ValueError(
                f"fast_period ({fast_period}) must be less than slow_period ({slow_period})"
            )

        self.symbol = symbol
        self.fast_period = fast_period
        self.slow_period = slow_period
        self.position_size_pct = position_size_pct
        self.strategy_id = strategy_id

        # Sliding window — keep only what we need
        self._prices: deque[Decimal] = deque(maxlen=slow_period + 2)

        # Track crossover state to avoid duplicate signals
        self._prev_fast: Decimal | None = None
        self._prev_slow: Decimal | None = None
        self._in_position: bool = False
        self._position_quantity: Decimal = Decimal("0")  # track what we bought

    def evaluate(
        self,
        snapshot: MarketSnapshot,
        positions: "dict | None" = None,
    ) -> StrategyResult:
        """
        Evaluate market snapshot and return trade intents.

        Syncs internal position tracking from `positions` if provided —
        this prevents state drift when orders are rejected or partially filled.

        Args:
            snapshot:  Current market state
            positions: Real open positions from PositionManager (source of truth)

        Returns:
            StrategyResult with 0 or 1 TradeIntent
        """
        # ── Sync position state from reality ─────────────────────────────
        # Always trust the real position state over internal tracking.
        # This prevents the strategy from trying to sell a position that was
        # never actually filled (e.g. BUY was rejected by risk engine).
        if positions is not None:
            pos = positions.get(self.symbol)
            actually_in_position = (
                pos is not None
                and not pos.is_closed
                and pos.quantity > 0
            )
            if actually_in_position != self._in_position:
                # State diverged — re-sync silently
                self._in_position = actually_in_position
                self._position_quantity = pos.quantity if actually_in_position else Decimal("0")  # type: ignore
        # Use close price for candle data, fall back to last trade price
        price = snapshot.close_price if snapshot.close_price is not None else snapshot.last_trade_price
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

        # Need enough data for both SMAs
        if len(prices_list) < self.slow_period:
            return _empty()

        current_fast = sma(prices_list, self.fast_period)
        current_slow = sma(prices_list, self.slow_period)

        if current_fast is None or current_slow is None:
            return _empty()

        intents: list[TradeIntent] = []

        if self._prev_fast is not None and self._prev_slow is not None:
            was_below = self._prev_fast <= self._prev_slow
            is_above = current_fast > current_slow

            was_above = self._prev_fast >= self._prev_slow
            is_below = current_fast < current_slow

            # Golden cross: fast crosses above slow → BUY
            if was_below and is_above and not self._in_position:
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

            # Death cross: fast crosses below slow → SELL entire position
            elif was_above and is_below and self._in_position and self._position_quantity > 0:
                intents.append(TradeIntent(
                    symbol=self.symbol,
                    side="SELL",
                    order_type="MARKET",
                    quantity=self._position_quantity,
                    strategy_id=self.strategy_id,
                ))
                self._in_position = False
                self._position_quantity = Decimal("0")

        self._prev_fast = current_fast
        self._prev_slow = current_slow

        return StrategyResult(
            strategy_id=self.strategy_id,
            symbol=self.symbol,
            timestamp=now,
            intents=tuple(intents),
        )

    def _calculate_quantity(self, current_price: Decimal) -> Decimal | None:
        """
        Calculate trade quantity, ensuring Binance minimum notional is met.

        On a $14 account, 25% = $3.50 which is below Binance's $5 minimum.
        We floor the notional at $6.00 (min $5.50 + fee buffer) while capping
        at position_size_pct of the reference capital.

        The RiskEngine will do the final validation against actual wallet balance.

        Returns:
            Quantity in base asset, or None if price is zero
        """
        BINANCE_MIN_NOTIONAL = Decimal("6.00")   # $5.50 min + 50¢ buffer
        reference_capital = Decimal("14")

        if current_price <= Decimal("0"):
            return None

        ideal_notional = reference_capital * self.position_size_pct
        notional = max(ideal_notional, BINANCE_MIN_NOTIONAL)

        # Don't exceed the reference capital
        notional = min(notional, reference_capital)

        quantity = notional / current_price
        quantity = quantity.quantize(Decimal("0.000001"))

        # Final check — should never fail given logic above
        if quantity * current_price < Decimal("5.50"):
            return None

        return quantity

    def seed_prices(self, prices: list) -> None:
        """
        Pre-load historical prices so indicators are warm before live trading.

        Call this with the last slow_period+2 closing prices from CSV/DB
        before starting the live loop. Without this, SMA needs slow_period
        live ticks before generating any signals.

        Args:
            prices: List of closing prices (Decimal or float), oldest first.
                    Only the last (slow_period + 2) are kept.
        """
        from decimal import Decimal
        self._prices.clear()
        for p in prices[-(self.slow_period + 2):]:
            self._prices.append(Decimal(str(p)))

    def reset(self) -> None:
        """Reset strategy state. Useful between backtests."""
        self._prices.clear()
        self._prev_fast = None
        self._prev_slow = None
        self._in_position = False
        self._position_quantity = Decimal("0")

    def __repr__(self) -> str:
        return (
            f"SMACrossoverStrategy("
            f"symbol={self.symbol!r}, "
            f"fast={self.fast_period}, "
            f"slow={self.slow_period}, "
            f"size={self.position_size_pct})"
        )
