"""
test_manager.py — ConnectionManager registry/fan-out tests (v1.6 Step 3).

Uses unstarted Connections with a recording send() seam (subclass spy), so
delivery is verified without threads. Concurrency test uses real threads.
"""

import socket
import threading

from api.websocket.connection import Connection
from api.websocket.manager import ConnectionManager


class _SpyConnection(Connection):
    """Records (topic, payload) instead of enqueueing."""

    def __init__(self):
        super().__init__(socket.socketpair()[0], max_queue=100)
        self.recorded = []

    def send(self, topic, payload) -> bool:
        if self._closed or self._closing:
            return False
        self.recorded.append((topic, payload))
        return True

    def _teardown(self):
        self._close_socket()
        self._closed = True


def _make_manager() -> tuple[ConnectionManager, list[_SpyConnection]]:
    manager = ConnectionManager()
    conns = [_SpyConnection() for _ in range(3)]
    for conn in conns:
        manager.register(conn)
    return manager, conns


def _teardown(conns):
    for conn in conns:
        conn._teardown()


class TestRegistry:
    def test_register_returns_unique_incrementing_ids(self):
        manager, conns = _make_manager()
        try:
            ids = manager.connection_ids()
            assert len(ids) == 3
            assert ids == sorted(ids)
            assert len(set(ids)) == 3
        finally:
            _teardown(conns)

    def test_get_returns_registered_connection(self):
        manager, conns = _make_manager()
        try:
            conn_id = manager.connection_ids()[0]
            assert manager.get(conn_id) is conns[0]
        finally:
            _teardown(conns)

    def test_unregister_removes_connection(self):
        manager, conns = _make_manager()
        try:
            conn_id = manager.connection_ids()[0]
            manager.unregister(conn_id)
            assert manager.get(conn_id) is None
            assert manager.active_connections == 2
            manager.unregister(conn_id)  # idempotent
        finally:
            _teardown(conns)

    def test_active_connections_count(self):
        manager, conns = _make_manager()
        try:
            assert manager.active_connections == 3
        finally:
            _teardown(conns)

    def test_unregister_unknown_id_is_noop(self):
        manager, conns = _make_manager()
        try:
            manager.unregister(999)
            assert manager.active_connections == 3
        finally:
            _teardown(conns)


class TestSubscriptions:
    def test_subscribe_and_unsubscribe(self):
        manager, conns = _make_manager()
        try:
            conn_id = manager.connection_ids()[0]
            assert manager.subscribe(conn_id, "wallet") is True
            assert conns[0].has_topic("wallet")
            assert manager.unsubscribe(conn_id, "wallet") is True
            assert not conns[0].has_topic("wallet")
            assert manager.unsubscribe(conn_id, "wallet") is False
        finally:
            _teardown(conns)

    def test_subscribe_unknown_conn_returns_false(self):
        manager, conns = _make_manager()
        try:
            assert manager.subscribe(999, "wallet") is False
            assert manager.unsubscribe(999, "wallet") is False
        finally:
            _teardown(conns)

    def test_topics_are_per_connection(self):
        manager, conns = _make_manager()
        try:
            ids = manager.connection_ids()
            manager.subscribe(ids[0], "wallet")
            manager.subscribe(ids[1], "orders")
            assert conns[0].topics == {"wallet"}
            assert conns[1].topics == {"orders"}
            assert conns[2].topics == set()
        finally:
            _teardown(conns)


class TestBroadcast:
    def test_fan_out_only_to_subscribers(self):
        manager, conns = _make_manager()
        try:
            ids = manager.connection_ids()
            manager.subscribe(ids[0], "wallet")
            manager.subscribe(ids[2], "wallet")
            manager.subscribe(ids[1], "orders")
            sent = manager.broadcast("wallet", {"balance": "14.0"})
            assert sent == 2
            assert conns[0].recorded == [("wallet", {"balance": "14.0"})]
            assert conns[1].recorded == []  # on orders only
            assert conns[2].recorded == [("wallet", {"balance": "14.0"})]
        finally:
            _teardown(conns)

    def test_broadcast_skips_unsubscribed_and_unregistered(self):
        manager, conns = _make_manager()
        try:
            ids = manager.connection_ids()
            manager.unregister(ids[2])
            manager.subscribe(ids[0], "wallet")
            sent = manager.broadcast("wallet", 1)
            assert sent == 1
            assert len(conns[0].recorded) == 1
        finally:
            _teardown(conns)

    def test_broadcast_empty_topic_noop(self):
        manager, conns = _make_manager()
        try:
            sent = manager.broadcast("nobody", 1)
            assert sent == 0
        finally:
            _teardown(conns)

    def test_send_sync_replay_delivers_in_order(self):
        manager, conns = _make_manager()
        try:
            conn_id = manager.connection_ids()[0]
            events = [
                {"topic": "wallet", "payload": {"balance": "13.9"}},
                {"topic": "orders", "payload": {"id": "o1"}},
                {"topic": "trades", "payload": {"id": "t1"}},
            ]
            sent = manager.send_sync_replay(conn_id, events)
            assert sent == 3
            assert conns[0].recorded == [
                ("wallet", {"balance": "13.9"}),
                ("orders", {"id": "o1"}),
                ("trades", {"id": "t1"}),
            ]
        finally:
            _teardown(conns)

    def test_send_sync_replay_unknown_conn_returns_zero(self):
        manager, conns = _make_manager()
        try:
            assert manager.send_sync_replay(999, [{"topic": "t"}]) == 0
        finally:
            _teardown(conns)


class TestConcurrency:
    def test_concurrent_broadcast_no_loss(self):
        manager, conns = _make_manager()
        try:
            ids = manager.connection_ids()
            for conn_id in ids:
                manager.subscribe(conn_id, "wallet")
            errors = []

            def worker(tag):
                try:
                    for i in range(50):
                        manager.broadcast("wallet", {"tag": tag, "i": i})
                except Exception as err:  # noqa: BLE001
                    errors.append(err)

            threads = [threading.Thread(target=worker, args=(t,)) for t in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=5)
            assert not errors
            for conn in conns:
                assert len(conn.recorded) == 200
                tags = {p["tag"] for _, p in conn.recorded}
                assert tags == {0, 1, 2, 3}
        finally:
            _teardown(conns)

    def test_concurrent_register_unregister_broadcast_no_crash(self):
        manager, conns = _make_manager()
        errors = []
        try:
            stop = threading.Event()

            def registrar():
                scratch = []
                try:
                    while not stop.is_set():
                        conn = _SpyConnection()
                        scratch.append(manager.register(conn))
                        for conn_id in scratch:
                            manager.unregister(conn_id)
                except Exception as err:  # noqa: BLE001
                    errors.append(err)

            def broadcaster():
                try:
                    for _ in range(200):
                        manager.broadcast("wallet", 1)
                except Exception as err:  # noqa: BLE001
                    errors.append(err)

            reg = threading.Thread(target=registrar)
            bcast = threading.Thread(target=broadcaster)
            reg.start()
            bcast.start()
            bcast.join(timeout=5)
            stop.set()
            reg.join(timeout=5)
            assert not errors
        finally:
            _teardown(conns)