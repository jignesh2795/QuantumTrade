"""
api.rest.routes.session_control — POST /api/v1/session/start|stop|strategy, /api/v1/mode/live/arm.

Step 7: the HTTP layer controls the ONE shared BotSession. No trading logic
lives here:

    HTTP request -> auth -> session controller -> BotSession -> TradingEngineService

Route semantics (plan C.2/K.4):
    - start: build a BotSession over the server's service and start it.
      Returns 201 + session id (ISO timestamp); 409 when already running.
    - stop: graceful stop (save snapshot + service.stop); 409 when no session
      or the session is not running. In live mode the arm gate resets.
    - strategy: validated registry lookup -> session/service attach.
    - arm: LIVE-only; requires the exact human confirmation phrase; the API
      token can never substitute for it. Omitted/wrong phrase -> 403.
"""

import threading
from datetime import datetime, timezone

from api.auth import LIVE_ARM_PHRASE
from api.rest.context import ApiContext
from api.rest.router import ApiError

# Serializes session start/stop/strategy transitions so concurrent POSTs can
# never spawn duplicate poll threads or tear down a session mid-start.
_LOCK = threading.Lock()

# ─── strategy registry (validated lookup, paper_trade CLI defaults) ──────────

_REGISTRY = {}


def _register(name: str, factory) -> None:
    _REGISTRY[name] = factory


def _registry() -> None:
    from decimal import Decimal

    from modules.strategies.bollinger_reversion import BollingerReversionStrategy
    from modules.strategies.candlestick_strategy import CandlestickPatternStrategy
    from modules.strategies.cci_strategy import CCIStrategy
    from modules.strategies.chart_pattern_strategy import ChartPatternStrategy
    from modules.strategies.dca_strategy import DCAStrategy
    from modules.strategies.donchian_breakout import DonchianBreakoutStrategy
    from modules.strategies.ema_crossover import EMACrossoverStrategy
    from modules.strategies.grid_strategy import MicroGridStrategy
    from modules.strategies.hma_crossover import HMACrossoverStrategy
    from modules.strategies.macd_crossover import MACDCrossoverStrategy
    from modules.strategies.rsi_reversion import RSIReversionStrategy
    from modules.strategies.sma_crossover import SMACrossoverStrategy
    from modules.strategies.stochastic_strategy import StochasticStrategy
    from modules.strategies.supertrend_strategy import SupertrendStrategy
    from modules.strategies.vwap_reversion import VWAPReversionStrategy
    from modules.strategies.zscore_reversion import ZScoreMeanReversionStrategy

    if _REGISTRY:
        return

    _register("sma", lambda s: SMACrossoverStrategy(
        symbol=s, fast_period=10, slow_period=30, strategy_id="SMA_10_30"))
    _register("ema", lambda s: EMACrossoverStrategy(
        symbol=s, fast_period=10, slow_period=30, strategy_id="EMA_10_30"))
    _register("hma", lambda s: HMACrossoverStrategy(
        symbol=s, fast_period=10, slow_period=30, strategy_id="HMA_10_30"))
    _register("macd", lambda s: MACDCrossoverStrategy(
        symbol=s, fast_period=12, slow_period=26, signal_period=9,
        strategy_id="MACD_12_26_9"))
    _register("bollinger", lambda s: BollingerReversionStrategy(
        symbol=s, period=20, std_multiplier=Decimal("2.0"), strategy_id="BB_20_2.0"))
    _register("rsi", lambda s: RSIReversionStrategy(
        symbol=s, rsi_period=14, oversold=Decimal("30"), overbought=Decimal("70"),
        strategy_id="RSI_14_30_70"))
    _register("stochastic", lambda s: StochasticStrategy(
        symbol=s, k_period=14, d_period=3, oversold=Decimal("20"),
        overbought=Decimal("80"), strategy_id="STOCH_14_3"))
    _register("cci", lambda s: CCIStrategy(
        symbol=s, period=20, threshold=Decimal("100"), mode="momentum",
        strategy_id="CCI_20_momentum"))
    _register("supertrend", lambda s: SupertrendStrategy(
        symbol=s, period=10, multiplier=Decimal("3"), strategy_id="SUPERTREND_10_3"))
    _register("donchian", lambda s: DonchianBreakoutStrategy(
        symbol=s, entry_period=30, exit_period=10, strategy_id="DONCHIAN_30_10"))
    _register("zscore", lambda s: ZScoreMeanReversionStrategy(
        symbol=s, period=20, strategy_id="ZSCORE_20"))
    _register("vwap", lambda s: VWAPReversionStrategy(
        symbol=s, band_pct=Decimal("0.015"), strategy_id="VWAP_0.015"))
    _register("candlestick", lambda s: CandlestickPatternStrategy(
        symbol=s, lookback=5, buy_threshold=4, strategy_id="CANDLE_5_4"))
    _register("chartpattern", lambda s: ChartPatternStrategy(
        symbol=s, history_bars=50, min_strength=2, strategy_id="CHART_50_2"))
    _register("grid", lambda s: MicroGridStrategy(
        symbol=s, grid_pct=Decimal("1.0"), position_size_pct=Decimal("0.50"),
        strategy_id="GRID_1.0"))
    _register("dca", lambda s: DCAStrategy(
        symbol=s, buy_interval=24, profit_pct=Decimal("2.0"),
        position_size_pct=Decimal("0.50"), strategy_id="DCA_24_2.0"))


