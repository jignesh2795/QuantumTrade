"""
application/bot_session.py — shared session/tick orchestration (v1.6 Step 5, plan E.2).

BotSession is THE shared loop: it owns the glue that paper_trade.py and
live_trade.py currently duplicate (safety pre-checks, equity-based daily-loss
halt, UTC day-rollover trade-count reset, ATR position sizing, regime-aware
strategy switching, indicator warm-up) and drives every tick through
TradingEngineService.process_snapshot — the single authoritative order path.

Layering (E.1/E.3):
    BotSession          — orchestration ONLY (no risk/order/wallet logic)
    TradingEngineService— application trading boundary (submit/process)
    OrderManager        — order + risk decision
    BrokerAdapter       — execution (paper simulated / live real)
    StateStore          — persistence (the service's store)
    EventBus            — wallet/position/order events (single source of truth)

Both runners construct BotSession (runner adoption, Step 6); the API's
session routes (Step 7) drive the same class. BotSession never touches
core/** and never calls OrderManager/RiskEngine/WalletManager mutating
paths directly.

Mode differences live entirely in the service (mode="paper" vs "live"
selects the safety profile and broker); BotSession is mode-agnostic.
"""

import threading
import time
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from core.contracts.market_snapshot import MarketSnapshot
from position_sizer import Candle, PositionSizer
from regime_switcher import RegimeSwitcher
from telegram_notifier import TelegramNotifier

# Candle history kept for ATR position sizing (matches paper session).
ATR_CANDLE_HISTORY = 30


