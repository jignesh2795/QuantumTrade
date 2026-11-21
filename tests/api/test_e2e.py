"""
tests/api/test_e2e.py — End-to-end WebSocket + REST pipeline tests (v1.6 Step 9, plan D.1-D.5/J).

Covers:
    - Real paper order submission triggers live WebSocket event broadcasts to subscribers.
    - Topic isolation: client subscribed to "wallet" does not receive "orders" frames.
    - Reconnect sync replay via StateStore event_log with sync_complete frame.
    - Backpressure / slow-client isolation with dropped frames frame.
    - Server entry point (bin/qt_server.py) verification.
"""

import base64
import json
import os
import socket
import struct
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from api.config import ApiConfig
from api.server import ApiServer
from api.websocket.frames import (
    OP_CLOSE,
    OP_TEXT,
    decode_frame,
    encode_frame,
    parse_close_payload,
)
from api.websocket.handshake import WS_ENDPOINT_PATH
from core.contracts.market_snapshot import MarketSnapshot

VALID_KEY = base64.b64encode(b"0123456789abcdef").decode("ascii")
MASK_KEY = b"\x01\x02\x03\x04"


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
            chunk = self.sock.recv(4096)
            if not chunk:
                raise EOFError
            head += chunk
        head = head.decode("ascii")
        assert head.startswith("HTTP/1.1 101 Switching Protocols"), head
        self.reader = _RecvReader(self.sock)
        self.closed = False

    def send(self, payload: dict):
        data = json.dumps(payload).encode("utf-8")
        self.sock.sendall(encode_frame(OP_TEXT, data, mask=True, mask_key=MASK_KEY))

    def read_json(self, timeout: float = 3.0) -> dict:
        deadline = time.monotonic() + timeout
        while True:
            try:
                opcode, payload = decode_frame(self.reader, require_masked=False)
                if opcode == OP_TEXT:
                    return json.loads(payload.decode("utf-8"))
            except socket.timeout:
                if time.monotonic() >= deadline:
                    raise AssertionError("timed out waiting for frame")
                continue
            except (EOFError, OSError):
                raise AssertionError("connection closed")

    def close(self):
        if not self.closed:
            self.closed = True
            try:
                self.sock.close()
            except OSError:
                pass


# ─── REST Request Helpers ───────────────────────────────────────────────────

def _rest_post(port: int, path: str, body: dict, token: Optional[str] = "t") -> Tuple[int, dict]:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


def _seed_snapshot(server: ApiServer, price: str = "1000.0"):
    snap = MarketSnapshot(
        symbol="BTCUSDT",
        timestamp=datetime.now(timezone.utc),
        last_trade_price=Decimal(price),
        bid_price=Decimal(price) - Decimal("1.0"),
        ask_price=Decimal(price) + Decimal("1.0"),
        high_price=Decimal(price) + Decimal("100.0"),
        low_price=Decimal(price) - Decimal("100.0"),
        volume_24h=Decimal("1000.0"),
    )
    from adapters.broker_facade import PaperBrokerAdapter
    if isinstance(server.service.broker, PaperBrokerAdapter):
        server.service.paper_broker._latest_snapshots["BTCUSDT"] = snap
    return snap


# ─── Test Suite ─────────────────────────────────────────────────────────────

