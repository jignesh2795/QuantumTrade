"""
test_ws_server.py — WebSocketServer end-to-end (v1.6 Step 4).

Real sockets against a live listener: handshake 101/400/401/404, connection
registration/removal, subscribe/unsubscribe over the wire, fan-out isolation,
control ping/pong, sync replay from a seeded StateStore, concurrent clients,
server stop (close 1001 + port release, no leaks).
"""

import base64
import json
import os
import socket
import struct
import tempfile
import time

from api.config import ApiConfig
from api.websocket.frames import (
    OP_CLOSE,
    OP_PING,
    OP_TEXT,
    decode_frame,
    encode_frame,
    parse_close_payload,
)
from api.websocket.handshake import WS_ENDPOINT_PATH
from api.websocket.manager import ConnectionManager
from api.websocket.ws_server import WebSocketServer
from infra.persistence.state_store import StateStore

VALID_KEY = base64.b64encode(b"0123456789abcdef").decode("ascii")
MASK_KEY = b"\x01\x02\x03\x04"


def _config(**overrides) -> ApiConfig:
    kwargs = {
        "port": 0,
        "ws_port": 0,
        "token": "t",
        "mode": "paper",
        "db_path": os.path.join(tempfile.mkdtemp(), "ws_test.db"),
        "ws_heartbeat_seconds": 60.0,
    }
    kwargs.update(overrides)
    return ApiConfig(**kwargs)


def _raw_request(port: int, request: bytes) -> tuple[int, str, dict, bytes]:
    """Send a raw HTTP request; return (status, status_text, headers, body)."""
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    try:
        sock.sendall(request)
        sock.settimeout(5)
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
        head, _, body = data.partition(b"\r\n\r\n")
        lines = head.decode("ascii", "replace").split("\r\n")
        status = int(lines[0].split()[1])
        headers = {}
        for line in lines[1:]:
            if ":" in line:
                key, _, value = line.partition(":")
                headers[key.strip().lower()] = value.strip()
        return status, lines[0], headers, body
    finally:
        sock.close()


def _upgrade_request(
    token="t", path=WS_ENDPOINT_PATH, key=VALID_KEY, connection="Upgrade", **extra
):
    lines = [
        f"GET {path} HTTP/1.1",
        "Host: 127.0.0.1",
        "Upgrade: websocket",
        f"Connection: {connection}",
        "Sec-WebSocket-Version: 13",
        f"Sec-WebSocket-Key: {key}",
        f"Authorization: Bearer {token}",
    ]
    for name, value in extra.items():
        lines.append(f"{name}: {value}")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("ascii")