def _build_strategy(name: str, symbol: str):
    """Registry lookup -> strategy instance. Unknown name -> 400."""
    _registry()
    factory = _REGISTRY.get(name)
    if factory is None:
        raise ApiError(
            400, "ERR_VALIDATION",
            f"Unknown strategy {name!r}. Available: {', '.join(sorted(_REGISTRY))}",
        )
    return factory(symbol)


# ─── live gate ────────────────────────────────────────────────────────────────

def _require_armed(ctx: ApiContext) -> None:
    """Live-mode session actions require reconciliation and both arm gates."""
    if ctx.config.mode == "live" and not ctx.service.reconciliation_ready:
        raise ApiError(
            409, "ERR_RECONCILIATION_REQUIRED",
            "Live account startup reconciliation has not been confirmed",
        )
    if ctx.config.mode == "live" and (not ctx.arm.is_armed or not ctx.service.is_live_armed):
        raise ApiError(
            403, "ERR_LIVE_NOT_ARMED",
            "Live mode requires arming with the exact confirmation phrase "
            f"(POST /api/v1/mode/live/arm with {{\"phrase\": {LIVE_ARM_PHRASE!r}}})",
        )


def _bool_flag(value) -> bool:
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


# ─── handlers ─────────────────────────────────────────────────────────────────

def handle_start(ctx: ApiContext, params: dict):
    """Start the embedded BotSession. 201 + session id; 409 when running."""
    _require_armed(ctx)
    symbol = str(params.get("symbol") or ctx.config.symbol)
    if symbol.strip().upper() != ctx.service.symbol.strip().upper():
        raise ApiError(
            422, "ERR_SYMBOL_MISMATCH",
            "Session symbol must match the configured trading service symbol",
        )
    name = str(params.get("strategy") or "").strip().lower()
    if not name:
        raise ApiError(400, "ERR_VALIDATION", "Field 'strategy' is required")
    strategy = _build_strategy(name, symbol)
    warmup_csv = params.get("warmup_csv") or None
    clear_state = _bool_flag(params.get("clear_state"))

    with _LOCK:
        if ctx.session is not None and ctx.session.is_running:
            raise ApiError(409, "ERR_SESSION_STATE", "A session is already running")
        if clear_state:
            ctx.service.state_store.clear()
        from application.bot_session import BotSession
        session = BotSession(
            service=ctx.service,
            symbol=symbol,
            strategy=strategy,
            adapter=ctx.market_adapter,
            poll_interval=ctx.config.poll_interval_seconds,
            warmup_csv=warmup_csv,
        )
        session.start()
        ctx.session = session
        ctx.started_at = session.started_at or datetime.now(timezone.utc)
        session_id = session.started_at.isoformat() if session.started_at else None

    return 201, {
        "session_id": session_id,
        "mode": ctx.config.mode,
        "symbol": symbol,
        "strategy": strategy.strategy_id,
        "poll_interval_seconds": ctx.config.poll_interval_seconds,
        "is_running": session.is_running,
    }


def handle_stop(ctx: ApiContext, params: dict) -> dict:
    """Authenticated stop remains available after a live safety disarm."""
    with _LOCK:
        session = ctx.session
        if session is None:
            raise ApiError(409, "ERR_SESSION_STATE", "No session has been started")
        if not session.is_running and not ctx.service.is_halted:
            raise ApiError(409, "ERR_SESSION_STATE", "Session is not running")
        stopped_at = datetime.now(timezone.utc)
        session.stop(reason="api session stop")
        if ctx.config.mode == "live":
            ctx.arm.reset()
            ctx.service.disarm_live()

    return {
        "stopped_at": stopped_at.isoformat(),
        "mode": ctx.config.mode,
        "symbol": session.symbol,
        "strategy": session.strategy.strategy_id,
        "is_running": session.is_running,
    }


def handle_strategy(ctx: ApiContext, params: dict) -> dict:
    """Attach/replace the active strategy (validated registry lookup)."""
    _require_armed(ctx)
    name = str(params.get("strategy") or "").strip().lower()
    if not name:
        raise ApiError(400, "ERR_VALIDATION", "Field 'strategy' is required")
    strategy = _build_strategy(name, ctx.config.symbol)
    with _LOCK:
        if ctx.session is not None:
            ctx.session.attach_strategy(strategy)
        else:
            ctx.service.attach_strategy(strategy)
    return {
        "active_strategy": strategy.strategy_id,
        "symbol": strategy.symbol,
    }


def handle_arm(ctx: ApiContext, params: dict) -> dict:
    """LIVE-only: arm real-money execution with the exact phrase (K.4)."""
    if ctx.config.mode != "live":
        raise ApiError(
            409, "ERR_SESSION_STATE", "Arm is live-mode only — paper sessions need no arm"
        )
    phrase = params.get("phrase")
    if phrase is None:
        raise ApiError(400, "ERR_VALIDATION", "Field 'phrase' is required")
    if not ctx.arm.arm(str(phrase)):
        raise ApiError(
            403, "ERR_LIVE_NOT_ARMED",
            "Arm phrase does not match the required confirmation — real-money "
            "trading stays locked",
        )
    try:
        ctx.service.arm_live()
    except RuntimeError as exc:
        ctx.arm.reset()
        code = (
            "ERR_RECONCILIATION_REQUIRED"
            if "reconciliation" in str(exc).lower()
            else "ERR_SAFETY_HALTED"
        )
        raise ApiError(409, code, str(exc)) from exc
    return {"armed": True, "mode": "live"}