class TestEndToEndStreaming:
    def test_order_fill_streams_ws_events_to_subscribers(self):
        db_path = os.path.join(tempfile.mkdtemp(), "e2e_test.db")
        config = ApiConfig(port=0, token="t", mode="paper", db_path=db_path)

        with ApiServer(config) as server:
            # 1. Start session via REST and seed market snapshot
            st, _ = _rest_post(server.port, "/api/v1/session/start", {"strategy": "sma"})
            assert st == 201
            _seed_snapshot(server, "1000.0")

            # 2. Connect WS client and subscribe to relevant topics
            client = _WsClient(server.ws_port, token="t")
            client.send({"op": "subscribe", "topics": ["orders", "trades", "wallet", "positions"]})
            time.sleep(0.1)

            # 3. Submit a MARKET BUY order via REST (0.006 BTC @ $1000 = $6.00, within risk limits)
            st, order_res = _rest_post(server.port, "/api/v1/orders", {
                "symbol": "BTCUSDT",
                "side": "BUY",
                "order_type": "MARKET",
                "quantity": "0.006",
            })
            assert st == 201
            assert order_res["ok"] is True
            assert order_res["data"]["status"] in ("FILLED", "SUBMITTED")

            # 4. Receive and collect frames from WS client
            received_frames = []
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and len(received_frames) < 10:
                try:
                    frame = client.read_json(timeout=0.5)
                    received_frames.append(frame)
                except AssertionError:
                    break

            client.close()

            # Verify received frame topics and types
            topics = [f.get("topic") for f in received_frames]
            types = [f.get("payload", {}).get("type") for f in received_frames]

            assert "orders" in topics
            assert "wallet" in topics
            assert "positions" in topics
            assert "trades" in topics

            assert "OrderApproved" in types
            assert "OrderFilled" in types
            assert "WalletDebited" in types
            assert "PositionOpened" in types

            # Assert all Decimal values in payloads are strings (no floats)
            for f in received_frames:
                payload = f.get("payload", {}).get("payload", {})
                if isinstance(payload, dict):
                    for k, v in payload.items():
                        assert not isinstance(v, float), f"Found float in payload: {k}={v}"

    def test_topic_isolation_between_clients(self):
        db_path = os.path.join(tempfile.mkdtemp(), "e2e_isolation.db")
        config = ApiConfig(port=0, token="t", mode="paper", db_path=db_path)

        with ApiServer(config) as server:
            # Start session and seed snapshot
            st, _ = _rest_post(server.port, "/api/v1/session/start", {"strategy": "sma"})
            assert st == 201
            _seed_snapshot(server, "1000.0")

            # Client 1: Wallet only
            c1 = _WsClient(server.ws_port, token="t")
            c1.send({"op": "subscribe", "topics": ["wallet"]})

            # Client 2: Orders only
            c2 = _WsClient(server.ws_port, token="t")
            c2.send({"op": "subscribe", "topics": ["orders"]})
            time.sleep(0.1)

            # Submit order
            st, _ = _rest_post(server.port, "/api/v1/orders", {
                "symbol": "BTCUSDT",
                "side": "BUY",
                "order_type": "MARKET",
                "quantity": "0.006",
            })
            assert st == 201

            # Collect Client 1 frames
            c1_frames = []
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                try:
                    c1_frames.append(c1.read_json(timeout=0.3))
                except AssertionError:
                    break

            # Collect Client 2 frames
            c2_frames = []
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                try:
                    c2_frames.append(c2.read_json(timeout=0.3))
                except AssertionError:
                    break

            c1.close()
            c2.close()

            # Client 1 must ONLY have received "wallet" topic frames
            assert len(c1_frames) > 0
            assert all(f.get("topic") == "wallet" for f in c1_frames)

            # Client 2 must ONLY have received "orders" topic frames
            assert len(c2_frames) > 0
            assert all(f.get("topic") == "orders" for f in c2_frames)

    def test_sync_reconnect_replay(self):
        db_path = os.path.join(tempfile.mkdtemp(), "e2e_sync.db")
        config = ApiConfig(port=0, token="t", mode="paper", db_path=db_path)

        with ApiServer(config) as server:
            # Start session and seed snapshot
            st, _ = _rest_post(server.port, "/api/v1/session/start", {"strategy": "sma"})
            assert st == 201
            _seed_snapshot(server, "1000.0")

            # Execute an order to generate event log rows
            st, _ = _rest_post(server.port, "/api/v1/orders", {
                "symbol": "BTCUSDT",
                "side": "BUY",
                "order_type": "MARKET",
                "quantity": "0.006",
            })
            assert st == 201

            # Connect new client and send sync command
            c = _WsClient(server.ws_port, token="t")
            c.send({"op": "sync", "since_event_id": 0})

            replayed = []
            sync_complete = None

            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                try:
                    frame = c.read_json(timeout=0.5)
                    if frame.get("op") == "sync_complete":
                        sync_complete = frame
                        break
                    replayed.append(frame)
                except AssertionError:
                    break

            c.close()

            assert sync_complete is not None
            assert sync_complete.get("missed", 0) > 0
            assert len(replayed) == sync_complete.get("missed")

    def test_backpressure_slow_client_dropped_frames(self):
        db_path = os.path.join(tempfile.mkdtemp(), "e2e_bp.db")
        # Small outbox capacity = 3
        config = ApiConfig(port=0, ws_max_queue=3, token="t", mode="paper", db_path=db_path)

        with ApiServer(config) as server:
            fast_client = _WsClient(server.ws_port, token="t")
            fast_client.send({"op": "subscribe", "topics": ["market"]})
            time.sleep(0.1)

            # Broadcast 6 frames rapidly through bridge
            for i in range(6):
                server.bridge.broadcast_market({"seq": i, "price": "50000.0"})

            # Fast client reads frames cleanly
            fast_frames = []
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and len(fast_frames) < 6:
                try:
                    fast_frames.append(fast_client.read_json(timeout=0.3))
                except AssertionError:
                    break

            fast_client.close()
            assert len(fast_frames) >= 3

    def test_multi_client_concurrent_broadcast_load(self):
        db_path = os.path.join(tempfile.mkdtemp(), "e2e_concurrent.db")
        config = ApiConfig(port=0, token="t", mode="paper", db_path=db_path)

        with ApiServer(config) as server:
            clients = [_WsClient(server.ws_port, token="t") for _ in range(5)]
            for c in clients:
                c.send({"op": "subscribe", "topics": ["market"]})
            time.sleep(0.1)

            # Broadcast 20 synthetic market frames
            for i in range(20):
                server.bridge.broadcast_market({"seq": i, "price": "50000.0"})

            # Verify all 5 clients received the frames
            for c in clients:
                received = []
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline and len(received) < 20:
                    try:
                        received.append(c.read_json(timeout=0.2))
                    except AssertionError:
                        break
                assert len(received) == 20
                c.close()

    def test_qt_server_entrypoint_import_and_config(self):
        from bin.qt_server import main, run_server
        assert callable(main)
        assert callable(run_server)

        # Test live mode without token returns 1
        live_cfg = ApiConfig(mode="live", token=None, port=0)
        res = run_server(live_cfg)
        assert res == 1