class BotSession:
    """
    Shared session runner: poll loop + one-tick safety/execution pipeline.

    Usage (runners / API):
        session = BotSession(service, adapter, symbol, strategy,
                             poll_interval=60, warmup_csv="data/BTCUSDT_1h.csv",
                             position_sizer=sizer, regime_switcher=switcher,
                             notifier=notifier, logger=logger)
        session.start()   # warmup -> service.start() -> poll thread
        ...
        session.stop()    # save snapshot -> service.stop() -> join thread

    tick(snapshot) is the synchronous pipeline and is safe to drive directly
    (tests, API steps) once the service is started; it is a no-op after
    stop(). The poll thread calls tick() once per poll interval.
    """

    def __init__(
        self,
        service,
        symbol: str,
        strategy,
        adapter=None,
        poll_interval: float = 60.0,
        warmup_csv: Optional[str] = None,
        position_sizer: Optional[PositionSizer] = None,
        regime_switcher: Optional[RegimeSwitcher] = None,
        notifier: Optional[TelegramNotifier] = None,
        logger=None,
        on_tick=None,
    ) -> None:
        self.service = service
        self._adapter = adapter  # market data source: get_market_snapshot(symbol)
        self.symbol = symbol
        self.strategy = strategy
        self.poll_interval = poll_interval
        self.warmup_csv = warmup_csv
        self._position_sizer = position_sizer
        self._regime_switcher = regime_switcher
        self._notifier = notifier if notifier is not None else TelegramNotifier.disabled()
        self._log = logger
        self._on_tick = on_tick  # runner UI hook, called before each tick pipeline

        self.service.attach_strategy(strategy)

        # Shared fill/rejection alerting (Telegram/logger) so both runners and
        # API sessions notify identically from the single event source.
        self.service.event_bus.subscribe("OrderFilled", self._on_fill)
        self.service.event_bus.subscribe("OrderRejected", self._on_rejected)

        # ATR candle history (OHLCV window for dynamic position sizing).
        self._candle_history: "deque[Candle]" = __import__(
            "collections", fromlist=["deque"]
        ).deque(maxlen=ATR_CANDLE_HISTORY)

        # Tracking
        self._started_at: Optional[datetime] = None
        self._poll_count: int = 0
        self._tick_count: int = 0
        self._last_snapshot: Optional[MarketSnapshot] = None
        self._last_day: Optional[object] = None
        self._halted_reason: Optional[str] = None
        self._running = False
        self._closed = False
        self._thread: Optional[threading.Thread] = None

    # ── lifecycle ─────────────────────────────────────────────────────────────

    def start(self) -> None:
        """Warm up indicators, start the service, spawn the poll thread.

        Idempotent: a running poll thread is left untouched.
        """
        if self._thread is not None and self._thread.is_alive():
            return
        if self.service.is_halted:
            active = self.service.state_store.list_active_halts()
            self._halted_reason = active[-1].reason if active else "safety_halt"
            raise RuntimeError(
                f"Cannot restart BotSession while service safety halt is active: {self._halted_reason}"
            )
        if self.warmup_csv:
            self.warmup_from_csv(self.warmup_csv)
        self.service.start()
        self._closed = False
        self._halted_reason = None
        self._running = True
        self._started_at = datetime.now(timezone.utc)
        self._thread = threading.Thread(
            target=self._poll_loop, daemon=True, name="bot-session"
        )
        self._thread.start()
        self._notify_startup()

    def stop(self, reason: str = "session stopped") -> None:
        """Graceful shutdown: stop the loop, persist state, stop the service.

        Idempotent. Saves the current wallet/position snapshot to the
        service's StateStore (same authoritative store the runners use).
        """
        if self._closed:
            return
        self._running = False
        self._closed = True
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=5)
        wallet = self.service.get_wallet()
        positions = self.service.get_positions()
        self.service.state_store.save_snapshot(wallet, positions)
        self.service.stop()
        pnl = wallet.balance - self.service.initial_balance
        self._notifier.send_shutdown(reason=reason, balance=wallet.balance, pnl=pnl)
        self._notifier.stop()
        if self._log is not None:
            self._log.close()

    def join(self, timeout: Optional[float] = None) -> None:
        """Block until the poll thread exits (halt or stop)."""
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def set_adapter(self, adapter) -> None:
        """Attach/replace the market data source (runner wiring)."""
        self._adapter = adapter

    def attach_strategy(self, strategy) -> None:
        """Replace the active strategy (API session-control path).

        Updates both the session's own reference (regime switcher target)
        and the service's active strategy; takes effect on the next tick.
        """
        self.strategy = strategy
        self.service.attach_strategy(strategy)

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def started_at(self) -> Optional[datetime]:
        return self._started_at

    @property
    def poll_count(self) -> int:
        """Snapshots fetched by the poll loop (0 in direct tick() usage)."""
        return self._poll_count

    @property
    def tick_count(self) -> int:
        return self._tick_count

    @property
    def last_snapshot(self) -> Optional[MarketSnapshot]:
        return self._last_snapshot

    @property
    def halted_reason(self) -> Optional[str]:
        return self._halted_reason

    @property
    def is_closed(self) -> bool:
        return self._closed

    # ── warmup ────────────────────────────────────────────────────────────────

    def warmup_from_csv(self, csv_path: str) -> None:
        """Pre-seed strategy indicators from an OHLCV CSV (idempotent)."""
        from modules.data.loader import load_csv

        try:
            snaps = list(load_csv(csv_path, symbol=self.symbol))
        except Exception as exc:  # noqa: BLE001 - warmup is best-effort
            self._log_line(f"  ⚠️  Warm-up CSV unreadable ({exc}) — starting cold")
            return
        if not snaps:
            self._log_line("  ⚠️  Warm-up CSV empty — starting cold")
            return
        closing_prices = [float(s.close_price) for s in snaps]
        if hasattr(self.strategy, "seed_prices"):
            self.strategy.seed_prices(closing_prices)
            self._log_line(
                f"  🌡️  Warmed up {self.strategy.strategy_id} "
                f"with {len(closing_prices)} candles from {csv_path}"
            )
        else:
            self._log_line("  ⚠️  Strategy has no seed_prices() — starting cold")

    # ── poll loop ─────────────────────────────────────────────────────────────

    def _poll_loop(self) -> None:
        while self._running:
            tick_start = time.monotonic()
            if self._adapter is None:
                self._log_line("  ⚠️  No market adapter attached — waiting")
                time.sleep(self.poll_interval)
                continue
            try:
                snapshot = self._adapter.get_market_snapshot(self.symbol)
            except Exception as exc:  # noqa: BLE001 - a failed fetch skips the tick
                self._log_line(f"  ⚠️  Price fetch failed: {exc}")
                self._notifier.send_error(error=str(exc), source="market_feed")
                snapshot = None
            if snapshot is not None:
                self._poll_count += 1
                try:
                    self.tick(snapshot)
                except Exception as exc:  # noqa: BLE001 - keep the loop alive
                    self._log_line(f"  ❌ Tick error: {exc}")
                    self._notifier.send_error(error=str(exc), source="tick")
            elapsed = time.monotonic() - tick_start
            sleep_time = max(0.0, self.poll_interval - elapsed)
            if sleep_time > 0:
                time.sleep(sleep_time)

    # ── single tick (the shared pipeline) ─────────────────────────────────────

    def tick(self, snapshot: MarketSnapshot):
        """
        Run one tick through the full session pipeline.

        Safety (circuit breaker, spread, trade rate) -> equity daily-loss
        halt -> UTC day-rollover trade-count reset -> regime switch -> ATR
        sizing -> service.process_snapshot (trailing stop -> strategy ->
        OrderManager/RiskEngine -> broker -> wallet/position events).

        Returns the service result dict, or None when the tick was blocked
        (safety, halt, or session closed). A no-op after stop().
        """
        if self._closed:
            return None
        if self.service.is_halted:
            self._running = False
            active = self.service.state_store.list_active_halts()
            if active:
                self._halted_reason = active[-1].reason
            return None
        self._tick_count += 1
        self._last_snapshot = snapshot

        # Runner UI hook (tick header / daily summary) before the pipeline.
        if self._on_tick is not None:
            self._on_tick(snapshot)

        self._candle_history.append(
            Candle(snapshot.high_price, snapshot.low_price, snapshot.close_price)
        )

        # UTC day rollover: unified trade-count reset in both modes (E.2).
        today = snapshot.timestamp.date()
        if self._last_day is not None and today != self._last_day:
            self.service.reset_trade_count()
            self._log_line("  📅 New UTC day — trade counter reset")
        self._last_day = today

        # Safety pre-checks (same non-optional glue the runners use today).
        safety = self.service.safety_monitor
        if not safety.is_safe_to_trade(snapshot):
            if safety.is_circuit_breaker_active():
                self._log_line(
                    f"  🛑 Circuit breaker ACTIVE at ${snapshot.last_trade_price}"
                )
                self._notifier.send_circuit_breaker(
                    reason="Circuit breaker active",
                    price=snapshot.last_trade_price,
                )
                self._halt("circuit_breaker", self.service.get_wallet().balance)
            return None

        # Equity-based daily loss (balance + open position value, so a fresh
        # buy is not mistaken for a loss).
        balance = self.service.get_wallet().balance
        equity = self._equity(snapshot)
        if safety.check_daily_loss(balance, current_equity=equity):
            self._halt("daily_loss", balance)
            return None

        # Regime-aware strategy switching (optional).
        if self._regime_switcher is not None:
            switched = self._regime_switcher.feed(snapshot)
            self.strategy = self._regime_switcher.current_strategy()
            self.service.attach_strategy(self.strategy)
            if switched:
                info = self._regime_switcher.current_regime_info()
                msg = (
                    f"🔀 Regime switch → {info['regime'].upper()} "
                    f"(conf: {info['confidence']:.0f}%) → {info['strategy_label']}"
                )
                self._log_line(f"  {msg}")
                if self._log is not None:
                    self._log.trade(msg)
                self._notifier.send_raw(f"📊 *Regime Switch*\n{msg}")

        # ATR-based dynamic position sizing (optional; updates the strategy's
        # position_size_pct before evaluation so quantities are right).
        if (
            self._position_sizer is not None
            and hasattr(self.strategy, "position_size_pct")
        ):
            new_pct = self._position_sizer.size(
                balance, list(self._candle_history), snapshot.last_trade_price
            )
            if new_pct != self.strategy.position_size_pct:
                self.strategy.position_size_pct = new_pct

        # Authoritative trading pipeline (trailing stop -> strategy -> risk ->
        # execution -> wallet/position events).
        result = self.service.process_snapshot(snapshot)
        if result.get("trailing_stop_triggered"):
            msg = (
                f"Trailing stop triggered — position closed at "
                f"${snapshot.last_trade_price}"
            )
            self._log_line(f"  🛑 {msg}")
            if self._log is not None:
                self._log.trade("TRAILING_STOP " + msg)
            self._notifier.send_raw(f"⚠️ *Trailing Stop*\n{msg}")
        return result

    # ── safety state (plan E.2 accessor) ──────────────────────────────────────

    def safety_state(self) -> dict:
        """Breaker / daily-loss / hourly-trades / daily-trades snapshot.

        Read-only: never mutates the safety monitor.
        """
        safety = self.service.safety_monitor
        balance = self.service.get_wallet().balance
        equity = self._equity(self._last_snapshot) if self._last_snapshot else balance
        return {
            "circuit_breaker_active": safety.is_circuit_breaker_active(),
            "daily_loss_limit_exceeded": self._daily_loss_breached(equity),
            "hourly_trades": self._hourly_trades(),
            "daily_trades": self.service.trade_count,
            "halted": self._halted_reason is not None,
            "halted_reason": self._halted_reason,
        }

    # ── helpers ───────────────────────────────────────────────────────────────

    def _equity(self, snapshot: MarketSnapshot) -> Decimal:
        equity = self.service.get_wallet().balance
        for pos in self.service.get_positions().values():
            if not pos.is_closed and pos.quantity > 0:
                equity += pos.quantity * snapshot.last_trade_price
        return equity

    def _daily_loss_breached(self, equity: Decimal) -> bool:
        safety = self.service.safety_monitor
        reference = safety.daily_starting_balance
        if reference <= 0:
            return False
        loss_pct = (reference - equity) / reference * Decimal("100")
        return loss_pct > safety.config.max_loss_per_day_pct

    def _hourly_trades(self) -> int:
        safety = self.service.safety_monitor
        current_hour = datetime.now().replace(minute=0, second=0, microsecond=0)
        return safety._trade_count_by_hour.get(current_hour, 0)

    def _halt(self, reason: str, balance: Decimal) -> None:
        self._halted_reason = reason
        self._running = False
        self.service.latch_halt(
            reason, source="BotSession",
            details={
                "balance": str(balance),
                "daily_starting_balance": str(self.service.safety_monitor.daily_starting_balance),
                "daily_start_date": self.service.clock.now().date().isoformat(),
                "strategy_id": self.strategy.strategy_id,
            },
        )
        limit = self.service.safety_monitor.config.max_loss_per_day_pct
        self._log_line(f"  🛑 Daily loss limit exceeded. Stopping for today.")
        self._notifier.send_daily_loss_limit(balance=balance, limit_pct=limit)

    def _notify_startup(self) -> None:
        wallet = self.service.get_wallet()
        self._notifier.send_startup(
            strategy_id=self.strategy.strategy_id,
            symbol=self.symbol,
            balance=wallet.balance,
        )

    def _on_fill(self, event) -> None:
        payload = getattr(event, "payload", None)
        side = getattr(payload, "side", None) or event.metadata.get("side", "?")
        qty = event.metadata.get("filled_quantity", "0")
        price = event.metadata.get("price", "0")
        balance = self.service.get_wallet().balance
        msg = f"{side} {qty} {self.symbol} @ ${price}"
        if self._log is not None:
            self._log.trade(msg)
        self._notifier.send_fill(
            side=side,
            qty=Decimal(str(qty)),
            price=Decimal(str(price)),
            balance=balance,
            symbol=self.symbol,
        )

    def _on_rejected(self, event) -> None:
        if self._log is not None:
            reason = event.metadata.get("reason", "unknown")
            self._log.trade(f"REJECTED: {reason}")

    def _log_line(self, msg: str) -> None:
        try:
            print(msg)
        except UnicodeEncodeError:
            print(msg.encode("ascii", errors="replace").decode("ascii"))