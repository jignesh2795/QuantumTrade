"""
api.websocket.handshake — RFC 6455 HTTP upgrade handling (v1.6, plan D.1/I.1-#15).

Pure protocol functions (no sockets, no domain state):
    - parse_upgrade_request(headers): validate Upgrade/Connection/Sec-WebSocket-*
      headers per RFC 6455 section 4.2.1; returns the Sec-WebSocket-Key.
    - build_handshake_response(key): 101 Switching Protocols with the computed
      Sec-WebSocket-Accept (base64(SHA1(key + WS_GUID))).
    - build_http_error(status, code, message): HTTP error body in the same JSON
      envelope as the REST layer (serialization.error_response).

Invalid upgrades raise HandshakeError(status, code, message) — the listener
maps these to the HTTP status directly (bad upgrade -> 400, bad auth -> 401,
unknown path -> 404).
"""

import base64
import binascii
import json
from typing import Mapping

from api.serialization import error_response
from api.websocket.frames import WS_GUID, compute_accept_key

# Single WS endpoint, versioned like the REST base path.
WS_ENDPOINT_PATH = "/api/v1/ws"

_STATUS_REASONS = {
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
}


class HandshakeError(Exception):
    """Upgrade request rejected before the 101 response.

    Args:
        status: HTTP status to respond with (400/401/404/405).
        code:   machine-readable error code (envelope).
        message: human-readable reason (envelope).
    """

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _get_header(headers: Mapping[str, str], name: str) -> str:
    """Case-insensitive header lookup (http.server headers are lowercase)."""
    target = name.lower()
    for key, value in headers.items():
        if str(key).lower() == target:
            return str(value)
    return ""


def parse_upgrade_request(headers: Mapping[str, str]) -> str:
    """
    Validate an RFC 6455 upgrade request (section 4.2.1).

    Returns the Sec-WebSocket-Key on success; raises HandshakeError(400, ...)
    on any invalid/missing header.
    """
    upgrade = _get_header(headers, "Upgrade")
    if "websocket" not in upgrade.lower():
        raise HandshakeError(
            400, "ERR_BAD_UPGRADE", "Upgrade header must include 'websocket'"
        )
    connection = _get_header(headers, "Connection")
    if "upgrade" not in connection.lower():
        raise HandshakeError(
            400, "ERR_BAD_UPGRADE", "Connection header must include 'Upgrade'"
        )
    version = _get_header(headers, "Sec-WebSocket-Version")
    if version != "13":
        raise HandshakeError(
            400, "ERR_WS_VERSION", "Sec-WebSocket-Version must be 13"
        )
    key = _get_header(headers, "Sec-WebSocket-Key")
    if not key:
        raise HandshakeError(
            400, "ERR_MISSING_WS_KEY", "Sec-WebSocket-Key header is required"
        )
    try:
        decoded = base64.b64decode(key, validate=True)
    except (binascii.Error, ValueError):
        decoded = b""
    if len(decoded) != 16:
        raise HandshakeError(
            400, "ERR_BAD_WS_KEY", "Sec-WebSocket-Key must decode to 16 bytes"
        )
    return key


def build_handshake_response(sec_websocket_key: str) -> bytes:
    """101 Switching Protocols response with the computed Accept value."""
    accept = compute_accept_key(sec_websocket_key)
    return (
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {accept}\r\n"
        "\r\n"
    ).encode("ascii")


def build_http_error(status: int, code: str, message: str) -> bytes:
    """HTTP error response body (JSON envelope, Connection: close)."""
    body = json.dumps(error_response(code, message), ensure_ascii=False).encode(
        "utf-8"
    )
    reason = _STATUS_REASONS.get(status, "Error")
    return (
        f"HTTP/1.1 {status} {reason}\r\n"
        "Content-Type: application/json\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n"
        "\r\n"
    ).encode("ascii") + body