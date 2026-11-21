"""
test_server.py — ApiServer lifecycle tests (v1.6 Step 2).

Covers: ephemeral binding, idempotent start/stop, serving real requests,
route inventory, live-mode service wiring without any network contact.
"""

import json
import os
import tempfile
import time
import urllib.error
import urllib.request

from api.config import ApiConfig
from api.server import ApiServer


def _request(port, path, token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


def _config(**overrides) -> ApiConfig:
    kwargs = {
        "port": 0,
        "token": "t",
        "mode": "paper",
        "db_path": os.path.join(tempfile.mkdtemp(), "test_state.db"),
    }
    kwargs.update(overrides)
    return ApiConfig(**kwargs)


class TestServerLifecycle:
    def test_ephemeral_port_binding(self):
        server = ApiServer(_config())
        server.start()
        assert server.port is not None
        assert isinstance(server.port, int)
        assert server.port > 0
        server.stop()

    def test_start_then_stop_then_restart(self):
        server = ApiServer(_config())
        server.start()
        first_port = server.port
        status, _ = _request(first_port, "/health")
        assert status == 200
        server.stop()
        server.start()
        second_port = server.port
        assert second_port != first_port
        status, _ = _request(second_port, "/health")
        assert status == 200
        server.stop()

    def test_stop_is_idempotent(self):
        server = ApiServer(_config())
        server.start()
        server.stop()
        server.stop()
        assert server.port is None

    def test_stop_after_never_started(self):
        server = ApiServer(_config())
        server.stop()
        assert server.port is None

    def test_start_is_idempotent(self):
        server = ApiServer(_config())
        server.start()
        server.start()
        status, _ = _request(server.port, "/health")
        assert status == 200
        server.stop()

    def test_server_binds_configured_host(self):
        server = ApiServer(_config(host="127.0.0.1"))
        server.start()
        status, _ = _request(server.port, "/health")
        assert status == 200
        server.stop()

    def test_urls_lists_routes(self):
        server = ApiServer(_config())
        urls = server.urls()
        assert "GET /health" in urls
        assert "GET /api/v1/status" in urls
        assert "GET /api/v1/wallet" in urls
        assert "GET /api/v1/events" in urls
        server.stop()

    def test_context_exposes_service_and_arm(self):
        server = ApiServer(_config())
        assert server.ctx.service is server.service
        assert server.ctx.arm is server.arm
        assert server.ctx.config.mode == "paper"
        server.stop()


class TestWebSocketWiring:
    def test_ws_server_starts_with_apiserver(self):
        server = ApiServer(_config())
        server.start()
        assert server.ws_port is not None
        assert server.ws_port > 0
        assert server.ws_url().startswith("ws://127.0.0.1:")
        server.stop()
        assert server.ws_port is None

    def test_rest_and_ws_coexist(self):
        server = ApiServer(_config())
        server.start()
        status, _ = _request(server.port, "/health")
        assert status == 200
        assert server.ws.active_connections == 0
        server.stop()

    def test_ws_port_follows_configured_port_when_unset(self):
        config = _config(port=0)  # ephemeral REST -> ephemeral WS
        server = ApiServer(config)
        server.start()
        assert server.ws_port > 0
        server.stop()

    def test_stop_closes_ws_connections(self):
        import base64
        import socket

        server = ApiServer(_config())
        server.start()
        sock = socket.create_connection(("127.0.0.1", server.ws_port), timeout=5)
        key = base64.b64encode(b"0123456789abcdef").decode("ascii")
        request = (
            "GET /api/v1/ws HTTP/1.1\r\n"
            "Host: 127.0.0.1\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Authorization: Bearer t\r\n"
            "\r\n"
        )
        sock.sendall(request.encode("ascii"))
        sock.settimeout(5)
        data = b""
        while b"\r\n\r\n" not in data:
            data += sock.recv(4096)
        assert data.startswith(b"HTTP/1.1 101 Switching Protocols")
        # The 101 is written before the server thread registers the
        # connection — under load the assert below could race ahead.
        deadline = time.monotonic() + 5
        while server.ws.active_connections == 0 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert server.ws.active_connections == 1
        server.stop()
        assert server.ws.active_connections == 0
        sock.close()


class TestLiveModeWiring:
    def test_live_mode_requires_credentials(self):
        saved = (os.environ.get("BINANCE_API_KEY"), os.environ.get("BINANCE_API_SECRET"))
        try:
            os.environ.pop("BINANCE_API_KEY", None)
            os.environ.pop("BINANCE_API_SECRET", None)
            raised = False
            try:
                ApiServer(_config(mode="live"))
            except ValueError:
                raised = True
            assert raised
        finally:
            if saved[0]:
                os.environ["BINANCE_API_KEY"] = saved[0]
            else:
                os.environ.pop("BINANCE_API_KEY", None)
            if saved[1]:
                os.environ["BINANCE_API_SECRET"] = saved[1]
            else:
                os.environ.pop("BINANCE_API_SECRET", None)

    def test_live_mode_builds_live_broker_without_network(self):
        saved = (os.environ.get("BINANCE_API_KEY"), os.environ.get("BINANCE_API_SECRET"))
        os.environ["BINANCE_API_KEY"] = "k"
        os.environ["BINANCE_API_SECRET"] = "s"
        server = None
        try:
            server = ApiServer(_config(mode="live"))
            assert server.service.mode == "live"
            assert server.service.broker.__class__.__name__ == "LiveBrokerAdapter"
            assert server.service.is_running is False
            server.start()
            status, _ = _request(server.port, "/health")
            assert status == 200
        finally:
            if server is not None:
                server.stop()
            if saved[0]:
                os.environ["BINANCE_API_KEY"] = saved[0]
            else:
                os.environ.pop("BINANCE_API_KEY", None)
            if saved[1]:
                os.environ["BINANCE_API_SECRET"] = saved[1]
            else:
                os.environ.pop("BINANCE_API_SECRET", None)