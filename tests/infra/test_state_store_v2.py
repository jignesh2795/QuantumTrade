"""WP-1 StateStore v2 migration, event projection and durable record tests."""

import sqlite3
import tempfile
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from core.events.domain_event import DomainEvent
from core.events.event_bus import EventBus
from core.position.events import create_position_closed_event
from core.position.position import Position
from core.position.position_manager import PositionManager
from core.time.clock import SimulatedClock
from core.wallet.events import create_wallet_credited_event
from core.wallet.wallet import Wallet
from core.wallet.wallet_manager import WalletManager
from infra.persistence.state_store import (
    IdempotencyConflictError,
    SCHEMA_VERSION,
    StateStore,
)


def _order_fill_event(clock: SimulatedClock) -> DomainEvent:
    from core.order.order import Order

    order = Order.create(
        intent_id=uuid4(), symbol="BTCUSDT", side="BUY", order_type="MARKET",
        quantity=Decimal("1"), price=None,
    )
    order = replace(order, filled_quantity=Decimal("1"))
    return DomainEvent(
        event_type="OrderFilled", timestamp=clock.now(), payload=order,
        metadata={"price": "10", "order_id": str(order.order_id)},
    )


class TestStateStoreV2Migration:
    def test_empty_database_migrates_to_v2(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "empty.db")
            assert store.get_schema_version() == SCHEMA_VERSION == 2
            with store._connect() as conn:
                names = {r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()}
                assert {"state_meta", "wallet", "positions", "event_log", "order_journal", "halt_state"} <= names
                cols = {r[1] for r in conn.execute("PRAGMA table_info(event_log)").fetchall()}
                assert "event_id" in cols
            store.close()

    def test_populated_v1_database_migrates_without_losing_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "v1.db"
            conn = sqlite3.connect(db)
            conn.executescript("""
                CREATE TABLE state_meta (id INTEGER PRIMARY KEY, schema_version INTEGER NOT NULL,
                    created_at TEXT NOT NULL, last_updated TEXT, last_cleared TEXT);
                CREATE TABLE wallet (id INTEGER PRIMARY KEY, balance TEXT NOT NULL,
                    reserved TEXT NOT NULL DEFAULT '0', updated_at TEXT NOT NULL);
                CREATE TABLE positions (symbol TEXT PRIMARY KEY, quantity TEXT NOT NULL,
                    avg_price TEXT NOT NULL, realized_pnl TEXT NOT NULL DEFAULT '0',
                    is_closed INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL);
                CREATE TABLE event_log (id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL, metadata TEXT NOT NULL, recorded_at TEXT NOT NULL);
            """)
            conn.execute("INSERT INTO state_meta(schema_version,created_at) VALUES(1,?)", ("2026-01-01T00:00:00+00:00",))
            conn.execute("INSERT INTO wallet(balance,reserved,updated_at) VALUES('123.4500','3.45','2026-01-01T00:00:00+00:00')")
            conn.execute("INSERT INTO positions VALUES('BTCUSDT','0.125','80000','1.25',0,'2026-01-01T00:00:00+00:00')")
            conn.execute("INSERT INTO event_log(event_type,metadata,recorded_at) VALUES('LegacyEvent','{}','2026-01-01T00:00:00+00:00')")
            conn.commit()
            conn.close()

            store = StateStore(db)
            wallet, positions = store.load()
            assert store.get_schema_version() == 2
            assert wallet == Wallet(Decimal("123.4500"), Decimal("3.45"))
            assert positions["BTCUSDT"].quantity == Decimal("0.125")
            assert store.get_event_log()[0]["event_type"] == "LegacyEvent"
            store.close()

    def test_migration_is_idempotent_when_reopened(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "repeat.db"
            first = StateStore(db)
            assert first.get_schema_version() == 2
            first.record_halt(reason="daily_loss", source="test")
            first.close()

            second = StateStore(db)
            assert second.get_schema_version() == 2
            assert len(second.list_active_halts()) == 1
            with second._connect() as conn:
                assert conn.execute("SELECT COUNT(*) FROM state_meta").fetchone()[0] == 1
            second.close()

    def test_v1_to_v2_migration_failure_rolls_back_schema_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "rollback.db"
            conn = sqlite3.connect(db)
            conn.executescript("""
                CREATE TABLE state_meta (id INTEGER PRIMARY KEY, schema_version INTEGER NOT NULL,
                    created_at TEXT NOT NULL, last_updated TEXT, last_cleared TEXT);
                CREATE TABLE wallet (id INTEGER PRIMARY KEY, balance TEXT NOT NULL,
                    reserved TEXT NOT NULL DEFAULT '0', updated_at TEXT NOT NULL);
                CREATE TABLE positions (symbol TEXT PRIMARY KEY, quantity TEXT NOT NULL,
                    avg_price TEXT NOT NULL, realized_pnl TEXT NOT NULL DEFAULT '0',
                    is_closed INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL);
                CREATE TABLE event_log (id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL, metadata TEXT NOT NULL, recorded_at TEXT NOT NULL);
                INSERT INTO state_meta(schema_version,created_at) VALUES(1,'2026-01-01T00:00:00+00:00');
                INSERT INTO wallet(balance,reserved,updated_at) VALUES('75.00','0','2026-01-01T00:00:00+00:00');
                CREATE TRIGGER inject_migration_failure BEFORE UPDATE ON state_meta
                    BEGIN SELECT RAISE(ABORT, 'injected migration failure'); END;
            """)
            conn.commit()
            conn.close()

            opened_connections = []
            original_connect = sqlite3.connect

            def tracked_connect(*args, **kwargs):
                connection = original_connect(*args, **kwargs)
                opened_connections.append(connection)
                return connection

            sqlite3.connect = tracked_connect
            try:
                try:
                    StateStore(db)
                    raise AssertionError("expected migration failure")
                except sqlite3.IntegrityError as exc:
                    assert "injected migration failure" in str(exc)
            finally:
                sqlite3.connect = original_connect

            assert len(opened_connections) == 1
            try:
                opened_connections[0].execute("SELECT 1")
                raise AssertionError("failed constructor retained an open SQLite connection")
            except sqlite3.ProgrammingError as exc:
                assert "closed" in str(exc).lower()

            check = sqlite3.connect(db)
            try:
                assert check.execute("SELECT schema_version FROM state_meta").fetchone()[0] == 1
                assert check.execute("SELECT balance FROM wallet").fetchone()[0] == "75.00"
                event_columns = {row[1] for row in check.execute("PRAGMA table_info(event_log)")}
                assert "event_id" not in event_columns
                tables = {row[0] for row in check.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )}
                assert "order_journal" not in tables
                assert "halt_state" not in tables
            finally:
                check.close()

    def test_newer_schema_version_is_rejected_without_downgrade(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "future.db"
            conn = sqlite3.connect(db)
            conn.executescript("""
                CREATE TABLE state_meta (id INTEGER PRIMARY KEY, schema_version INTEGER NOT NULL,
                    created_at TEXT NOT NULL, last_updated TEXT, last_cleared TEXT);
                INSERT INTO state_meta(schema_version,created_at) VALUES(3,'2026-01-01T00:00:00+00:00');
            """)
            conn.commit()
            conn.close()
            opened_connections = []
            original_connect = sqlite3.connect

            def tracked_connect(*args, **kwargs):
                connection = original_connect(*args, **kwargs)
                opened_connections.append(connection)
                return connection

            sqlite3.connect = tracked_connect
            try:
                try:
                    StateStore(db)
                    raise AssertionError("expected newer schema rejection")
                except RuntimeError as exc:
                    assert "newer than supported" in str(exc)
            finally:
                sqlite3.connect = original_connect

            assert len(opened_connections) == 1
            try:
                opened_connections[0].execute("SELECT 1")
                raise AssertionError("failed constructor retained an open SQLite connection")
            except sqlite3.ProgrammingError as exc:
                assert "closed" in str(exc).lower()

            check = sqlite3.connect(db)
            try:
                assert check.execute("SELECT schema_version FROM state_meta").fetchone()[0] == 3
            finally:
                check.close()


class TestStateStoreV2Events:
    def test_wallet_event_actual_balance_payload_is_projected(self):
        with tempfile.TemporaryDirectory() as tmp:
            bus = EventBus()
            store = StateStore(Path(tmp) / "wallet.db")
            store.attach(bus)
            clock = SimulatedClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
            event = create_wallet_credited_event(
                amount=Decimal("5"), balance=Decimal("105.00"), reserved=Decimal("2"),
                available=Decimal("103.00"), order_id=uuid4(), timestamp=clock.now(),
            )
            bus.publish(event)
            wallet, _ = store.load()
            assert wallet == Wallet(Decimal("105.00"), Decimal("2"))
            store.close()

    def test_position_dictionary_payload_and_closed_event_are_projected(self):
        with tempfile.TemporaryDirectory() as tmp:
            bus = EventBus()
            store = StateStore(Path(tmp) / "position.db")
            store.attach(bus)
            clock = SimulatedClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
            bus.publish(DomainEvent(
                event_type="PositionOpened", timestamp=clock.now(),
                payload={"symbol": "BTCUSDT", "quantity": Decimal("0.2"),
                         "avg_price": Decimal("100"), "realized_pnl": Decimal("0")},
            ))
            _, positions = store.load()
            assert positions["BTCUSDT"].quantity == Decimal("0.2")
            bus.publish(create_position_closed_event(
                symbol="BTCUSDT", realized_pnl=Decimal("7.25"),
                order_id=uuid4(), timestamp=clock.now(),
            ))
            all_positions = store.load_position_records(include_closed=True)
            assert all_positions["BTCUSDT"].is_closed
            assert all_positions["BTCUSDT"].realized_pnl == Decimal("7.25")
            store.close()

    def test_order_fill_aggregate_snapshot_is_atomic_after_managers(self):
        with tempfile.TemporaryDirectory() as tmp:
            bus = EventBus()
            clock = SimulatedClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
            wallet_manager = WalletManager(Wallet(Decimal("1000")), bus, clock)
            position_manager = PositionManager(bus, clock)
            store = StateStore(Path(tmp) / "aggregate.db")
            store.attach(bus, snapshot_provider=lambda: (
                wallet_manager.current_wallet, position_manager.all_positions()
            ))
            bus.publish(_order_fill_event(clock))
            wallet, positions = store.load()
            assert wallet is not None and wallet.balance == Decimal("990")
            assert positions["BTCUSDT"].quantity == Decimal("1")
            store.close()

    def test_aggregate_snapshot_rolls_back_wallet_when_position_write_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "atomic.db")
            initial = Position("BTCUSDT", Decimal("1"), Decimal("100"), Decimal("0"))
            store.save_snapshot(Wallet(Decimal("1000")), {"BTCUSDT": initial})
            with store._connect() as conn:
                conn.execute("""CREATE TRIGGER reject_position_insert BEFORE INSERT ON positions
                    BEGIN SELECT RAISE(ABORT, 'injected write failure'); END""")
            try:
                store.save_snapshot(
                    Wallet(Decimal("500")),
                    {"ETHUSDT": Position("ETHUSDT", Decimal("2"), Decimal("50"), Decimal("0"))},
                )
                raise AssertionError("expected injected database failure")
            except sqlite3.IntegrityError:
                pass
            wallet, positions = store.load()
            assert wallet is not None and wallet.balance == Decimal("1000")
            assert positions["BTCUSDT"].quantity == Decimal("1")
            assert "ETHUSDT" not in positions
            store.close()

    def test_duplicate_event_id_is_logged_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "events.db")
            event_id = str(uuid4())
            assert store.log_event("E", {"x": 1}, event_id=event_id)
            assert not store.log_event("E", {"x": 1}, event_id=event_id)
            assert len(store.get_event_log()) == 1
            store.close()


