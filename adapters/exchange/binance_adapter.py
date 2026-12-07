"""
BinanceAdapter — Real Binance REST API implementation.

Uses stdlib urllib only — no python-binance SDK needed.

Implements:
  - HMAC-SHA256 signed requests for authenticated endpoints
  - Public endpoints for market data (no auth needed)
  - Rate limiter (respects Binance's 1200 req/min weight limit)
  - Retry with exponential backoff on 5xx errors
  - Circuit breaker on repeated failures
  - clientOrderId for idempotent order submission

API endpoints used:
  GET  /api/v3/ping                — connectivity test
  GET  /api/v3/ticker/bookTicker   — best bid/ask (public)
  GET  /api/v3/ticker/24hr         — 24h stats (public)
  GET  /api/v3/account             — balances (signed)
  POST /api/v3/order               — submit order (signed)
  DELETE /api/v3/order             — cancel order (signed)
  GET  /api/v3/order               — order status (signed)

Security notes:
  - API keys loaded from environment variables only — never hardcoded
  - Testnet by default — flip testnet=False only when ready
  - Use API keys with NO withdrawal permission
  - Enable IP whitelist on Binance account

Usage:
  export BINANCE_API_KEY="your_key_here"
  export BINANCE_API_SECRET="your_secret_here"
"""

import hashlib
import hmac
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from _version import __version__
from decimal import Decimal
from typing import Any, Optional

from adapters.exchange.exchange_adapter import ExchangeAdapter
from adapters.exchange.exchange_config import ExchangeConfig
from adapters.exchange.models import ExchangeBalance, ExchangeOrder, ExchangePosition
from core.contracts.market_snapshot import MarketSnapshot
from core.order.order import Order

# ─── Endpoints ────────────────────────────────────────────────────────────────

MAINNET_BASE = "https://api.binance.com"
TESTNET_BASE  = "https://testnet.binance.vision"

_MIN_REQUEST_INTERVAL = 0.12   # seconds → ~500 req/min max (limit is 1200/min weight)
_MAX_RETRIES = 3
_RETRY_BASE_DELAY = 1.0        # seconds, doubles each retry


class RateLimiter:
    """Token-bucket rate limiter: enforces minimum interval between requests."""

    def __init__(self, min_interval: float = _MIN_REQUEST_INTERVAL):
        self._min_interval = min_interval
        self._last_call = 0.0

    def wait(self) -> None:
        now = time.monotonic()
        elapsed = now - self._last_call
        if elapsed < self._min_interval:
            time.sleep(self._min_interval - elapsed)
        self._last_call = time.monotonic()


class CircuitBreaker:
    """Opens after N consecutive failures, auto-resets after cooldown."""

    def __init__(self, failure_threshold: int = 5, cooldown_seconds: float = 60.0):
        self._threshold = failure_threshold
        self._cooldown = cooldown_seconds
        self._failures = 0
        self._opened_at: Optional[float] = None

    def record_success(self) -> None:
        self._failures = 0
        self._opened_at = None

    def record_failure(self) -> None:
        self._failures += 1
        if self._failures >= self._threshold:
            self._opened_at = time.monotonic()

    def is_open(self) -> bool:
        if self._opened_at is None:
            return False
        if time.monotonic() - self._opened_at > self._cooldown:
            self._failures = 0
            self._opened_at = None
            return False
        return True

    @property
    def failure_count(self) -> int:
        return self._failures


