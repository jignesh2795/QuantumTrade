"""
api.config — API server configuration (v1.6).

Loaded from QT_API_* environment variables with sane localhost defaults.
Live mode REQUIRES QT_API_TOKEN.
"""

import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Mapping, Optional

# Matches the runner DB paths (paper_trade.py / live_trade.py constants).
_DB_PATHS = {
    "paper": Path(__file__).resolve().parent.parent / "data" / "paper_trading_state.db",
    "live": Path(__file__).resolve().parent.parent / "data" / "live_trading_state.db",
}


@dataclass(frozen=True)
class ApiConfig:
    """Frozen API configuration. Money-free, no logic beyond validation."""

    host: str = "127.0.0.1"
    port: int = 8443
    ws_port: Optional[int] = None        # None -> port + 1 (0 when port == 0)
    token: Optional[str] = None          # required in live mode
    mode: str = "paper"                  # "paper" | "live"
    symbol: str = "BTCUSDT"
    poll_interval_seconds: float = 60.0
    db_path: Optional[str] = None        # None -> per-mode default
    ws_heartbeat_seconds: float = 30.0
    ws_max_queue: int = 200
    log_requests: bool = False
    max_snapshot_age_seconds: Decimal | None = None
    max_future_clock_skew_seconds: Decimal | None = None

    def resolved_db_path(self) -> str:
        """Per-mode default when db_path is not configured."""
        return self.db_path or str(_DB_PATHS[self.mode])

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "ApiConfig":
        """
        Build from environment (defaults to os.environ).

        Raises:
            ValueError: invalid mode/port/interval or missing token in live mode
        """
        env = env if env is not None else os.environ

        def _get(key: str, default: str) -> str:
            return env.get(key, default)

        mode = _get("QT_API_MODE", "paper").lower()
        if mode not in ("paper", "live"):
            raise ValueError(f"QT_API_MODE must be 'paper' or 'live', got '{mode}'")

        token = env.get("QT_API_TOKEN") or None
        if mode == "live" and not token:
            raise ValueError("QT_API_TOKEN is required in live mode")

        port = int(_get("QT_API_PORT", "8443"))
        if not (1 <= port <= 65535):
            raise ValueError(f"QT_API_PORT out of range: {port}")

        poll_interval = float(_get("QT_API_POLL_INTERVAL", "60.0"))
        if not (1.0 <= poll_interval <= 3600.0):
            raise ValueError(f"QT_API_POLL_INTERVAL out of range: {poll_interval}")

        heartbeat = float(_get("QT_API_WS_HEARTBEAT", "30.0"))
        if not (5.0 <= heartbeat <= 300.0):
            raise ValueError(f"QT_API_WS_HEARTBEAT out of range: {heartbeat}")

        ws_port_raw = env.get("QT_API_WS_PORT")
        ws_port = None
        if ws_port_raw:
            ws_port = int(ws_port_raw)
            if not (1 <= ws_port <= 65535):
                raise ValueError(f"QT_API_WS_PORT out of range: {ws_port}")

        max_queue = int(_get("QT_API_WS_MAX_QUEUE", "200"))
        if not (10 <= max_queue <= 10000):
            raise ValueError(f"QT_API_WS_MAX_QUEUE out of range: {max_queue}")

        def _positive_decimal_optional(key: str) -> Decimal | None:
            raw = env.get(key)
            if raw is None or not raw.strip():
                return None
            try:
                value = Decimal(raw)
            except (InvalidOperation, TypeError, ValueError) as exc:
                raise ValueError(f"{key} must be a positive finite Decimal") from exc
            if not value.is_finite() or value <= 0:
                raise ValueError(f"{key} must be a positive finite Decimal")
            return value

        max_snapshot_age = _positive_decimal_optional("QT_API_MAX_SNAPSHOT_AGE_SECONDS")
        max_future_skew = _positive_decimal_optional("QT_API_MAX_FUTURE_CLOCK_SKEW_SECONDS")

        return cls(
            host=_get("QT_API_HOST", "127.0.0.1"),
            port=port,
            ws_port=ws_port,
            token=token,
            mode=mode,
            symbol=_get("QT_API_SYMBOL", "BTCUSDT"),
            poll_interval_seconds=poll_interval,
            db_path=env.get("QT_API_DB_PATH") or None,
            ws_heartbeat_seconds=heartbeat,
            ws_max_queue=max_queue,
            log_requests=_get("QT_API_LOG_REQUESTS", "0") in ("1", "true", "yes"),
            max_snapshot_age_seconds=max_snapshot_age,
            max_future_clock_skew_seconds=max_future_skew,
        )