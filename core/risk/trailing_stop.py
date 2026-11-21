"""
trailing_stop.py — Core trailing stop risk manager.

Provides TrailingStopManager to track price peaks for open positions
and trigger force-close sell signals when drawdown from peak exceeds threshold.
"""

from decimal import Decimal
from typing import Dict, Optional

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.trade_intent import TradeIntent
from core.position.position import Position


class TrailingStopManager:
    """
    Tracks price peaks for open positions and checks drawdown percentages against thresholds.
    """

    def __init__(self, trailing_stop_pct: Optional[Decimal | float] = None):
        if trailing_stop_pct is not None:
            self.trailing_stop_pct = Decimal(str(trailing_stop_pct))
        else:
            self.trailing_stop_pct = None

        self._position_peaks: Dict[str, Decimal] = {}

    @property
    def is_enabled(self) -> bool:
        """Check if trailing stop is enabled."""
        return self.trailing_stop_pct is not None and self.trailing_stop_pct > Decimal("0")

    def update_peak_on_buy(self, symbol: str, entry_price: Decimal) -> None:
        """Set or update the peak price upon a new buy entry."""
        if self.is_enabled:
            self._position_peaks[symbol] = entry_price

    def clear_peak(self, symbol: str) -> None:
        """Remove peak tracking for closed or non-existent positions."""
        self._position_peaks.pop(symbol, None)

    def get_peak(self, symbol: str) -> Optional[Decimal]:
        """Get the peak price tracked for a given symbol."""
        return self._position_peaks.get(symbol)

    def check_trailing_stop(
        self,
        snapshot: MarketSnapshot,
        position: Optional[Position],
        strategy_id: str = "DEFAULT",
    ) -> Optional[TradeIntent]:
        """
        Evaluate if current market price drops below trailing stop threshold from peak.

        Args:
            snapshot: Current market snapshot
            position: Current open position for the symbol
            strategy_id: Strategy identifier to associate with the sell intent

        Returns:
            TradeIntent (SELL MARKET) if trailing stop triggered, else None.
        """
        if not self.is_enabled:
            return None

        symbol = snapshot.symbol
        if position is None or position.is_closed or position.quantity <= Decimal("0"):
            self.clear_peak(symbol)
            return None

        current_price = snapshot.last_trade_price
        peak = self._position_peaks.get(symbol, current_price)

        if current_price > peak:
            self._position_peaks[symbol] = current_price
            return None

        if peak <= Decimal("0"):
            return None

        drop_pct = ((peak - current_price) / peak) * Decimal("100")
        if drop_pct >= self.trailing_stop_pct:
            return TradeIntent(
                symbol=symbol,
                side="SELL",
                order_type="MARKET",
                quantity=position.quantity,
                strategy_id=f"{strategy_id}_TRAIL",
            )

        return None
