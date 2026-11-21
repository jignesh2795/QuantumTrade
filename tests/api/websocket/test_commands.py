"""
test_commands.py — control protocol handler (v1.6 Step 4, plan D.1/D.4).

Drives CommandHandler.handle() with spy connections (no sockets): topic
subscribe/unsubscribe, unknown-topic/unknown-op error frames, ping->pong,
sync replay ordering + sync_complete, malformed frames.
"""

import json
import socket

from api.websocket.commands import CommandHandler, TOPICS, event_topic
from api.websocket.connection import Connection
from api.websocket.frames import OP_BINARY, OP_TEXT
from api.websocket.manager import ConnectionManager


class _SpyConnection(Connection):
    def __init__(self):
        super().__init__(socket.socketpair()[0], max_queue=100)
        self.recorded = []

    def send(self, topic, payload) -> bool:
        if self._closed or self._closing:
            return False
        self.recorded.append(("frame", {"topic": topic, "payload": payload}))
        return True

    def send_control(self, payload) -> bool:
        if self._closed or self._closing:
            return False
        self.recorded.append(("control", payload))
        return True

    def _teardown(self):
        self._close_socket()
        self._closed = True


def _setup(event_rows=None):
    manager = ConnectionManager()
    conn = _SpyConnection()
    conn_id = manager.register(conn)
    handler = CommandHandler(manager, event_reader=lambda s, l: event_rows or [])
    return handler, conn, conn_id


def _text(payload: dict) -> bytes:
    return json.dumps(payload).encode("utf-8")


class TestSubscribe:
    def test_subscribe_adds_topics(self):
        handler, conn, conn_id = _setup()
        handler.handle(conn_id, OP_TEXT, _text({"op": "subscribe", "topics": ["wallet", "orders"]}))
        assert conn.topics == {"wallet", "orders"}
        assert conn.recorded == []

    def test_subscribe_unknown_topic_sends_error_frame_not_close(self):
        handler, conn, conn_id = _setup()
        handler.handle(conn_id, OP_TEXT, _text({"op": "subscribe", "topics": ["nope"]}))
        assert conn.topics == set()
        assert conn.recorded == [
            ("control", {
                "op": "error", "code": "ERR_UNKNOWN_TOPIC",
                "message": "unknown topic 'nope'", "details": {"topic": "nope"},
            })
        ]

    def test_subscribe_mixed_known_and_unknown(self):
        handler, conn, conn_id = _setup()
        handler.handle(conn_id, OP_TEXT, _text({"op": "subscribe", "topics": ["wallet", "nope"]}))
        assert conn.topics == {"wallet"}
        assert conn.recorded[0][1]["code"] == "ERR_UNKNOWN_TOPIC"

    def test_subscribe_topics_must_be_list_of_strings(self):
        for bad in ("wallet", [1, 2], [None], 7):
            handler, conn, conn_id = _setup()
            handler.handle(conn_id, OP_TEXT, _text({"op": "subscribe", "topics": bad}))
            assert conn.topics == set()
            assert conn.recorded[0][1]["code"] == "ERR_BAD_TOPICS"

    def test_all_plan_topics_are_registered(self):
        assert TOPICS == {
            "market", "status", "wallet", "positions",
            "orders", "trades", "safety", "session",
        }


class TestUnsubscribe:
    def test_unsubscribe_removes_topic(self):
        handler, conn, conn_id = _setup()
        handler.handle(conn_id, OP_TEXT, _text({"op": "subscribe", "topics": ["wallet"]}))
        handler.handle(conn_id, OP_TEXT, _text({"op": "unsubscribe", "topics": ["wallet"]}))
        assert conn.topics == set()

    def test_unsubscribe_unknown_topic_is_silent(self):
        handler, conn, conn_id = _setup()
        handler.handle(conn_id, OP_TEXT, _text({"op": "unsubscribe", "topics": ["nope"]}))
        assert conn.recorded == []

    def test_unsubscribe_bad_shape_sends_error(self):
        handler, conn, conn_id = _setup()
        handler.handle(conn_id, OP_TEXT, _text({"op": "unsubscribe", "topics": "wallet"}))
        assert conn.recorded[0][1]["code"] == "ERR_BAD_TOPICS"


class TestPing:
    def test_ping_gets_pong(self):
        handler, conn, conn_id = _setup()
        handler.handle(conn_id, OP_TEXT, _text({"op": "ping"}))
        assert conn.recorded == [("control", {"op": "pong"})]


