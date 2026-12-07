"""
live_trade.py — Production live trading runner.

⚠️  THIS USES REAL MONEY. READ BEFORE RUNNING. ⚠️

Prerequisites (in order — do not skip steps):
  1. ✅ Backtesting passes (run_backtest.py shows profit)
  2. ✅ 30 days of profitable paper trading (paper_trade.py)
  3. ✅ Binance testnet validated (orders submitted/filled successfully)
  4. ✅ Telegram alerts working (telegram_notifier.py --test)
  5. ✅ API key has NO withdrawal permission (set on Binance)
  6. ✅ IP whitelist enabled on Binance for your server IP
  7. ✅ You understand the risk: you can lose the entire $14

Safety systems active during live trading:
  - LiveSafetyMonitor: daily loss limit, trade rate, circuit breaker
  - RiskEngine: min notional, max position size, max daily trades
  - Kill-switch: manual emergency stop
  - BalanceReconciler: startup state validation
  - StateStore: crash-safe persistence
  - Telegram: real-time alerts to your phone

Setup:
  export BINANCE_API_KEY="your_live_key"         # NO withdrawal permission
  export BINANCE_API_SECRET="your_live_secret"
  export TELEGRAM_BOT_TOKEN="your_bot_token"     # optional but strongly recommended
  export TELEGRAM_CHAT_ID="your_chat_id"         # optional but strongly recommended

Usage:
  # TESTNET (safe — fake money)
  python live_trade.py --testnet

  # MAINNET (real money — only after validating testnet)
  python live_trade.py

  # Override strategy
  python live_trade.py --strategy rsi --period 14

Controls:
  Ctrl+C — graceful shutdown (closes no positions, saves state, sends alert)

Capital discipline:
  - Start with your $14 allocation only
  - Risk engine caps position at 50% of wallet per trade
  - Daily loss limit: 5% (= $0.70 on $14) → trading halts for the day
  - Scale up ONLY after 3 profitable months of live trading
"""

import argparse
import os
import signal
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from adapters.exchange.binance_adapter import BinanceAdapter
from adapters.exchange.exchange_config import ExchangeConfig
from core.events.domain_event import DomainEvent
from infra.persistence.state_store import StateStore
from infra.reconciler import BalanceReconciler
from modules.strategies.rsi_reversion import RSIReversionStrategy
from modules.strategies.sma_crossover import SMACrossoverStrategy
from telegram_notifier import TelegramNotifier

# ─── Config ───────────────────────────────────────────────────────────────────

LIVE_DB_PATH   = Path(__file__).parent / "data" / "live_trading_state.db"
POLL_INTERVAL  = 60.0    # seconds between price checks
DAILY_LOSS_PCT = Decimal("5")   # 5% daily loss → halt (= $0.70 on $14)
MAX_TRADES_DAY = 5       # maximum fills per day
MAX_POSITION_PCT = Decimal("50")  # max 50% of wallet per position

# ─── Strategy builder ─────────────────────────────────────────────────────────

def build_strategy(args):
    symbol = args.symbol
    if args.strategy == "sma":
        return SMACrossoverStrategy(
            symbol=symbol,
            fast_period=args.fast,
            slow_period=args.slow,
            strategy_id=f"SMA_{args.fast}_{args.slow}",
        )
    elif args.strategy == "rsi":
        return RSIReversionStrategy(
            symbol=symbol,
            rsi_period=args.period,
            oversold=Decimal(str(args.oversold)),
            overbought=Decimal(str(args.overbought)),
            strategy_id=f"RSI_{args.period}_{args.oversold}_{args.overbought}",
        )
    raise ValueError(f"Unknown strategy: {args.strategy}")


# ─── Main session ─────────────────────────────────────────────────────────────

