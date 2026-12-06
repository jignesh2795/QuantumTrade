"""Deterministic fake exchange for WP-0 recovery and failure-path tests."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any


@dataclass(frozen=True)
class FakeExchangeOrder:
    client_order_id: str
    exchange_order_id: str
    status: str
    requested_quantity: Decimal
    filled_quantity: Decimal = Decimal("0")
    average_fill_price: Decimal | None = None


class FakeExchange:
    """Fake transport with explicit accept/timeout/reconciliation scenarios.

    Modes:
      - accept_then_timeout: exchange stores order, submit raises timeout.
      - delayed_lookup: order becomes visible after N not-found lookups.
      - partial_fill_cancel_failure: returns a partial fill; cancel raises.
      - reject: definitive rejection.
      - accept: immediate accepted order.
    """

    def __init__(self, mode: str = "accept", *, delayed_lookups: int = 0) -> None:
        allowed = {
            "accept", "accept_then_timeout", "delayed_lookup",
            "partial_fill_cancel_failure", "reject",
        }
        if mode not in allowed:
            raise ValueError(f"Unsupported fake exchange mode: {mode}")
        self.mode = mode
        self.delayed_lookups = delayed_lookups
        self.submissions: list[dict[str, Any]] = []
        self.orders: dict[str, FakeExchangeOrder] = {}
        self.lookup_count: dict[str, int] = {}
        self.cancel_requests: list[str] = []

    def submit_order(
        self, *, client_order_id: str, symbol: str, side: str,
        quantity: Decimal, order_type: str = "MARKET",
        price: Decimal | None = None,
    ) -> FakeExchangeOrder:
        request = {
            "client_order_id": client_order_id, "symbol": symbol,
            "side": side, "quantity": Decimal(str(quantity)),
            "order_type": order_type, "price": None if price is None else Decimal(str(price)),
        }
        self.submissions.append(request)
        if self.mode == "reject":
            raise ValueError("FAKE_DEFINITIVE_REJECTION")
        if self.mode == "partial_fill_cancel_failure":
            order = FakeExchangeOrder(
                client_order_id, f"fake-{len(self.submissions)}", "PARTIALLY_FILLED",
                request["quantity"], request["quantity"] / Decimal("2"), Decimal("100"),
            )
        else:
            order = FakeExchangeOrder(
                client_order_id, f"fake-{len(self.submissions)}", "ACCEPTED",
                request["quantity"], Decimal("0"), None,
            )
        self.orders[client_order_id] = order
        if self.mode == "accept_then_timeout":
            raise TimeoutError("FAKE_ACCEPTED_THEN_RESPONSE_LOST")
        return order

    def get_order_by_client_id(self, client_order_id: str) -> FakeExchangeOrder | None:
        count = self.lookup_count.get(client_order_id, 0)
        self.lookup_count[client_order_id] = count + 1
        if self.mode == "delayed_lookup" and count < self.delayed_lookups:
            return None
        return self.orders.get(client_order_id)

    def cancel_order(self, client_order_id: str) -> FakeExchangeOrder:
        self.cancel_requests.append(client_order_id)
        order = self.orders.get(client_order_id)
        if order is None:
            raise LookupError("FAKE_ORDER_NOT_FOUND")
        if self.mode == "partial_fill_cancel_failure":
            raise TimeoutError("FAKE_CANCEL_OUTCOME_UNKNOWN")
        cancelled = FakeExchangeOrder(
            order.client_order_id, order.exchange_order_id, "CANCELED",
            order.requested_quantity, order.filled_quantity, order.average_fill_price,
        )
        self.orders[client_order_id] = cancelled
        return cancelled