class TestUnknownOpAndMalformed:
    def test_unknown_op_sends_error_frame(self):
        handler, conn, conn_id = _setup()
        handler.handle(conn_id, OP_TEXT, _text({"op": "launch-missiles"}))
        assert conn.recorded[0][1]["code"] == "ERR_UNKNOWN_OP"

    def test_missing_op_field(self):
        handler, conn, conn_id = _setup()
        handler.handle(conn_id, OP_TEXT, _text({"topic": "wallet"}))
        assert conn.recorded[0][1]["code"] == "ERR_UNKNOWN_OP"

    def test_bad_json_sends_error_frame(self):
        handler, conn, conn_id = _setup()
        handler.handle(conn_id, OP_TEXT, b"{not json")
        assert conn.recorded[0][1]["code"] == "ERR_BAD_JSON"

    def test_non_object_json(self):
        handler, conn, conn_id = _setup()
        handler.handle(conn_id, OP_TEXT, b"[1,2,3]")
        assert conn.recorded[0][1]["code"] == "ERR_BAD_JSON"

    def test_binary_frames_rejected(self):
        handler, conn, conn_id = _setup()
        handler.handle(conn_id, OP_BINARY, b"\x00\x01")
        assert conn.recorded[0][1]["code"] == "ERR_UNSUPPORTED"

    def test_unknown_connection_is_ignored(self):
        handler, conn, _ = _setup()
        handler.handle(9999, OP_TEXT, _text({"op": "ping"}))
        assert conn.recorded == []


class TestSync:
    def test_replay_in_order_then_sync_complete(self):
        rows = [
            {"id": 11, "type": "WalletCredited", "timestamp": "t1", "metadata": {}},
            {"id": 12, "type": "OrderFilled", "timestamp": "t2", "metadata": {}},
            {"id": 13, "type": "SomethingElse", "timestamp": "t3", "metadata": {}},
        ]
        handler, conn, conn_id = _setup(event_rows=rows)
        handler.handle(conn_id, OP_TEXT, _text({"op": "sync", "since_event_id": 10}))
        topics = [r[1]["topic"] for r in conn.recorded if r[0] == "frame"]
        assert topics == ["wallet", "orders", "events"]
        frames = [r[1]["payload"] for r in conn.recorded if r[0] == "frame"]
        assert [f["id"] for f in frames] == [11, 12, 13]
        assert conn.recorded[-1] == ("control", {"op": "sync_complete", "missed": 3})

    def test_sync_zero_missed(self):
        handler, conn, conn_id = _setup(event_rows=[])
        handler.handle(conn_id, OP_TEXT, _text({"op": "sync", "since_event_id": 5}))
        assert conn.recorded == [("control", {"op": "sync_complete", "missed": 0})]

    def test_sync_bad_since_id(self):
        for bad in ("10", -1, 1.5, None, True, {}):
            handler, conn, conn_id = _setup()
            handler.handle(conn_id, OP_TEXT, _text({"op": "sync", "since_event_id": bad}))
            assert conn.recorded[0][1]["code"] == "ERR_BAD_SYNC", bad

    def test_sync_without_reader_sends_error(self):
        manager = ConnectionManager()
        conn = _SpyConnection()
        conn_id = manager.register(conn)
        handler = CommandHandler(manager)  # no event_reader
        handler.handle(conn_id, OP_TEXT, _text({"op": "sync", "since_event_id": 0}))
        assert conn.recorded[0][1]["code"] == "ERR_UNKNOWN_OP"

    def test_reader_exception_becomes_error_frame(self):
        def boom(since, limit):
            raise OSError("disk on fire")

        manager = ConnectionManager()
        conn = _SpyConnection()
        conn_id = manager.register(conn)
        handler = CommandHandler(manager, event_reader=boom)
        handler.handle(conn_id, OP_TEXT, _text({"op": "sync", "since_event_id": 0}))
        assert conn.recorded[0][1]["code"] == "ERR_SYNC_FAILED"


class TestEventTopic:
    def test_known_event_types_map_to_plan_topics(self):
        assert event_topic("OrderFilled") == "orders"
        assert event_topic("TradeFeeCharged") == "trades"
        assert event_topic("WalletCredited") == "wallet"
        assert event_topic("PositionClosed") == "positions"

    def test_unknown_event_types_default_to_events(self):
        assert event_topic("StrategyKilled") == "events"