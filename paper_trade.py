"""
paper_trade.py — Paper trading: real market data, simulated fills, real persistence.

Paper trading is the mandatory validation step between backtesting and live trading.
It uses:
  - REAL price data from Binance (so signals reflect actual market conditions)
  - SIMULATED order fills (no real money moves)
  - REAL persistence (StateStore) so you can stop/restart cleanly
  - REAL risk engine and kill-switch (same rules as live)

This is the system running exactly as it would live, except fills are synthetic.
30 days of profitable paper trading is the minimum bar before going live.

Usage:
  # Paper trade with BinanceAdapter (real prices, no API key auth needed for quotes)
  python paper_trade.py --symbol BTCUSDT --strategy sma --fast 10 --slow 30

  # Paper trade with RSI strategy
  python paper_trade.py --strategy rsi --period 14 --oversold 30 --overbought 70

  # With Binance testnet API key (optional — needed only for order submission testing)
  export BINANCE_API_KEY="your_testnet_key"
  export BINANCE_API_SECRET="your_testnet_secret"
  python paper_trade.py --testnet-orders

  # Reset paper trading state (start fresh)
  python paper_trade.py --reset

Controls:
  Ctrl+C — graceful shutdown (saves state, prints session summary)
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
from core.contracts.market_snapshot import MarketSnapshot
from core.events.domain_event import DomainEvent
from core.wallet.wallet import Wallet
from infra.persistence.state_store import StateStore
from logger import SessionLogger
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
from position_sizer import PositionSizer
from regime_switcher import RegimeSwitcher
from telegram_notifier import TelegramNotifier

# ─── Constants ────────────────────────────────────────────────────────────────

PAPER_DB_PATH     = Path(__file__).parent / "data" / "paper_trading_state.db"
POLL_INTERVAL     = 60.0   # seconds between market checks (1 per minute = 1h candle rhythm)


def build_strategy(args):
    """Construct the strategy from CLI args."""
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
    elif args.strategy == "macd":
        return MACDCrossoverStrategy(
            symbol=symbol,
            fast_period=args.macd_fast,
            slow_period=args.macd_slow,
            signal_period=args.macd_signal,
            strategy_id=f"MACD_{args.macd_fast}_{args.macd_slow}_{args.macd_signal}",
        )
    elif args.strategy == "bollinger":
        return BollingerReversionStrategy(
            symbol=symbol,
            period=args.bb_period,
            std_multiplier=Decimal(str(args.bb_std)),
            strategy_id=f"BB_{args.bb_period}_{args.bb_std}",
        )
    elif args.strategy == "ema":
        return EMACrossoverStrategy(
            symbol=symbol,
            fast_period=args.fast,
            slow_period=args.slow,
            strategy_id=f"EMA_{args.fast}_{args.slow}",
        )
    elif args.strategy == "hma":
        return HMACrossoverStrategy(
            symbol=symbol,
            fast_period=args.fast,
            slow_period=args.slow,
            strategy_id=f"HMA_{args.fast}_{args.slow}",
        )
    elif args.strategy == "supertrend":
        return SupertrendStrategy(
            symbol=symbol,
            period=args.st_period,
            multiplier=Decimal(str(args.st_mult)),
            strategy_id=f"SUPERTREND_{args.st_period}_{args.st_mult}",
        )
    elif args.strategy == "stochastic":
        return StochasticStrategy(
            symbol=symbol,
            k_period=args.k_period,
            d_period=args.d_period,
            oversold=Decimal(str(args.oversold)),
            overbought=Decimal(str(args.overbought)),
            strategy_id=f"STOCH_{args.k_period}_{args.d_period}",
        )
    elif args.strategy == "cci":
        return CCIStrategy(
            symbol=symbol,
            period=args.period,
            threshold=Decimal(str(args.cci_threshold)),
            mode=args.cci_mode,
            strategy_id=f"CCI_{args.period}_{args.cci_mode}",
        )
    elif args.strategy == "donchian":
        return DonchianBreakoutStrategy(
            symbol=symbol,
            entry_period=args.slow,
            exit_period=args.fast,
            strategy_id=f"DONCHIAN_{args.slow}_{args.fast}",
        )
    elif args.strategy == "zscore":
        return ZScoreMeanReversionStrategy(
            symbol=symbol,
            period=args.period,
            strategy_id=f"ZSCORE_{args.period}",
        )
    elif args.strategy == "vwap":
        return VWAPReversionStrategy(
            symbol=symbol,
            band_pct=Decimal(str(args.vwap_band)),
            strategy_id=f"VWAP_{args.vwap_band}",
        )
    elif args.strategy == "candlestick":
        return CandlestickPatternStrategy(
            symbol=symbol,
            lookback=args.candle_lookback,
            buy_threshold=args.candle_threshold,
            strategy_id=f"CANDLE_{args.candle_lookback}_{args.candle_threshold}",
        )
    elif args.strategy == "chartpattern":
        return ChartPatternStrategy(
            symbol=symbol,
            history_bars=args.chart_bars,
            min_strength=args.chart_strength,
            strategy_id=f"CHART_{args.chart_bars}_{args.chart_strength}",
        )
    elif args.strategy == "grid":
        return MicroGridStrategy(
            symbol=symbol,
            grid_pct=Decimal(str(args.grid_pct)),
            position_size_pct=Decimal("0.50"),
            strategy_id=f"GRID_{args.grid_pct}",
        )
    elif args.strategy == "dca":
        return DCAStrategy(
            symbol=symbol,
            buy_interval=args.buy_interval,
            profit_pct=Decimal(str(args.profit_pct)),
            position_size_pct=Decimal("0.50"),
            strategy_id=f"DCA_{args.buy_interval}_{args.profit_pct}",
        )
    else:
        raise ValueError(f"Unknown strategy: {args.strategy}")


class PaperTradingSession:
    """
    Paper trading session manager.

    Wires:
      BinanceAdapter (real prices) → Strategy → RiskEngine → SimulatedFill → StateStore

    The key difference from live trading:
      - Order fills are synthetic (immediate, at ask price)
      - No real Binance orders are submitted
      - Everything else is identical to live
    """

    def __init__(self, strategy, symbol: str, initial_balance: Decimal,
                 poll_interval: float = POLL_INTERVAL, reset: bool = False,
                 notifier: TelegramNotifier | None = None,
                 regime_switch: bool = False,
                 atr_sizing: bool = True,
                 trailing_stop_pct: float | None = None,
                 max_snapshot_age_seconds: Decimal | None = None,
                 max_future_clock_skew_seconds: Decimal | None = None):
        self.symbol = symbol
        self.poll_interval = poll_interval

        # ── Persistence ───────────────────────────────────────────────────────
        self.store = StateStore(PAPER_DB_PATH)
        if reset:
            self.store.clear()
            print("🔄 Paper trading state cleared — fresh start")

        # ── Load or initialise wallet ─────────────────────────────────────────
        saved_wallet, saved_positions = self.store.load()
        if saved_wallet is not None:
            starting_wallet = saved_wallet
            print(f"📂 Restored state: ${saved_wallet.balance:.4f} USDT "
                  f"| {len(saved_positions)} open position(s)")
        else:
            starting_wallet = Wallet(balance=initial_balance)
            print(f"🆕 Fresh paper trading session: ${initial_balance} USDT")

        # ── Core Application Service Pipeline ──────────────────────────────────
        from application.trading_service import TradingEngineService
        self.service = TradingEngineService(
            symbol=symbol,
            initial_balance=starting_wallet.balance,
            mode="paper",
            db_path=str(PAPER_DB_PATH),
            trailing_stop_pct=trailing_stop_pct,
            max_snapshot_age_seconds=max_snapshot_age_seconds,
            max_future_clock_skew_seconds=max_future_clock_skew_seconds,
        )
        self.service.attach_strategy(strategy)

        # Expose references to preserve existing helper behavior
        self.event_bus = self.service.event_bus
        self.clock = self.service.clock
        self.wallet_manager = self.service.wallet_manager
        self.position_manager = self.service.position_manager
        self.risk_engine = self.service.risk_engine
        self.order_manager = self.service.order_manager
        self.execution_engine = self.service.execution_engine
        self.safety = self.service.safety_monitor
        self.strategy = strategy

        # ── Attach persistence ────────────────────────────────────────────────
        # TradingEngineService already attaches its own StateStore (same DB);
        # reuse it so wallet/position events are not written twice (duplicate
        # event_log rows) and shutdown saves go to the same authoritative store.
        self.store = self.service.state_store

        # ── Session logger ─────────────────────────────────────────────
        self._log = SessionLogger(mode="paper")

        # ── Telegram notifier ─────────────────────────────────────────────
        self._notifier = notifier if notifier is not None else TelegramNotifier.disabled()
        self._notifier.start()

        # ── Optional regime switcher / ATR sizing (driven by BotSession) ──────
        self._regime_switcher: RegimeSwitcher | None = None
        if regime_switch:
            self._regime_switcher = RegimeSwitcher(symbol=symbol)
            print("  🔀 Regime-aware strategy switching ENABLED")
        self._position_sizer = (
            PositionSizer(
                risk_pct=Decimal("0.01"),
                atr_period=14,
                atr_multiplier=2,
                min_pct=Decimal("0.20"),
                max_pct=Decimal("0.50"),
            )
            if atr_sizing
            else None
        )
        self._trailing_stop_pct: float | None = trailing_stop_pct

        # ── Shared orchestration: BotSession (single tick/poll path) ──────────
        from application.bot_session import BotSession
        self._session = BotSession(
            service=self.service,
            adapter=None,  # attached via attach_adapter() before run()
            symbol=symbol,
            strategy=strategy,
            poll_interval=poll_interval,
            position_sizer=self._position_sizer,
            regime_switcher=self._regime_switcher,
            notifier=self._notifier,
            logger=self._log,
            on_tick=self._on_tick,
        )

        # ── Tracking (session summary / daily Telegram summary) ───────────────
        self._session_start = datetime.now(timezone.utc)
        self._start_balance = starting_wallet.balance
        self._last_daily_summary_date: str | None = None  # YYYY-MM-DD
        self._shutdown_done = False

        # Console-only subscriptions (fills/fees/rejections). Telegram + logger
        # alerting for fills/rejections is handled by BotSession.
        self.event_bus.subscribe("OrderFilled", self._on_fill)
        self.event_bus.subscribe("WalletFeeDebited", self._on_fee)
        self.event_bus.subscribe("OrderRejected", self._on_rejected)

    def attach_adapter(self, adapter: BinanceAdapter) -> None:
        """Attach a live Binance adapter for real price data."""
        self._session.set_adapter(adapter)

    def warmup_from_csv(self, csv_path: str, symbol: str = "BTCUSDT") -> None:
        """Pre-seed strategy indicators from a CSV (delegated to BotSession)."""
        self._session.warmup_from_csv(csv_path)

    def tick(self, snapshot: MarketSnapshot):
        """Forward one tick to BotSession — the single shared tick path."""
        return self._session.tick(snapshot)

    def _on_tick(self, snapshot: MarketSnapshot) -> None:
        """Runner UI hook: tick header + UTC daily Telegram summary."""
        w = self.wallet_manager.current_wallet
        positions = self.position_manager.all_positions()
        open_pos = {s: p for s, p in positions.items() if not p.is_closed}

        ts_str = snapshot.timestamp.strftime("%Y-%m-%d %H:%M:%S UTC")
        print(f"\n[{ts_str}] Tick #{self._session.tick_count} | "
              f"${snapshot.last_trade_price} | "
              f"Wallet: ${w.available:.4f} | "
              f"Positions: {len(open_pos)} | "
              f"Strategy: {self.strategy.strategy_id}")

        self._maybe_send_daily_summary(snapshot)

    def _on_fill(self, event: DomainEvent) -> None:
        """Log fills to console (Telegram/logger handled by BotSession)."""
        m = event.metadata
        side = m.get("side", "?")
        qty  = m.get("filled_quantity", "?")
        price = m.get("price", "?")
        symbol = m.get("symbol", "?")
        ts = event.timestamp.strftime("%H:%M:%S")
        emoji = "🟢" if side == "BUY" else "🔴"
        print(f"  {emoji} [{ts}] {side} {qty} {symbol} @ ${price}")

    def _on_fee(self, event: DomainEvent) -> None:
        """Log fees to console."""
        fee = event.metadata.get("fee", "?")
        print(f"  💸 Fee: ${fee}")

    def _on_rejected(self, event: DomainEvent) -> None:
        """Log order rejections (reason from risk checks)."""
        reason = event.metadata.get("reason", "unknown reason")
        print(f"  ⚠️  Order rejected: {reason}")

    def run(self) -> None:
        """Run the session: banner, then BotSession's poll loop."""
        print(f"\n{'=' * 60}")
        print(f"  📄 PAPER TRADING SESSION")
        print(f"{'=' * 60}")
        print(f"  Symbol:    {self.symbol}")
        print(f"  Strategy:  {self.strategy.strategy_id}")
        print(f"  Balance:   ${self.wallet_manager.current_wallet.balance:.4f} USDT")
        print(f"  Interval:  {self.poll_interval:.0f}s")
        print(f"  DB:        {PAPER_DB_PATH}")
        if self._regime_switcher:
            print(f"  Mode:      Regime-aware switching")
        if self._position_sizer is not None:
            print(f"  Sizing:    ATR-based dynamic (1% risk, 14-period)")
        else:
            print(f"  Sizing:    Fixed (strategy default)")
        if self._trailing_stop_pct is not None:
            print(f"  Trail:     {self._trailing_stop_pct:.1f}% trailing stop ENABLED")
        print(f"{'=' * 60}")
        print(f"  Press Ctrl+C to stop cleanly\n")

        self._session.start()
        self._session.join()

    def _maybe_send_daily_summary(self, snapshot: MarketSnapshot) -> None:
        """Send a daily Telegram summary once per calendar day (UTC)."""
        today = snapshot.timestamp.strftime("%Y-%m-%d")
        if today == self._last_daily_summary_date:
            return
        # Only send once the date actually changes (not on the very first tick)
        if self._last_daily_summary_date is not None:
            wallet = self.wallet_manager.current_wallet
            pnl = wallet.balance - self._start_balance
            positions = self.position_manager.all_positions()
            open_pos = {
                s: p.quantity
                for s, p in positions.items()
                if not p.is_closed
            }
            self._notifier.send_daily_summary(
                balance=wallet.balance,
                day_pnl=pnl,
                trades=self.service.trade_count,
                open_positions=open_pos,
            )
            print(f"\n  📊 Daily summary sent to Telegram ({self._last_daily_summary_date})")
        self._last_daily_summary_date = today

    def shutdown(self) -> None:
        """Graceful shutdown: delegate to BotSession, print session summary."""
        if self._shutdown_done:
            return
        self._shutdown_done = True
        print(f"\n\n{'=' * 60}")
        print(f"  📄 PAPER TRADING SESSION ENDED")
        print(f"{'=' * 60}")

        self._session.stop(reason="User requested")

        # Session summary
        wallet = self.wallet_manager.current_wallet
        positions = self.position_manager.all_positions()
        duration = datetime.now(timezone.utc) - self._session_start
        hours = duration.total_seconds() / 3600
        pnl = wallet.balance - self._start_balance
        trade_count = self.service.trade_count
        pnl_pct = (pnl / self._start_balance * 100) if self._start_balance > 0 else Decimal("0")

        print(f"  Duration:    {hours:.1f}h ({self._session.tick_count} ticks)")
        print(f"  Trades:      {trade_count}")
        print(f"  Start bal:   ${self._start_balance:.4f}")
        print(f"  End bal:     ${wallet.balance:.4f}")
        print(f"  Session P&L: ${pnl:+.4f} ({pnl_pct:+.2f}%)")

        open_pos = {s: p for s, p in positions.items() if not p.is_closed}
        if open_pos:
            print(f"\n  Open Positions:")
            for sym, pos in open_pos.items():
                print(f"    {sym}: {pos.quantity} @ ${pos.avg_price}")

        print(f"\n  State saved to: {PAPER_DB_PATH}")
        print(f"{'=' * 60}\n")


