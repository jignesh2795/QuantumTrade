"""
api.websocket.frames — RFC 6455 wire primitives (v1.6, plan D.1/I.1-#11).

Pure, dependency-free functions (stdlib struct/base64/hashlib/os only):

    - compute_accept_key():   Sec-WebSocket-Accept value for the handshake
    - encode_frame():         server->client frames (unmasked) / client frames (masked)
    - decode_frame():         parse one frame from a byte reader
    - encode_close()/parse_close_payload(): close-frame helpers

Policy (plan D.1):
    - client frames MUST be masked; server frames MUST NOT be
    - no fragmentation support (FIN=0 and CONT opcode -> 1002 protocol error)
    - control frames (close/ping/pong) max 125 bytes
    - max payload 64 KiB (MAX_FRAME_PAYLOAD) -> 1009 oversize
    - RSV bits / unknown opcodes -> 1002

decode_frame(reader) reads from any object exposing read(n) that returns
exactly n bytes (socket.makefile("rb"), io.BytesIO, test readers). A clean
end-of-stream before a full frame raises EOFError.
"""

import base64
import hashlib
import os
import struct
from typing import Optional, Tuple

# RFC 6455 handshake GUID (section 4.2.2)
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

# Frame policy (plan D.1)
MAX_FRAME_PAYLOAD = 64 * 1024          # 65536 bytes
MAX_CONTROL_PAYLOAD = 125              # RFC 6455 section 5.5

# Opcodes (RFC 6455 section 5.2)
OP_CONT = 0x0
OP_TEXT = 0x1
OP_BINARY = 0x2
OP_CLOSE = 0x8
OP_PING = 0x9
OP_PONG = 0xA

_VALID_OPCODES = frozenset({OP_TEXT, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG})
_CONTROL_OPCODES = frozenset({OP_CLOSE, OP_PING, OP_PONG})


class FrameError(Exception):
    """Malformed/oversized frame. `code` is the WebSocket close code (plan D.6)."""

    def __init__(self, code: int, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


def compute_accept_key(sec_websocket_key: str) -> str:
    """Sec-WebSocket-Accept = base64(SHA1(key + GUID)) (RFC 6455 section 4.2.2)."""
    digest = hashlib.sha1(
        (str(sec_websocket_key) + WS_GUID).encode("ascii")
    ).digest()
    return base64.b64encode(digest).decode("ascii")


def encode_frame(
    opcode: int,
    payload: bytes = b"",
    *,
    mask: bool = False,
    mask_key: Optional[bytes] = None,
    fin: bool = True,
    rsv: int = 0,
) -> bytes:
    """
    Encode one WebSocket frame.

    Client->server frames MUST pass mask=True (mask_key injectable for tests;
    a random 4-byte key is used otherwise). Server frames stay unmasked.
    """
    payload = bytes(payload)
    if opcode not in _VALID_OPCODES:
        raise ValueError(f"invalid opcode {opcode}")
    if opcode in _CONTROL_OPCODES and len(payload) > MAX_CONTROL_PAYLOAD:
        raise ValueError("control frame payload exceeds 125 bytes")

    first = (0x80 if fin else 0) | ((rsv & 0x7) << 4) | opcode
    mask_bit = 0x80 if mask else 0
    length = len(payload)

    if length < 126:
        header = struct.pack("!BB", first, mask_bit | length)
    elif length <= 0xFFFF:
        header = struct.pack("!BBH", first, mask_bit | 126, length)
    else:
        header = struct.pack("!BBQ", first, mask_bit | 127, length)

    if not mask:
        return header + payload

    key = mask_key or os.urandom(4)
    masked = bytes(b ^ key[i % 4] for i, b in enumerate(payload))
    return header + key + masked


def decode_frame(reader, *, require_masked: bool = True) -> Tuple[int, bytes]:
    """
    Read and decode exactly one frame from `reader`.

    Args:
        reader: object with read(n) returning exactly n bytes; raises EOFError
                on clean end-of-stream.
        require_masked: True when reading client->server frames (mask required);
                        False when reading server->client frames (mask forbidden).

    Returns:
        (opcode, payload)

    Raises:
        EOFError: stream ended before a complete frame
        FrameError: protocol violation (code 1002) or oversize (code 1009)
    """
    first = _read_exact(reader, 1)[0]
    second = _read_exact(reader, 1)[0]

    fin = bool(first & 0x80)
    rsv = (first >> 4) & 0x7
    opcode = first & 0x0F
    masked = bool(second & 0x80)
    length7 = second & 0x7F

    if rsv:
        raise FrameError(1002, f"RSV bits set (rsv={rsv})")
    if opcode not in _VALID_OPCODES:
        raise FrameError(1002, f"invalid opcode 0x{opcode:x}")
    if opcode == OP_CONT or not fin:
        raise FrameError(1002, "fragmented frames are not supported")
    if opcode in _CONTROL_OPCODES and length7 > MAX_CONTROL_PAYLOAD:
        raise FrameError(1002, f"control frame payload exceeds {MAX_CONTROL_PAYLOAD} bytes")

    if require_masked and not masked:
        raise FrameError(1002, "client frame is not masked")
    if not require_masked and masked:
        raise FrameError(1002, "server frame must not be masked")

    if length7 == 126:
        length = struct.unpack("!H", _read_exact(reader, 2))[0]
    elif length7 == 127:
        length = struct.unpack("!Q", _read_exact(reader, 8))[0]
    else:
        length = length7

    if length > MAX_FRAME_PAYLOAD:
        raise FrameError(1009, f"frame payload {length} exceeds {MAX_FRAME_PAYLOAD}")

    if masked:
        # Wire order: header | 4-byte mask key | masked payload (RFC 6455 5.3).
        key = _read_exact(reader, 4)
        raw = _read_exact(reader, length)
        payload = bytes(b ^ key[i % 4] for i, b in enumerate(raw))
    else:
        payload = _read_exact(reader, length)
    return opcode, payload


def encode_close(code: Optional[int] = None, reason: str = "") -> bytes:
    """
    Encode a close frame. Reason is UTF-8, truncated to the 123-byte limit.
    `code` defaults to 1000 (normal closure).
    """
    if code is None:
        code = 1000
    reason_bytes = str(reason).encode("utf-8")[:123]
    return encode_frame(OP_CLOSE, struct.pack("!H", int(code)) + reason_bytes)


def parse_close_payload(payload: bytes) -> Tuple[Optional[int], str]:
    """
    Decode a close-frame payload.

    Returns:
        (code, reason) — code is None for an empty payload (RFC 1005 semantics).

    Raises:
        FrameError(1002): 1-byte payload or invalid close code
    """
    if not payload:
        return None, ""
    if len(payload) == 1:
        raise FrameError(1002, "close frame with 1-byte payload")
    code = struct.unpack("!H", payload[:2])[0]
    if not (1000 <= code <= 4999):
        raise FrameError(1002, f"invalid close code {code}")
    return code, payload[2:].decode("utf-8", "replace")


def _read_exact(reader, n: int) -> bytes:
    """Read exactly n bytes; EOFError when the stream ends early."""
    if n == 0:
        return b""
    data = reader.read(n)
    if len(data) < n:
        raise EOFError(f"stream ended mid-frame: need {n} bytes, got {len(data)}")
    return data
