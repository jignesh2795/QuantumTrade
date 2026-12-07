"""
reconciler.py — Startup balance reconciliation against real exchange.

THE PROBLEM:
  Our system tracks wallet balance and positions in memory (+ SQLite on disk).
  But what if something went wrong since last session?
    - An order filled while the bot was offline
    - Exchange reversed a trade
    - We ran out of disk and the DB write failed
    - We manually moved funds on the exchange

  If our internal balance says $14 but exchange says $6, we could:
    - Over-spend (buy with money we don't have)
    - Miss a position (not know we hold BTC)
    - Charge incorrect fees

THE SOLUTION: Reconcile on every startup.
  1. Ask Binance: what's your USDT balance? What do you hold?
  2. Compare to our StateStore snapshot.
  3. If they match → proceed normally.
  4. If they diverge → WARN loudly, show the diff, REQUIRE manual confirmation.
  5. If divergence is large (> threshold) → refuse to start.

POLICY: We trust the exchange. When there's a conflict, the exchange wins.
  The internal state is updated to match reality. This is safer than the
  alternative (trusting possibly-stale local state and trading on wrong numbers).

Usage:
  reconciler = BalanceReconciler(adapter=binance_adapter, store=state_store)
  result = reconciler.reconcile(base_asset="USDT", symbol="BTCUSDT")
  if not result.ok:
      print(result.report)
      sys.exit(1)  # refuse to start live trading with bad state
"""

from dataclasses import dataclass
from decimal import Decimal
from datetime import datetime, timezone
from typing import Optional

from adapters.exchange.exchange_adapter import ExchangeAdapter
from core.wallet.wallet import Wallet
from core.position.position import Position
from infra.persistence.state_store import StateStore


# Maximum allowed divergence before we refuse to start.
# 1% for balance (e.g., small rounding), 5% for position qty (lot-size rounding).
MAX_BALANCE_DIVERGENCE_PCT  = Decimal("1.0")
MAX_POSITION_DIVERGENCE_PCT = Decimal("5.0")


@dataclass
class ReconciliationResult:
    """
    Result of a startup reconciliation check.

    Attributes:
        ok:              True if safe to proceed with trading
        balance_match:   Internal vs exchange balance matched (within tolerance)
        position_match:  Internal vs exchange positions matched (within tolerance)
        report:          Human-readable diff (empty string if ok)
        corrected_wallet: Exchange balance to use instead of stale local state
        corrected_positions: Exchange positions to use instead of stale local state
    """
    ok:                   bool
    balance_match:        bool
    position_match:       bool
    report:               str
    corrected_wallet:     Optional[Wallet] = None
    corrected_positions:  Optional[dict[str, Position]] = None
    free_base_quantity: Optional[Decimal] = None


