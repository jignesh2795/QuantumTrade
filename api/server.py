"""
api.server — ApiServer: composes HTTP server + router + BotSession + service (v1.6).

Lifecycle:
    - start(): bind ThreadingHTTPServer on (host, port) and serve in a daemon
      thread. The service is constructed but NOT started (is_running=False);
      session start/polling arrives with POST /api/v1/session/start (Step 7).
    - stop(): idempotent; stops a running BotSession (persists state), shuts
      the HTTP server down, closes the listener, disarms live mode.
    - live mode: builds the same BinanceAdapter + LiveBrokerAdapter wiring as
      live_trade.py, but never connects — no network contact until a session
      starts. Missing BINANCE_API_KEY/SECRET -> ValueError at build.
"""

import os
import threading
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from typing import Optional

from api.auth import LiveArm
from api.config import ApiConfig
from api.rest.context import ApiContext
from api.rest.handler import make_request_handler
from api.rest.router import Router
from api.rest.routes import register_control_routes, register_read_routes
from api.websocket.bridge import EventBusBridge
from api.websocket.manager import ConnectionManager
from api.websocket.ws_server import WebSocketServer
from application.trading_service import TradingEngineService


class ApiServer:
    """REST API server for QuantumTrade (read layer + session control)."""

    def __init__(
        self,
        config: ApiConfig,
        service: Optional[TradingEngineService] = None,
        market_adapter=None,
    ) -> None:
        self.config = config
        self.router = Router()
        register_read_routes(self.router)
        register_control_routes(self.router)
        self.arm = LiveArm()
        self._market_adapter = market_adapter or self._build_market_adapter(config)
        self.service = service if service is not None else self._build_service(config)
        if self.service.mode.lower() != config.mode.lower():
            raise ValueError(
                f"API/service mode mismatch: config={config.mode!r}, service={self.service.mode!r}"
            )
        if self.service.symbol.strip().upper() != config.symbol.strip().upper():
            raise ValueError(
                f"API/service symbol mismatch: config={config.symbol!r}, service={self.service.symbol!r}"
            )
        if config.max_snapshot_age_seconds is not None or config.max_future_clock_skew_seconds is not None:
            self.service.configure_snapshot_policy(
                max_snapshot_age_seconds=(
                    config.max_snapshot_age_seconds
                    if config.max_snapshot_age_seconds is not None
                    else self.service.max_snapshot_age_seconds
                ),
                max_future_clock_skew_seconds=(
                    config.max_future_clock_skew_seconds
                    if config.max_future_clock_skew_seconds is not None
                    else self.service.max_future_clock_skew_seconds
                ),
            )
        self.ctx = ApiContext(
            config=config,
            service=self.service,
            arm=self.arm,
            market_adapter=self._market_adapter,
        )
        self.ws_manager = ConnectionManager()
        self.ws = WebSocketServer(config, self.ws_manager)
        self.bridge = EventBusBridge(self.service.event_bus, self.ws_manager)
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    @staticmethod
    def _build_market_adapter(config: ApiConfig):
        """Market data source for the session poll loop (per mode)."""
        from adapters.exchange.binance_adapter import BinanceAdapter
        from adapters.exchange.exchange_config import ExchangeConfig

        if config.mode == "live":
            api_key = os.environ.get("BINANCE_API_KEY", "")
            api_secret = os.environ.get("BINANCE_API_SECRET", "")
            if not api_key or not api_secret:
                raise ValueError(
                    "Live mode requires BINANCE_API_KEY and BINANCE_API_SECRET env vars"
                )
            return BinanceAdapter(ExchangeConfig(
                api_key=api_key, api_secret=api_secret, testnet=True,
            ))
        return BinanceAdapter(ExchangeConfig(
            api_key="no_key", api_secret="no_secret", testnet=True,
        ))

    def _build_service(self, config: ApiConfig) -> TradingEngineService:
        service = TradingEngineService(
            symbol=config.symbol,
            mode=config.mode,
            db_path=config.resolved_db_path(),
            max_snapshot_age_seconds=config.max_snapshot_age_seconds,
            max_future_clock_skew_seconds=config.max_future_clock_skew_seconds,
        )
        if config.mode == "live":
            from adapters.broker_facade import LiveBrokerAdapter
            service.set_broker(LiveBrokerAdapter(
                exchange_adapter=self._market_adapter,
                event_bus=service.event_bus,
                clock=service.clock,
            ))
        return service

    # ── lifecycle ───────────────────────────────────────────────────────────

    def start(self) -> None:
        """Bind the listener and start serving (idempotent)."""
        if self._httpd is not None:
            return
        self.ctx.mark_started()
        self.bridge.start()
        handler_cls = make_request_handler(self.router, self.ctx, self.config)
        self._httpd = ThreadingHTTPServer((self.config.host, self.config.port), handler_cls)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        self.ws.start()

    def stop(self) -> None:
        """Stop a running session, close WS connections, shut listeners (idempotent)."""
        self.bridge.stop()
        self.ws.stop()
        if self.ctx.session is not None and not self.ctx.session.is_closed:
            self.ctx.session.stop(reason="api server shutdown")
        httpd, self._httpd = self._httpd, None
        thread, self._thread = self._thread, None
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        if thread is not None:
            thread.join(timeout=5)
        self.arm.reset()
        self.service.disarm_live()

    # ── introspection ───────────────────────────────────────────────────────

    @property
    def port(self) -> Optional[int]:
        """Actual bound port (useful when config.port == 0 for ephemeral binds)."""
        if self._httpd is None:
            return None
        return self._httpd.server_address[1]

    @property
    def ws_port(self) -> Optional[int]:
        """Actual WebSocket listener port (None until started)."""
        return self.ws.port

    def ws_url(self) -> str:
        """WebSocket endpoint URL (call after start())."""
        return self.ws.url

    def urls(self) -> list[str]:
        """Registered routes as 'METHOD /path' strings."""
        return sorted(f"{method} {path}" for method, path in self.router.routes())

    def __enter__(self) -> "ApiServer":
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()