"""SQLite persistence for wallet/position projections and durable safety state.

Schema v2 adds a durable order journal and halt-state record while preserving
all v1 wallet, position, event-log, and metadata rows.  All money/quantity
values are serialized as Decimal strings; this module never converts money to
float.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Optional

from core.events.domain_event import DomainEvent
from core.events.event_bus import EventBus
from core.position.position import Position
from core.wallet.wallet import Wallet

DEFAULT_DB_PATH = Path(__file__).parent.parent.parent / "data" / "trading_state.db"
SCHEMA_VERSION = 2

ORDER_STATES = {
    "PREPARED", "ACCEPTED", "PARTIALLY_FILLED", "FILLED",
    "REJECTED", "CANCELED", "UNKNOWN",
}
_TERMINAL_ORDER_STATES = {"FILLED", "REJECTED", "CANCELED"}
_ORDER_TRANSITIONS = {
    "PREPARED": {"PREPARED", "ACCEPTED", "PARTIALLY_FILLED", "FILLED", "REJECTED", "CANCELED", "UNKNOWN"},
    "ACCEPTED": {"ACCEPTED", "PARTIALLY_FILLED", "FILLED", "CANCELED", "UNKNOWN"},
    "PARTIALLY_FILLED": {"PARTIALLY_FILLED", "FILLED", "CANCELED", "UNKNOWN"},
    "UNKNOWN": {"UNKNOWN", "ACCEPTED", "PARTIALLY_FILLED", "FILLED", "REJECTED", "CANCELED"},
    "FILLED": {"FILLED"},
    "REJECTED": {"REJECTED"},
    "CANCELED": {"CANCELED"},
}


class IdempotencyConflictError(ValueError):
    """An idempotency key was reused for a different canonical request."""


@dataclass(frozen=True)
class OrderJournalRecord:
    local_order_id: str
    idempotency_key: str | None
    request_hash: str
    client_order_id: str
    exchange_order_id: str | None
    symbol: str
    side: str
    order_type: str
    requested_quantity: Decimal
    limit_price: Decimal | None
    state: str
    cumulative_filled_quantity: Decimal
    average_fill_price: Decimal | None
    last_error_class: str | None
    last_error_message: str | None
    created_at: str
    updated_at: str
    last_reconciled_at: str | None


@dataclass(frozen=True)
class HaltStateRecord:
    scope_key: str
    scope: str
    symbol: str | None
    reason: str
    source: str
    details: Mapping[str, Any]
    created_at: str
    acknowledged_by: str | None
    acknowledged_at: str | None
    cleared_at: str | None


SnapshotProvider = Callable[[], tuple[Wallet, dict[str, Position]]]


class StateStore:
    """Thread-safe SQLite store with transactional aggregate snapshots."""

    def __init__(self, db_path: str | Path = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path) if str(db_path) != ":memory:" else Path(":memory:")
        if str(db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn: sqlite3.Connection | None = None
        self._lock = threading.RLock()
        self._snapshot_provider: SnapshotProvider | None = None
        self._attached = False
        try:
            self._init_db()
        except BaseException:
            # A failed migration must not retain a Windows file handle.  The
            # constructor raises, so callers cannot otherwise close this store.
            self.close()
            raise

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Yield the single serialized connection and commit/rollback atomically."""
        with self._lock:
            if self._conn is None:
                self._conn = sqlite3.connect(
                    str(self.db_path), check_same_thread=False, timeout=5.0
                )
                self._conn.execute("PRAGMA foreign_keys = ON")
                self._conn.execute("PRAGMA busy_timeout = 5000")
            conn = self._conn
            try:
                yield conn
            except BaseException:
                conn.rollback()
                raise
            else:
                conn.commit()

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _decimal(value: Any, field: str, *, allow_none: bool = False) -> Decimal | None:
        if value is None and allow_none:
            return None
        try:
            result = Decimal(str(value))
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise ValueError(f"{field} must be a valid Decimal") from exc
        if not result.is_finite():
            raise ValueError(f"{field} must be finite")
        return result

    def _init_db(self) -> None:
        """Create v1 tables and apply the v1→v2 migration transactionally."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("""CREATE TABLE IF NOT EXISTS state_meta (
                id INTEGER PRIMARY KEY,
                schema_version INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                last_updated TEXT,
                last_cleared TEXT
            )""")
            conn.execute("""CREATE TABLE IF NOT EXISTS wallet (
                id INTEGER PRIMARY KEY,
                balance TEXT NOT NULL,
                reserved TEXT NOT NULL DEFAULT '0',
                updated_at TEXT NOT NULL
            )""")
            conn.execute("""CREATE TABLE IF NOT EXISTS positions (
                symbol TEXT PRIMARY KEY,
                quantity TEXT NOT NULL,
                avg_price TEXT NOT NULL,
                realized_pnl TEXT NOT NULL DEFAULT '0',
                is_closed INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            )""")
            conn.execute("""CREATE TABLE IF NOT EXISTS event_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                metadata TEXT NOT NULL,
                recorded_at TEXT NOT NULL
            )""")

            row = conn.execute("SELECT MAX(schema_version) FROM state_meta").fetchone()
            version = row[0] if row and row[0] is not None else 0
            if version > SCHEMA_VERSION:
                raise RuntimeError(
                    f"Database schema {version} is newer than supported schema {SCHEMA_VERSION}"
                )
            if version == 0:
                conn.execute(
                    "INSERT INTO state_meta (schema_version, created_at) VALUES (1, ?)",
                    (self._now(),),
                )
                version = 1

            if version == 1:
                columns = {
                    r[1] for r in conn.execute("PRAGMA table_info(event_log)").fetchall()
                }
                if "event_id" not in columns:
                    conn.execute("ALTER TABLE event_log ADD COLUMN event_id TEXT")
                conn.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS ux_event_log_event_id "
                    "ON event_log(event_id) WHERE event_id IS NOT NULL"
                )
                conn.execute("""CREATE TABLE IF NOT EXISTS order_journal (
                    local_order_id TEXT PRIMARY KEY,
                    idempotency_key TEXT UNIQUE,
                    request_hash TEXT NOT NULL,
                    client_order_id TEXT NOT NULL UNIQUE,
                    exchange_order_id TEXT,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL CHECK(side IN ('BUY','SELL')),
                    order_type TEXT NOT NULL CHECK(order_type IN ('MARKET','LIMIT')),
                    requested_quantity TEXT NOT NULL,
                    limit_price TEXT,
                    state TEXT NOT NULL CHECK(state IN
                      ('PREPARED','ACCEPTED','PARTIALLY_FILLED','FILLED','REJECTED','CANCELED','UNKNOWN')),
                    cumulative_filled_quantity TEXT NOT NULL DEFAULT '0',
                    average_fill_price TEXT,
                    last_error_class TEXT,
                    last_error_message TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_reconciled_at TEXT
                )""")
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS ix_order_journal_state "
                    "ON order_journal(state, updated_at)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS ix_order_journal_symbol "
                    "ON order_journal(symbol, state)"
                )
                conn.execute("""CREATE TABLE IF NOT EXISTS halt_state (
                    scope_key TEXT PRIMARY KEY,
                    scope TEXT NOT NULL CHECK(scope IN ('ACCOUNT','SYMBOL')),
                    symbol TEXT,
                    reason TEXT NOT NULL,
                    source TEXT NOT NULL,
                    details_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    acknowledged_by TEXT,
                    acknowledged_at TEXT,
                    cleared_at TEXT,
                    CHECK ((scope='ACCOUNT' AND symbol IS NULL) OR
                           (scope='SYMBOL' AND symbol IS NOT NULL))
                )""")
                conn.execute("UPDATE state_meta SET schema_version = ?", (SCHEMA_VERSION,))
                version = SCHEMA_VERSION

            if version == SCHEMA_VERSION:
                tables = {r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()}
                required = {"state_meta", "wallet", "positions", "event_log", "order_journal", "halt_state"}
                missing = required - tables
                if missing:
                    raise RuntimeError(f"Schema v2 is incomplete; missing tables: {sorted(missing)}")
                event_columns = {r[1] for r in conn.execute("PRAGMA table_info(event_log)").fetchall()}
                if "event_id" not in event_columns:
                    raise RuntimeError("Schema v2 is incomplete; event_log.event_id is missing")

    def get_schema_version(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT MAX(schema_version) FROM state_meta").fetchone()
        return int(row[0] or 0)

    def load(self) -> tuple[Optional[Wallet], dict[str, Position]]:
        """Load the most recent wallet and all currently open positions."""
        with self._connect() as conn:
            wallet_row = conn.execute(
                "SELECT balance, reserved FROM wallet ORDER BY id DESC LIMIT 1"
            ).fetchone()
            rows = conn.execute(
                "SELECT symbol, quantity, avg_price, realized_pnl FROM positions WHERE is_closed=0"
            ).fetchall()
        wallet = None if wallet_row is None else Wallet(
            balance=Decimal(wallet_row[0]), reserved=Decimal(wallet_row[1])
        )
        positions = {
            row[0]: Position(
                symbol=row[0], quantity=Decimal(row[1]),
                avg_price=Decimal(row[2]), realized_pnl=Decimal(row[3])
            ) for row in rows
        }
        return wallet, positions

    def load_position_records(self, include_closed: bool = True) -> dict[str, Position]:
        """Load persisted positions, optionally including closed records."""
        sql = "SELECT symbol, quantity, avg_price, realized_pnl, is_closed FROM positions"
        if not include_closed:
            sql += " WHERE is_closed=0"
        with self._connect() as conn:
            rows = conn.execute(sql).fetchall()
        result: dict[str, Position] = {}
        for symbol, qty, avg_price, pnl, closed in rows:
            if closed:
                result[symbol] = Position.closed(symbol, Decimal(pnl))
            else:
                result[symbol] = Position(
                    symbol=symbol, quantity=Decimal(qty),
                    avg_price=Decimal(avg_price), realized_pnl=Decimal(pnl)
                )
        return result

    def attach(
        self, event_bus: EventBus, snapshot_provider: SnapshotProvider | None = None
    ) -> None:
        """Attach after state managers so aggregate snapshots see their updates.

        When a provider is supplied, wallet/position child events are audit-logged
        only.  A complete wallet+positions snapshot is committed after the
        manager-produced position event or outer order lifecycle event.  Without
        a provider, dictionary payloads are projected directly for compatibility.
        """
        if self._attached:
            raise RuntimeError("StateStore is already attached to an EventBus")
        self._snapshot_provider = snapshot_provider
        for event_type in (
            "WalletDebited", "WalletCredited", "WalletFeeDebited",
            "WalletReserved", "WalletReleased",
        ):
            event_bus.subscribe(event_type, self._on_wallet_change)
        for event_type in (
            "PositionOpened", "PositionIncreased", "PositionReduced", "PositionClosed"
        ):
            event_bus.subscribe(event_type, self._on_position_change)
        # Order lifecycle events that affect reservations but not positions.
        for event_type in ("OrderSubmitted", "OrderCancelled", "OrderRejected", "OrderFailed"):
            event_bus.subscribe(event_type, self._on_lifecycle_event)
        # Fees are emitted after WalletManager applies them.
        event_bus.subscribe("TradeFeeCharged", self._on_lifecycle_event)
        # Keep outer fill events in the audit log, without writing an interim
        # aggregate before PositionManager has completed its projection.
        for event_type in ("OrderPartiallyFilled", "OrderFilled"):
            event_bus.subscribe(event_type, self._on_event_log_only)
        self._attached = True

    def _on_event_log_only(self, event: DomainEvent) -> None:
        self.log_event(event.event_type, event.metadata, event_id=str(event.event_id))

    def _on_wallet_change(self, event: DomainEvent) -> None:
        if self._snapshot_provider is not None:
            self.log_event(event.event_type, event.metadata, event_id=str(event.event_id))
            return
        payload = event.payload if isinstance(event.payload, Mapping) else {}
        balance_value = payload.get("balance", event.metadata.get("balance_after"))
        reserved_value = payload.get("reserved", event.metadata.get("reserved", "0"))
        with self._connect() as conn:
            inserted = self._insert_event_log(conn, event.event_type, event.metadata, event.timestamp, str(event.event_id))
            if not inserted or balance_value is None:
                return
            wallet = Wallet(
                balance=self._decimal(balance_value, "wallet.balance"),
                reserved=self._decimal(reserved_value or "0", "wallet.reserved"),
            )
            self._write_wallet(conn, wallet)
            self._update_meta(conn)

    def _on_position_change(self, event: DomainEvent) -> None:
        if self._snapshot_provider is not None:
            self._persist_aggregate_event(event)
            return
        payload = event.payload
        if isinstance(payload, Position):
            position = payload
        elif isinstance(payload, Mapping):
            symbol = str(payload.get("symbol") or event.metadata.get("symbol") or "").upper()
            if not symbol:
                raise ValueError("Position event is missing symbol")
            quantity = self._decimal(payload.get("quantity", event.metadata.get("quantity", "0")), "position.quantity")
            pnl = self._decimal(payload.get("realized_pnl", event.metadata.get("realized_pnl", "0")), "position.realized_pnl")
            avg = self._decimal(payload.get("avg_price", event.metadata.get("avg_price")), "position.avg_price", allow_none=True)
            position = Position.closed(symbol, pnl) if quantity == 0 or avg is None else Position(
                symbol=symbol, quantity=quantity, avg_price=avg, realized_pnl=pnl
            )
        else:
            raise TypeError(f"Unsupported position event payload: {type(payload).__name__}")
        with self._connect() as conn:
            inserted = self._insert_event_log(conn, event.event_type, event.metadata, event.timestamp, str(event.event_id))
            if not inserted:
                return
            self._write_position(conn, position)
            self._update_meta(conn)

    def _on_lifecycle_event(self, event: DomainEvent) -> None:
        if self._snapshot_provider is not None:
            self._persist_aggregate_event(event)
        else:
            self.log_event(event.event_type, event.metadata, event_id=str(event.event_id))

    def _persist_aggregate_event(self, event: DomainEvent) -> None:
        if self._snapshot_provider is None:
            self.log_event(event.event_type, event.metadata, event_id=str(event.event_id))
            return
        wallet, positions = self._snapshot_provider()
        if not isinstance(wallet, Wallet):
            raise TypeError("snapshot_provider must return a Wallet")
        if not isinstance(positions, dict) or any(not isinstance(p, Position) for p in positions.values()):
            raise TypeError("snapshot_provider positions must be dict[str, Position]")
        with self._connect() as conn:
            inserted = self._insert_event_log(conn, event.event_type, event.metadata, event.timestamp, str(event.event_id))
            if not inserted:
                return
            self._write_aggregate_snapshot(conn, wallet, positions)

    def save_snapshot(self, wallet: Wallet, positions: dict[str, Position]) -> None:
        """Atomically replace the wallet and complete position projection."""
        if not isinstance(wallet, Wallet):
            raise TypeError("wallet must be Wallet")
        if any(not isinstance(position, Position) for position in positions.values()):
            raise TypeError("positions must contain Position instances")
        with self._connect() as conn:
            self._write_aggregate_snapshot(conn, wallet, positions)

    def _write_aggregate_snapshot(
        self, conn: sqlite3.Connection, wallet: Wallet, positions: dict[str, Position]
    ) -> None:
        self._write_wallet(conn, wallet)
        conn.execute("DELETE FROM positions")
        now = self._now()
        for position in positions.values():
            self._write_position(conn, position, now=now)
        self._update_meta(conn)

    def _write_wallet(self, conn: sqlite3.Connection, wallet: Wallet) -> None:
        conn.execute("DELETE FROM wallet")
        conn.execute(
            "INSERT INTO wallet (balance, reserved, updated_at) VALUES (?, ?, ?)",
            (str(wallet.balance), str(wallet.reserved), self._now()),
        )

    def _write_position(
        self, conn: sqlite3.Connection, position: Position,
        *, now: str | None = None,
    ) -> None:
        # `conn` is explicit to keep the complete aggregate in one transaction.
        timestamp = now or self._now()
        conn.execute(
            """INSERT INTO positions
               (symbol, quantity, avg_price, realized_pnl, is_closed, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(symbol) DO UPDATE SET
                 quantity=excluded.quantity, avg_price=excluded.avg_price,
                 realized_pnl=excluded.realized_pnl, is_closed=excluded.is_closed,
                 updated_at=excluded.updated_at""",
            (position.symbol, str(position.quantity), str(position.avg_price),
             str(position.realized_pnl), 1 if position.is_closed else 0, timestamp),
        )

    def _update_meta(self, conn: sqlite3.Connection) -> None:
        conn.execute("UPDATE state_meta SET last_updated=?", (self._now(),))

    def log_event(
        self, event_type: str, metadata: dict[str, Any], event_id: str | None = None,
        timestamp: datetime | None = None,
    ) -> bool:
        """Append a domain event once; returns False for a duplicate event ID."""
        with self._connect() as conn:
            return self._insert_event_log(
                conn, event_type, metadata, timestamp or datetime.now(timezone.utc), event_id
            )

    def _insert_event_log(
        self, conn: sqlite3.Connection, event_type: str, metadata: Mapping[str, Any],
        timestamp: datetime, event_id: str | None,
    ) -> bool:
        cur = conn.execute(
            """INSERT OR IGNORE INTO event_log
               (event_type, metadata, recorded_at, event_id) VALUES (?, ?, ?, ?)""",
            (event_type, json.dumps(dict(metadata), default=str), timestamp.isoformat(), event_id),
        )
        return cur.rowcount == 1

    def get_latest_event_by_type(self, event_type: str) -> dict[str, Any] | None:
        """Fetch the newest event-log record for one event type."""
        if not event_type or not event_type.strip():
            raise ValueError("event_type must be non-empty")
        with self._connect() as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM event_log WHERE event_type=? ORDER BY id DESC LIMIT 1",
                (event_type,),
            ).fetchone()
        return None if row is None else dict(row)

    def get_event_log(self, limit: int = 100) -> list[dict[str, Any]]:
        if limit <= 0:
            raise ValueError("limit must be positive")
        with self._connect() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM event_log ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _validate_order_fill_invariants(
        state: str,
        requested_quantity: Decimal,
        cumulative_filled_quantity: Decimal,
        average_fill_price: Decimal | None,
    ) -> None:
        """Reject journal states whose fill facts contradict the order lifecycle."""
        if state in {"PREPARED", "ACCEPTED", "REJECTED"}:
            if cumulative_filled_quantity != 0 or average_fill_price is not None:
                raise ValueError(
                    f"{state} order cannot contain fill quantity or average fill price"
                )
        elif state == "PARTIALLY_FILLED":
            if not (Decimal("0") < cumulative_filled_quantity < requested_quantity):
                raise ValueError(
                    "PARTIALLY_FILLED quantity must be greater than zero and less than requested quantity"
                )
            if average_fill_price is None:
                raise ValueError("PARTIALLY_FILLED order requires average_fill_price")
        elif state == "FILLED":
            if cumulative_filled_quantity != requested_quantity:
                raise ValueError("FILLED order quantity must equal requested quantity")
            if average_fill_price is None:
                raise ValueError("FILLED order requires average_fill_price")
        elif state == "CANCELED":
            if cumulative_filled_quantity >= requested_quantity:
                raise ValueError("CANCELED order quantity must be less than requested quantity")
            if cumulative_filled_quantity > 0 and average_fill_price is None:
                raise ValueError("CANCELED order with fills requires average_fill_price")

        # Apply this cross-state invariant after lifecycle-specific checks so a
        # zero-quantity PARTIALLY_FILLED record reports its quantity violation.
        if cumulative_filled_quantity == 0 and average_fill_price is not None:
            raise ValueError("average_fill_price requires a positive cumulative fill quantity")

    # ------------------------------------------------------------------
    # Durable order journal (schema v2)
    # ------------------------------------------------------------------
    def create_order_record(
        self, *, local_order_id: str, idempotency_key: str | None,
        request_hash: str, client_order_id: str, symbol: str, side: str,
        order_type: str, requested_quantity: Decimal, limit_price: Decimal | None = None,
        state: str = "PREPARED", created_at: datetime | None = None,
    ) -> OrderJournalRecord:
        if not all((local_order_id, request_hash, client_order_id, symbol)):
            raise ValueError("order identifiers, request_hash and symbol are required")
        if idempotency_key is not None and not idempotency_key.strip():
            raise ValueError("idempotency_key must be non-empty when supplied")
        side = side.upper()
        order_type = order_type.upper()
        state = state.upper()
        if side not in {"BUY", "SELL"} or order_type not in {"MARKET", "LIMIT"}:
            raise ValueError("Unsupported order side or type")
        if state not in ORDER_STATES:
            raise ValueError(f"Unsupported order state: {state}")
        qty = self._decimal(requested_quantity, "requested_quantity")
        if qty <= 0:
            raise ValueError("requested_quantity must be positive")
        price = self._decimal(limit_price, "limit_price", allow_none=True)
        if order_type == "LIMIT" and (price is None or price <= 0):
            raise ValueError("LIMIT order requires a positive limit_price")
        if order_type == "MARKET" and price is not None:
            raise ValueError("MARKET order must not have limit_price")
        self._validate_order_fill_invariants(state, qty, Decimal("0"), None)
        now = (created_at or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
        with self._connect() as conn:
            if idempotency_key is not None:
                row = conn.execute(
                    "SELECT * FROM order_journal WHERE idempotency_key=?", (idempotency_key,)
                ).fetchone()
                if row:
                    existing = self._order_from_row(row)
                    if existing.request_hash != request_hash:
                        raise IdempotencyConflictError("Idempotency key reused with a different request")
                    return existing
            conn.execute(
                """INSERT INTO order_journal
                (local_order_id,idempotency_key,request_hash,client_order_id,symbol,side,order_type,
                 requested_quantity,limit_price,state,cumulative_filled_quantity,created_at,updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?, ?, ?)""",
                (local_order_id, idempotency_key, request_hash, client_order_id, symbol.upper(),
                 side, order_type, str(qty), None if price is None else str(price), state,
                 "0", now, now),
            )
            row = conn.execute(
                "SELECT * FROM order_journal WHERE local_order_id=?", (local_order_id,)
            ).fetchone()
        return self._order_from_row(row)

    def update_order_record(
        self, local_order_id: str, *, state: str,
        cumulative_filled_quantity: Decimal | None = None,
        average_fill_price: Decimal | None = None,
        exchange_order_id: str | None = None,
        last_error_class: str | None = None,
        last_error_message: str | None = None,
        reconciled_at: datetime | None = None,
    ) -> OrderJournalRecord:
        state = state.upper()
        if state not in ORDER_STATES:
            raise ValueError(f"Unsupported order state: {state}")
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM order_journal WHERE local_order_id=?", (local_order_id,)
            ).fetchone()
            if row is None:
                raise KeyError(local_order_id)
            current = self._order_from_row(row)
            if state not in _ORDER_TRANSITIONS[current.state]:
                raise ValueError(f"Invalid order transition {current.state} -> {state}")
            filled = current.cumulative_filled_quantity if cumulative_filled_quantity is None else self._decimal(cumulative_filled_quantity, "cumulative_filled_quantity")
            if filled < current.cumulative_filled_quantity or filled > current.requested_quantity:
                raise ValueError("cumulative_filled_quantity must be monotonic and <= requested quantity")
            avg = current.average_fill_price if average_fill_price is None else self._decimal(average_fill_price, "average_fill_price")
            if avg is not None and avg <= 0:
                raise ValueError("average_fill_price must be positive")
            self._validate_order_fill_invariants(
                state, current.requested_quantity, filled, avg
            )
            now = self._now()
            conn.execute(
                """UPDATE order_journal SET state=?, cumulative_filled_quantity=?,
                   average_fill_price=?, exchange_order_id=COALESCE(?,exchange_order_id),
                   last_error_class=?, last_error_message=?, updated_at=?,
                   last_reconciled_at=COALESCE(?,last_reconciled_at)
                   WHERE local_order_id=?""",
                (state, str(filled), None if avg is None else str(avg), exchange_order_id,
                 last_error_class, last_error_message, now,
                 None if reconciled_at is None else reconciled_at.astimezone(timezone.utc).isoformat(),
                 local_order_id),
            )
            updated = conn.execute(
                "SELECT * FROM order_journal WHERE local_order_id=?", (local_order_id,)
            ).fetchone()
        return self._order_from_row(updated)

    @staticmethod
    def _order_from_row(row: sqlite3.Row | tuple) -> OrderJournalRecord:
        values = dict(row) if isinstance(row, sqlite3.Row) else None
        if values is None:
            keys = [
                "local_order_id", "idempotency_key", "request_hash", "client_order_id",
                "exchange_order_id", "symbol", "side", "order_type", "requested_quantity",
                "limit_price", "state", "cumulative_filled_quantity", "average_fill_price",
                "last_error_class", "last_error_message", "created_at", "updated_at", "last_reconciled_at",
            ]
            values = dict(zip(keys, row))
        return OrderJournalRecord(
            local_order_id=values["local_order_id"], idempotency_key=values["idempotency_key"],
            request_hash=values["request_hash"], client_order_id=values["client_order_id"],
            exchange_order_id=values["exchange_order_id"], symbol=values["symbol"],
            side=values["side"], order_type=values["order_type"],
            requested_quantity=Decimal(values["requested_quantity"]),
            limit_price=None if values["limit_price"] is None else Decimal(values["limit_price"]),
            state=values["state"], cumulative_filled_quantity=Decimal(values["cumulative_filled_quantity"]),
            average_fill_price=None if values["average_fill_price"] is None else Decimal(values["average_fill_price"]),
            last_error_class=values["last_error_class"], last_error_message=values["last_error_message"],
            created_at=values["created_at"], updated_at=values["updated_at"],
            last_reconciled_at=values["last_reconciled_at"],
        )

    def get_order_record(self, local_order_id: str) -> OrderJournalRecord | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM order_journal WHERE local_order_id=?", (local_order_id,)).fetchone()
        return None if row is None else self._order_from_row(row)

    def get_order_by_idempotency_key(self, key: str) -> OrderJournalRecord | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM order_journal WHERE idempotency_key=?", (key,)).fetchone()
        return None if row is None else self._order_from_row(row)

    def list_order_records(self, states: set[str] | None = None, limit: int = 1000) -> list[OrderJournalRecord]:
        if limit <= 0:
            raise ValueError("limit must be positive")
        with self._connect() as conn:
            if states:
                normalized = sorted(s.upper() for s in states)
                unknown = set(normalized) - ORDER_STATES
                if unknown:
                    raise ValueError(f"Unknown states: {sorted(unknown)}")
                placeholders = ",".join("?" for _ in normalized)
                rows = conn.execute(
                    f"SELECT * FROM order_journal WHERE state IN ({placeholders}) ORDER BY created_at LIMIT ?",
                    (*normalized, limit),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM order_journal ORDER BY created_at LIMIT ?", (limit,)).fetchall()
        return [self._order_from_row(row) for row in rows]

    def list_unresolved_order_records(self, limit: int = 1000) -> list[OrderJournalRecord]:
        return self.list_order_records({"PREPARED", "ACCEPTED", "PARTIALLY_FILLED", "UNKNOWN"}, limit)

    # ------------------------------------------------------------------
    # Durable halt state (schema v2)
    # ------------------------------------------------------------------
    def record_halt(
        self, *, reason: str, scope: str = "ACCOUNT", source: str,
        symbol: str | None = None, details: Mapping[str, Any] | None = None,
        created_at: datetime | None = None,
    ) -> HaltStateRecord:
        scope = scope.upper()
        if scope not in {"ACCOUNT", "SYMBOL"}:
            raise ValueError("scope must be ACCOUNT or SYMBOL")
        if not reason.strip() or not source.strip():
            raise ValueError("reason and source are required")
        if scope == "ACCOUNT":
            if symbol is not None:
                raise ValueError("ACCOUNT halt cannot specify symbol")
            scope_key = "ACCOUNT"
        else:
            if not symbol or not symbol.strip():
                raise ValueError("SYMBOL halt requires symbol")
            symbol = symbol.upper()
            scope_key = f"SYMBOL:{symbol}"
        now = (created_at or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
        details_json = json.dumps(dict(details or {}), sort_keys=True, default=str)
        with self._connect() as conn:
            existing = conn.execute("SELECT * FROM halt_state WHERE scope_key=?", (scope_key,)).fetchone()
            if existing is None or existing[9] is not None:
                conn.execute(
                    """INSERT INTO halt_state
                    (scope_key,scope,symbol,reason,source,details_json,created_at,acknowledged_by,acknowledged_at,cleared_at)
                    VALUES (?,?,?,?,?,?,?,NULL,NULL,NULL)
                    ON CONFLICT(scope_key) DO UPDATE SET
                      scope=excluded.scope, symbol=excluded.symbol, reason=excluded.reason,
                      source=excluded.source, details_json=excluded.details_json,
                      created_at=excluded.created_at, acknowledged_by=NULL,
                      acknowledged_at=NULL, cleared_at=NULL""",
                    (scope_key, scope, symbol, reason, source, details_json, now),
                )
            row = conn.execute("SELECT * FROM halt_state WHERE scope_key=?", (scope_key,)).fetchone()
        return self._halt_from_row(row)

    @staticmethod
    def _halt_from_row(row: sqlite3.Row | tuple) -> HaltStateRecord:
        values = dict(row) if isinstance(row, sqlite3.Row) else None
        if values is None:
            keys = ["scope_key", "scope", "symbol", "reason", "source", "details_json", "created_at", "acknowledged_by", "acknowledged_at", "cleared_at"]
            values = dict(zip(keys, row))
        return HaltStateRecord(
            scope_key=values["scope_key"], scope=values["scope"], symbol=values["symbol"],
            reason=values["reason"], source=values["source"],
            details=json.loads(values["details_json"]), created_at=values["created_at"],
            acknowledged_by=values["acknowledged_by"], acknowledged_at=values["acknowledged_at"],
            cleared_at=values["cleared_at"],
        )

    def get_halt_state(self, scope_key: str = "ACCOUNT") -> HaltStateRecord | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM halt_state WHERE scope_key=?", (scope_key,)).fetchone()
        return None if row is None else self._halt_from_row(row)

    def list_active_halts(self) -> list[HaltStateRecord]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM halt_state WHERE cleared_at IS NULL ORDER BY created_at").fetchall()
        return [self._halt_from_row(row) for row in rows]

    def acknowledge_and_clear_halt(self, scope_key: str = "ACCOUNT", acknowledged_by: str = "") -> HaltStateRecord:
        if not acknowledged_by.strip():
            raise ValueError("acknowledged_by is required to clear a halt")
        now = self._now()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM halt_state WHERE scope_key=?", (scope_key,)).fetchone()
            if row is None:
                raise KeyError(scope_key)
            if row[9] is None:
                unresolved = conn.execute(
                    "SELECT COUNT(*) FROM order_journal "
                    "WHERE state IN ('PREPARED','ACCEPTED','PARTIALLY_FILLED','UNKNOWN')"
                ).fetchone()[0]
                if unresolved:
                    raise RuntimeError(
                        f"Cannot clear halt while {unresolved} unresolved order(s) remain"
                    )
                conn.execute(
                    "UPDATE halt_state SET acknowledged_by=?, acknowledged_at=?, cleared_at=? WHERE scope_key=?",
                    (acknowledged_by.strip(), now, now, scope_key),
                )
            updated = conn.execute("SELECT * FROM halt_state WHERE scope_key=?", (scope_key,)).fetchone()
        return self._halt_from_row(updated)

    def clear(self) -> None:
        """Clear legacy wallet/position projections and ordinary event history.

        Deliberately preserves v2 order-journal and halt records, plus the
        DailyRiskBaselineSet event: a dashboard/account reset must never erase
        unresolved exposure, a safety latch, or the current day's loss baseline.
        """
        with self._connect() as conn:
            conn.execute("DELETE FROM wallet")
            conn.execute("DELETE FROM positions")
            # Keep the persisted daily-loss baseline across dashboard/state resets.
            # Ordinary projections/history can be cleared, but a same-day reset
            # must not manufacture a fresh risk budget.
            conn.execute(
                "DELETE FROM event_log "
                "WHERE event_type != ? AND event_type NOT LIKE ?",
                ("DailyRiskBaselineSet", "SafetyPriceBaselineSet:%"),
            )
            conn.execute("UPDATE state_meta SET last_cleared=?", (self._now(),))

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None
                self._attached = False
