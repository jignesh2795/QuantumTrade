"""
api.rest.context — per-server request context handed to route handlers (v1.6).

ApiContext is the surface the HTTP layer may touch:
    - ApiConfig (server settings),
    - TradingEngineService (read methods only: get_wallet, get_positions,
      get_status, safety_monitor, state_store, paper_broker),
    - BotSession (Step 7 session control: the single start/stop path),
    - market_adapter (the session's market data source — injected for tests),
    - LiveArm (the live-mode gate; used by POST handlers),
    - started_at (server/session start timestamp for status/session views).

No business logic lives here — handlers only read.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Optional

from api.auth import LiveArm
from api.config import ApiConfig
from application.trading_service import TradingEngineService

if TYPE_CHECKING:
    from application.bot_session import BotSession


@dataclass
class ApiContext:
    config: ApiConfig
    service: TradingEngineService
    arm: LiveArm
    started_at: Optional[datetime] = None
    session: Optional["BotSession"] = None
    market_adapter: Any = None

    def mark_started(self) -> None:
        self.started_at = datetime.now(timezone.utc)