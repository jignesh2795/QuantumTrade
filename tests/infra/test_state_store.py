"""
test_state_store.py — StateStore restart/resume behavior (v1.5.1 test gap).

Covers:
    - Save → reopen → restore identical wallet/position state
    - Event log persistence across connections
    - clear() wipes all tables
"""

import tempfile
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from core.position.position import Position
from core.wallet.wallet import Wallet
from infra.persistence.state_store import StateStore


class TestStateStoreRestart:
    """State survives close/reopen of the store (file-based DB)."""

    def test_save_then_reopen_restores_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "state.db"

            store1 = StateStore(db)
            wallet = Wallet(balance=Decimal("123.45"), reserved=Decimal("10"))
            pos = Position(
                symbol="BTCUSDT",
                quantity=Decimal("0.0021"),
                avg_price=Decimal("58000.0"),
                realized_pnl=Decimal("0"),
            )
            store1.save_snapshot(wallet, {"BTCUSDT": pos})
            store1.close()

            store2 = StateStore(db)
            restored_wallet, restored_positions = store2.load()
            store2.close()

            assert restored_wallet is not None
            assert restored_wallet.balance == Decimal("123.45")
            assert restored_wallet.reserved == Decimal("10")
            assert restored_positions["BTCUSDT"].quantity == Decimal("0.0021")
            assert restored_positions["BTCUSDT"].avg_price == Decimal("58000.0")

    def test_event_log_persists_across_connections(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "state.db"

            store1 = StateStore(db)
            store1.log_event("OrderFilled", {"symbol": "BTCUSDT"})
            store1.close()

            store2 = StateStore(db)
            events = store2.get_event_log()
            store2.close()
            assert len(events) == 1
            assert events[0]["event_type"] == "OrderFilled"

    def test_clear_wipes_all_tables(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "state.db"

            store1 = StateStore(db)
            store1.save_snapshot(
                Wallet(balance=Decimal("50")), {}
            )
            store1.log_event("OrderFilled", {"symbol": "BTCUSDT"})
            store1.clear()
            store1.close()

            store2 = StateStore(db)
            restored_wallet, restored_positions = store2.load()
            assert restored_wallet is None
            assert restored_positions == {}
            assert store2.get_event_log() == []
            store2.close()

    def test_memory_db_persists_schema_across_calls(self) -> None:
        """':memory:' keeps one connection so schema survives (v1.5.1 fix)."""
        store = StateStore(":memory:")
        store.log_event("OrderFilled", {"symbol": "BTCUSDT"})
        assert len(store.get_event_log()) == 1
        store.close()

    def test_attach_subscribes_and_auto_persists_wallet_events(self) -> None:
        """Wallet events routed through the bus are persisted automatically."""
        from core.events.event_bus import EventBus
        from core.events.domain_event import DomainEvent
        from core.time.clock import SimulatedClock

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "state.db"
            clock = SimulatedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
            event_bus = EventBus()
            store = StateStore(db)
            store.attach(event_bus)

            event_bus.publish(
                DomainEvent(
                    event_type="WalletDebited",
                    timestamp=clock.now(),
                    payload=Decimal("5"),
                    metadata={"balance_after": "95", "reserved": "0"},
                )
            )

            events = store.get_event_log()
            store.close()
            assert len(events) == 1
            assert events[0]["event_type"] == "WalletDebited"
