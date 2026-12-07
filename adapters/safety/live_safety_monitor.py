"""Deterministic, clock-injected safety observations and read-only submission checks."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID
from decimal import Decimal

from core.contracts.market_snapshot import MarketSnapshot
from core.time.clock import Clock, SystemClock


@dataclass(frozen=True)
class LiveSafetyConfig:
    max_loss_per_day_pct: Decimal = Decimal("5")
    max_trades_per_hour: int = 100
    max_spread_pct: Decimal = Decimal("1")
    max_price_move_pct: Decimal = Decimal("10")
    position_check_interval_seconds: int = 300


class LiveSafetyMonitor:
    """Stateful snapshot observer plus read-only per-submission evaluator."""

    def __init__(
        self,
        config: LiveSafetyConfig,
        starting_balance: Decimal,
        clock: Clock | None = None,
    ) -> None:
        self.config = config
        self.clock = clock or SystemClock()
        self.starting_balance = starting_balance
        self.daily_starting_balance = starting_balance
        now = self._utc_now()
        self._trade_count_by_hour: dict[datetime, int] = {}
        self._last_price: Decimal | None = None
        self._last_snapshot_id = None
        self._circuit_breaker_active = False
        self._last_position_check = now
        self._daily_reset_time = now.replace(hour=0, minute=0, second=0, microsecond=0)

    @staticmethod
    def _validate_utc(value: datetime, field: str) -> None:
        if value.tzinfo is None or value.utcoffset() is None or value.utcoffset().total_seconds() != 0:
            raise ValueError(f"{field} must be UTC-aware")

    def _utc_now(self) -> datetime:
        now = self.clock.now()
        self._validate_utc(now, "clock.now()")
        return now

    def observe_snapshot(
        self,
        snapshot: MarketSnapshot,
        *,
        now_utc: datetime | None = None,
        current_equity: Decimal | None = None,
    ) -> bool:
        """Advance state once per snapshot; return False when breaker is active."""
        now = now_utc or self._utc_now()
        self._validate_utc(now, "now_utc")
        self._validate_utc(snapshot.timestamp, "snapshot.timestamp")
        if snapshot.snapshot_id == self._last_snapshot_id:
            return not self._circuit_breaker_active

        if now.date() > self._daily_reset_time.date() and current_equity is not None:
            if not current_equity.is_finite() or current_equity < 0:
                raise ValueError("current_equity must be finite and non-negative")
            self.daily_starting_balance = current_equity
            self._daily_reset_time = now.replace(hour=0, minute=0, second=0, microsecond=0)

        self._last_snapshot_id = snapshot.snapshot_id
        if self._circuit_breaker_active:
            return False
        if not self._check_price_movement(snapshot):
            self._circuit_breaker_active = True
            return False
        return True

    def evaluate_submission(
        self,
        snapshot: MarketSnapshot,
        *,
        current_balance: Decimal,
        current_equity: Decimal | None = None,
        now_utc: datetime | None = None,
    ) -> tuple[bool, str | None]:
        """Read-only safety gate. It never changes price or daily baselines."""
        now = now_utc or self._utc_now()
        self._validate_utc(now, "now_utc")
        if self._circuit_breaker_active:
            return False, "CIRCUIT_BREAKER"
        if not self._check_spread(snapshot):
            return False, "SPREAD_LIMIT"
        if not self._check_trade_rate(now):
            return False, "HOURLY_TRADE_LIMIT"
        reference = current_equity if current_equity is not None else current_balance
        if not reference.is_finite() or reference < 0:
            return False, "INVALID_EQUITY"
        if self.daily_starting_balance > 0:
            loss_pct = (
                (self.daily_starting_balance - reference)
                / self.daily_starting_balance
                * Decimal("100")
            )
            if loss_pct > self.config.max_loss_per_day_pct:
                return False, "DAILY_LOSS_LIMIT"
        return True, None

    def is_safe_to_trade(self, snapshot: MarketSnapshot) -> bool:
        """Compatibility wrapper; application code uses observation/evaluation separately."""
        self.observe_snapshot(snapshot)
        ok, _ = self.evaluate_submission(
            snapshot,
            current_balance=self.daily_starting_balance,
            now_utc=self._utc_now(),
        )
        return ok

    def record_trade(self, now_utc: datetime | None = None) -> None:
        """Record one confirmed fill in its UTC hour bucket."""
        now = now_utc or self._utc_now()
        self._validate_utc(now, "now_utc")
        current_hour = now.replace(minute=0, second=0, microsecond=0)
        self._prune_old_hours(current_hour)
        self._trade_count_by_hour[current_hour] = (
            self._trade_count_by_hour.get(current_hour, 0) + 1
        )

    def check_daily_loss(
        self,
        current_balance: Decimal,
        current_equity: Decimal | None = None,
        now_utc: datetime | None = None,
    ) -> bool:
        """Compatibility method with UTC rollover and explicit None handling."""
        now = now_utc or self._utc_now()
        self._validate_utc(now, "now_utc")
        reference = current_equity if current_equity is not None else current_balance
        if now.date() > self._daily_reset_time.date():
            if not reference.is_finite() or reference < 0:
                raise ValueError("daily baseline must be finite and non-negative")
            self.daily_starting_balance = reference
            self._daily_reset_time = now.replace(hour=0, minute=0, second=0, microsecond=0)
            return False
        if not reference.is_finite() or reference < 0:
            raise ValueError("equity must be finite and non-negative")
        if self.daily_starting_balance == 0:
            return False
        loss_pct = (
            (self.daily_starting_balance - reference)
            / self.daily_starting_balance
            * Decimal("100")
        )
        return loss_pct > self.config.max_loss_per_day_pct

    def reset_circuit_breaker(self) -> None:
        self._circuit_breaker_active = False
        self._last_price = None
        self._last_snapshot_id = None

    def restore_price_baseline(
        self, price: Decimal, snapshot_id: str, timestamp: datetime
    ) -> None:
        """Restore the last accepted market price after a process restart."""
        if not price.is_finite() or price <= 0:
            raise ValueError("price baseline must be finite and positive")
        self._validate_utc(timestamp, "price baseline timestamp")
        try:
            restored_id = UUID(str(snapshot_id))
        except (TypeError, ValueError) as exc:
            raise ValueError("snapshot_id must be a valid UUID") from exc
        self._last_price = price
        self._last_snapshot_id = restored_id

    def restore_daily_baseline(self, equity: Decimal, utc_date: str) -> None:
        """Restore the persisted daily-start equity without clearing any halt."""
        if not equity.is_finite() or equity < 0:
            raise ValueError("daily baseline equity must be finite and non-negative")
        try:
            day = datetime.strptime(utc_date, "%Y-%m-%d").date()
        except (TypeError, ValueError) as exc:
            raise ValueError("utc_date must use YYYY-MM-DD") from exc
        self.daily_starting_balance = equity
        self._daily_reset_time = datetime(
            day.year, day.month, day.day, tzinfo=timezone.utc
        )

    @property
    def daily_reset_date(self):
        return self._daily_reset_time.date()

    def is_circuit_breaker_active(self) -> bool:
        return self._circuit_breaker_active

    def _check_price_movement(self, snapshot: MarketSnapshot) -> bool:
        current_price = snapshot.last_trade_price
        if not current_price.is_finite() or current_price <= 0:
            return False
        if self._last_price is None:
            self._last_price = current_price
            return True
        price_move_pct = abs(
            (current_price - self._last_price) / self._last_price * Decimal("100")
        )
        self._last_price = current_price
        return price_move_pct <= self.config.max_price_move_pct

    def _check_spread(self, snapshot: MarketSnapshot) -> bool:
        if snapshot.bid_price is None or snapshot.ask_price is None:
            return True
        mid = (snapshot.bid_price + snapshot.ask_price) / Decimal("2")
        if mid <= 0:
            return False
        spread_pct = (snapshot.ask_price - snapshot.bid_price) / mid * Decimal("100")
        return spread_pct <= self.config.max_spread_pct

    def _check_trade_rate(self, now_utc: datetime) -> bool:
        current_hour = now_utc.replace(minute=0, second=0, microsecond=0)
        return self._trade_count_by_hour.get(current_hour, 0) < self.config.max_trades_per_hour

    def _prune_old_hours(self, current_hour: datetime) -> None:
        cutoff = current_hour - timedelta(hours=24)
        self._trade_count_by_hour = {
            hour: count for hour, count in self._trade_count_by_hour.items()
            if hour >= cutoff
        }
