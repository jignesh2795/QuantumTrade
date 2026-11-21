"""
telegram_notifier.py — Telegram alerts for fills, errors, and daily P&L.

Sends real-time notifications to your Telegram account so you can
monitor the bot from your phone without keeping a terminal open.

Setup (5 minutes):
  1. Message @BotFather on Telegram → /newbot → copy the token
  2. Message your new bot once (so it can find your chat_id)
  3. Run: python telegram_notifier.py --find-chat-id
  4. Set env vars:
       export TELEGRAM_BOT_TOKEN="123456:ABC-your-token"
       export TELEGRAM_CHAT_ID="987654321"

Notifications sent:
  ✅ Order fills  (BUY/SELL, quantity, price, resulting wallet balance)
  ❌ Errors       (exchange failures, circuit breaker, daily loss limit)
  📊 Daily P&L    (summary at midnight UTC)
  🚀 Startup      (bot came online)
  ⏹  Shutdown     (bot stopped, reason)

Design:
  - Sends via stdlib urllib — no external library needed
  - Non-blocking: puts messages on a queue, background thread sends them
  - Silently drops messages if Telegram is unreachable (never crashes trading)
  - Rate limited: max 20 messages/min (Telegram limit is 30)
  - Message deduplication: won't spam the same error repeatedly

Usage:
    # Standalone check
    python telegram_notifier.py --find-chat-id

    # In trading code
    notifier = TelegramNotifier.from_env()
    notifier.start()
    notifier.send_startup(strategy_id="SMA_10_30", symbol="BTCUSDT", balance=Decimal("14"))
    # ... trading loop ...
    notifier.send_fill(side="BUY", qty=Decimal("0.00013"), price=Decimal("50000"), ...)
    notifier.stop()
"""

import json
import os
import queue
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

# Telegram API base
TELEGRAM_API = "https://api.telegram.org/bot{token}/{method}"

# Rate limiting — Telegram allows 30 messages/min per bot; we use 20 to be safe
_MIN_SEND_INTERVAL = 3.0   # seconds between messages → 20/min
_MAX_QUEUE = 50            # drop messages if queue fills (prevents memory bloat)
_SEND_TIMEOUT = 10         # seconds for HTTP request


@dataclass
class TelegramConfig:
    """Telegram bot configuration."""
    bot_token: str
    chat_id: str

    @classmethod
    def from_env(cls) -> "TelegramConfig":
        """Load config from environment variables."""
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
        chat_id = os.environ.get("TELEGRAM_CHAT_ID", "")
        if not token or not chat_id:
            raise ValueError(
                "TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID env vars are required.\n"
                "Run: python telegram_notifier.py --find-chat-id"
            )
        return cls(bot_token=token, chat_id=chat_id)


