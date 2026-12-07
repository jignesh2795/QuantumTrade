"""Typed decisions and readiness snapshots for the application trading gate."""

from dataclasses import dataclass


@dataclass(frozen=True)
class GateDecision:
    allowed: bool
    code: str
    reason: str
    retryable: bool = False


@dataclass(frozen=True)
class ServiceReadiness:
    lifecycle: str
    mode: str
    symbol: str
    halted: bool
    active_halt_keys: tuple[str, ...]
    unresolved_order_count: int
    reconciliation_ready: bool
    live_armed: bool
