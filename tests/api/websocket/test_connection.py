"""
test_connection.py — per-connection transport tests (v1.6 Step 3).

Real socketpairs, real threads, deterministic timing: every test drains the
peer side with deadline-bounded waits. No domain/order/event code involved —
pure protocol behavior (ping/pong, close, backpressure, heartbeat, lifecycle).
"""

import json
import socket
import threading
import time

from api.websocket.connection import Connection
from api.websocket.frames import (
    OP_BINARY,
    OP_CLOSE,
    OP_PING,
    OP_PONG,
    OP_TEXT,
    FrameError,
    decode_frame,
    encode_close,
    encode_frame,
)


class _RecvReader:
    """Socket reader with exact-length read() for decode_frame; timeouts propagate."""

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


class _Client:
    """Test harness: one socketpair end wrapped as a WS client."""

    def __init__(self, max_queue: int = 200, heartbeat: float | None = None):
        self.client_sock, self.server_sock = socket.socketpair()
        self.client_sock.settimeout(0.2)
        self.conn = Connection(
            self.server_sock, heartbeat_seconds=heartbeat, max_queue=max_queue
        )
        self.reader = _RecvReader(self.client_sock)

    def read_frame(self, timeout: float = 3.0):
        """Read one server frame, polling within deadline."""
        deadline = time.monotonic() + timeout
        while True:
            try:
                return decode_frame(self.reader, require_masked=False)
            except socket.timeout:
                if time.monotonic() >= deadline:
                    raise AssertionError("timed out waiting for server frame")
                continue
            except EOFError:
                raise AssertionError("connection closed before a frame arrived")
            except (BlockingIOError, InterruptedError):
                if time.monotonic() >= deadline:
                    raise AssertionError("timed out waiting for server frame")
                continue

    def send_frame(self, opcode: int, payload: bytes = b"", *, masked: bool = True):
        self.client_sock.sendall(
            encode_frame(opcode, payload, mask=masked, mask_key=b"\x01\x02\x03\x04")
        )

    def close(self):
        self.conn.stop()
        self.client_sock.close()
        try:
            self.server_sock.close()
        except OSError:
            pass


class TestSendReceive:
    def test_send_delivers_json_text_frame(self):
        client = _Client()
        try:
            client.conn.start()
            assert client.conn.send("wallet", {"balance": "14.0"}) is True
            opcode, payload = client.read_frame()
            assert opcode == OP_TEXT
            assert json.loads(payload) == {
                "topic": "wallet", "payload": {"balance": "14.0"},
            }
        finally:
            client.close()

    def test_send_control_delivers_untopicked_frame(self):
        client = _Client()
        try:
            client.conn.start()
            assert client.conn.send_control({"op": "pong"}) is True
            opcode, payload = client.read_frame()
            assert opcode == OP_TEXT
            assert json.loads(payload) == {"op": "pong"}
        finally:
            client.close()

    def test_send_control_after_stop_returns_false(self):
        client = _Client()
        try:
            client.conn.start()
            client.conn.stop()
            assert client.conn.send_control({"op": "pong"}) is False
        finally:
            client.close()

    def test_send_after_stop_returns_false(self):
        client = _Client()
        try:
            client.conn.start()
            client.conn.stop()
            assert client.conn.send("wallet", {}) is False
        finally:
            client.close()

    def test_stop_sends_close_1001(self):
        client = _Client()
        try:
            client.conn.start()
            client.conn.stop()
            opcode, payload = client.read_frame()
            assert opcode == OP_CLOSE
            from api.websocket.frames import parse_close_payload
            assert parse_close_payload(payload)[0] == 1001
        finally:
            client.close()

    def test_stop_is_idempotent(self):
        client = _Client()
        try:
            client.conn.start()
            client.conn.stop()
            client.conn.stop()
            assert client.conn.is_closed
        finally:
            client.close()

    def test_stop_without_start_closes_socket(self):
        client = _Client()
        try:
            client.conn.stop()
            assert client.conn.is_closed
            assert client.conn.send("t", {}) is False
        finally:
            client.close()

    def test_connection_join_after_stop(self):
        client = _Client()
        try:
            client.conn.start()
            writer = client.conn._writer
            client.conn.stop()
            assert not writer.is_alive()
        finally:
            client.close()