class TelegramNotifier:
    """
    Async Telegram notifier for trading alerts.

    Enqueues messages and sends them in a background thread so trading
    logic is never blocked by network calls.

    Messages are silently discarded if:
    - Telegram is unreachable (network error)
    - Queue is full (> 50 pending messages)
    - Bot token / chat_id is invalid

    Trading NEVER stops due to notification failures.

    Example:
        >>> notifier = TelegramNotifier.from_env()
        >>> notifier.start()
        >>> notifier.send_fill("BUY", qty, price, balance, symbol="BTCUSDT")
        >>> notifier.stop()
    """

    def __init__(self, config: TelegramConfig, mode: str = "paper") -> None:
        """
        Args:
            config: Telegram bot config
            mode:   "paper" or "live" — shown in notifications header
        """
        self._config = config
        self._mode = mode.upper()
        self._queue: queue.Queue[str] = queue.Queue(maxsize=_MAX_QUEUE)
        self._thread: Optional[threading.Thread] = None
        self._running = False
        self._last_error: Optional[str] = None  # for deduplication

    @classmethod
    def from_env(cls, mode: str = "paper") -> "TelegramNotifier":
        """Create notifier from environment variables."""
        config = TelegramConfig.from_env()
        return cls(config, mode=mode)

    @classmethod
    def disabled(cls) -> "TelegramNotifier":
        """
        Create a no-op notifier that silently discards all messages.

        Use when TELEGRAM_BOT_TOKEN is not set — same API, zero network calls.
        """
        return _DisabledNotifier()

    def start(self) -> None:
        """Start background send thread."""
        self._running = True
        self._thread = threading.Thread(target=self._send_loop, daemon=True, name="telegram-notifier")
        self._thread.start()

    def stop(self) -> None:
        """Drain queue and stop background thread."""
        self._running = False
        if self._thread:
            self._thread.join(timeout=15.0)

    # ─── Notification methods ─────────────────────────────────────────────────

    def send_startup(
        self,
        strategy_id: str,
        symbol: str,
        balance: Decimal,
    ) -> None:
        """Bot came online."""
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        text = (
            f"🚀 *QuantumTrade Online*\n"
            f"Mode: `{self._mode}`\n"
            f"Strategy: `{strategy_id}`\n"
            f"Symbol: `{symbol}`\n"
            f"Balance: `${balance:.4f} USDT`\n"
            f"Time: `{ts}`"
        )
        self._enqueue(text)

    def send_shutdown(self, reason: str, balance: Decimal, pnl: Decimal) -> None:
        """Bot stopped."""
        pnl_emoji = "📈" if pnl >= 0 else "📉"
        text = (
            f"⏹ *QuantumTrade Stopped*\n"
            f"Reason: `{reason}`\n"
            f"Final balance: `${balance:.4f} USDT`\n"
            f"Session P&L: {pnl_emoji} `${pnl:+.4f}`"
        )
        self._enqueue(text)

    def send_fill(
        self,
        side: str,
        qty: Decimal,
        price: Decimal,
        balance: Decimal,
        symbol: str,
        fee: Optional[Decimal] = None,
    ) -> None:
        """Order filled."""
        emoji = "🟢" if side == "BUY" else "🔴"
        ts = datetime.now(timezone.utc).strftime("%H:%M:%S UTC")
        fee_line = f"\nFee: `${fee:.5f}`" if fee else ""
        text = (
            f"{emoji} *{side} Filled* `[{ts}]`\n"
            f"Symbol: `{symbol}`\n"
            f"Qty: `{qty}` @ `${price:,.2f}`\n"
            f"Notional: `${qty * price:.4f}`"
            f"{fee_line}\n"
            f"Balance: `${balance:.4f} USDT`"
        )
        self._enqueue(text)

    def send_error(self, error: str, source: str = "system") -> None:
        """
        Error occurred — deduplicated to prevent spam.

        If the exact same error fires repeatedly, only the first is sent.
        The counter resets when a different error occurs.
        """
        if error == self._last_error:
            return   # deduplicate
        self._last_error = error
        ts = datetime.now(timezone.utc).strftime("%H:%M:%S UTC")
        text = (
            f"⚠️ *Error* `[{ts}]`\n"
            f"Source: `{source}`\n"
            f"`{error[:200]}`"   # truncate very long errors
        )
        self._enqueue(text)

    def send_daily_summary(
        self,
        balance: Decimal,
        day_pnl: Decimal,
        trades: int,
        open_positions: dict[str, Decimal],
    ) -> None:
        """Daily P&L summary — call this around midnight UTC."""
        pnl_emoji = "📈" if day_pnl >= 0 else "📉"
        date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        pos_lines = "\n".join(
            f"  • `{sym}`: `{qty}`" for sym, qty in open_positions.items()
        ) or "  _None_"
        text = (
            f"📊 *Daily Summary* `{date_str}`\n"
            f"Balance: `${balance:.4f} USDT`\n"
            f"Day P&L: {pnl_emoji} `${day_pnl:+.4f}`\n"
            f"Trades: `{trades}`\n"
            f"Open positions:\n{pos_lines}"
        )
        self._enqueue(text)

    def send_circuit_breaker(self, reason: str, price: Decimal) -> None:
        """Circuit breaker triggered."""
        text = (
            f"🛑 *Circuit Breaker Active*\n"
            f"Reason: `{reason}`\n"
            f"Price: `${price:,.2f}`\n"
            f"Trading halted until manual reset."
        )
        self._enqueue(text)

    def send_daily_loss_limit(self, balance: Decimal, limit_pct: Decimal) -> None:
        """Daily loss limit hit."""
        text = (
            f"🛑 *Daily Loss Limit Hit*\n"
            f"Limit: `{limit_pct}%`\n"
            f"Balance: `${balance:.4f} USDT`\n"
            f"Trading halted for the day."
        )
        self._enqueue(text)

    def send_raw(self, text: str) -> None:
        """Send arbitrary text (for testing/custom alerts)."""
        self._enqueue(text)

    # ─── Internal ─────────────────────────────────────────────────────────────

    def _enqueue(self, text: str) -> None:
        """Add message to send queue (non-blocking, drops if full)."""
        try:
            self._queue.put_nowait(text)
        except queue.Full:
            pass   # drop silently — queue overflow means we're flooded

    def _send_loop(self) -> None:
        """Background thread: drains queue and sends to Telegram."""
        last_send = 0.0
        while self._running or not self._queue.empty():
            try:
                text = self._queue.get(timeout=1.0)
            except queue.Empty:
                continue

            # Rate limit
            elapsed = time.monotonic() - last_send
            if elapsed < _MIN_SEND_INTERVAL:
                time.sleep(_MIN_SEND_INTERVAL - elapsed)

            self._send_message(text)
            last_send = time.monotonic()

    def _send_message(self, text: str) -> bool:
        """
        Send a single message to Telegram. Returns True on success.
        Never raises — trading must never be blocked by notification failures.
        """
        url = TELEGRAM_API.format(token=self._config.bot_token, method="sendMessage")
        payload = json.dumps({
            "chat_id":    self._config.chat_id,
            "text":       text,
            "parse_mode": "Markdown",
        }).encode()
        headers = {"Content-Type": "application/json"}

        try:
            req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=_SEND_TIMEOUT) as resp:
                return resp.status == 200
        except Exception:
            return False   # silently suppress all errors


