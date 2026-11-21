"""
api.websocket.ws_server — WebSocket listener (v1.6, plan I.1-#15, C.7).

WebSocketServer: dedicated ThreadingHTTPServer listener thread.

    start()  -> bind (host, ws_port; ws_port = config.ws_port or port + 1) and
                serve; per-connection handler threads perform:
                    path check (404) -> auth (401) -> upgrade validation (400)
                    -> 101 + hijack -> Connection + register -> reader loop
    stop()   -> close every connection (close frame 1001), unregister, shut
                the listener down (idempotent)
    url      -> ws://host:port/api/v1/ws

The upgrade flow:
    1. GET /api/v1/ws with Authorization: Bearer <token> (same check_token
       rule as REST — /health is the only public path).
    2. RFC 6455 headers validated by api.websocket.handshake.
    3. 101 response written, then the socket is handed to Connection; the
       handler thread drives feed_inbox() until the connection ends, then
       unregisters and stops it (no socket/resource leaks).

No market data, no event bus, no order paths: the listener only upgrades
sockets and runs the control protocol (api.websocket.commands).
"""

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional

from api.auth import check_token
from api.config import ApiConfig
from api.websocket.commands import CommandHandler
from api.websocket.connection import Connection
from api.websocket.handshake import (
    WS_ENDPOINT_PATH,
    HandshakeError,
    build_handshake_response,
    build_http_error,
    parse_upgrade_request,
)
from api.websocket.manager import ConnectionManager
from api.rest.routes._utils import event_log_view, read_event_rows


class _DetachedWriter:
    """Stand-in for wfile after the 101 response: BaseHTTPRequestHandler's
    finish() must not close the hijacked socket (the Connection owns it)."""

    closed = True

    def flush(self) -> None:
        pass

    def close(self) -> None:
        pass


class _WsHttpServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, config: ApiConfig, manager: ConnectionManager,
                 commands: CommandHandler) -> None:
        super().__init__(address, _WsRequestHandler)
        self.config = config
        self.manager = manager
        self.commands = commands


class _WsRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "QuantumTrade/1.6"

    def do_GET(self) -> None:  # noqa: N802 (http.server API)
        if self.path != WS_ENDPOINT_PATH:
            self._send_error(404, "ERR_NOT_FOUND", f"unknown path {self.path!r}")
            return
        provided = self._bearer_token()
        if not check_token(self.server.config.token, provided):
            self._send_error(401, "ERR_UNAUTHORIZED", "missing or invalid token")
            return
        try:
            key = parse_upgrade_request(self.headers)
        except HandshakeError as err:
            self._send_error(err.status, err.code, err.message)
            return
        self._upgrade(key)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        if self.server.config.log_requests:
            super().log_message(format, *args)

    # ── internals ───────────────────────────────────────────────────────────

    def _bearer_token(self) -> Optional[str]:
        header = self.headers.get("Authorization", "")
        if header.startswith("Bearer "):
            return header[7:]
        return None

    def _send_error(self, status: int, code: str, message: str) -> None:
        try:
            self.wfile.write(build_http_error(status, code, message))
            self.wfile.flush()
        except OSError:
            pass

    def _upgrade(self, key: str) -> None:
        try:
            self.wfile.write(build_handshake_response(key))
            self.wfile.flush()
        except OSError:
            return
        self.wfile = _DetachedWriter()  # finish() must not close the socket
        # The socket is hijacked: the http server must not read or close it.
        self.close_connection = True
        cfg = self.server.config
        conn = Connection(
            self.connection,
            heartbeat_seconds=cfg.ws_heartbeat_seconds,
            max_queue=cfg.ws_max_queue,
        )
        conn_id = self.server.manager.register(conn)
        conn.on_message = lambda opcode, payload: self.server.commands.handle(
            conn_id, opcode, payload
        )
        # Start the writer BEFORE registering: server.stop() iterates the
        # registry, and a registered-but-not-started connection would be
        # closed with its close frame still queued (writer never drains).
        conn.start()
        try:
            while conn.feed_inbox():
                pass
        finally:
            self.server.manager.unregister(conn_id)
            conn.stop()


class WebSocketServer:
    """WS listener: accept -> handshake -> Connection (plan I.1-#15)."""

    def __init__(self, config: ApiConfig, manager: ConnectionManager) -> None:
        self._config = config
        self._manager = manager
        self._commands = CommandHandler(manager, self.read_events)
        self._httpd: Optional[_WsHttpServer] = None
        self._thread: Optional[threading.Thread] = None

    # ── lifecycle ───────────────────────────────────────────────────────────

    def start(self) -> None:
        """Bind the listener and start serving (idempotent)."""
        if self._httpd is not None:
            return
        self._httpd = _WsHttpServer(
            (self._config.host, self._ws_port()), self._config, self._manager,
            self._commands,
        )
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, daemon=True, name="ws-listener"
        )
        self._thread.start()

    def stop(self) -> None:
        """Close all connections (1001) and shut the listener (idempotent)."""
        for conn_id in self._manager.connection_ids():
            conn = self._manager.get(conn_id)
            if conn is not None:
                conn.stop()
                self._manager.unregister(conn_id)
        httpd, self._httpd = self._httpd, None
        thread, self._thread = self._thread, None
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        if thread is not None:
            thread.join(timeout=5)

    # ── introspection ───────────────────────────────────────────────────────

    @property
    def port(self) -> Optional[int]:
        """Actual bound port (ephemeral binds when ws_port/port == 0)."""
        if self._httpd is None:
            return None
        return self._httpd.server_address[1]

    @property
    def url(self) -> str:
        """ws:// endpoint URL (None port until started)."""
        port = self.port
        if port is None:
            return f"ws://{self._config.host}:?/api/v1/ws"
        return f"ws://{self._config.host}:{port}{WS_ENDPOINT_PATH}"

    @property
    def active_connections(self) -> int:
        return self._manager.active_connections

    @property
    def manager(self) -> ConnectionManager:
        """Connection registry (used by tests to drive broadcasts)."""
        return self._manager

    # ── sync replay source (plan D.4) ───────────────────────────────────────

    def read_events(self, since_id: int, limit: int) -> list:
        """Ascending event views with id > since_id (thread-local StateStore
        per call — same pattern as the REST routes; infra/ untouched).

        Rows are mapped through event_log_view so payloads match the REST
        /api/v1/events shape (type/timestamp keys) and drive event_topic()."""
        rows = read_event_rows(self._config.resolved_db_path(), limit)
        return [
            event_log_view(row)
            for row in reversed(rows)
            if row.get("id", 0) > since_id
        ]

    # ── helpers ─────────────────────────────────────────────────────────────

    def _ws_port(self) -> int:
        if self._config.ws_port is not None:
            return self._config.ws_port
        if self._config.port == 0:  # ephemeral REST -> ephemeral WS
            return 0
        return self._config.port + 1