class LiveTradingSession:
    """
    Production live trading session.

    Identical pipeline to paper trading, except:
    - Orders are submitted to real Binance via LiveBrokerAdapter (real fills)
    - Service runs with mode="live" safety profile (5% daily loss, 1% spread)
    - Balance reconciler runs on startup
    - Telegram alerts are strongly recommended

    The trading pipeline (trailing → strategy → risk → execution →
    wallet/position) runs exclusively through
    TradingEngineService.process_snapshot (v1.5.1 consolidation).

    Never run this without completing the 30-day paper trading validation.
    """

    def __init__(
        self,
        strategy,
        symbol:         str,
        adapter:        BinanceAdapter,
        notifier:       TelegramNotifier,
        poll_interval:  float = POLL_INTERVAL,
        testnet:        bool = True,
        max_snapshot_age_seconds: Decimal | None = None,
        max_future_clock_skew_seconds: Decimal | None = None,
    ) -> None:
        self.symbol        = symbol
        self._adapter      = adapter
        self._notifier     = notifier
        self._poll_interval = poll_interval
        self._testnet      = testnet

        # ── Persistence ───────────────────────────────────────────────────────
        self._store = StateStore(LIVE_DB_PATH)

        # ── Reconcile with exchange BEFORE initialising anything else ─────────
        reconciler = BalanceReconciler(adapter=adapter, store=self._store)
        result = reconciler.reconcile(base_asset="USDT", symbol=symbol)
        print(result.report)

        if not result.ok:
            notifier.send_error("Startup reconciliation failed — trading aborted", "reconciler")
            raise RuntimeError("Reconciliation failed — refusing to start live trading")

        # Use exchange-truth values (corrected_wallet contains real balance)
        real_wallet = result.corrected_wallet
        real_positions = result.corrected_positions or {}

        print(f"\n  💰 Live balance (exchange): ${real_wallet.balance:.4f} USDT")

        # ── Core service pipeline (mode="live" → live safety profile) ─────────
        from application.trading_service import TradingEngineService
        from adapters.broker_facade import LiveBrokerAdapter
        self._service = TradingEngineService(
            symbol=symbol,
            initial_balance=real_wallet.balance,
            mode="live",
            db_path=str(LIVE_DB_PATH),
            initial_wallet=real_wallet,
            initial_positions=real_positions,
            max_snapshot_age_seconds=max_snapshot_age_seconds,
            max_future_clock_skew_seconds=max_future_clock_skew_seconds,
        )
        self._service.attach_strategy(strategy)
        self._service.set_broker(
            LiveBrokerAdapter(
                exchange_adapter=adapter,
                event_bus=self._service.event_bus,
                clock=self._service.clock,
            )
        )
        self._service.mark_reconciliation_ready(True)
        if result.free_base_quantity is not None:
            self._service.set_reconciled_free_base_quantity(
                symbol, result.free_base_quantity
            )
        # Construction occurs only after main() has passed the explicit
        # CLI confirmation (or the caller explicitly selected --testnet).
        self._service.arm_live()

        # ── Shared orchestration: BotSession (single tick/poll path) ─────────
        from application.bot_session import BotSession
        self._session = BotSession(
            service=self._service,
            adapter=adapter,   # real market data feed
            symbol=symbol,
            strategy=strategy,
            poll_interval=poll_interval,
            notifier=notifier,
            on_tick=self._on_tick,
        )

        # Expose references for session helpers / status
        self._event_bus = self._service.event_bus
        self._wallet_manager = self._service.wallet_manager
        self._position_manager = self._service.position_manager
        self._safety = self._service.safety_monitor
        self._strategy = strategy

        # ── Tracking ──────────────────────────────────────────────────────────
        self._session_start  = datetime.now(timezone.utc)
        self._start_balance  = real_wallet.balance
        self._day_start_bal  = real_wallet.balance
        self._last_day       = datetime.now(timezone.utc).date()
        self._shutdown_done  = False

        # Console-only subscriptions (fees/rejections). Telegram + logger
        # alerting for fills/rejections is handled by BotSession.
        self._event_bus.subscribe("WalletFeeDebited", self._on_fee)
        self._event_bus.subscribe("OrderRejected", self._on_rejected)

    def tick(self, snapshot) -> None:
        """Forward one tick to BotSession — the single shared tick path."""
        return self._session.tick(snapshot)

    def _on_tick(self, snapshot) -> None:
        """Runner UI hook: tick header + midnight-UTC daily Telegram summary."""
        w = self._wallet_manager.current_wallet
        open_pos = {
            s: p for s, p in self._position_manager.all_positions().items()
            if not p.is_closed
        }
        ts = snapshot.timestamp.strftime("%H:%M:%S UTC")
        print(f"\n[{ts}] Tick #{self._session.tick_count} | "
              f"${snapshot.last_trade_price:,.2f} | "
              f"Wallet: ${w.available:.4f} | "
              f"Pos: {len(open_pos)}")

        # Daily rollover (keyed on exchange snapshot date — the same key
        # BotSession uses for the trade-count reset). The summary is emitted
        # before BotSession resets the counter, so it reports yesterday's
        # trade count.
        today = snapshot.timestamp.date()
        if today != self._last_day:
            self._emit_daily_summary()
            self._day_start_bal = self._wallet_manager.current_wallet.balance
            self._last_day = today

    def _on_rejected(self, event: DomainEvent) -> None:
        """Log order rejections (reason from risk checks)."""
        reason = event.metadata.get("reason", "unknown reason")
        print(f"  ⚠️  Order rejected: {reason}")

    def _on_fee(self, event: DomainEvent) -> None:
        fee = event.metadata.get("fee", "0")
        print(f"  💸 Fee: ${fee}")

    def _emit_daily_summary(self) -> None:
        """Send daily P&L to Telegram at midnight UTC."""
        balance = self._wallet_manager.current_wallet.balance
        day_pnl = balance - self._day_start_bal
        positions = self._position_manager.all_positions()
        open_pos = {
            sym: pos.quantity
            for sym, pos in positions.items()
            if not pos.is_closed
        }
        self._notifier.send_daily_summary(
            balance        = balance,
            day_pnl        = day_pnl,
            trades         = self._service.trade_count,
            open_positions = open_pos,
        )

    def run(self) -> None:
        """Run the session: banner, then BotSession's poll loop."""
        mode_label = "TESTNET" if self._testnet else "⚠️  MAINNET — REAL MONEY"
        print(f"\n{'=' * 60}")
        print(f"  🔴 LIVE TRADING SESSION")
        print(f"{'=' * 60}")
        print(f"  Mode:      {mode_label}")
        print(f"  Symbol:    {self.symbol}")
        print(f"  Strategy:  {self._strategy.strategy_id}")
        print(f"  Balance:   ${self._wallet_manager.current_wallet.balance:.4f} USDT")
        print(f"  Daily loss limit: {DAILY_LOSS_PCT}%")
        print(f"  Max trades/day:   {MAX_TRADES_DAY}")
        print(f"  DB:        {LIVE_DB_PATH}")
        print(f"{'=' * 60}")
        print(f"  Press Ctrl+C to stop\n")

        self._session.start()
        self._session.join()

    def shutdown(self, reason: str = "manual stop") -> None:
        """Graceful shutdown: delegate to BotSession, print session summary."""
        if self._shutdown_done:
            return
        self._shutdown_done = True
        wallet = self._wallet_manager.current_wallet
        pnl = wallet.balance - self._start_balance
        pnl_pct = pnl / self._start_balance * 100 if self._start_balance > 0 else Decimal("0")

        duration = datetime.now(timezone.utc) - self._session_start
        hours = duration.total_seconds() / 3600

        self._session.stop(reason=reason)

        print(f"\n{'=' * 60}")
        print(f"  🔴 LIVE SESSION ENDED: {reason}")
        print(f"{'=' * 60}")
        print(f"  Duration:   {hours:.1f}h ({self._session.tick_count} ticks)")
        print(f"  Trades:     {self._service.trade_count}")
        print(f"  Balance:    ${wallet.balance:.4f}")
        print(f"  P&L:        ${pnl:+.4f} ({pnl_pct:+.2f}%)")
        print(f"  State saved to: {LIVE_DB_PATH}")
        print(f"{'=' * 60}\n")


