"""
test_reconciler.py — BalanceReconciler startup reconciliation (v1.5.1 test gap).

Covers:
    - Matching local/exchange state → ok, no correction needed
    - Divergence with auto_correct → ok, exchange values returned as truth
    - Divergence without auto_correct → refusal (ok=False)
    - Exchange fetch failure → refusal
"""

from decimal import Decimal

from adapters.exchange.exchange_adapter import ExchangeAdapter
from adapters.exchange.models import ExchangeBalance, ExchangePosition
from core.position.position import Position
from core.wallet.wallet import Wallet
from infra.persistence.state_store import StateStore
from infra.reconciler import BalanceReconciler


class FakeExchangeAdapter(ExchangeAdapter):
    """Deterministic exchange stub for reconciliation tests."""

    def __init__(
        self, balance: Decimal = Decimal("1000"),
        position_qty: Decimal = Decimal("0"),
        free_base_quantity: Decimal | None = None,
        fail_fetch: bool = False,
    ):
        self._balance = balance
        self._position_qty = position_qty
        self._free_base_quantity = free_base_quantity
        self._fail_fetch = fail_fetch

    def get_balance(self, asset: str) -> ExchangeBalance:
        if self._fail_fetch:
            raise RuntimeError("network down")
        return ExchangeBalance(asset=asset, free=self._balance, locked=Decimal("0"))

    def get_position(self, symbol: str) -> ExchangePosition:
        if self._fail_fetch:
            raise RuntimeError("network down")
        return ExchangePosition(
            symbol=symbol,
            quantity=self._position_qty,
            average_entry_price=Decimal("50000"),
            unrealized_pnl=Decimal("0"),
            free_quantity=self._free_base_quantity,
        )

    # Unused by the reconciler — required by the abstract interface
    def connect(self) -> bool:
        return True

    def disconnect(self) -> None:
        pass

    def get_market_snapshot(self, symbol: str):
        raise NotImplementedError

    def submit_order(self, order):
        raise NotImplementedError

    def cancel_order(self, exchange_order_id: str, symbol: str):
        raise NotImplementedError

    def get_order_status(self, exchange_order_id: str, symbol: str):
        raise NotImplementedError


class TestBalanceReconciler:
    """Reconciliation decision logic."""

    def _store_with(self, wallet: Wallet | None, positions: dict):
        store = StateStore(":memory:")
        if wallet is not None:
            store.save_snapshot(wallet, positions)
        return store

    def test_matching_state_is_ok(self) -> None:
        store = self._store_with(Wallet(balance=Decimal("1000")), {})
        reconciler = BalanceReconciler(
            FakeExchangeAdapter(balance=Decimal("1000")), store
        )

        result = reconciler.reconcile()

        assert result.ok is True
        assert result.balance_match is True
        assert result.position_match is True
        assert result.corrected_wallet.balance == Decimal("1000")

    def test_divergence_auto_corrects_to_exchange_truth(self) -> None:
        store = self._store_with(Wallet(balance=Decimal("14")), {})
        reconciler = BalanceReconciler(
            FakeExchangeAdapter(balance=Decimal("123.45")), store
        )

        result = reconciler.reconcile(auto_correct=True)

        assert result.ok is True          # corrected → safe to proceed
        assert result.balance_match is False
        assert result.corrected_wallet.balance == Decimal("123.45")

    def test_divergence_without_auto_correct_refuses_to_start(self) -> None:
        store = self._store_with(Wallet(balance=Decimal("14")), {})
        reconciler = BalanceReconciler(
            FakeExchangeAdapter(balance=Decimal("123.45")), store
        )

        result = reconciler.reconcile(auto_correct=False)

        assert result.ok is False
        assert "MANUAL ACTION REQUIRED" in result.report

    def test_position_divergence_detected_and_corrected(self) -> None:
        store = self._store_with(Wallet(balance=Decimal("1000")), {})
        reconciler = BalanceReconciler(
            FakeExchangeAdapter(
                balance=Decimal("1000"),
                position_qty=Decimal("0.05"),
            ),
            store,
        )

        result = reconciler.reconcile(auto_correct=True)

        assert result.ok is True
        assert result.position_match is False
        assert result.corrected_positions["BTCUSDT"].quantity == Decimal("0.05")

    def test_reconciled_free_base_quantity_is_carried_forward(self) -> None:
        store = self._store_with(Wallet(balance=Decimal("1000")), {})
        reconciler = BalanceReconciler(
            FakeExchangeAdapter(
                balance=Decimal("1000"),
                position_qty=Decimal("0.5"),
                free_base_quantity=Decimal("0.3"),
            ),
            store,
        )

        result = reconciler.reconcile(auto_correct=True)

        assert result.ok is True
        assert result.free_base_quantity == Decimal("0.3")

    def test_fetch_failure_refuses_to_start(self) -> None:
        store = self._store_with(Wallet(balance=Decimal("1000")), {})
        reconciler = BalanceReconciler(
            FakeExchangeAdapter(fail_fetch=True), store
        )

        result = reconciler.reconcile()

        assert result.ok is False
        assert "Exchange fetch failed" in result.report