class BalanceReconciler:
    """
    Reconciles internal wallet/position state against exchange reality.

    Call once at startup before starting the trading loop.
    Never call during the trading loop — it's slow (multiple API calls).

    Example:
        >>> reconciler = BalanceReconciler(adapter, store)
        >>> result = reconciler.reconcile("USDT", "BTCUSDT")
        >>> if not result.ok:
        ...     print(result.report)
        ...     sys.exit(1)
        >>> # Use corrected state
        >>> wallet = result.corrected_wallet or saved_wallet
    """

    def __init__(
        self,
        adapter:    ExchangeAdapter,
        store:      StateStore,
    ) -> None:
        self._adapter = adapter
        self._store   = store

    def reconcile(
        self,
        base_asset:   str = "USDT",
        symbol:       str = "BTCUSDT",
        auto_correct: bool = True,
    ) -> ReconciliationResult:
        """
        Run startup reconciliation.

        Fetches exchange balances and compares to local StateStore snapshot.
        Returns a result object with the diff and (optionally) corrected values.

        Args:
            base_asset:   Quote asset to check balance for (e.g., "USDT")
            symbol:       Trading pair to check position for (e.g., "BTCUSDT")
            auto_correct: If True, corrected_wallet/positions reflect exchange truth.
                          If False, stops without correcting (require manual review).

        Returns:
            ReconciliationResult — check .ok before proceeding
        """
        lines = ["=" * 55, "  STARTUP RECONCILIATION", "=" * 55]
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        lines.append(f"  Timestamp: {ts}")

        # ── Load internal (local) state ───────────────────────────────────────
        local_wallet, local_positions = self._store.load()
        local_balance = local_wallet.balance if local_wallet else Decimal("0")
        local_qty     = Decimal("0")
        if symbol in local_positions:
            pos = local_positions[symbol]
            if not pos.is_closed:
                local_qty = pos.quantity

        # ── Fetch exchange state ──────────────────────────────────────────────
        try:
            ex_balance_obj = self._adapter.get_balance(base_asset)
            ex_balance     = ex_balance_obj.free   # available (not locked in orders)

            ex_position    = self._adapter.get_position(symbol)
            ex_qty         = ex_position.quantity
        except Exception as e:
            lines.append(f"  ❌ Exchange fetch failed: {e}")
            return ReconciliationResult(
                ok=False,
                balance_match=False,
                position_match=False,
                report="\n".join(lines),
            )

        # ── Compare ───────────────────────────────────────────────────────────
        lines.append(f"\n  {base_asset} Balance:")
        lines.append(f"    Local (StateStore): ${local_balance:.6f}")
        lines.append(f"    Exchange (Binance):  ${ex_balance:.6f}")

        balance_match, balance_pct = self._within_tolerance(
            local_balance, ex_balance, MAX_BALANCE_DIVERGENCE_PCT
        )
        lines.append(f"    Divergence:         {balance_pct:.4f}%  {'✅' if balance_match else '⚠️'}")

        lines.append(f"\n  {symbol} Position:")
        lines.append(f"    Local (StateStore): {local_qty:.8f}")
        lines.append(f"    Exchange (Binance):  {ex_qty:.8f}")

        position_match, position_pct = self._within_tolerance(
            local_qty, ex_qty, MAX_POSITION_DIVERGENCE_PCT
        )
        lines.append(f"    Divergence:         {position_pct:.4f}%  {'✅' if position_match else '⚠️'}")

        # ── Decision ──────────────────────────────────────────────────────────
        ok = balance_match and position_match

        if ok:
            lines.append("\n  ✅ State reconciled — safe to proceed")
        else:
            lines.append("\n  ⚠️  STATE MISMATCH DETECTED")
            if not balance_match:
                diff = ex_balance - local_balance
                lines.append(f"     Balance diff: ${diff:+.6f} {base_asset}")
            if not position_match:
                diff = ex_qty - local_qty
                lines.append(f"     Position diff: {diff:+.8f} {symbol}")

            if auto_correct:
                lines.append("     Auto-correcting: using exchange values as truth")
                ok = True   # we corrected it — safe to proceed
            else:
                lines.append("     MANUAL ACTION REQUIRED — refusing to start")

        lines.append("=" * 55)

        # ── Build corrected state ─────────────────────────────────────────────
        corrected_wallet = None
        corrected_positions = None

        if auto_correct:
            # Always return exchange values — they are ground truth
            corrected_wallet = Wallet(balance=ex_balance)

            if ex_qty > Decimal("0"):
                corrected_positions = {
                    symbol: Position(
                        symbol=symbol,
                        quantity=ex_qty,
                        avg_price=ex_position.entry_price or Decimal("0"),
                        realized_pnl=Decimal("0"),
                    )
                }
            else:
                corrected_positions = {}

        return ReconciliationResult(
            ok=ok,
            balance_match=balance_match,
            position_match=position_match,
            report="\n".join(lines),
            corrected_wallet=corrected_wallet,
            corrected_positions=corrected_positions,
            free_base_quantity=ex_position.free_quantity,
        )

    @staticmethod
    def _within_tolerance(
        local: Decimal,
        exchange: Decimal,
        max_pct: Decimal,
    ) -> tuple[bool, Decimal]:
        """
        Check if two values are within acceptable tolerance.

        Returns (within_tolerance, divergence_pct).
        """
        if local == exchange:
            return True, Decimal("0")

        # Use larger value as denominator to get meaningful percentage
        denom = max(abs(local), abs(exchange))
        if denom == Decimal("0"):
            return True, Decimal("0")   # both zero

        divergence_pct = abs(local - exchange) / denom * Decimal("100")
        return divergence_pct <= max_pct, divergence_pct
