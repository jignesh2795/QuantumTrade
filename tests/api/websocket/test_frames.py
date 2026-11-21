"""
test_frames.py — RFC 6455 wire-primitive tests (v1.6 Step 3).

Covers the handshake accept vector, length-encoding boundaries (125/126/
65535/65536), masking rules in both directions, protocol-error codes (1002),
oversize (1009), fragment rejection, EOF handling, and close-payload helpers.
"""

import io

from api.websocket.frames import (
    OP_BINARY,
    OP_CLOSE,
    OP_CONT,
    OP_PING,
    OP_PONG,
    OP_TEXT,
    MAX_FRAME_PAYLOAD,
    FrameError,
    compute_accept_key,
    decode_frame,
    encode_close,
    encode_frame,
    parse_close_payload,
)


def _decode(data: bytes, require_masked: bool = True):
    return decode_frame(io.BytesIO(data), require_masked=require_masked)


def _frame(first: int, second: int, rest: bytes = b"") -> bytes:
    return bytes([first, second]) + rest


class TestHandshakeAccept:
    def test_rfc6455_accept_vector(self):
        # Official RFC 6455 section 1.3 example.
        assert compute_accept_key("dGhlIHNhbXBsZSBub25jZQ==") == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="

    def test_different_keys_give_different_accepts(self):
        a = compute_accept_key("dGhlIHNhbXBsZSBub25jZQ==")
        b = compute_accept_key("b25jZQ==")
        assert a != b

    def test_accept_value_is_base64(self):
        value = compute_accept_key("dGhlIHNhbXBsZSBub25jZQ==")
        assert len(value) == 28  # 20-byte SHA1 -> base64


class TestEncodeDecodeRoundTrip:
    def test_text_roundtrip(self):
        opcode, payload = _decode(encode_frame(OP_TEXT, b"hello"), require_masked=False)
        assert (opcode, payload) == (OP_TEXT, b"hello")

    def test_binary_roundtrip(self):
        data = bytes(range(256))
        opcode, payload = _decode(encode_frame(OP_BINARY, data), require_masked=False)
        assert (opcode, payload) == (OP_BINARY, data)

    def test_empty_payload_roundtrip(self):
        opcode, payload = _decode(encode_frame(OP_TEXT), require_masked=False)
        assert (opcode, payload) == (OP_TEXT, b"")

    def test_ping_and_pong_roundtrip(self):
        opcode, payload = _decode(encode_frame(OP_PING, b"abc"), require_masked=False)
        assert (opcode, payload) == (OP_PING, b"abc")
        opcode, payload = _decode(encode_frame(OP_PONG, b""), require_masked=False)
        assert (opcode, payload) == (OP_PONG, b"")

    def test_control_frame_over_125_rejected_by_encoder(self):
        try:
            encode_frame(OP_PING, b"x" * 126)
        except ValueError:
            return
        assert False, "encode_frame must reject control frames > 125 bytes"

    def test_masked_roundtrip_with_fixed_key(self):
        key = b"\x01\x02\x03\x04"
        data = b"masked payload 123456789"
        opcode, payload = _decode(
            encode_frame(OP_TEXT, data, mask=True, mask_key=key), require_masked=True
        )
        assert (opcode, payload) == (OP_TEXT, data)

    def test_server_frames_decode_unmasked(self):
        opcode, payload = _decode(
            encode_frame(OP_TEXT, b"server says hi"), require_masked=False
        )
        assert (opcode, payload) == (OP_TEXT, b"server says hi")


class TestLengthEncoding:
    def test_boundary_125_uses_7bit_length(self):
        raw = encode_frame(OP_TEXT, b"x" * 125)
        assert raw[1] & 0x7F == 125

    def test_boundary_126_uses_16bit_length(self):
        raw = encode_frame(OP_TEXT, b"x" * 126)
        assert raw[1] & 0x7F == 126
        assert raw[2:4] == (126).to_bytes(2, "big")

    def test_65535_uses_16bit_length(self):
        raw = encode_frame(OP_TEXT, b"x" * 65535)
        assert raw[1] & 0x7F == 126
        assert raw[2:4] == (65535).to_bytes(2, "big")

    def test_65536_uses_64bit_length(self):
        raw = encode_frame(OP_TEXT, b"x" * 65536)
        assert raw[1] & 0x7F == 127
        assert raw[2:10] == (65536).to_bytes(8, "big")

    def test_roundtrip_at_all_length_forms(self):
        for size in (0, 1, 125, 126, 65535, 65536, MAX_FRAME_PAYLOAD):
            opcode, payload = _decode(encode_frame(OP_BINARY, b"x" * size), require_masked=False)
            assert len(payload) == size, size

    def test_mask_key_is_four_bytes(self):
        raw = encode_frame(OP_TEXT, b"abcd", mask=True, mask_key=b"WXYZ")
        assert raw[2:6] == b"WXYZ"


