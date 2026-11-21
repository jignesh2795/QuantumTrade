"""
test_serialization.py — JSON-safe conversion invariants (v1.6).

Every Decimal MUST serialize as a string; timestamps are ISO-8601 UTC 'Z'.
"""

from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from api.serialization import (
    dumps,
    dt_to_iso,
    error_response,
    ok_response,
    to_jsonable,
)


class TestToJsonable:
    def test_decimal_serializes_as_string_not_float(self) -> None:
        for value in (Decimal("49.95"), Decimal("5.50"), Decimal("0")):
            assert to_jsonable(value) == str(value)
            assert not isinstance(to_jsonable(value), float)

    def test_nested_decimals_stay_strings(self) -> None:
        result = to_jsonable({"balance": Decimal("100.00"), "reserved": Decimal("0")})
        assert result == {"balance": "100.00", "reserved": "0"}

    def test_money_in_lists_and_tuples(self) -> None:
        assert to_jsonable([Decimal("1.5"), ("x", Decimal("2.0"))]) == [
            "1.5",
            ["x", "2.0"],
        ]

    def test_float_passthrough_for_metrics(self) -> None:
        assert to_jsonable(0.187) == 0.187

    def test_datetime_iso_utc_z(self) -> None:
        dt = datetime(2026, 8, 17, 12, 30, 0, tzinfo=timezone.utc)
        assert to_jsonable(dt) == "2026-08-17T12:30:00Z"

    def test_naive_datetime_assumed_utc(self) -> None:
        dt = datetime(2026, 8, 17, 12, 30, 0)
        assert dt_to_iso(dt) == "2026-08-17T12:30:00Z"

    def test_offset_datetime_normalized_to_z(self) -> None:
        from datetime import timedelta
        dt = datetime(2026, 8, 17, 14, 30, 0, tzinfo=timezone(timedelta(hours=2)))
        assert dt_to_iso(dt) == "2026-08-17T12:30:00Z"

    def test_uuid_becomes_string(self) -> None:
        uid = uuid4()
        assert to_jsonable(uid) == str(uid)

    def test_dict_keys_str_coerced(self) -> None:
        assert to_jsonable({1: "a"}) == {"1": "a"}

    def test_to_dict_objects_use_to_dict(self) -> None:
        class _HasToDict:
            def to_dict(self):
                return {"v": Decimal("7.25")}
        assert to_jsonable(_HasToDict()) == {"v": "7.25"}

    def test_unknown_object_falls_back_to_str(self) -> None:
        assert to_jsonable(object()) == str(object())


class TestEnvelopes:
    def test_ok_envelope_shape(self) -> None:
        assert ok_response({"balance": Decimal("14")}) == {
            "ok": True,
            "data": {"balance": "14"},
        }

    def test_error_envelope_shape_with_details(self) -> None:
        body = error_response("ERR_ORDER_REJECTED", "rejected", {"reason": "x"})
        assert body == {
            "ok": False,
            "error": {"code": "ERR_ORDER_REJECTED", "message": "rejected",
                      "details": {"reason": "x"}},
        }

    def test_error_envelope_without_details(self) -> None:
        body = error_response("ERR_NOT_FOUND", "nope")
        assert body == {"ok": False, "error": {"code": "ERR_NOT_FOUND",
                                               "message": "nope"}}

    def test_dumps_round_trips(self) -> None:
        import json
        raw = json.loads(dumps({"balance": Decimal("49.95")}))
        assert raw == {"balance": "49.95"}