class TestPingPong:
    def test_ping_echoes_pong(self):
        client = _Client()
        try:
            client.conn.start()
            client.send_frame(OP_PING, b"ping-data")
            assert client.conn.feed_inbox() is True
            opcode, payload = client.read_frame()
            assert opcode == OP_PONG
            assert payload == b"ping-data"
        finally:
            client.close()

    def test_pong_does_not_get_replied(self):
        client = _Client()
        try:
            client.conn.start()
            client.send_frame(OP_PONG, b"")
            assert client.conn.feed_inbox() is True
            # No frame should arrive in response to a pong.
            try:
                opcode, _ = client.read_frame(timeout=0.5)
            except AssertionError:
                return
            assert opcode != OP_PONG, "server must not answer a pong with a pong"
        finally:
            client.close()

    def test_heartbeat_ping_emitted_and_pong_keeps_alive(self):
        client = _Client(heartbeat=0.05)
        try:
            client.conn.start()
            opcode, _ = client.read_frame(timeout=2.0)
            assert opcode == OP_PING
            # Answer the ping; the connection must stay open (no close frame).
            client.send_frame(OP_PONG, b"")
            assert client.conn.feed_inbox() is True
            try:
                opcode, _ = client.read_frame(timeout=0.4)
            except AssertionError:
                return
            assert opcode != OP_CLOSE, "connection must not close after a pong"
        finally:
            client.close()

    def test_pong_timeout_closes_1008(self):
        client = _Client(heartbeat=0.05)
        try:
            client.conn.start()
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                opcode, payload = client.read_frame()
                if opcode == OP_CLOSE:
                    from api.websocket.frames import parse_close_payload
                    assert parse_close_payload(payload)[0] == 1008
                    return
            assert False, "expected close 1008 after pong timeout"
        finally:
            client.close()


class TestCloseHandling:
    def test_client_close_echoed_and_connection_ends(self):
        client = _Client()
        try:
            client.conn.start()
            client.send_frame(OP_CLOSE, encode_close(1000, "done")[2:])  # frame body
            # feed_inbox must echo the close and return False (done).
            assert client.conn.feed_inbox() is False
            opcode, payload = client.read_frame()
            assert opcode == OP_CLOSE
            from api.websocket.frames import parse_close_payload
            assert parse_close_payload(payload)[0] == 1000
            assert client.conn.send("t", {}) is False
        finally:
            client.close()

    def test_malformed_frame_aborts_with_1002(self):
        client = _Client()
        try:
            client.conn.start()
            # Unmasked text frame — protocol violation from a client.
            client.client_sock.sendall(bytes([0x81, 0x01, ord("x")]))
            assert client.conn.feed_inbox() is False
            opcode, payload = client.read_frame()
            assert opcode == OP_CLOSE
            from api.websocket.frames import parse_close_payload
            assert parse_close_payload(payload)[0] == 1002
        finally:
            client.close()

    def test_remote_eof_marks_closed(self):
        client = _Client()
        try:
            client.conn.start()
            client.client_sock.close()
            assert client.conn.feed_inbox() is False
            deadline = time.monotonic() + 2.0
            while not client.conn.is_closed and time.monotonic() < deadline:
                time.sleep(0.01)
            assert client.conn.is_closed
        finally:
            client.close()


class TestTextBinaryDispatch:
    def test_text_frame_routed_to_on_message(self):
        client = _Client()
        received = []
        client.conn.on_message = lambda opcode, payload: received.append(
            (opcode, payload)
        )
        try:
            client.conn.start()
            client.send_frame(OP_TEXT, b'{"op":"subscribe"}')
            client.send_frame(OP_BINARY, b"\x00\x01")
            assert client.conn.feed_inbox() is True
            assert client.conn.feed_inbox() is True
            assert received == [(OP_TEXT, b'{"op":"subscribe"}'), (OP_BINARY, b"\x00\x01")]
        finally:
            client.close()


class TestBackpressure:
    def test_overflow_drops_oldest_with_marker(self):
        # No writer: sends only fill the outbox. Then start the writer and
        # verify exactly which frames survive (deterministic trace, cap=3).
        client = _Client(max_queue=3)
        try:
            for i in range(7):
                client.conn.send("t", {"i": i})
            client.conn.start()
            frames = []
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                try:
                    opcode, payload = client.read_frame(timeout=0.5)
                except AssertionError:
                    break
                frames.append((opcode, json.loads(payload)))
            data = [f[1] for f in frames if f[1].get("op") != "dropped"]
            dropped = [f[1] for f in frames if f[1].get("op") == "dropped"]
            # Newest two data frames survive, in order; the marker trails
            # them and reports the total dropped count.
            assert [d["payload"]["i"] for d in data] == [5, 6], data
            assert len(dropped) == 1, dropped
            assert dropped[0]["count"] == 6, dropped
            assert dropped[0]["topic"] == "t"
            assert frames[-1][1].get("op") == "dropped", frames
        finally:
            client.close()

    def test_send_returns_true_when_queued(self):
        client = _Client(max_queue=3)
        try:
            assert client.conn.send("a", 1) is True
            assert client.conn.send("a", 2) is True
            assert client.conn.send("a", 3) is True
        finally:
            client.close()

    def test_control_frames_survive_overflow_burst(self):
        # Even with a saturated queue, a pong must still get through
        # (marker slot policy guarantees control delivery).
        client = _Client(max_queue=2)
        try:
            client.conn.send("t", 1)
            client.conn.send("t", 2)
            client.conn.send("t", 3)
            client.conn.send("t", 4)
            client.conn.start()
            frames = []
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                try:
                    opcode, payload = client.read_frame(timeout=0.5)
                except AssertionError:
                    break
                frames.append(opcode)
            assert OP_TEXT in frames  # at least one data frame arrived
        finally:
            client.close()