class TestFrameValidation:
    def test_unmasked_client_frame_rejected(self):
        raw = _frame(0x81, 0x01, b"x")  # text, unmasked
        try:
            _decode(raw, require_masked=True)
        except FrameError as err:
            assert err.code == 1002
            return
        assert False, "unmasked client frame must be rejected"

    def test_masked_server_frame_rejected(self):
        raw = _frame(0x81, 0x80 | 0x01, b"abcdx")  # text, masked bit set
        try:
            _decode(raw, require_masked=False)
        except FrameError as err:
            assert err.code == 1002
            return
        assert False, "masked server frame must be rejected"

    def test_rsv_bits_rejected(self):
        raw = _frame(0x81 | 0x40, 0x80 | 0x01, b"abcdx")  # RSV1 set
        try:
            _decode(raw, require_masked=True)
        except FrameError as err:
            assert err.code == 1002
            return
        assert False, "RSV bits must be rejected"

    def test_invalid_opcode_rejected(self):
        raw = _frame(0x80 | 0x3, 0x80 | 0x00, b"abcd")  # opcode 0x3
        try:
            _decode(raw, require_masked=True)
        except FrameError as err:
            assert err.code == 1002
            return
        assert False, "invalid opcode must be rejected"

    def test_fragmented_frame_rejected(self):
        raw = _frame(0x01, 0x80 | 0x03, b"abcdabc")  # FIN=0, opcode text
        try:
            _decode(raw, require_masked=True)
        except FrameError as err:
            assert err.code == 1002
            return
        assert False, "fragmented frames must be rejected"

    def test_continuation_opcode_rejected(self):
        raw = _frame(0x80 | OP_CONT, 0x80 | 0x00, b"abcd")  # CONT opcode
        try:
            _decode(raw, require_masked=True)
        except FrameError as err:
            assert err.code == 1002
            return
        assert False, "continuation frames must be rejected"

    def test_oversize_frame_rejected_1009(self):
        # Declared length 65537 > MAX_FRAME_PAYLOAD, masked with a key.
        header = _frame(0x81, 0x80 | 127, (65537).to_bytes(8, "big") + b"abcd")
        try:
            _decode(header, require_masked=True)
        except FrameError as err:
            assert err.code == 1009
            return
        assert False, "oversize frames must be rejected"

    def test_eof_mid_frame_raises_eof_error(self):
        try:
            _decode(b"\x81", require_masked=True)
        except EOFError:
            return
        assert False, "short stream must raise EOFError"

    def test_eof_on_empty_stream(self):
        try:
            _decode(b"", require_masked=True)
        except EOFError:
            return
        assert False, "empty stream must raise EOFError"


class TestClosePayload:
    def test_close_roundtrip(self):
        raw = encode_close(1000, "bye")
        opcode, payload = _decode(raw, require_masked=False)
        assert opcode == OP_CLOSE
        assert parse_close_payload(payload) == (1000, "bye")

    def test_close_defaults_to_1000(self):
        opcode, payload = _decode(encode_close(), require_masked=False)
        assert parse_close_payload(payload) == (1000, "")

    def test_empty_close_payload_means_no_status(self):
        assert parse_close_payload(b"") == (None, "")

    def test_reason_truncated_to_123_bytes(self):
        raw = encode_close(1000, "x" * 500)
        _, payload = _decode(raw, require_masked=False)
        _, reason = parse_close_payload(payload)
        assert len(reason.encode("utf-8")) == 123

    def test_one_byte_payload_rejected(self):
        try:
            parse_close_payload(b"\x03")
        except FrameError as err:
            assert err.code == 1002
            return
        assert False, "1-byte close payload must be rejected"

    def test_invalid_close_code_rejected(self):
        try:
            parse_close_payload(b"\x03\xe8")  # 1000 is valid; use 999
        except FrameError:
            pass
        try:
            parse_close_payload((999).to_bytes(2, "big"))
        except FrameError as err:
            assert err.code == 1002
            return
        assert False, "invalid close code must be rejected"