"""
test_binance_adapter.py — BinanceAdapter HTTP-layer tests with mocked transport.

Covers (v1.5.1 test gap):
    - HMAC-SHA256 request signing
    - 5xx retry with backoff then success
    - Circuit breaker opening after repeated failures
    - Idempotent clientOrderId on order submission
    - Market snapshot parsing from mocked responses
"""

import io
import json
import urllib.error
from decimal import Decimal
from unittest import mock
from uuid import uuid4

from adapters.exchange import binance_adapter as ba
from adapters.exchange.binance_adapter import BinanceAdapter, BinanceAPIError
from adapters.exchange.exchange_config import ExchangeConfig
from core.order.order import Order


def _make_adapter() -> BinanceAdapter:
    return BinanceAdapter(
        ExchangeConfig(api_key="test_key", api_secret="test_secret", testnet=True)
    )


class _FakeResponse:
    """Real http.client.HTTPResponse stand-in (supports `with`)."""

    def __init__(self, payload: dict):
        self._data = json.dumps(payload).encode()

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _ok_response(payload: dict):
    """Context-manager fake HTTP response with JSON payload."""
    return _FakeResponse(payload)


def _err_response(status: int, body: dict | None = None):
    payload = json.dumps(body or {"code": -1000, "msg": "mock error"}).encode()
    return urllib.error.HTTPError(
        url="https://testnet.binance.vision",
        code=status,
        msg="mock",
        hdrs={},
        fp=io.BytesIO(payload),
    )


class TestBinanceAdapterSigning:
    """HMAC-SHA256 request signing."""

    def test_sign_adds_timestamp_and_signature(self) -> None:
        adapter = _make_adapter()
        signed = adapter._sign({"symbol": "BTCUSDT"})

        assert "timestamp" in signed
        assert isinstance(signed["timestamp"], int)
        assert "signature" in signed
        assert len(signed["signature"]) == 64  # hex SHA256
        int(signed["signature"], 16)          # must be valid hex

    def test_signature_is_deterministic(self) -> None:
        adapter = _make_adapter()

        # Freeze the clock: the signature embeds a timestamp, so the two calls
        # must see identical time (fixes a second-boundary flake, v1.6 hardening).
        with mock.patch.object(ba.time, "time", return_value=1720000000.0):
            first = adapter._sign({"symbol": "BTCUSDT"})
            second = adapter._sign({"symbol": "BTCUSDT"})

        assert first["signature"] == second["signature"]


class TestBinanceAdapterRetry:
    """Retry with backoff on transient 5xx errors."""

    def test_retries_then_succeeds(self) -> None:
        adapter = _make_adapter()
        urlopen = mock.Mock(side_effect=[
            _err_response(502),
            _err_response(502),
            _ok_response({"serverTime": 1720000000000}),
        ])
        with mock.patch.object(ba.urllib.request, "urlopen", urlopen), \
             mock.patch.object(ba.time, "sleep"):
            result = adapter._get_public("/api/v3/time")

        assert result == {"serverTime": 1720000000000}
        assert urlopen.call_count == 3
        assert adapter._circuit_breaker.failure_count == 0  # success resets


class TestBinanceAdapterCircuitBreaker:
    """Circuit breaker opens after repeated failures."""

    def test_opens_after_failure_threshold(self) -> None:
        adapter = _make_adapter()
        with mock.patch.object(
            ba.urllib.request, "urlopen", mock.Mock(side_effect=_err_response(500))
        ), mock.patch.object(ba.time, "sleep"):
            for _ in range(5):
                try:
                    adapter._get_public("/api/v3/time")
                    assert False, "expected BinanceAPIError"
                except BinanceAPIError:
                    pass

        assert adapter._circuit_breaker.is_open() is True

        # Next request refuses before touching the network
        with mock.patch.object(ba.urllib.request, "urlopen") as urlopen:
            try:
                adapter._get_public("/api/v3/time")
                assert False, "expected RuntimeError"
            except RuntimeError as e:
                assert "Circuit breaker OPEN" in str(e)
        urlopen.assert_not_called()


class TestBinanceAdapterIdempotency:
    """clientOrderId is stamped on every order submission."""

    def test_submit_order_includes_new_client_order_id(self) -> None:
        adapter = _make_adapter()
        captured = {}

        def fake_post_signed(path: str, params: dict):
            captured.update(params)
            return {
                "orderId": 12345,
                "symbol": "BTCUSDT",
                "side": "BUY",
                "type": "MARKET",
                "status": "FILLED",
                "price": "0.00000000",
                "origQty": "0.01",
                "executedQty": "0.01",
                "cummulativeQuoteQty": "500.0",
                "clientOrderId": params["newClientOrderId"],
            }

        order = Order.create(
            intent_id=uuid4(),
            symbol="BTCUSDT",
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("0.01"),
        )
        with mock.patch.object(adapter, "_post_signed", side_effect=fake_post_signed):
            ex_order = adapter.submit_order(order)

        assert "newClientOrderId" in captured
        assert captured["newClientOrderId"].startswith("qt_")
        assert ex_order.is_filled
        assert ex_order.filled_quantity == Decimal("0.01")
        assert ex_order.average_fill_price == Decimal("50000")  # 500 / 0.01


class TestBinanceAdapterMarketData:
    """Market snapshot parsing from mocked ticker responses."""

    def test_get_market_snapshot_builds_ohlcv(self) -> None:
        adapter = _make_adapter()

        def fake_get_public(path: str, params: dict | None = None):
            if path == "/api/v3/ticker/bookTicker":
                return {"symbol": "BTCUSDT", "bidPrice": "49990.0",
                        "askPrice": "50010.0"}
            if path == "/api/v3/ticker/24hr":
                return {
                    "symbol": "BTCUSDT", "lastPrice": "50000.0",
                    "openPrice": "49000.0", "highPrice": "51000.0",
                    "lowPrice": "48000.0", "volume": "1234.5",
                }
            raise AssertionError(f"unexpected path: {path}")

        with mock.patch.object(adapter, "_get_public", side_effect=fake_get_public):
            snap = adapter.get_market_snapshot("BTCUSDT")

        assert snap.symbol == "BTCUSDT"
        assert snap.last_trade_price == Decimal("50000.0")
        assert snap.bid_price == Decimal("49990.0")
        assert snap.ask_price == Decimal("50010.0")
        assert snap.open_price == Decimal("49000.0")
        assert snap.high_price == Decimal("51000.0")
        assert snap.low_price == Decimal("48000.0")
