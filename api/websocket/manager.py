"""
api.websocket.manager — connection registry + broadcast (v1.6, plan D.2/I.1-#13).

Thread-safe ConnectionManager:
    - register/unregister connections (monotonic integer ids)
    - per-connection topic subscribe/unsubscribe
    - broadcast(topic, payload): fan-out only to connections subscribed to
      the topic; snapshot taken under lock, sends happen outside the lock so
      one slow client never blocks others (per-connection outbox queues)
    - send_sync_replay(conn_id, events): ordered replay for the reconnect
      sync protocol (plan D.4) — event dicts {"topic", "payload"}

This module is pure transport bookkeeping: no domain logic, no event bus.
"""

import threading
from typing import Any, Dict, List, Optional

from api.websocket.connection import Connection


class ConnectionManager:
    """Registry + topic-based broadcast fan-out."""

    def __init__(self) -> None:
        self._connections: Dict[int, Connection] = {}
        self._lock = threading.Lock()
        self._next_id = 1

    # ── registry ────────────────────────────────────────────────────────────

    def register(self, conn: Connection) -> int:
        """Add a connection; returns its unique id."""
        with self._lock:
            conn_id = self._next_id
            self._next_id += 1
            self._connections[conn_id] = conn
        return conn_id

    def unregister(self, conn_id: int) -> None:
        """Remove a connection (idempotent)."""
        with self._lock:
            self._connections.pop(conn_id, None)

    def get(self, conn_id: int) -> Optional[Connection]:
        with self._lock:
            return self._connections.get(conn_id)

    @property
    def active_connections(self) -> int:
        with self._lock:
            return len(self._connections)

    def connection_ids(self) -> List[int]:
        with self._lock:
            return list(self._connections)

    # ── subscriptions ───────────────────────────────────────────────────────

    def subscribe(self, conn_id: int, topic: str) -> bool:
        conn = self.get(conn_id)
        if conn is None:
            return False
        return conn.subscribe(topic)

    def unsubscribe(self, conn_id: int, topic: str) -> bool:
        conn = self.get(conn_id)
        if conn is None:
            return False
        return conn.unsubscribe(topic)

    # ── fan-out ─────────────────────────────────────────────────────────────

    def broadcast(self, topic: str, payload: Any) -> int:
        """
        Send one frame to every connection subscribed to `topic`.

        Returns the number of accepted sends (drops/closed conns not counted).
        """
        with self._lock:
            targets = [
                conn for conn in self._connections.values() if conn.has_topic(topic)
            ]
        return sum(1 for conn in targets if conn.send(topic, payload))

    def send_sync_replay(self, conn_id: int, events: List[Dict[str, Any]]) -> int:
        """
        Replay ordered events to one connection (reconnect sync, plan D.4).

        Each event is {"topic": ..., "payload": ...}. Returns count sent.
        """
        conn = self.get(conn_id)
        if conn is None:
            return 0
        sent = 0
        for event in events:
            topic = event.get("topic", "")
            payload = event.get("payload", event)
            if conn.send(topic, payload):
                sent += 1
        return sent