# ─── Entry point ─────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="QuantumTrade — LIVE TRADING (real money)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
⚠️  DO NOT run this until you have:
  1. 30 days profitable paper trading
  2. Verified testnet with --testnet flag
  3. Read ALL docstrings in this file
  4. Set up Telegram alerts

Testnet first:
  python live_trade.py --testnet

Then mainnet:
  python live_trade.py
        """,
    )
    parser.add_argument("--symbol",     type=str,   default="BTCUSDT")
    parser.add_argument("--strategy",   type=str,   default="sma", choices=["sma", "rsi"])
    parser.add_argument("--testnet",    action="store_true", help="Use Binance testnet")
    parser.add_argument("--interval",   type=float, default=POLL_INTERVAL)
    # SMA
    parser.add_argument("--fast",       type=int,   default=10)
    parser.add_argument("--slow",       type=int,   default=30)
    # RSI
    parser.add_argument("--period",     type=int,   default=14)
    parser.add_argument("--oversold",   type=float, default=30.0)
    parser.add_argument("--overbought", type=float, default=70.0)
    args = parser.parse_args()

    # ── Safety gate: require explicit --testnet OR confirm mainnet ─────────────
    if not args.testnet:
        print("\n" + "⚠️ " * 20)
        print("  YOU ARE ABOUT TO TRADE WITH REAL MONEY")
        print("  This will submit real orders to Binance mainnet.")
        print("⚠️ " * 20)
        confirm = input("\n  Type 'I understand this uses real money' to continue: ")
        if confirm.strip() != "I understand this uses real money":
            print("Aborted.")
            sys.exit(0)

    # ── API key validation ────────────────────────────────────────────────────
    api_key    = os.environ.get("BINANCE_API_KEY", "")
    api_secret = os.environ.get("BINANCE_API_SECRET", "")
    if not api_key or not api_secret:
        print("❌ Set BINANCE_API_KEY and BINANCE_API_SECRET env vars.")
        sys.exit(1)

    # ── Build components ──────────────────────────────────────────────────────
    strategy = build_strategy(args)

    config = ExchangeConfig(
        api_key    = api_key,
        api_secret = api_secret,
        testnet    = args.testnet,
    )
    adapter = BinanceAdapter(config)
    if not adapter.connect():
        print("❌ Cannot connect to Binance. Check API keys and internet.")
        sys.exit(1)

    # Telegram (optional — falls back to disabled if env vars not set)
    mode = "testnet" if args.testnet else "live"
    try:
        notifier = TelegramNotifier.from_env(mode=mode)
        notifier.start()
        print("✅ Telegram alerts active")
    except ValueError:
        print("ℹ️  Telegram not configured — alerts disabled")
        print("   Set TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID to enable alerts")
        notifier = TelegramNotifier.disabled()

    # ── Start session ─────────────────────────────────────────────────────────
    try:
        session = LiveTradingSession(
            strategy      = strategy,
            symbol        = args.symbol,
            adapter       = adapter,
            notifier      = notifier,
            poll_interval = args.interval,
            testnet       = args.testnet,
        )
    except RuntimeError as e:
        print(f"\n❌ STARTUP FAILED: {e}")
        sys.exit(1)

    # ── Signal handlers ───────────────────────────────────────────────────────
    def _signal_handler(sig, frame):
        print("\n⏹  Shutdown signal received...")
        session.shutdown(reason=f"signal {sig}")
        sys.exit(0)

    signal.signal(signal.SIGINT, _signal_handler)
    signal.signal(signal.SIGTERM, _signal_handler)

    # ── Run ───────────────────────────────────────────────────────────────────
    try:
        session.run()
    finally:
        session.shutdown(reason="normal exit")


if __name__ == "__main__":
    main()
