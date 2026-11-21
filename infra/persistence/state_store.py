"""
state_store.py â€” SQLite persistence for Wallet and Position state.

WHY THIS EXISTS:
    WalletManager and PositionManager are pure in-memory components by design.
    This is correct for backtesting (deterministic, no side effects).
    
    But for paper/live trading, we need survival across restarts:
    - Crash at 2am with open BTC position â†’ restart â†’ system forgets position
    - Wallet resets to $14 even if $7 is deployed
    
    StateStore solves this with a simple SQLite file that is:
    - Written on every fill/fee event
    - Read once at startup to restore state
    - Never read again during operation (memory is source of truth)

USAGE:
    # At startup
    store = StateStore("trading_state.db")
    wallet, positions = store.load()
    wallet_manager = WalletManager(wallet, ...)
    
    # Subscribe to events so writes happen automatically
    store.attach(event_bus)
    
    # On clean shutdown
    store.save_snapshot(wallet_manager.current_wallet, position_manager.all_positions())
"""

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Iterator, Optional

from core.events.domain_event import DomainEvent
from core.events.event_bus import EventBus
from core.position.position import Position
from core.wallet.wallet import Wallet

# Default state file location
DEFAULT_DB_PATH = Path(__file__).parent.parent.parent / "data" / "trading_state.db"

# Schema version â€” increment when schema changes
SCHEMA_VERSION = 1