class TestOrderJournalV2:
    def test_order_and_unknown_outcome_survive_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "journal.db"
            store = StateStore(db)
            created = store.create_order_record(
                local_order_id="local-1", idempotency_key="idem-1", request_hash="hash-1",
                client_order_id="qt_local-1", symbol="BTCUSDT", side="BUY",
                order_type="MARKET", requested_quantity=Decimal("0.00100000"),
            )
            assert created.state == "PREPARED"
            unknown = store.update_order_record(
                "local-1", state="UNKNOWN", last_error_class="TimeoutError",
                last_error_message="response lost",
            )
            assert unknown.cumulative_filled_quantity == Decimal("0")
            store.close()

            reopened = StateStore(db)
            persisted = reopened.get_order_record("local-1")
            assert persisted is not None and persisted.state == "UNKNOWN"
            assert persisted.requested_quantity == Decimal("0.00100000")
            assert [r.local_order_id for r in reopened.list_unresolved_order_records()] == ["local-1"]
            resolved = reopened.update_order_record(
                "local-1", state="FILLED", cumulative_filled_quantity=Decimal("0.001"),
                average_fill_price=Decimal("100.25"), exchange_order_id="exchange-1",
                reconciled_at=datetime.now(timezone.utc),
            )
            assert resolved.state == "FILLED"
            assert resolved.average_fill_price == Decimal("100.25")
            reopened.close()

    def test_idempotency_key_replay_and_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "idem.db")
            first = store.create_order_record(
                local_order_id="local-1", idempotency_key="same-key", request_hash="same-hash",
                client_order_id="client-1", symbol="BTCUSDT", side="BUY",
                order_type="LIMIT", requested_quantity=Decimal("1"), limit_price=Decimal("100"),
            )
            replay = store.create_order_record(
                local_order_id="local-2", idempotency_key="same-key", request_hash="same-hash",
                client_order_id="client-2", symbol="BTCUSDT", side="BUY",
                order_type="LIMIT", requested_quantity=Decimal("1"), limit_price=Decimal("100"),
            )
            assert replay.local_order_id == first.local_order_id
            try:
                store.create_order_record(
                    local_order_id="local-3", idempotency_key="same-key", request_hash="different-hash",
                    client_order_id="client-3", symbol="BTCUSDT", side="BUY",
                    order_type="LIMIT", requested_quantity=Decimal("2"), limit_price=Decimal("100"),
                )
                raise AssertionError("expected idempotency conflict")
            except IdempotencyConflictError:
                pass
            store.close()

    def test_empty_idempotency_key_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "empty-key.db")
            try:
                store.create_order_record(
                    local_order_id="local-empty", idempotency_key="", request_hash="h",
                    client_order_id="client-empty", symbol="BTCUSDT", side="BUY",
                    order_type="MARKET", requested_quantity=Decimal("1"),
                )
                raise AssertionError("expected empty idempotency key rejection")
            except ValueError as exc:
                assert "idempotency_key" in str(exc)
            store.close()

    def test_state_transition_and_fill_monotonicity_are_enforced(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "transitions.db")
            store.create_order_record(
                local_order_id="local-1", idempotency_key=None, request_hash="h",
                client_order_id="client-1", symbol="BTCUSDT", side="BUY",
                order_type="MARKET", requested_quantity=Decimal("2"),
            )
            store.update_order_record(
                "local-1", state="PARTIALLY_FILLED",
                cumulative_filled_quantity=Decimal("1"),
                average_fill_price=Decimal("100"),
            )
            try:
                store.update_order_record("local-1", state="UNKNOWN", cumulative_filled_quantity=Decimal("0.5"))
                raise AssertionError("expected monotonic fill rejection")
            except ValueError as exc:
                assert "monotonic" in str(exc)
            store.update_order_record("local-1", state="FILLED", cumulative_filled_quantity=Decimal("2"))
            try:
                store.update_order_record("local-1", state="PREPARED")
                raise AssertionError("expected terminal state rejection")
            except ValueError as exc:
                assert "Invalid order transition" in str(exc)
            store.close()


    def test_filled_state_requires_full_quantity_and_average_price(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "filled-invariants.db")
            store.create_order_record(
                local_order_id="filled-1", idempotency_key=None, request_hash="h",
                client_order_id="filled-client-1", symbol="BTCUSDT", side="BUY",
                order_type="MARKET", requested_quantity=Decimal("2"),
            )
            try:
                store.update_order_record(
                    "filled-1", state="FILLED",
                    cumulative_filled_quantity=Decimal("1"),
                    average_fill_price=Decimal("100"),
                )
                raise AssertionError("expected incomplete FILLED quantity rejection")
            except ValueError as exc:
                assert "equal requested quantity" in str(exc)

            try:
                store.update_order_record(
                    "filled-1", state="FILLED",
                    cumulative_filled_quantity=Decimal("2"),
                )
                raise AssertionError("expected FILLED average price requirement")
            except ValueError as exc:
                assert "average_fill_price" in str(exc)

            filled = store.update_order_record(
                "filled-1", state="FILLED",
                cumulative_filled_quantity=Decimal("2"),
                average_fill_price=Decimal("100"),
            )
            assert filled.state == "FILLED"
            assert filled.cumulative_filled_quantity == Decimal("2")
            store.close()

    def test_average_fill_price_requires_a_nonzero_fill(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "zero-fill-price.db")
            try:
                store.create_order_record(
                    local_order_id="zero-1", idempotency_key=None, request_hash="h",
                    client_order_id="zero-client-1", symbol="BTCUSDT", side="BUY",
                    order_type="MARKET", requested_quantity=Decimal("2"),
                )
                try:
                    store.update_order_record(
                        "zero-1", state="CANCELED",
                        average_fill_price=Decimal("100"),
                    )
                    raise AssertionError("expected average price without fill rejection")
                except ValueError as exc:
                    assert "positive cumulative fill quantity" in str(exc)
                canceled = store.update_order_record("zero-1", state="CANCELED")
                assert canceled.cumulative_filled_quantity == Decimal("0")
                assert canceled.average_fill_price is None
            finally:
                store.close()


    def test_partial_rejected_and_canceled_fill_invariants(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "other-fill-invariants.db")
            try:
                store.create_order_record(
                    local_order_id="partial-1", idempotency_key=None, request_hash="h",
                    client_order_id="partial-client-1", symbol="BTCUSDT", side="BUY",
                    order_type="MARKET", requested_quantity=Decimal("2"),
                )
                for quantity in (Decimal("0"), Decimal("2")):
                    try:
                        store.update_order_record(
                            "partial-1", state="PARTIALLY_FILLED",
                            cumulative_filled_quantity=quantity,
                            average_fill_price=Decimal("100"),
                        )
                        raise AssertionError("expected partial-fill quantity bounds rejection")
                    except ValueError as exc:
                        assert "PARTIALLY_FILLED quantity" in str(exc)

                try:
                    store.update_order_record(
                        "partial-1", state="PARTIALLY_FILLED",
                        cumulative_filled_quantity=Decimal("1"),
                    )
                    raise AssertionError("expected partial-fill average price requirement")
                except ValueError as exc:
                    assert "average_fill_price" in str(exc)

                store.update_order_record(
                    "partial-1", state="PARTIALLY_FILLED",
                    cumulative_filled_quantity=Decimal("1"),
                    average_fill_price=Decimal("100"),
                )
                try:
                    store.update_order_record(
                        "partial-1", state="CANCELED",
                        cumulative_filled_quantity=Decimal("2"),
                    )
                    raise AssertionError("expected fully-filled order not to be labeled canceled")
                except ValueError as exc:
                    assert "less than requested quantity" in str(exc)

                canceled = store.update_order_record("partial-1", state="CANCELED")
                assert canceled.state == "CANCELED"
                assert canceled.cumulative_filled_quantity == Decimal("1")
            finally:
                store.close()

            rejected = StateStore(Path(tmp) / "rejected-fill-invariants.db")
            try:
                rejected.create_order_record(
                    local_order_id="reject-1", idempotency_key=None, request_hash="h",
                    client_order_id="reject-client-1", symbol="BTCUSDT", side="BUY",
                    order_type="MARKET", requested_quantity=Decimal("2"),
                )
                try:
                    rejected.update_order_record(
                        "reject-1", state="REJECTED",
                        cumulative_filled_quantity=Decimal("1"),
                    )
                    raise AssertionError("expected rejected order fill quantity rejection")
                except ValueError as exc:
                    assert "REJECTED order cannot contain fill quantity" in str(exc)
                rejected.update_order_record("reject-1", state="REJECTED")
            finally:
                rejected.close()


