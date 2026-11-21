"""
position_sizer.py — ATR-based dynamic position sizing.

Replaces the flat 25-40% position size used by all strategies with a
volatility-adjusted size. In calm markets, trade bigger. In violent markets,
trade smaller. This is one of the most impactful risk improvements possible.

Method: ATR (Average True Range) sizing
  - Compute ATR(14) from recent OHLCV data
  - Risk 1% of wallet per trade
  - Position size = (wallet * risk_pct) / (ATR * atr_multiplier)
  - Clamp to [min_pct, max_pct] as guardrails

Example (BTC at $50,000, ATR = $500, wallet = $14):
  Risk amount = $14 * 1% = $0.14
  Raw size   = $0.14 / $500 = 0.00028 BTC
  Notional   = 0.00028 * $50,000 = $14  → 100% of wallet
  Clamped    = $14 * 40% = $5.60  (max_pct guardrail)

In a very calm market (ATR = $100):
  Raw size   = $0.14 / $100 = 0.0014 BTC
  Notional   = 0.0014 * $50,000 = $70  → 500% of wallet (way over)
  Clamped    = $14 * 40% = $5.60  (still max_pct)

The guardrails ensure we never go above max_pct regardless of ATR.
The real benefit is on the downside: in volatile markets ATR can be
$2,000+, which would drop position size to $14 * 1% / $2,000 = tiny.
Clamped up to min_pct = 20% → still tradeable but conservative.

Usage:
    from position_sizer import PositionSizer

    sizer = PositionSizer(risk_pct=Decimal("0.01"), atr_multiplier=2)
    pct = sizer.size(wallet_balance=Decimal("14"), recent_candles=candles, price=Decimal("50000"))
    # pct is a Decimal like 0.25 (= 25% of wallet)
"""

from decimal import Decimal
from typing import NamedTuple


class Candle(NamedTuple):
    high: Decimal
    low: Decimal
    close: Decimal


class PositionSizer:
    """
    ATR-based dynamic position sizing.

    Attributes:
        risk_pct:        Fraction of wallet to risk per trade (default: 1%)
        atr_period:      ATR lookback period (default: 14 candles)
        atr_multiplier:  Stop-loss distance in ATR units (default: 2)
        min_pct:         Floor position size as fraction of wallet (default: 0.20)
        max_pct:         Cap position size as fraction of wallet (default: 0.40)
    """

    def __init__(
        self,
        risk_pct: Decimal = Decimal("0.01"),
        atr_period: int = 14,
        atr_multiplier: int = 2,
        min_pct: Decimal = Decimal("0.20"),
        max_pct: Decimal = Decimal("0.40"),
    ) -> None:
        self.risk_pct = risk_pct
        self.atr_period = atr_period
        self.atr_multiplier = Decimal(str(atr_multiplier))
        self.min_pct = min_pct
        self.max_pct = max_pct

    def atr(self, candles: list[Candle]) -> Decimal | None:
        """
        Compute Average True Range over `atr_period` candles.

        True Range = max(high-low, |high-prev_close|, |low-prev_close|)
        ATR = simple average of TR over the window.

        Returns None if not enough candles.
        """
        if len(candles) < self.atr_period + 1:
            return None

        window = candles[-(self.atr_period + 1):]
        trs = []
        for i in range(1, len(window)):
            prev_close = window[i - 1].close
            curr = window[i]
            tr = max(
                curr.high - curr.low,
                abs(curr.high - prev_close),
                abs(curr.low - prev_close),
            )
            trs.append(tr)

        return sum(trs, Decimal("0")) / Decimal(len(trs))

    def size(
        self,
        wallet_balance: Decimal,
        candles: list[Candle],
        price: Decimal,
    ) -> Decimal:
        """
        Compute position size as a fraction of wallet balance.

        Args:
            wallet_balance: Available USDT balance
            candles:        Recent OHLCV candles (need atr_period + 1 minimum)
            price:          Current asset price

        Returns:
            Position size as fraction of wallet (e.g. Decimal("0.25") = 25%).
            Falls back to midpoint (min+max)/2 if ATR unavailable.
        """
        atr_value = self.atr(candles)

        if atr_value is None or atr_value == Decimal("0") or price == Decimal("0"):
            # Not enough data — use conservative default (middle of range)
            return (self.min_pct + self.max_pct) / Decimal("2")

        # Dollar amount to risk
        risk_amount = wallet_balance * self.risk_pct

        # Stop distance in USDT
        stop_distance = atr_value * self.atr_multiplier

        # Qty we can buy and still only lose risk_amount at the stop
        qty = risk_amount / stop_distance

        # Convert qty to position notional fraction
        notional = qty * price
        pct = notional / wallet_balance

        # Clamp to guardrails
        return max(self.min_pct, min(self.max_pct, pct))

    def size_info(
        self,
        wallet_balance: Decimal,
        candles: list[Candle],
        price: Decimal,
    ) -> dict:
        """
        Same as size() but returns a debug dict with intermediate values.
        Useful for logging and strategy introspection.
        """
        atr_value = self.atr(candles)
        pct = self.size(wallet_balance, candles, price)
        notional = wallet_balance * pct
        return {
            "atr": float(atr_value) if atr_value else None,
            "position_pct": float(pct),
            "notional_usdt": float(notional),
            "wallet_balance": float(wallet_balance),
        }
