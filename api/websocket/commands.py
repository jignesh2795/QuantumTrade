"""
api.websocket.commands — client-to-server control protocol (v1.6, plan D.1/D.4).

Client control frames (JSON text, one per frame):
    {"op":"subscribe","topics":[...]}
    {"op":"unsubscribe","topics":[...]}
    {"op":"ping"}
    {"op":"sync","since_event_id":U}

Replies:
    {"op":"pong"}                                     (to ping)
    {"op":"error","code":"ERR_UNKNOWN_TOPIC","topic":...}   (frame, NOT close)
    {"op":"error","code":"ERR_UNKNOWN_OP","op":...}
    {"op":"error","code":"ERR_BAD_JSON"|"ERR_BAD_TOPICS"|"ERR_BAD_SYNC"|...}
    {"op":"sync_complete","missed":N}  after replaying missed event_log rows
    (subscribe/unsubscribe have no ack; effect is observable via broadcasts)

Replay (plan D.4): server keeps NO durable per-client state. The client
reconnects -> subscribes -> sends sync with the last event id it saw; the
server replays rows from StateStore.get_event_log with id > since_event_id in
ascending order, each as a topic-routed frame, then sends sync_complete.

This module is pure protocol: it only mutates Connection topic sets and
queues frames. Event rows come from a caller-provided reader (thread-local
StateStore, see api.rest.routes._utils.read_event_rows) — no infra access here.
"""

import json
from typing import Callable, Dict, List, Optional

from api.websocket.frames import OP_BINARY, OP_TEXT

# Plan D.3 stream topics (Step 4 has no producers yet — registry only).
TOPICS = frozenset(
    {
        "market",
        "status",
        "wallet",
        "positions",
        "orders",
        "trades",
        "safety",
        "session",
    }
)

# event_log event_type -> stream topic (plan D.3 row mapping).
_EVENT_TOPIC_MAP: Dict[str, str] = {
    "WalletReserved": "wallet",
    "WalletReleased": "wallet",
    "WalletDebited": "wallet",
    "WalletCredited": "wallet",
    "WalletFeeDebited": "wallet",
    "PositionOpened": "positions",
    "PositionIncreased": "positions",
    "PositionReduced": "positions",
    "PositionClosed": "positions",
    "OrderApproved": "orders",
    "OrderRejected": "orders",
    "OrderSubmitted": "orders",
    "OrderPartiallyFilled": "orders",
    "OrderFilled": "orders",
    "TradeFeeCharged": "trades",
}

SYNC_LIMIT = 1000  # replay window cap (same max as REST ?limit)


def event_topic(event_type: str) -> str:
    """Map an event_log event_type to its stream topic (default 'events')."""
    return _EVENT_TOPIC_MAP.get(event_type, "events")


class CommandHandler:
    """Handles one control frame for one connection (transport callback)."""

    def __init__(
        self,
        manager,
        event_reader: Optional[Callable[[int, int], List[dict]]] = None,
    ) -> None:
        """
        Args:
            manager: ConnectionManager (topic membership + frame delivery).
            event_reader: read_events(since_id, limit) -> ascending event rows
                with {"id", "type", "timestamp", "metadata"}; None disables
                sync (ERR_UNKNOWN_OP until a reader is wired in Step 5).
        """
        self._manager = manager
        self._event_reader = event_reader

    def handle(self, conn_id: int, opcode: int, payload: bytes) -> None:
        """Connection.on_message callback: one client frame in."""
        conn = self._manager.get(conn_id)
        if conn is None:
            return
        if opcode != OP_TEXT:
            self._error(
                conn,
                "ERR_UNSUPPORTED",
                "only text control frames are supported",
            )
            return
        try:
            message = json.loads(payload.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._error(conn, "ERR_BAD_JSON", "control frame must be valid JSON")
            return
        if not isinstance(message, dict):
            self._error(conn, "ERR_BAD_JSON", "control frame must be a JSON object")
            return
        op = message.get("op")
        if op == "ping":
            conn.send_control({"op": "pong"})
            return
        if op == "subscribe":
            self._subscribe(conn, message)
            return
        if op == "unsubscribe":
            self._unsubscribe(conn, message)
            return
        if op == "sync":
            self._sync(conn, message)
            return
        self._error(
            conn, "ERR_UNKNOWN_OP", f"unknown control op {op!r}", details={"op": op}
        )

    # ── handlers ───────────────────────────────────────────────────────────

    def _subscribe(self, conn, message: dict) -> None:
        topics = message.get("topics")
        if not isinstance(topics, list) or not all(
            isinstance(t, str) for t in topics
        ):
            self._error(conn, "ERR_BAD_TOPICS", "topics must be a list of strings")
            return
        for topic in topics:
            if topic in TOPICS:
                conn.subscribe(topic)
            else:
                self._error(
                    conn,
                    "ERR_UNKNOWN_TOPIC",
                    f"unknown topic {topic!r}",
                    details={"topic": topic},
                )

    def _unsubscribe(self, conn, message: dict) -> None:
        topics = message.get("topics")
        if not isinstance(topics, list) or not all(
            isinstance(t, str) for t in topics
        ):
            self._error(conn, "ERR_BAD_TOPICS", "topics must be a list of strings")
            return
        for topic in topics:
            conn.unsubscribe(topic)

    def _sync(self, conn, message: dict) -> None:
        if self._event_reader is None:
            self._error(
                conn, "ERR_UNKNOWN_OP", "sync is not available yet", details={"op": "sync"}
            )
            return
        since = message.get("since_event_id")
        if isinstance(since, bool) or not isinstance(since, int) or since < 0:
            self._error(
                conn,
                "ERR_BAD_SYNC",
                "since_event_id must be a non-negative integer",
            )
            return
        try:
            rows = self._event_reader(since, SYNC_LIMIT)
        except Exception:  # noqa: BLE001 - replay failure is a frame, not a crash
            self._error(conn, "ERR_SYNC_FAILED", "could not read event log")
            return
        for row in rows:
            conn.send(event_topic(str(row.get("type", ""))), row)
        conn.send_control({"op": "sync_complete", "missed": len(rows)})

    # ── helpers ────────────────────────────────────────────────────────────

    def _error(self, conn, code: str, message: str, details=None) -> None:
        reply = {"op": "error", "code": code, "message": message}
        if details is not None:
            reply["details"] = details
        conn.send_control(reply)