def main():
    parser = argparse.ArgumentParser(
        description="QuantumTrade Paper Trading",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python paper_trade.py                              # SMA 10/30, BTCUSDT
  python paper_trade.py --strategy rsi               # RSI 14, 30/70
  python paper_trade.py --strategy macd              # MACD 12/26/9
  python paper_trade.py --strategy bollinger         # Bollinger 20/2
  python paper_trade.py --fast 5 --slow 20           # SMA 5/20
  python paper_trade.py --symbol ETHUSDT             # Different pair
  python paper_trade.py --interval 300               # Check every 5 min
  python paper_trade.py --regime-switch              # Auto-switch strategy by regime
  python paper_trade.py --reset                      # Fresh start

Telegram alerts (optional):
  export TELEGRAM_BOT_TOKEN="your_token"
  export TELEGRAM_CHAT_ID="your_chat_id"
  python paper_trade.py  # will auto-detect and send alerts

Minimum recommended run: 30 days before going live.
        """,
    )
    parser.add_argument("--symbol",    type=str,   default="BTCUSDT")
    parser.add_argument("--strategy",  type=str,   default="sma",
                        choices=["sma", "ema", "hma", "macd", "bollinger",
                                 "rsi", "stochastic", "cci", "supertrend",
                                 "donchian", "zscore", "vwap",
                                 "candlestick", "chartpattern",
                                 "grid", "dca"])
    parser.add_argument("--balance",   type=float, default=14.0,
                        help="Starting balance in USDT (only used on first run)")
    parser.add_argument("--interval",  type=float, default=POLL_INTERVAL,
                        help=f"Seconds between price checks (default: {POLL_INTERVAL})")
    parser.add_argument("--warmup-csv", type=str,   default="data/BTCUSDT_1h.csv",
                        help="CSV to seed strategy indicators (default: data/BTCUSDT_1h.csv)")
    parser.add_argument("--no-warmup",  action="store_true",
                        help="Skip indicator warm-up (start cold)")
    parser.add_argument("--reset",     action="store_true",
                        help="Clear saved state and start fresh")
    parser.add_argument("--regime-switch", action="store_true",
                        help="Auto-switch strategy based on detected market regime")
    parser.add_argument("--no-atr-sizing", action="store_true",
                        help="Disable ATR-based dynamic position sizing (use strategy default)")
    parser.add_argument("--trailing-stop", type=float, default=None, metavar="PCT",
                        help="Trailing stop: close position if price drops PCT%% from peak (e.g. 5.0)")
    # SMA options
    parser.add_argument("--fast",      type=int,   default=10)
    parser.add_argument("--slow",      type=int,   default=30)
    # RSI options
    parser.add_argument("--period",      type=int,   default=14)
    parser.add_argument("--oversold",    type=float, default=30.0)
    parser.add_argument("--overbought",  type=float, default=70.0)
    # MACD options
    parser.add_argument("--macd-fast",   type=int,   default=12)
    parser.add_argument("--macd-slow",   type=int,   default=26)
    parser.add_argument("--macd-signal", type=int,   default=9)
    # Bollinger options
    parser.add_argument("--bb-period",   type=int,   default=20)
    parser.add_argument("--bb-std",      type=float, default=2.0,
                        help="Bollinger band std multiplier (default: 2.0)")
    # Supertrend options
    parser.add_argument("--st-period",   type=int,   default=10)
    parser.add_argument("--st-mult",     type=float, default=3.0,
                        help="Supertrend ATR multiplier (default: 3.0)")
    # Stochastic options
    parser.add_argument("--k-period",    type=int,   default=14)
    parser.add_argument("--d-period",    type=int,   default=3)
    # CCI options
    parser.add_argument("--cci-threshold", type=float, default=100.0)
    parser.add_argument("--cci-mode",    type=str,   default="momentum",
                        choices=["momentum", "reversion"])
    # VWAP options
    parser.add_argument("--vwap-band",   type=float, default=0.015,
                        help="VWAP deviation %% to trigger signal (default: 0.015 = 1.5%%)")
    # Candlestick pattern options
    parser.add_argument("--candle-lookback",  type=int,   default=5,
                        help="Number of recent candles to scan for patterns (default: 5)")
    parser.add_argument("--candle-threshold", type=int,   default=4,
                        help="Minimum pattern score to trigger trade (default: 4)")
    # Chart pattern options
    parser.add_argument("--chart-bars",     type=int,   default=50,
                        help="History bars for chart pattern detection (default: 50)")
    parser.add_argument("--chart-strength", type=int,   default=2,
                        help="Minimum pattern strength 1-3 (default: 2)")
    # Grid options
    parser.add_argument("--grid-pct",   type=float, default=1.0,
                        help="Grid spacing %% (default: 1.0)")
    # DCA options
    parser.add_argument("--buy-interval",type=int,   default=24,
                        help="DCA candles between buys (default: 24)")
    parser.add_argument("--profit-pct",  type=float, default=2.0,
                        help="DCA profit target %% (default: 2.0)")
    args = parser.parse_args()

    # ── Build Telegram notifier (auto-detect from env) ────────────────────────
    token   = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID",   "")
    if token and chat_id:
        from telegram_notifier import TelegramConfig
        notifier = TelegramNotifier(TelegramConfig(bot_token=token, chat_id=chat_id))
        print("📱 Telegram notifications ENABLED")
    else:
        notifier = TelegramNotifier.disabled()
        print("📱 Telegram notifications disabled (set TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID to enable)")

    # ── Build strategy ────────────────────────────────────────────────────────
    strategy = build_strategy(args)

    # ── Build session ─────────────────────────────────────────────────────────
    session = PaperTradingSession(
        strategy=strategy,
        symbol=args.symbol,
        initial_balance=Decimal(str(args.balance)),
        poll_interval=args.interval,
        reset=args.reset,
        notifier=notifier,
        regime_switch=args.regime_switch,
        atr_sizing=not args.no_atr_sizing,
        trailing_stop_pct=args.trailing_stop,
    )

    # ── Connect to Binance (public endpoints — no API key needed for prices) ──
    config = ExchangeConfig(
        api_key    = os.environ.get("BINANCE_API_KEY",    "no_key"),
        api_secret = os.environ.get("BINANCE_API_SECRET", "no_secret"),
        testnet    = True,
    )
    adapter = BinanceAdapter(config)

    # Try to connect — will fail auth but public endpoints work without key
    print("🌐 Connecting to Binance for live price data...")
    try:
        # Only ping — skip account check if no real API key
        adapter._get_public("/api/v3/ping")
        adapter._sync_server_time()
        adapter._connected = True
        print("✅ Connected (public endpoints — no API key required for quotes)")
    except Exception as e:
        print(f"❌ Cannot reach Binance: {e}")
        print("   Check internet connection.")
        sys.exit(1)

    session.attach_adapter(adapter)

    # ── Warm up strategy indicators from CSV ──────────────────────────────────
    if not args.no_warmup:
        session.warmup_from_csv(args.warmup_csv, symbol=args.symbol)
    else:
        print("  ❄️  Warm-up skipped — starting cold")

    # ── Signal handling — Ctrl+C triggers clean shutdown ─────────────────────
    def _signal_handler(sig, frame):
        print("\n\n⏹  Shutdown requested...")
        session.shutdown()
        sys.exit(0)

    signal.signal(signal.SIGINT, _signal_handler)
    signal.signal(signal.SIGTERM, _signal_handler)

    # ── Run ───────────────────────────────────────────────────────────────────
    try:
        session.run()
    except KeyboardInterrupt:
        pass
    finally:
        session.shutdown()


if __name__ == "__main__":
    main()