class BinanceAdapter(ExchangeAdapter):
    """
    Real Binance REST API adapter. No external SDK required.

    All authenticated requests are signed with HMAC-SHA256.
    Rate limiting and circuit breaking are built in.

    Example:
        >>> import os
        >>> config = ExchangeConfig(
        ...     api_key=os.environ["BINANCE_API_KEY"],
        ...     api_secret=os.environ["BINANCE_API_SECRET"],
        ...     testnet=True,
        ... )
        >>> adapter = BinanceAdapter(config)
        >>> adapter.connect()
        >>> snapshot = adapter.get_market_snapshot("BTCUSDT")
        >>> print(snapshot.last_trade_price)
    """

    def __init__(self, config: ExchangeConfig) -> None:
        super().__init__(config)
        self._base_url = TESTNET_BASE if config.testnet else MAINNET_BASE
        self._rate_limiter = RateLimiter()
        self._circuit_breaker = CircuitBreaker()
        self._server_time_offset_ms: int = 0

    # ─── Connection ───────────────────────────────────────────────────────────

    def connect(self) -> bool:
        """Test connectivity, sync server time, and validate API key."""
        net = "TESTNET" if self.config.testnet else "MAINNET"
        print(f"🔌 Connecting to Binance {net} ({self._base_url})...")
        try:
            self._get_public("/api/v3/ping")
            self._sync_server_time()
            self._get_signed("/api/v3/account", {"omitZeroBalances": "true"})
            self._connected = True
            print(f"✅ Connected to Binance {net}")
            return True
        except Exception as e:
            print(f"❌ Connection failed: {e}")
            return False

    def disconnect(self) -> None:
        self._connected = False
        print("🔌 Disconnected from Binance")

    # ─── Market Data ──────────────────────────────────────────────────────────

    def get_market_snapshot(self, symbol: str) -> MarketSnapshot:
        """
        Fetch live market snapshot using bookTicker + 24hr stats.

        Args:
            symbol: Trading pair (e.g., "BTCUSDT")

        Returns:
            MarketSnapshot with live OHLCV + bid/ask data
        """
        # bookTicker: ultra-lightweight — just best bid/ask
        ticker = self._get_public("/api/v3/ticker/bookTicker", {"symbol": symbol})
        bid = Decimal(ticker["bidPrice"])
        ask = Decimal(ticker["askPrice"])

        # 24hr stats for OHLCV and last trade price
        stats = self._get_public("/api/v3/ticker/24hr", {"symbol": symbol})
        last_price = Decimal(stats["lastPrice"])
        open_p  = Decimal(stats["openPrice"])
        high_p  = Decimal(stats["highPrice"])
        low_p   = Decimal(stats["lowPrice"])
        volume  = Decimal(stats["volume"])

        return MarketSnapshot(
            symbol=symbol,
            timestamp=datetime.now(timezone.utc),
            last_trade_price=last_price,
            bid_price=bid,
            ask_price=ask,
            open_price=open_p,
            high_price=high_p,
            low_price=low_p,
            close_price=last_price,
            volume_24h=volume,
        )

    # ─── Order Management ─────────────────────────────────────────────────────

    def submit_order(self, order: Order) -> ExchangeOrder:
        """
        Submit order to Binance with idempotent clientOrderId.

        If the request crashes after sending but before receiving the response,
        a retry with the same clientOrderId is safe — Binance deduplicates it.

        Args:
            order: System order in APPROVED state

        Returns:
            ExchangeOrder from Binance
        """
        # Deterministic client ID: "qt_" + first 28 chars of system order_id
        client_id = f"qt_{str(order.order_id)[:28]}"

        params: dict[str, Any] = {
            "symbol":           order.symbol,
            "side":             order.side,
            "type":             order.order_type,
            "quantity":         self._format_qty(order.quantity),
            "newClientOrderId": client_id,
            "newOrderRespType": "RESULT",  # includes fill info in response
        }

        if order.order_type == "LIMIT":
            if order.price is None:
                raise ValueError(f"LIMIT order {order.order_id} has no price")
            params["price"]       = self._format_price(order.price)
            params["timeInForce"] = "GTC"

        try:
            response = self._post_signed("/api/v3/order", params)
        except BinanceAPIError as e:
            if e.code == -2010:  # DUPLICATE_ORDER — idempotency worked
                return self.get_order_status(client_id, order.symbol)
            raise

        return self._parse_order(response)

    def cancel_order(self, exchange_order_id: str, symbol: str) -> bool:
        """Cancel order by clientOrderId."""
        try:
            self._delete_signed("/api/v3/order", {
                "symbol": symbol,
                "origClientOrderId": exchange_order_id,
            })
            return True
        except BinanceAPIError as e:
            if e.code == -2011:  # UNKNOWN_ORDER — already filled/cancelled
                return True
            raise

    def get_order_status(self, exchange_order_id: str, symbol: str) -> ExchangeOrder:
        """Get current order status from Binance."""
        response = self._get_signed("/api/v3/order", {
            "symbol": symbol,
            "origClientOrderId": exchange_order_id,
        })
        return self._parse_order(response)

    # ─── Account Data ─────────────────────────────────────────────────────────

    def get_balance(self, asset: str) -> ExchangeBalance:
        """
        Fetch real balance from Binance exchange account.

        This is the startup method — call it to seed WalletManager with
        the true balance rather than a hardcoded initial value.

        Args:
            asset: Asset symbol (e.g., "USDT")
        """
        account = self._get_signed("/api/v3/account", {"omitZeroBalances": "false"})
        for b in account.get("balances", []):
            if b["asset"] == asset:
                free   = Decimal(b["free"])
                locked = Decimal(b["locked"])
                return ExchangeBalance(
                    asset=asset,
                    free=free,
                    locked=locked,
                    total=free + locked,
                )
        return ExchangeBalance(asset=asset, free=Decimal("0"),
                               locked=Decimal("0"), total=Decimal("0"))

    def get_position(self, symbol: str) -> ExchangePosition:
        """
        Derive position from base asset balance (spot trading).

        For spot, "position" = how much of the base asset you hold.
        e.g., BTCUSDT → read BTC balance.
        """
        base_asset = self._get_base_asset(symbol)
        balance = self.get_balance(base_asset)
        quantity = balance.total

        if quantity == Decimal("0"):
            return ExchangePosition(
                symbol=symbol, quantity=Decimal("0"),
                average_entry_price=Decimal("0"), unrealized_pnl=Decimal("0"),
                free_quantity=balance.free,
            )

        try:
            ticker = self._get_public("/api/v3/ticker/price", {"symbol": symbol})
            current_price = Decimal(ticker["price"])
        except Exception:
            current_price = Decimal("0")

        return ExchangePosition(
            symbol=symbol, quantity=quantity,
            average_entry_price=current_price, unrealized_pnl=Decimal("0"),
            free_quantity=balance.free,
        )

    # ─── HTTP Layer ───────────────────────────────────────────────────────────

    def _get_public(self, path: str, params: dict | None = None) -> Any:
        url = self._build_url(path, params)
        return self._request("GET", url)

    def _get_signed(self, path: str, params: dict | None = None) -> Any:
        params = self._sign(params or {})
        url = self._build_url(path, params)
        return self._request("GET", url, auth=True)

    def _post_signed(self, path: str, params: dict) -> Any:
        params = self._sign(params)
        body = urllib.parse.urlencode(params).encode()
        url = self._base_url + path
        return self._request("POST", url, body=body, auth=True)

    def _delete_signed(self, path: str, params: dict) -> Any:
        params = self._sign(params)
        url = self._build_url(path, params)
        return self._request("DELETE", url, auth=True)

    def _build_url(self, path: str, params: dict | None = None) -> str:
        base = self._base_url + path
        if params:
            return base + "?" + urllib.parse.urlencode(params)
        return base

    def _sign(self, params: dict) -> dict:
        """Stamp timestamp and add HMAC-SHA256 signature."""
        params["timestamp"] = int(time.time() * 1000) + self._server_time_offset_ms
        query = urllib.parse.urlencode(params)
        sig = hmac.new(
            self.config.api_secret.encode(),
            query.encode(),
            hashlib.sha256,
        ).hexdigest()
        params["signature"] = sig
        return params

    def _sync_server_time(self) -> None:
        """Measure round-trip and estimate server time offset."""
        local_before = int(time.time() * 1000)
        response = self._get_public("/api/v3/time")
        local_after = int(time.time() * 1000)
        server_time = response["serverTime"]
        self._server_time_offset_ms = server_time - (local_before + local_after) // 2

    def _request(self, method: str, url: str,
                 body: bytes | None = None, auth: bool = False) -> Any:
        """
        Execute HTTP request with rate limiting, circuit breaker, and retries.

        Raises:
            BinanceAPIError: Binance returned an API error code
            RuntimeError:    Network failure or circuit breaker open
        """
        if self._circuit_breaker.is_open():
            raise RuntimeError(
                f"Circuit breaker OPEN — {self._circuit_breaker.failure_count} "
                "consecutive failures. Waiting for cooldown."
            )

        headers = {"User-Agent": f"QuantumTrade/{__version__}", "Content-Type": "application/x-www-form-urlencoded"}
        if auth:
            headers["X-MBX-APIKEY"] = self.config.api_key

        last_exc: Exception | None = None

        for attempt in range(_MAX_RETRIES):
            self._rate_limiter.wait()
            try:
                req = urllib.request.Request(url, data=body, headers=headers, method=method)
                with urllib.request.urlopen(req, timeout=self.config.timeout_seconds) as resp:
                    data = json.loads(resp.read().decode())
                    self._circuit_breaker.record_success()
                    return data

            except urllib.error.HTTPError as e:
                raw = e.read().decode()
                try:
                    err = json.loads(raw)
                    code, msg = err.get("code", 0), err.get("msg", str(e))
                except Exception:
                    code, msg = e.code, raw

                if 400 <= e.code < 500:
                    self._circuit_breaker.record_failure()
                    raise BinanceAPIError(code=code, message=msg, http_status=e.code)

                # 5xx — retry with backoff
                last_exc = BinanceAPIError(code=code, message=msg, http_status=e.code)
                delay = _RETRY_BASE_DELAY * (2 ** attempt)
                print(f"⚠️  Binance {e.code}, retry {attempt+1}/{_MAX_RETRIES} in {delay:.1f}s")
                time.sleep(delay)

            except urllib.error.URLError as e:
                last_exc = RuntimeError(f"Network error: {e.reason}")
                time.sleep(_RETRY_BASE_DELAY * (2 ** attempt))

            except Exception as e:
                last_exc = e
                break

        self._circuit_breaker.record_failure()
        raise last_exc or RuntimeError("Request failed")

    # ─── Formatting helpers ───────────────────────────────────────────────────

    def _parse_order(self, data: dict) -> ExchangeOrder:
        status_map = {
            "NEW": "NEW", "PARTIALLY_FILLED": "PARTIALLY_FILLED",
            "FILLED": "FILLED", "CANCELED": "CANCELED",
            "CANCELLED": "CANCELED", "REJECTED": "REJECTED", "EXPIRED": "CANCELED",
        }
        status = status_map.get(data.get("status", ""), "UNKNOWN")
        price_str = data.get("price", "0")
        price = Decimal(price_str) if price_str and price_str != "0.00000000" else None
        filled_qty = Decimal(data.get("executedQty", "0"))
        try:
            cqq = Decimal(data.get("cummulativeQuoteQty", "0"))
            avg_fill = cqq / filled_qty if filled_qty > 0 else None
        except Exception:
            avg_fill = None

        return ExchangeOrder(
            exchange_order_id  = str(data.get("orderId", data.get("clientOrderId", ""))),
            symbol             = data.get("symbol", ""),
            side               = data.get("side", ""),
            order_type         = data.get("type", ""),
            quantity           = Decimal(data.get("origQty", "0")),
            price              = price,
            status             = status,
            filled_quantity    = filled_qty,
            average_fill_price = avg_fill,
        )

    @staticmethod
    def _format_qty(qty: Decimal) -> str:
        return f"{qty:.8f}".rstrip("0").rstrip(".")

    @staticmethod
    def _format_price(price: Decimal) -> str:
        return f"{price:.2f}"

    @staticmethod
    def _get_base_asset(symbol: str) -> str:
        for quote in ("USDT", "BUSD", "USDC", "BTC", "ETH", "BNB"):
            if symbol.endswith(quote):
                return symbol[:-len(quote)]
        return symbol[:3]


class BinanceAPIError(Exception):
    """Binance returned an error code in a 4xx response."""

    def __init__(self, code: int, message: str, http_status: int = 0):
        self.code = code
        self.message = message
        self.http_status = http_status
        super().__init__(f"Binance error {code}: {message} (HTTP {http_status})")
