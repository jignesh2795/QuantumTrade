"""
regime_switcher.py — Live regime detection + automatic strategy switching.

Uses the existing RegimeAnalyzer to classify current market conditions
every N ticks, then switches to the best-matched strategy:

  TRENDING   →  SMA Crossover or MACD (trend-following)
  RANGING    →  Bollinger Reversion or RSI (mean-reversion)
  VOLATILE   →  RSI (waits for extreme RSI before entering)
  CALM       →  DCA or Grid (low-frequency accumulation)

This wires together the RegimeAnalyzer (built in Phase 2 but never used
in live trading) with the paper trading session.

Design:
  - Checks regime every `check_every` ticks (default: 20)
  - Requires `min_candles` history before first classification (default: 50)
  - Only switches if confidence >= `min_confidence` (default: 60)
  - Re-seeds indicators on strategy switch using seed_prices()
  - Thread-safe (reads snapshot history, doesn't mutate external state)

Usage:
    switcher = RegimeSwitcher(symbol="BTCUSDT", check_every=20)
    switcher.feed(snapshot)  # call every tick
    current = switcher.current_strategy()
    regime_info = switcher.current_regime_info()
"""

from collections import deque
from decimal import Decimal

from core.contracts.market_snapshot import MarketSnapshot
from core.robustness.regime import MarketRegime
from core.robustness.regime_analyzer import RegimeAnalyzer
from modules.strategies.bollinger_reversion import BollingerReversionStrategy
from modules.strategies.macd_crossover import MACDCrossoverStrategy
from modules.strategies.rsi_reversion import RSIReversionStrategy
from modules.strategies.sma_crossover import SMACrossoverStrategy

# Strategy preference per regime
_REGIME_STRATEGY_MAP = {
    MarketRegime.TRENDING:  "macd",
    MarketRegime.RANGING:   "bollinger",
    MarketRegime.VOLATILE:  "rsi",
    MarketRegime.CALM:      "sma",
}

_STRATEGY_DISPLAY = {
    "macd":     "MACD (trending)",
    "bollinger":"Bollinger (ranging)",
    "rsi":      "RSI (volatile)",
    "sma":      "SMA (calm/trend)",
}


def _build_strategy(name: str, symbol: str):
    """Build a fresh strategy instance by name."""
    if name == "macd":
        return MACDCrossoverStrategy(symbol=symbol, strategy_id="MACD_12_26_9")
    elif name == "bollinger":
        return BollingerReversionStrategy(symbol=symbol, strategy_id="BB_20_2")
    elif name == "rsi":
        return RSIReversionStrategy(
            symbol=symbol,
            rsi_period=14,
            oversold=Decimal("30"),
            overbought=Decimal("70"),
            strategy_id="RSI_14_30_70",
        )
    else:  # sma
        return SMACrossoverStrategy(
            symbol=symbol, fast_period=5, slow_period=20, strategy_id="SMA_5_20"
        )


class RegimeSwitcher:
    """
    Watches incoming market snapshots, classifies regime, and maintains
    the currently-active strategy.

    Attributes:
        symbol:         Trading pair
        check_every:    Re-classify regime every N ticks
        min_candles:    Minimum history before first classification
        min_confidence: Minimum confidence to trigger a switch (0-100)
    """

    def __init__(
        self,
        symbol: str = "BTCUSDT",
        check_every: int = 20,
        min_candles: int = 50,
        min_confidence: Decimal = Decimal("60"),
    ) -> None:
        self.symbol = symbol
        self.check_every = check_every
        self.min_candles = min_candles
        self.min_confidence = min_confidence

        self._analyzer = RegimeAnalyzer()
        self._history: deque[MarketSnapshot] = deque(maxlen=200)
        self._tick_count = 0
        self._current_regime: MarketRegime | None = None
        self._current_confidence: Decimal = Decimal("0")
        self._current_strategy_name = "sma"
        self._strategy = _build_strategy("sma", symbol)
        self._switch_count = 0
        self._last_switch_tick = 0

    def feed(self, snapshot: MarketSnapshot) -> bool:
        """
        Feed a new market snapshot. Returns True if strategy was switched.

        Call this every tick before calling current_strategy().
        """
        self._history.append(snapshot)
        self._tick_count += 1

        # Only check regime periodically and when we have enough history
        if (
            self._tick_count % self.check_every != 0
            or len(self._history) < self.min_candles
        ):
            return False

        return self._maybe_switch()

    def _maybe_switch(self) -> bool:
        """Run regime analysis and switch strategy if warranted."""
        snapshots = list(self._history)
        results = self._analyzer.analyze(snapshots, window_size=min(50, len(snapshots)))

        if not results:
            return False

        # Use the most recent result
        latest = results[-1]
        new_regime = latest.regime
        confidence = latest.confidence

        if confidence < self.min_confidence:
            return False

        # Determine which strategy fits this regime
        new_strategy_name = _REGIME_STRATEGY_MAP.get(new_regime, "sma")

        # Don't switch if already using the right strategy
        if new_strategy_name == self._current_strategy_name:
            self._current_regime = new_regime
            self._current_confidence = confidence
            return False

        # Switch!
        old_name = self._current_strategy_name
        self._current_regime = new_regime
        self._current_confidence = confidence
        self._current_strategy_name = new_strategy_name
        self._switch_count += 1
        self._last_switch_tick = self._tick_count

        # Build fresh strategy and re-seed with history
        new_strat = _build_strategy(new_strategy_name, self.symbol)
        closing_prices = [float(s.close_price) for s in snapshots]
        if hasattr(new_strat, "seed_prices"):
            new_strat.seed_prices(closing_prices)

        self._strategy = new_strat
        return True

    def current_strategy(self):
        """Return the currently-active strategy."""
        return self._strategy

    def current_regime_info(self) -> dict:
        """Return a dict summarising the current regime state."""
        return {
            "regime": self._current_regime.value if self._current_regime else "unknown",
            "confidence": float(self._current_confidence),
            "strategy": self._current_strategy_name,
            "strategy_label": _STRATEGY_DISPLAY.get(self._current_strategy_name, "?"),
            "tick": self._tick_count,
            "switches": self._switch_count,
            "last_switch_tick": self._last_switch_tick,
            "history_len": len(self._history),
        }
