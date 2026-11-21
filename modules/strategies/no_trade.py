"""
NoTrade — Defensive strategy that holds cash and does nothing.

Used when:
- Market regime is unfavourable (VOLATILE, TRENDING_DOWN)
- Consecutive losses triggered cooldown
- Balance too low to trade safely
- System is in an unknown/uncertain state

This strategy intentionally produces zero trade intents.
"""

from core.contracts.market_snapshot import MarketSnapshot
from core.contracts.strategy_result import StrategyResult
from core.strategy.strategy import Strategy


class NoTradeStrategy(Strategy):
    """
    Defensive cash-holding strategy.

    Produces zero intents on every tick.
    Use this as a safe fallback when conditions are unfavourable.
    """

    def __init__(self, symbol: str = "BTCUSDT", strategy_id: str = "no_trade",
                 reason: str = "Defensive mode — holding cash") -> None:
        self.symbol = symbol
        self.strategy_id = strategy_id
        self.reason = reason

    def evaluate(self, snapshot: MarketSnapshot, positions=None) -> StrategyResult:
        """Always returns empty intents — never trades."""
        return StrategyResult(
            strategy_id=self.strategy_id,
            symbol=self.symbol,
            timestamp=snapshot.timestamp,
            intents=(),
        )

    def __repr__(self) -> str:
        return f"NoTradeStrategy(reason={self.reason!r})"
