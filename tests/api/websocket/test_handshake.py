"""
test_handshake.py — RFC 6455 upgrade validation (v1.6 Step 4).

Pure protocol tests: header parsing, key validation, 101 response bytes,
HTTP error envelopes. No sockets involved.
"""

import base64

from api.websocket.frames import compute_accept_key, WS_GUID
from api.websocket.handshake import (
    WS_ENDPOINT_PATH,
    HandshakeError,
    build_handshake_response,
    build_http_error,
    parse_upgrade_request,
)

VALID_KEY = base64.b64encode(b"0123456789abcdef").decode("ascii")


def _headers(**overrides) -> dict:
    headers = {
        "Upgrade": "websocket",
        "Connection": "Upgrade",
        "Sec-WebSocket-Version": "13",
        "Sec-WebSocket-Key": VALID_KEY,
    }
    headers.update(overrides)
    return headers


class TestParseUpgradeRequest:
    def test_valid_request_returns_key(self):
        assert parse_upgrade_request(_headers()) == VALID_KEY

    def test_headers_are_case_insensitive(self):
        headers = {
            "upgrade": "WebSocket",
            "connection": "keep-alive, upgrade",
            "sec-websocket-version": "13",
            "sec-websocket-key": VALID_KEY,
        }
        assert parse_upgrade_request(headers) == VALID_KEY

    def test_missing_upgrade_header(self):
        headers = _headers()
        headers.pop("Upgrade")
        try:
            parse_upgrade_request(headers)
        except HandshakeError as err:
            assert err.status == 400
            assert err.code == "ERR_BAD_UPGRADE"
        else:
            raise AssertionError("expected HandshakeError")

    def test_wrong_upgrade_value(self):
        try:
            parse_upgrade_request(_headers(Upgrade="h2c"))
        except HandshakeError as err:
            assert err.code == "ERR_BAD_UPGRADE"
        else:
            raise AssertionError("expected HandshakeError")

    def test_connection_header_without_upgrade_token(self):
        try:
            parse_upgrade_request(_headers(Connection="keep-alive"))
        except HandshakeError as err:
            assert err.code == "ERR_BAD_UPGRADE"
        else:
            raise AssertionError("expected HandshakeError")

    def test_missing_connection_header(self):
        headers = _headers()
        headers.pop("Connection")
        try:
            parse_upgrade_request(headers)
        except HandshakeError as err:
            assert err.code == "ERR_BAD_UPGRADE"
        else:
            raise AssertionError("expected HandshakeError")

    def test_wrong_version(self):
        try:
            parse_upgrade_request(_headers(**{"Sec-WebSocket-Version": "8"}))
        except HandshakeError as err:
            assert err.code == "ERR_WS_VERSION"
        else:
            raise AssertionError("expected HandshakeError")

    def test_missing_key(self):
        headers = _headers()
        headers.pop("Sec-WebSocket-Key")
        try:
            parse_upgrade_request(headers)
        except HandshakeError as err:
            assert err.code == "ERR_MISSING_WS_KEY"
        else:
            raise AssertionError("expected HandshakeError")

    def test_key_not_base64(self):
        try:
            parse_upgrade_request(_headers(**{"Sec-WebSocket-Key": "not base64!"}))
        except HandshakeError as err:
            assert err.code == "ERR_BAD_WS_KEY"
        else:
            raise AssertionError("expected HandshakeError")

    def test_key_wrong_decoded_length(self):
        # Valid base64, but decodes to 8 bytes instead of 16.
        short_key = base64.b64encode(b"12345678").decode("ascii")
        try:
            parse_upgrade_request(_headers(**{"Sec-WebSocket-Key": short_key}))
        except HandshakeError as err:
            assert err.code == "ERR_BAD_WS_KEY"
        else:
            raise AssertionError("expected HandshakeError")

    def test_all_rejections_are_400(self):
        for bad in (
            lambda: parse_upgrade_request(_headers(Upgrade="x")),
            lambda: parse_upgrade_request(_headers(**{"Sec-WebSocket-Version": "1"})),
            lambda: parse_upgrade_request(_headers(**{"Sec-WebSocket-Key": ""})),
        ):
            try:
                bad()
            except HandshakeError as err:
                assert err.status == 400
            else:
                raise AssertionError("expected HandshakeError")


class TestHandshakeResponse:
    def test_101_status_and_headers(self):
        response = build_handshake_response(VALID_KEY).decode("ascii")
        lines = response.split("\r\n")
        assert lines[0] == "HTTP/1.1 101 Switching Protocols"
        assert "Upgrade: websocket" in lines
        assert "Connection: Upgrade" in lines

    def test_accept_value_matches_rfc_vector(self):
        # RFC 6455 section 1.3 example.
        accept = compute_accept_key("dGhlIHNhbXBsZSBub25jZQ==")
        assert accept == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="
        assert f"Sec-WebSocket-Accept: {accept}" in (
            build_handshake_response("dGhlIHNhbXBsZSBub25jZQ==").decode("ascii")
        )

    def test_accept_derived_from_guid_concatenation(self):
        import hashlib

        expect = base64.b64encode(
            hashlib.sha1((VALID_KEY + WS_GUID).encode("ascii")).digest()
        ).decode("ascii")
        assert expect in build_handshake_response(VALID_KEY).decode("ascii")

    def test_response_is_ascii_bytes(self):
        assert isinstance(build_handshake_response(VALID_KEY), bytes)

    def test_endpoint_path_is_versioned(self):
        assert WS_ENDPOINT_PATH == "/api/v1/ws"


class TestHttpError:
    def test_error_envelope_shape(self):
        import json

        response = build_http_error(400, "ERR_BAD_UPGRADE", "nope")
        _, _, body = response.partition(b"\r\n\r\n")
        assert json.loads(body) == {
            "ok": False,
            "error": {"code": "ERR_BAD_UPGRADE", "message": "nope"},
        }

    def test_401_uses_unauthorized_reason(self):
        response = build_http_error(401, "ERR_UNAUTHORIZED", "no token")
        assert response.startswith(b"HTTP/1.1 401 Unauthorized\r\n")
        assert b"Content-Type: application/json" in response
        assert b"Connection: close" in response

    def test_404_uses_not_found_reason(self):
        assert build_http_error(404, "ERR_NOT_FOUND", "x").startswith(
            b"HTTP/1.1 404 Not Found\r\n"
        )

    def test_unknown_status_falls_back(self):
        assert build_http_error(599, "X", "y").startswith(b"HTTP/1.1 599 Error\r\n")