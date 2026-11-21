"""
test_fee_handling.py — Execution fee → TradeFeeCharged → wallet debit (v1.5.1 gap).

Covers:
    - Immediate fill fee debited exactly once (0.1% of notional)
    - Partial fill charges fee on each fill, total equals full fee
"""

from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from core.contracts.market_snapshot import MarketSnapshot
from core.events.event_bus import EventBus
from core.execution.execution_engine import ExecutionConfig, ExecutionEngine
from core.order.order import Order
from core.order.order_state import OrderState
from core.time.clock import SimulatedClock
from core.wallet.wallet import Wallet
from core.wallet.wallet_manager import WalletManager


def _make_context(fill_policy: str):
    clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
    event_bus = EventBus()
    wallet = Wallet(balance=Decimal("10000"))
    wallet_manager = WalletManager(wallet, event_bus, clock)
    engine = ExecutionEngine(
        event_bus, clock, ExecutionConfig(fill_policy=fill_policy)
    )
    snapshot = MarketSnapshot(
        symbol="BTCUSDT",
        timestamp=clock.now(),
        last_trade_price=Decimal("50000.0"),
        bid_price=Decimal("49999.0"),
        ask_price=Decimal("50001.0"),
    )
    return clock, wallet_manager, engine, snapshot


def _approved_market_buy(clock):
    return Order.create(
        intent_id=uuid4(),
        symbol="BTCUSDT",
        side="BUY",
        order_type="MARKET",
        quantity=Decimal("0.01"),
    ).with_state(OrderState.APPROVED)


class TestFeeHandling:

    def test_immediate_fill_charges_fee_once(self) -> None:
        """0.01 BTC @ 50000 → fee 0.5 USDT debited exactly once."""
        clock, wallet_manager, engine, snapshot = _make_context("IMMEDIATE")
        order = _approved_market_buy(clock)

        engine.execute(order, snapshot)

        # 10000 − 500 (cost) − 0.5 (fee)
        assert wallet_manager.current_wallet.balance == Decimal("9499.5")
        assert wallet_manager.current_wallet.reserved == Decimal("0")

    def test_partial_fills_charge_fee_per_fill(self) -> None:
        """Half-fill + half-fill → fee charged on each, total = full fee."""
        clock, wallet_manager, engine, snapshot = _make_context("PARTIAL")
        order = _approved_market_buy(clock)

        # First execution fills half (ratio 0.5)
        [partial] = engine.execute(order, snapshot)
        assert wallet_manager.current_wallet.balance == Decimal("9749.75")
        # 10000 − 250 (half cost) − 0.25 (half fee)

        # Second execution fills the remainder (state must be PARTIALLY_FILLED)
        engine.execute(partial, snapshot)
        assert wallet_manager.current_wallet.balance == Decimal("9499.5")
        # − 250 − 0.25 again → same total as immediate fill