class _DisabledNotifier(TelegramNotifier):
    """No-op notifier — all methods do nothing."""

    def __init__(self) -> None:
        pass

    def start(self) -> None: pass
    def stop(self) -> None: pass
    def send_startup(self, **kwargs) -> None: pass
    def send_shutdown(self, **kwargs) -> None: pass
    def send_fill(self, **kwargs) -> None: pass
    def send_error(self, **kwargs) -> None: pass
    def send_daily_summary(self, **kwargs) -> None: pass
    def send_circuit_breaker(self, **kwargs) -> None: pass
    def send_daily_loss_limit(self, **kwargs) -> None: pass
    def send_raw(self, text: str) -> None: pass
    def _enqueue(self, text: str) -> None: pass


# ─── Standalone helpers ────────────────────────────────────────────────────────

def find_chat_id(bot_token: str) -> None:
    """
    Fetch recent messages to the bot and print the sender's chat_id.
    Run this once after messaging your bot to find your chat_id.
    """
    url = TELEGRAM_API.format(token=bot_token, method="getUpdates")
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            data = json.loads(resp.read().decode())
    except Exception as e:
        print(f"❌ Failed to reach Telegram: {e}")
        return

    if not data.get("ok"):
        print(f"❌ Telegram API error: {data}")
        return

    updates = data.get("result", [])
    if not updates:
        print("⚠️  No messages found. Send any message to your bot first, then retry.")
        return

    print("✅ Found recent messages to your bot:")
    seen = set()
    for update in updates:
        msg = update.get("message", update.get("channel_post", {}))
        chat = msg.get("chat", {})
        chat_id = chat.get("id")
        username = chat.get("username") or chat.get("title") or "?"
        if chat_id and chat_id not in seen:
            seen.add(chat_id)
            print(f"   chat_id: {chat_id}  (from: @{username})")
    print("\nSet this in your environment:")
    print(f'   export TELEGRAM_CHAT_ID="{list(seen)[0]}"')


def test_notification(bot_token: str, chat_id: str) -> None:
    """Send a test message to verify the bot works."""
    notifier = TelegramNotifier(TelegramConfig(bot_token=bot_token, chat_id=chat_id))
    notifier.start()
    notifier.send_raw("🧪 *QuantumTrade test message* — bot is configured correctly!")
    time.sleep(5)   # give queue time to drain
    notifier.stop()
    print("✅ Test message sent — check your Telegram!")


# ─── CLI ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Telegram notifier setup helper")
    parser.add_argument("--find-chat-id", action="store_true",
                        help="Find your chat_id (message your bot first)")
    parser.add_argument("--test", action="store_true",
                        help="Send a test message")
    args = parser.parse_args()

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    if not token:
        print("❌ Set TELEGRAM_BOT_TOKEN environment variable first.")
        print("   Get a token from @BotFather on Telegram → /newbot")
        sys.exit(1)

    if args.find_chat_id:
        print(f"🔍 Looking for recent messages to bot token {token[:10]}...")
        find_chat_id(token)
    elif args.test:
        chat_id = os.environ.get("TELEGRAM_CHAT_ID", "")
        if not chat_id:
            print("❌ Set TELEGRAM_CHAT_ID environment variable first.")
            print("   Run: python telegram_notifier.py --find-chat-id")
            sys.exit(1)
        test_notification(token, chat_id)
    else:
        parser.print_help()
