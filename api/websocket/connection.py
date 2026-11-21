"""
api.websocket.connection — one WebSocket connection (v1.6, plan D.2/I.1-#12).

Per-connection responsibilities:
    - outbox: bounded queue.Queue(maxsize) + ONE writer thread (daemon);
      all socket writes happen in the writer thread — never in readers.
    - backpressure: on overflow drop the oldest frame and enqueue a
      {"op":"dropped","count":N,"topic":...} marker (plan D.2) so the client
      knows it missed data. Control frames (pong/close) share the queue but
      the first overflow of a burst reserves a slot for the marker.
    - heartbeat: writer sends ping every `heartbeat_seconds`; a missing pong
      for 2 intervals closes with 1008 (plan D.6).
    - close handling: client close is echoed (same code); stop() sends 1001;
      malformed client frames -> close 1002; oversize -> 1009 (via FrameError).

feed_inbox() reads one client frame and reacts (ping->pong, close->echo,
text/binary -> on_message callback). It is called by the owner (ws_server
reader thread, later step) or directly by tests.

This module is pure transport: it never touches orders, events, or domain
state (Step 3 boundary).
"""

import json
import queue
import socket
import threading
import time
from typing import Callable, Optional, Set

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
    parse_close_payload,
)

# Writer idle poll (also the heartbeat granularity floor).
_WRITER_POLL_SECONDS = 0.1


class _RecvReader:
    """Raw-socket reader with exact-length read() for decode_frame.

    A makefile is not used: on Windows a timed-out makefile read poisons the
    object ('cannot read from timed out object'). Raw recv with socket.timeout
    polling stays healthy between polls.
    """

    def __init__(self, sock: socket.socket) -> None:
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

    def close(self) -> None:
        self._buf = b""