class _RecvReader:
    """Raw-socket reader with exact-length read() for decode_frame.

    A makefile is NOT used: on Windows a timed-out makefile read poisons the
    object ("cannot read from timed out object") and it never recovers. Raw
    recv with socket.timeout polling stays healthy between polls.
    """

    def __init__(self, sock: socket.socket):
        self.sock = sock
        self._buf = b""

    def read(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise EOFError
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out


class _WsClient:
    """Real WS client over a raw socket (masked frames, unmasked reads)."""

    def __init__(self, port: int, token="t"):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.sock.settimeout(0.2)
        self.sock.sendall(_upgrade_request(token=token))
        head = b""
        while b"\r\n\r\n" not in head:
            head += self.sock.recv(4096)
        head = head.decode("ascii")
        assert head.startswith("HTTP/1.1 101 Switching Protocols"), head
        self.reader = _RecvReader(self.sock)
        self.closed = False

    def send(self, payload: dict):
        data = json.dumps(payload).encode("utf-8")
        self.sock.sendall(encode_frame(OP_TEXT, data, mask=True, mask_key=MASK_KEY))

    def send_close(self, code: int = 1000):
        # encode_close() returns a complete (unmasked) frame; clients must
        # mask, so build the 2-byte code payload and wrap it here.
        self.sock.sendall(
            encode_frame(
                OP_CLOSE, struct.pack("!H", code), mask=True, mask_key=MASK_KEY
            )
        )

    def send_binary(self, payload: bytes):
        self.sock.sendall(encode_frame(0x2, payload, mask=True, mask_key=MASK_KEY))

    def read_frame(self, timeout: float = 5.0):
        """One server frame, deadline-bounded; raises AssertionError on EOF."""
        deadline = time.monotonic() + timeout
        while True:
            try:
                return decode_frame(self.reader, require_masked=False)
            except socket.timeout:
                if time.monotonic() >= deadline:
                    raise AssertionError("timed out waiting for frame")
                continue
            except EOFError:
                raise AssertionError("connection closed")
            except OSError:
                # makefile reads on a timed-out socket raise a plain OSError
                if time.monotonic() >= deadline:
                    raise AssertionError("connection closed")
                continue

    def expect_text(self, timeout: float = 5.0) -> dict:
        opcode, payload = self.read_frame(timeout=timeout)
        assert opcode == OP_TEXT, opcode
        return json.loads(payload)

    def close(self):
        if not self.closed:
            self.closed = True
            try:
                self.sock.close()
            except OSError:
                pass


def _wait_until(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("condition not met in time")


def _wait_topic(server, topic: str, present: bool, timeout: float = 5.0) -> None:
    """Wait until any connection has (or lacks) `topic` — the handler thread
    applies subscribe/unsubscribe asynchronously after the client sends it."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        got = any(
            server.manager.get(cid).has_topic(topic)
            for cid in server.manager.connection_ids()
        )
        if got == present:
            return
        time.sleep(0.02)
    raise AssertionError("topic membership not met in time")


def _wait_all_topics(server, topic: str, timeout: float = 5.0) -> None:
    """Wait until EVERY connected client holds `topic`."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        cids = server.manager.connection_ids()
        if cids and all(
            server.manager.get(cid).has_topic(topic) for cid in cids
        ):
            return
        time.sleep(0.02)
    raise AssertionError("not all connections subscribed in time")


class TestHandshakeOverWire:
    def _start_server(self, **overrides):
        server = WebSocketServer(_config(**overrides), ConnectionManager())
        server.start()
        return server

    def test_successful_handshake_101(self):
        server = self._start_server()
        try:
            client = _WsClient(server.port)
            try:
                _wait_until(lambda: server.active_connections == 1)
            finally:
                client.close()
        finally:
            server.stop()

    def test_missing_upgrade_header_rejected_400(self):
        server = self._start_server()
        try:
            request = _upgrade_request()
            request = request.replace(b"Upgrade: websocket\r\n", b"")
            status, _, headers, body = _raw_request(server.port, request)
            assert status == 400
            assert json.loads(body)["error"]["code"] == "ERR_BAD_UPGRADE"
        finally:
            server.stop()

    def test_connection_header_without_upgrade_rejected_400(self):
        server = self._start_server()
        try:
            request = _upgrade_request(connection="keep-alive")
            status, _, _, body = _raw_request(server.port, request)
            assert status == 400
            assert json.loads(body)["error"]["code"] == "ERR_BAD_UPGRADE"
        finally:
            server.stop()

    def test_invalid_key_rejected_400(self):
        server = self._start_server()
        try:
            status, _, _, body = _raw_request(
                server.port, _upgrade_request(key="not base64!!")
            )
            assert status == 400
            assert json.loads(body)["error"]["code"] == "ERR_BAD_WS_KEY"
        finally:
            server.stop()

    def test_missing_token_rejected_401(self):
        server = self._start_server()
        try:
            status, _, _, body = _raw_request(server.port, _upgrade_request(token=None))
            assert status == 401
            assert json.loads(body)["error"]["code"] == "ERR_UNAUTHORIZED"
        finally:
            server.stop()

    def test_wrong_token_rejected_401(self):
        server = self._start_server()
        try:
            status, _, _, body = _raw_request(server.port, _upgrade_request(token="wrong"))
            assert status == 401
            assert json.loads(body)["error"]["code"] == "ERR_UNAUTHORIZED"
        finally:
            server.stop()

    def test_unknown_path_rejected_404(self):
        server = self._start_server()
        try:
            status, _, _, body = _raw_request(
                server.port, _upgrade_request(path="/api/v1/nope")
            )
            assert status == 404
            assert json.loads(body)["error"]["code"] == "ERR_NOT_FOUND"
        finally:
            server.stop()

    def test_failed_handshakes_do_not_register_connections(self):
        server = self._start_server()
        try:
            _raw_request(server.port, _upgrade_request(token="bad"))
            _raw_request(server.port, _upgrade_request(key="nope"))
            assert server.active_connections == 0
        finally:
            server.stop()


class TestConnectionLifecycle:
    def test_unregister_on_client_close(self):
        server = WebSocketServer(_config(), ConnectionManager())
        server.start()
        try:
            client = _WsClient(server.port)
            _wait_until(lambda: server.active_connections == 1)
            client.send_close(1000)
            _wait_until(lambda: server.active_connections == 0)
        finally:
            server.stop()

    def test_client_eof_unregisters(self):
        server = WebSocketServer(_config(), ConnectionManager())
        server.start()
        try:
            client = _WsClient(server.port)
            _wait_until(lambda: server.active_connections == 1)
            client.close()  # abrupt EOF
            _wait_until(lambda: server.active_connections == 0)
        finally:
            server.stop()

    def test_server_stop_closes_connections_with_1001(self):
        server = WebSocketServer(_config(), ConnectionManager())
        server.start()
        client = _WsClient(server.port)
        try:
            _wait_until(lambda: server.active_connections == 1)
            server.stop()
            opcode, payload = client.read_frame(timeout=5.0)
            assert opcode == OP_CLOSE
            code, _ = parse_close_payload(payload)
            assert code == 1001
        finally:
            client.close()

    def test_server_stop_releases_port(self):
        server = WebSocketServer(_config(ws_port=0), ConnectionManager())
        server.start()
        port = server.port
        server.stop()
        server2 = WebSocketServer(_config(ws_port=port), ConnectionManager())
        server2.start()
        try:
            client = _WsClient(server2.port)
            _wait_until(lambda: server2.active_connections == 1)
            client.close()
        finally:
            server2.stop()

    def test_stop_is_idempotent_and_never_started(self):
        server = WebSocketServer(_config(), ConnectionManager())
        server.stop()
        server.stop()
        assert server.port is None
        assert server.active_connections == 0


class TestSubscribeUnsubscribeOverWire:
    def test_subscribe_then_broadcast_reaches_client(self):
        server = WebSocketServer(_config(), ConnectionManager())
        server.start()
        try:
            client = _WsClient(server.port)
            client.send({"op": "subscribe", "topics": ["wallet"]})
            _wait_topic(server, "wallet", present=True)
            assert server.manager.broadcast("wallet", {"balance": "14.0"}) == 1
            assert client.expect_text() == {
                "topic": "wallet", "payload": {"balance": "14.0"},
            }
            client.close()
        finally:
            server.stop()

    def test_unsubscribe_stops_delivery(self):
        server = WebSocketServer(_config(), ConnectionManager())
        server.start()
        try:
            client = _WsClient(server.port)
            client.send({"op": "subscribe", "topics": ["wallet"]})
            _wait_topic(server, "wallet", present=True)
            client.send({"op": "unsubscribe", "topics": ["wallet"]})
            _wait_topic(server, "wallet", present=False)
            assert server.manager.broadcast("wallet", 1) == 0
            client.close()
        finally:
            server.stop()

    def test_fan_out_isolation_between_clients(self):
        server = WebSocketServer(_config(), ConnectionManager())
        server.start()
        try:
            a = _WsClient(server.port)
            b = _WsClient(server.port)
            a.send({"op": "subscribe", "topics": ["wallet"]})
            b.send({"op": "subscribe", "topics": ["orders"]})
            _wait_until(lambda: server.active_connections == 2)
            _wait_topic(server, "wallet", present=True)
            _wait_topic(server, "orders", present=True)
            assert server.manager.broadcast("wallet", {"v": 1}) == 1
            assert a.expect_text()["topic"] == "wallet"
            assert server.manager.broadcast("orders", {"v": 2}) == 1
            assert b.expect_text()["topic"] == "orders"
            a.close()
            b.close()
        finally:
            server.stop()

    def test_unknown_topic_sends_error_frame(self):
        server = WebSocketServer(_config(), ConnectionManager())
        server.start()
        try:
            client = _WsClient(server.port)
            client.send({"op": "subscribe", "topics": ["crypto-signals"]})
            frame = client.expect_text()
            assert frame["op"] == "error"
            assert frame["code"] == "ERR_UNKNOWN_TOPIC"
            assert frame["details"] == {"topic": "crypto-signals"}
            client.close()
        finally:
            server.stop()

    def test_unknown_op_sends_error_frame(self):
        server = WebSocketServer(_config(), ConnectionManager())
        server.start()
        try:
            client = _WsClient(server.port)
            client.send({"op": "send-money"})
            assert client.expect_text()["code"] == "ERR_UNKNOWN_OP"
            client.close()
        finally:
            server.stop()

    def test_control_ping_gets_pong(self):
        server = WebSocketServer(_config(), ConnectionManager())
        server.start()
        try:
            client = _WsClient(server.port)
            client.send({"op": "ping"})
            assert client.expect_text() == {"op": "pong"}
            client.close()
        finally:
            server.stop()

    def test_binary_control_frame_rejected(self):
        server = WebSocketServer(_config(), ConnectionManager())
        server.start()
        try:
            client = _WsClient(server.port)
            client.send_binary(b"\x00\x01")
            assert client.expect_text()["code"] == "ERR_UNSUPPORTED"
            client.close()
        finally:
            server.stop()

    def test_malformed_json_sends_error_frame(self):
        server = WebSocketServer(_config(), ConnectionManager())
        server.start()
        try:
            client = _WsClient(server.port)
            client.sock.sendall(
                encode_frame(OP_TEXT, b"{oops", mask=True, mask_key=MASK_KEY)
            )
            assert client.expect_text()["code"] == "ERR_BAD_JSON"
            client.close()
        finally:
            server.stop()


class TestSyncOverWire:
    def _seed(self, db_path, events):
        store = StateStore(db_path)
        try:
            for event_type, metadata in events:
                store.log_event(event_type, metadata)
        finally:
            store.close()

    def test_sync_replays_missed_events_in_order(self):
        db_path = os.path.join(tempfile.mkdtemp(), "sync.db")
        self._seed(db_path, [
            ("WalletCredited", {"amount": "1.0"}),
            ("OrderFilled", {"order_id": "o1"}),
            ("WalletDebited", {"amount": "0.1"}),
        ])
        server = WebSocketServer(_config(db_path=db_path), ConnectionManager())
        server.start()
        try:
            client = _WsClient(server.port)
            client.send({"op": "subscribe", "topics": ["wallet"]})
            client.send({"op": "sync", "since_event_id": 0})
            frames = []
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                frame = client.expect_text(timeout=1.0)
                frames.append(frame)
                if frame.get("op") == "sync_complete":
                    break
            replayed = [f for f in frames if "topic" in f]
            assert [f["topic"] for f in replayed] == ["wallet", "orders", "wallet"]
            assert [f["payload"]["id"] for f in replayed] == [1, 2, 3]
            assert frames[-1] == {"op": "sync_complete", "missed": 3}
            client.close()
        finally:
            server.stop()

    def test_sync_since_id_filters_older_events(self):
        db_path = os.path.join(tempfile.mkdtemp(), "sync2.db")
        self._seed(db_path, [
            ("OrderFilled", {"id": "old"}),
            ("OrderFilled", {"id": "new"}),
        ])
        server = WebSocketServer(_config(db_path=db_path), ConnectionManager())
        server.start()
        try:
            client = _WsClient(server.port)
            client.send({"op": "subscribe", "topics": ["orders"]})
            client.send({"op": "sync", "since_event_id": 1})
            frames = []
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                frame = client.expect_text(timeout=1.0)
                frames.append(frame)
                if frame.get("op") == "sync_complete":
                    break
            replayed = [f for f in frames if "topic" in f]
            assert [f["payload"]["id"] for f in replayed] == [2]
            assert frames[-1]["missed"] == 1
            client.close()
        finally:
            server.stop()


class TestConcurrency:
    def test_three_clients_all_receive_broadcasts(self):
        server = WebSocketServer(_config(), ConnectionManager())
        server.start()
        clients = []
        try:
            for _ in range(3):
                client = _WsClient(server.port)
                client.send({"op": "subscribe", "topics": ["status"]})
                clients.append(client)
            _wait_until(lambda: server.active_connections == 3)
            _wait_all_topics(server, "status")
            for i in range(5):
                assert server.manager.broadcast("status", {"i": i}) == 3
            for client in clients:
                received = [client.expect_text()["payload"]["i"] for _ in range(5)]
                assert received == [0, 1, 2, 3, 4]
        finally:
            for client in clients:
                client.close()
            server.stop()

    def test_heartbeat_ping_arrives_over_wire(self):
        server = WebSocketServer(
            _config(ws_heartbeat_seconds=0.2), ConnectionManager()
        )
        server.start()
        try:
            client = _WsClient(server.port)
            opcode, _ = client.read_frame(timeout=5.0)
            assert opcode == OP_PING
            client.close()
        finally:
            server.stop()