class StateStore:
    """
    SQLite persistence for trading state.

    Persists wallet balance and positions so they survive process restarts.
    Writes are triggered by domain events â€” no manual save calls needed.

    Tables:
        state_meta:   Schema version, timestamps
        wallet:       Latest wallet snapshot (one row)
        positions:    One row per symbol, current position
        event_log:    Append-only audit trail of all fills/fees (optional)

    Example:
        >>> store = StateStore("data/trading_state.db")
        >>> wallet, positions = store.load()
        >>>
        >>> # Attach to event bus â€” writes happen automatically
        >>> store.attach(event_bus)
        >>>
        >>> # Manual snapshot on shutdown
        >>> store.save_snapshot(wallet_manager.current_wallet,
        ...                     position_manager.all_positions())
    """

    def __init__(self, db_path: str | Path = DEFAULT_DB_PATH) -> None:
        """
        Initialize StateStore.

        Args:
            db_path: Path to SQLite database file (created if missing)
        """
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # One connection per store lifetime (":memory:" databases are
        # per-connection, and file DBs must be closed explicitly on Windows).
        self._conn: Optional["sqlite3.Connection"] = None
        self._lock = threading.Lock()
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator["sqlite3.Connection"]:
        """
        Return the store's single connection (opened lazily), thread-safe.

        The connection is created with check_same_thread=False and every
        access is serialized by a lock: the session poll thread persists
        fills while the HTTP layer (session start/stop, clear_state) reads
        and writes from other threads. Without this, sqlite3 raises
        ProgrammingError when a connection created in one thread is used
        in another.

        NOTE: this context manager REPLACES the sqlite3 connection's own
        __enter__/__exit__ (the caller writes `with self._connect() as
        conn:`), so the commit/rollback the connection's context manager
        used to provide must happen here — otherwise every DML transaction
        stays open forever and the second connection to the same DB file
        blocks with "database is locked".
        """
        with self._lock:
            if self._conn is None:
                self._conn = sqlite3.connect(
                    str(self.db_path), check_same_thread=False,
                )
            conn = self._conn
            try:
                yield conn
            except BaseException:
                conn.rollback()
                raise
            else:
                conn.commit()

    # â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    # Public API
    # â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def load(self) -> tuple[Optional[Wallet], dict[str, Position]]:
        """
        Load persisted state from disk.

        Call this ONCE at startup to restore state from previous session.

        Returns:
            (wallet, positions) â€” wallet is None if no state exists yet
            positions is {} if no positions were open

        Example:
            >>> wallet, positions = store.load()
            >>> if wallet is None:
            ...     wallet = Wallet(balance=Decimal("14"))  # fresh start
        """
        wallet = self._load_wallet()
        positions = self._load_positions()
        return wallet, positions

    def attach(self, event_bus: EventBus) -> None:
        """
        Subscribe to domain events and auto-persist state changes.

        Call this after creating WalletManager and PositionManager.
        Persistence then happens automatically on every fill/fee.

        Args:
            event_bus: The application's event bus
        """
        # Wallet events
        event_bus.subscribe("WalletDebited", self._on_wallet_change)
        event_bus.subscribe("WalletCredited", self._on_wallet_change)
        event_bus.subscribe("WalletFeeDebited", self._on_wallet_change)
        event_bus.subscribe("WalletReserved", self._on_wallet_change)
        event_bus.subscribe("WalletReleased", self._on_wallet_change)

        # Position events
        event_bus.subscribe("PositionOpened", self._on_position_change)
        event_bus.subscribe("PositionIncreased", self._on_position_change)
        event_bus.subscribe("PositionReduced", self._on_position_change)
        event_bus.subscribe("PositionClosed", self._on_position_change)

    def save_snapshot(
        self,
        wallet: Wallet,
        positions: dict[str, Position],
    ) -> None:
        """
        Explicitly save current state snapshot.

        Call this on clean shutdown to ensure latest state is written.

        Args:
            wallet:    Current wallet state
            positions: Current positions (all, including closed)
        """
        self._save_wallet(wallet)
        for symbol, position in positions.items():
            self._save_position(position)
        self._update_meta()

    def close(self) -> None:
        """Release the underlying connection. Call this on shutdown."""
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def log_event(self, event_type: str, metadata: dict) -> None:
        """
        Append an event to the audit log.

        Args:
            event_type: Type of event (e.g., "OrderFilled")
            metadata:   Event metadata as dict
        """
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO event_log (event_type, metadata, recorded_at)
                VALUES (?, ?, ?)
                """,
                (
                    event_type,
                    json.dumps(metadata, default=str),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )

    def get_event_log(self, limit: int = 100) -> list[dict]:
        """
        Retrieve recent events from audit log.

        Args:
            limit: Maximum number of events to return (newest first)

        Returns:
            List of event dicts
        """
        with self._connect() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT * FROM event_log
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def clear(self) -> None:
        """
        Wipe all persisted state.

        USE WITH CARE â€” call this to start completely fresh.
        Does NOT delete the database file, just clears the tables.
        """
        with self._connect() as conn:
            conn.execute("DELETE FROM wallet")
            conn.execute("DELETE FROM positions")
            conn.execute("DELETE FROM event_log")
            conn.execute(
                "UPDATE state_meta SET last_cleared=?",
                (datetime.now(timezone.utc).isoformat(),),
            )

    # â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    # Event handlers (auto-called by EventBus)
    # â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def _on_wallet_change(self, event: DomainEvent) -> None:
        """Persist wallet state when any wallet event fires."""
        # Extract wallet snapshot from event metadata
        balance_after = event.metadata.get("balance_after")
        reserved = event.metadata.get("reserved")

        if balance_after is not None:
            balance = Decimal(str(balance_after))
            reserved_amt = Decimal(str(reserved)) if reserved else Decimal("0")
            wallet = Wallet(balance=balance, reserved=reserved_amt)
            self._save_wallet(wallet)

        # Log to audit trail
        self.log_event(event.event_type, event.metadata)

    def _on_position_change(self, event: DomainEvent) -> None:
        """Persist position state when any position event fires."""
        position = event.payload
        if isinstance(position, Position):
            self._save_position(position)

        self.log_event(event.event_type, {
            "symbol": getattr(position, "symbol", "?"),
            "quantity": str(getattr(position, "quantity", "?")),
            "avg_price": str(getattr(position, "avg_price", "?")),
            "realized_pnl": str(getattr(position, "realized_pnl", "?")),
        })

    # â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    # Internal DB operations
    # â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def _init_db(self) -> None:
        """Create schema if it doesn't exist."""
        with self._connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS state_meta (
                    id              INTEGER PRIMARY KEY,
                    schema_version  INTEGER NOT NULL,
                    created_at      TEXT NOT NULL,
                    last_updated    TEXT,
                    last_cleared    TEXT
                );

                CREATE TABLE IF NOT EXISTS wallet (
                    id          INTEGER PRIMARY KEY,
                    balance     TEXT NOT NULL,
                    reserved    TEXT NOT NULL DEFAULT '0',
                    updated_at  TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS positions (
                    symbol          TEXT PRIMARY KEY,
                    quantity        TEXT NOT NULL,
                    avg_price       TEXT NOT NULL,
                    realized_pnl    TEXT NOT NULL DEFAULT '0',
                    is_closed       INTEGER NOT NULL DEFAULT 0,
                    updated_at      TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS event_log (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type  TEXT NOT NULL,
                    metadata    TEXT NOT NULL,
                    recorded_at TEXT NOT NULL
                );
            """)

            # Seed meta row if empty
            row = conn.execute("SELECT COUNT(*) FROM state_meta").fetchone()
            if row[0] == 0:
                conn.execute(
                    "INSERT INTO state_meta (schema_version, created_at) VALUES (?, ?)",
                    (SCHEMA_VERSION, datetime.now(timezone.utc).isoformat()),
                )

    def _load_wallet(self) -> Optional[Wallet]:
        """Load latest wallet snapshot from DB."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT balance, reserved FROM wallet ORDER BY id DESC LIMIT 1"
            ).fetchone()

        if row is None:
            return None

        return Wallet(
            balance=Decimal(row[0]),
            reserved=Decimal(row[1]),
        )

    def _load_positions(self) -> dict[str, Position]:
        """Load all non-closed positions from DB."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT symbol, quantity, avg_price, realized_pnl
                FROM positions
                WHERE is_closed = 0
                """
            ).fetchall()

        positions = {}
        for row in rows:
            symbol, qty, avg_price, realized_pnl = row
            positions[symbol] = Position(
                symbol=symbol,
                quantity=Decimal(qty),
                avg_price=Decimal(avg_price),
                realized_pnl=Decimal(realized_pnl),
            )
        return positions

    def _save_wallet(self, wallet: Wallet) -> None:
        """Upsert wallet state."""
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            # Keep only one row â€” delete old, insert new
            conn.execute("DELETE FROM wallet")
            conn.execute(
                "INSERT INTO wallet (balance, reserved, updated_at) VALUES (?, ?, ?)",
                (str(wallet.balance), str(wallet.reserved), now),
            )

    def _save_position(self, position: Position) -> None:
        """Upsert position for symbol."""
        now = datetime.now(timezone.utc).isoformat()
        is_closed = 1 if position.is_closed else 0

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO positions (symbol, quantity, avg_price, realized_pnl, is_closed, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol) DO UPDATE SET
                    quantity     = excluded.quantity,
                    avg_price    = excluded.avg_price,
                    realized_pnl = excluded.realized_pnl,
                    is_closed    = excluded.is_closed,
                    updated_at   = excluded.updated_at
                """,
                (
                    position.symbol,
                    str(position.quantity),
                    str(position.avg_price),
                    str(position.realized_pnl),
                    is_closed,
                    now,
                ),
            )

    def _update_meta(self) -> None:
        """Update last_updated timestamp in meta."""
        with self._connect() as conn:
            conn.execute(
                "UPDATE state_meta SET last_updated=?",
                (datetime.now(timezone.utc).isoformat(),),
            )