class Connection:
    """A single WebSocket connection with a bounded outbox and writer thread."""

    def __init__(
        self,
        sock,
        *,
        heartbeat_seconds: Optional[float] = None,
        max_queue: int = 200,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        """
        Args:
            sock: connected socket (post-handshake).
            heartbeat_seconds: ping interval; None disables heartbeat/timeouts.
            max_queue: outbox capacity (ws_max_queue from ApiConfig).
            clock: monotonic clock for heartbeat (default time.monotonic).
        """
        self._sock = sock
        # Reader poll granularity: recv wakes at most every SO_POLL seconds so
        # stop()/close from another thread can never deadlock against a reader
        # blocked forever in recv (Windows closesocket/close semantics).
        try:
            self._sock.settimeout(0.5)
        except OSError:
            pass
        self._reader = _RecvReader(self._sock)
        self._heartbeat = heartbeat_seconds
        self._clock = clock or time.monotonic
        self._outbox: queue.Queue = queue.Queue(maxsize=max_queue)
        self._stop_event = threading.Event()
        self._writer: Optional[threading.Thread] = None

        self._topics: Set[str] = set()
        self._closed = False
        self._closing = False

        # Heartbeat state (writer-thread owned; pong from reader thread).
        # last_ping_at starts "now" so the first ping waits a full interval
        # instead of firing on the writer's first idle tick.
        self._last_ping_at: Optional[float] = self._clock()
        self._ping_outstanding_at: Optional[float] = None

        # Drop/marker bookkeeping (marker_lock protects cross-thread state;
        # RLock so _drop_one may be invoked while _queue_frame holds it).
        self._marker_lock = threading.RLock()
        self._dropped_count = 0
        self._dropped_queued = False
        self._queued_marker = b""

        # Optional text/binary callback: on_message(opcode, payload).
        self.on_message: Optional[Callable[[int, bytes], None]] = None

    # ── lifecycle ───────────────────────────────────────────────────────────

    def start(self) -> None:
        """Start the writer thread (idempotent)."""
        if self._writer is not None:
            return
        self._writer = threading.Thread(
            target=self._writer_loop,
            name=f"ws-writer-{id(self)}",
            daemon=True,
        )
        self._writer.start()

    def stop(self) -> None:
        """Send close 1001 and shut the connection down (idempotent)."""
        if self._closed:
            return
        self._queue_frame(encode_close(1001, "server shutdown"), topic=None)
        self._closing = True
        self._stop_event.set()
        if self._writer is not None and self._writer.is_alive():
            self._writer.join(timeout=2)
        if not self._closed:
            if self._outbox.qsize() > 0:
                # Writer never drained (never started or died): send the close
                # frame synchronously so the peer always sees a 1001.
                try:
                    while True:
                        self._sock.sendall(self._outbox.get_nowait())
                except queue.Empty:
                    pass
                except OSError:
                    pass
            self._close_socket()
            self._closed = True

    # ── sending (any thread; enqueue-only) ──────────────────────────────────

    def send(self, topic: str, payload) -> bool:
        """Enqueue one JSON text frame {topic, payload}. False when closing."""
        if self._closed or self._closing:
            return False
        frame = json.dumps(
            {"topic": topic, "payload": payload}, ensure_ascii=False
        ).encode("utf-8")
        return self._queue_frame(encode_frame(OP_TEXT, frame), topic=topic)

    def send_control(self, payload: dict) -> bool:
        """Enqueue a control frame (op/pong/error/sync_complete), no topic
        wrapper. Used by the control protocol (plan D.1/D.4)."""
        if self._closed or self._closing:
            return False
        frame = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        return self._queue_frame(encode_frame(OP_TEXT, frame), topic=None)

    # ── receiving (owner thread / tests) ────────────────────────────────────

    def feed_inbox(self) -> bool:
        """
        Read and handle ONE client frame.

        Returns False when the connection is done (closed, closing, EOF,
        protocol error) — the caller should stop feeding and let stop()
        finish the shutdown.
        """
        if self._closed or self._closing:
            return False
        if self._reader is None:
            self._reader = _RecvReader(self._sock)
        while True:
            try:
                opcode, payload = decode_frame(self._reader, require_masked=True)
                break
            except socket.timeout:
                # Reader poll granularity (0.5s socket timeout): wake up and
                # check whether stop() shut the connection down.
                if self._closed or self._closing:
                    return False
                continue
            except EOFError:
                self._remote_closed()
                return False
            except FrameError as err:
                self._abort(err.code, err.message)
                return False
            except OSError:
                self._remote_closed()
                return False
        return self._handle_frame(opcode, payload)

    # ── topic membership (manager drives these) ─────────────────────────────

    def subscribe(self, topic: str) -> bool:
        self._topics.add(topic)
        return True

    def unsubscribe(self, topic: str) -> bool:
        if topic in self._topics:
            self._topics.discard(topic)
            return True
        return False

    def has_topic(self, topic: str) -> bool:
        return topic in self._topics

    @property
    def topics(self) -> Set[str]:
        return set(self._topics)

    @property
    def is_closed(self) -> bool:
        return self._closed

    # ── frame handling ──────────────────────────────────────────────────────

    def _handle_frame(self, opcode: int, payload: bytes) -> bool:
        if opcode == OP_PING:
            self._queue_frame(encode_frame(OP_PONG, payload), topic=None)
            return True
        if opcode == OP_PONG:
            self._ping_outstanding_at = None
            return True
        if opcode == OP_CLOSE:
            try:
                code, _ = parse_close_payload(payload)
            except FrameError as err:
                self._abort(err.code, err.message)
                return False
            self._queue_frame(encode_close(code or 1000, ""), topic=None)
            self._closing = True
            return False
        if self.on_message is not None:
            self.on_message(opcode, payload)
        return True

    # ── writer thread ───────────────────────────────────────────────────────

    def _writer_loop(self) -> None:
        try:
            while True:
                try:
                    item = self._outbox.get(timeout=_WRITER_POLL_SECONDS)
                except queue.Empty:
                    # Exit only when the queue is drained AND stop() ran — the
                    # close frame queued by stop() must always go out, even if
                    # the writer had not started its loop yet.
                    if self._stop_event.is_set():
                        break
                    if self._heartbeat is not None:
                        self._heartbeat_tick()
                    continue
                if self._heartbeat is not None and self._ping_due():
                    self._send_ping()
                with self._marker_lock:
                    if item == self._queued_marker:
                        self._dropped_queued = False
                try:
                    self._sock.sendall(item)
                except OSError:
                    break
                if self._closing:
                    break
        finally:
            self._close_socket()
            self._closed = True

    def _heartbeat_tick(self) -> None:
        now = self._clock()
        if (
            self._ping_outstanding_at is not None
            and now - self._ping_outstanding_at >= 2 * self._heartbeat
        ):
            self._abort(1008, "pong timeout")
            return
        if self._last_ping_at is None or now - self._last_ping_at >= self._heartbeat:
            self._send_ping()

    def _ping_due(self) -> bool:
        if self._last_ping_at is None:
            return True
        return self._clock() - self._last_ping_at >= self._heartbeat

    def _send_ping(self) -> None:
        now = self._clock()
        try:
            self._sock.sendall(encode_frame(OP_PING))
            self._last_ping_at = now
            self._ping_outstanding_at = now
        except OSError:
            pass

    # ── outbox + backpressure ───────────────────────────────────────────────

    def _queue_frame(self, data: bytes, topic: Optional[str]) -> bool:
        """Enqueue one frame. On overflow: drop oldest, then marker (plan D.2).

        Data frames always land first (one drop frees a slot); the dropped
        marker is appended only if a slot remains or after dropping one more
        frame — so the marker can never starve a data frame.
        """
        if self._closed or self._closing:
            return False
        try:
            self._outbox.put_nowait(data)
            return True
        except queue.Full:
            pass
        # Overflow: drop the oldest frame to make room for the data frame.
        self._drop_one()
        try:
            self._outbox.put_nowait(data)
        except queue.Full:
            return False
        # Data landed; append the dropped-marker if one is not already queued.
        with self._marker_lock:
            if not self._dropped_queued:
                if self._outbox.full():
                    self._drop_one()
                self._enqueue_marker(topic)
        return True

    def _drop_one(self) -> None:
        with self._marker_lock:
            try:
                victim = self._outbox.get_nowait()
            except queue.Empty:
                return
            self._dropped_count += 1
            if victim == self._queued_marker:
                self._dropped_queued = False

    def _enqueue_marker(self, topic: Optional[str]) -> None:
        payload: dict = {"op": "dropped", "count": self._dropped_count}
        if topic is not None:
            payload["topic"] = topic
        marker = encode_frame(
            OP_TEXT, json.dumps(payload, ensure_ascii=False).encode("utf-8")
        )
        try:
            self._outbox.put_nowait(marker)
            self._queued_marker = marker
            self._dropped_queued = True
        except queue.Full:
            self._dropped_queued = False

    # ── shutdown helpers ────────────────────────────────────────────────────

    def _abort(self, code: int, message: str) -> None:
        """Close with an error code (malformed frame, oversize, pong timeout)."""
        self._queue_frame(encode_close(code, message), topic=None)
        self._closing = True
        if self._writer is None or not self._writer.is_alive():
            self._close_socket()
            self._closed = True

    def _remote_closed(self) -> None:
        self._closing = True
        self._stop_event.set()
        self._close_socket()
        self._closed = True

    def _close_socket(self) -> None:
        try:
            if self._reader is not None:
                self._reader.close()
        except OSError:
            pass
        try:
            self._sock.close()
        except OSError:
            pass
