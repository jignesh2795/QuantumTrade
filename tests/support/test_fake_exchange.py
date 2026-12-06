"""Deterministic WP-0 fake-exchange scenario tests."""

from decimal import Decimal

from tests.support.fake_exchange import FakeExchange


class TestFakeExchangeFixtures:
    def test_accept_then_timeout_is_reconcilable_by_same_client_id(self):
        exchange = FakeExchange("accept_then_timeout")
        try:
            exchange.submit_order(
                client_order_id="qt-stable-1", symbol="BTCUSDT", side="BUY",
                quantity=Decimal("0.01"),
            )
            raise AssertionError("expected response-loss timeout")
        except TimeoutError:
            pass
        found = exchange.get_order_by_client_id("qt-stable-1")
        assert found is not None
        assert found.status == "ACCEPTED"
        assert len(exchange.submissions) == 1
        assert exchange.submissions[0]["client_order_id"] == "qt-stable-1"

    def test_delayed_lookup_remains_unknown_until_order_is_visible(self):
        exchange = FakeExchange("delayed_lookup", delayed_lookups=2)
        exchange.submit_order(
            client_order_id="qt-delay", symbol="BTCUSDT", side="BUY",
            quantity=Decimal("1"),
        )
        assert exchange.get_order_by_client_id("qt-delay") is None
        assert exchange.get_order_by_client_id("qt-delay") is None
        assert exchange.get_order_by_client_id("qt-delay").status == "ACCEPTED"

    def test_partial_fill_and_cancel_failure_preserve_known_fill(self):
        exchange = FakeExchange("partial_fill_cancel_failure")
        result = exchange.submit_order(
            client_order_id="qt-partial", symbol="BTCUSDT", side="BUY",
            quantity=Decimal("2"),
        )
        assert result.status == "PARTIALLY_FILLED"
        assert result.filled_quantity == Decimal("1")
        try:
            exchange.cancel_order("qt-partial")
            raise AssertionError("expected ambiguous cancel timeout")
        except TimeoutError:
            pass
        assert exchange.orders["qt-partial"].filled_quantity == Decimal("1")
        assert exchange.cancel_requests == ["qt-partial"]

    def test_definitive_rejection_is_distinct_from_unknown(self):
        exchange = FakeExchange("reject")
        try:
            exchange.submit_order(
                client_order_id="qt-reject", symbol="BTCUSDT", side="BUY",
                quantity=Decimal("1"),
            )
            raise AssertionError("expected definitive rejection")
        except ValueError as exc:
            assert "DEFINITIVE_REJECTION" in str(exc)
        assert exchange.orders == {}
