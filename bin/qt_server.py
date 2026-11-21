#!/usr/bin/env python3
"""
bin/qt_server.py — QuantumTrade REST + WebSocket API server entry point (v1.6).

Usage:
    python bin/qt_server.py

Configuration is loaded from environment variables (QT_API_*), with CLI defaults:
    QT_API_HOST: Bind host (default: 127.0.0.1)
    QT_API_PORT: REST HTTP port (default: 8443)
    QT_API_WS_PORT: WebSocket port (default: 8444)
    QT_API_MODE: Trading mode (paper|live, default: paper)
    QT_API_TOKEN: API bearer token (required in live mode, optional in paper)
    QT_API_SYMBOL: Default trading symbol (default: BTCUSDT)
    QT_API_STRATEGY: Default strategy (default: sma)
"""

import os
import signal
import sys
import time

# Ensure project root is in sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api.config import ApiConfig
from api.server import ApiServer


def run_server(config: ApiConfig | None = None) -> int:
    """Run the QuantumTrade API server until interrupted."""
    if config is None:
        config = ApiConfig.from_env()

    # In live mode, ensure token is configured
    if config.mode == "live" and not config.token:
        print("ERROR: Live mode requires QT_API_TOKEN environment variable.", file=sys.stderr)
        return 1

    server = ApiServer(config)
    print("=" * 60)
    print("  QuantumTrade API Server v1.6.0")
    print("=" * 60)
    print(f"  Mode:       {config.mode.upper()}")
    print(f"  Symbol:     {config.symbol}")
    print(f"  Strategy:   {config.strategy}")
    print(f"  REST API:   http://{config.host}:{config.port}/api/v1")
    print(f"  WebSocket:  ws://{config.host}:{config.ws_port or (config.port + 1 if config.port else 8444)}/api/v1/ws")
    print(f"  Auth:       {'Enabled (Token configured)' if config.token else 'Disabled (Paper mode only)'}")
    print("=" * 60)
    print("Starting server... Press Ctrl+C to stop.\n")

    server.start()

    stop_requested = False

    def handle_signal(signum, frame):
        nonlocal stop_requested
        if not stop_requested:
            stop_requested = True
            print("\nShutting down QuantumTrade API Server...")
            server.stop()
            print("Server stopped cleanly.")

    try:
        signal.signal(signal.SIGINT, handle_signal)
        signal.signal(signal.SIGTERM, handle_signal)
    except (ValueError, AttributeError):
        pass  # Windows or non-main thread

    try:
        while not stop_requested:
            time.sleep(0.5)
    except KeyboardInterrupt:
        handle_signal(signal.SIGINT, None)

    return 0


def main() -> int:
    return run_server()


if __name__ == "__main__":
    sys.exit(main())