class TestHaltStateV2:
    def test_halt_persists_and_requires_acknowledgement_to_clear(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "halt.db"
            store = StateStore(db)
            first = store.record_halt(reason="daily_loss", source="safety_monitor")
            repeated = store.record_halt(reason="daily_loss", source="safety_monitor")
            assert first.created_at == repeated.created_at
            assert len(store.list_active_halts()) == 1
            store.close()

            reopened = StateStore(db)
            assert reopened.get_halt_state().reason == "daily_loss"
            try:
                reopened.acknowledge_and_clear_halt(acknowledged_by=" ")
                raise AssertionError("expected actor requirement")
            except ValueError as exc:
                assert "acknowledged_by" in str(exc)
            cleared = reopened.acknowledge_and_clear_halt(acknowledged_by="operator")
            assert cleared.cleared_at is not None
            assert cleared.acknowledged_by == "operator"
            assert reopened.list_active_halts() == []
            reopened.close()

    def test_halt_cannot_be_cleared_while_any_order_is_unresolved(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "halt-unresolved.db")
            store.record_halt(reason="unknown_order", source="reconciler")
            store.create_order_record(
                local_order_id="local-unknown", idempotency_key=None, request_hash="h",
                client_order_id="client-unknown", symbol="BTCUSDT", side="BUY",
                order_type="MARKET", requested_quantity=Decimal("1"),
            )
            store.update_order_record("local-unknown", state="UNKNOWN")
            try:
                store.acknowledge_and_clear_halt(acknowledged_by="operator")
                raise AssertionError("expected unresolved order to block halt clearance")
            except RuntimeError as exc:
                assert "unresolved order" in str(exc)
            store.update_order_record("local-unknown", state="REJECTED")
            cleared = store.acknowledge_and_clear_halt(acknowledged_by="operator")
            assert cleared.cleared_at is not None
            store.close()

    def test_clear_preserves_safety_state_and_daily_risk_baseline(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "clear.db")
            store.record_halt(reason="unknown_order", source="reconciler")
            store.create_order_record(
                local_order_id="local-1", idempotency_key=None, request_hash="h",
                client_order_id="client-1", symbol="BTCUSDT", side="BUY",
                order_type="MARKET", requested_quantity=Decimal("1"), state="UNKNOWN",
            )
            store.log_event(
                "DailyRiskBaselineSet",
                {"utc_date": "2026-12-07", "equity": "100"},
                event_id="daily-risk-baseline:2026-12-07",
            )
            store.log_event(
                "SafetyPriceBaselineSet:BTCUSDT",
                {
                    "symbol": "BTCUSDT", "price": "50000",
                    "snapshot_id": "00000000-0000-0000-0000-000000000001",
                    "timestamp": "2026-12-07T10:00:00+00:00",
                },
                event_id="safety-price-baseline:BTCUSDT:00000000-0000-0000-0000-000000000001",
            )
            store.log_event("OrderFilled", {"symbol": "BTCUSDT"})

            store.clear()

            assert len(store.list_active_halts()) == 1
            assert store.get_order_record("local-1").state == "UNKNOWN"
            baseline = store.get_latest_event_by_type("DailyRiskBaselineSet")
            assert baseline is not None
            rows = store.get_event_log(100)
            assert {row["event_type"] for row in rows} == {
                "DailyRiskBaselineSet", "SafetyPriceBaselineSet:BTCUSDT"
            }
            store.close()

class TestTradingServicePersistenceIntegration:
    def test_real_service_pipeline_persists_wallet_and_positions_atomically(self):
        from application.trading_service import TradingEngineService
        from core.contracts.market_snapshot import MarketSnapshot
        from core.contracts.trade_intent import TradeIntent

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "service.db"
            service = TradingEngineService(
                symbol="BTCUSDT", initial_balance=Decimal("100"),
                mode="paper", db_path=str(db),
                max_snapshot_age_seconds=Decimal("31536000"),
                max_future_clock_skew_seconds=Decimal("5"),
            )
            service.start()
            snapshot = MarketSnapshot(
                symbol="BTCUSDT", timestamp=datetime.now(timezone.utc),
                last_trade_price=Decimal("1000"), bid_price=Decimal("1000"),
                ask_price=Decimal("1000"), open_price=Decimal("1000"),
                high_price=Decimal("1000"), low_price=Decimal("1000"),
                close_price=Decimal("1000"),
            )
            buy = TradeIntent(
                symbol="BTCUSDT", side="BUY", order_type="MARKET",
                quantity=Decimal("0.01"), strategy_id="wp1-test",
            )
            ok, exchange_order, reason = service.submit_intent(buy, snapshot)
            assert ok and exchange_order is not None and reason is None

            reopened = StateStore(db)
            wallet, positions = reopened.load()
            assert wallet is not None and wallet.balance == Decimal("89.99")
            assert positions["BTCUSDT"].quantity == Decimal("0.01")
            reopened.close()

            sell = TradeIntent(
                symbol="BTCUSDT", side="SELL", order_type="MARKET",
                quantity=Decimal("0.01"), strategy_id="wp1-test",
            )
            ok, exchange_order, reason = service.submit_intent(sell, snapshot)
            assert ok and exchange_order is not None and reason is None

            reopened = StateStore(db)
            wallet, positions = reopened.load()
            all_positions = reopened.load_position_records(include_closed=True)
            assert wallet is not None and wallet.balance == Decimal("99.98")
            assert "BTCUSDT" not in positions
            assert all_positions["BTCUSDT"].is_closed
            reopened.close()
            service.stop()
            service.state_store.close()
