"""
api.serialization — JSON-safe conversion for API/WS payloads (v1.6).

Rules (project-wide):
    - Money is ALWAYS Decimal -> str (never float).
    - Timestamps are ISO-8601 UTC with trailing 'Z'.
    - UUIDs and anything unhandled -> str (lossless for JSON).
"""

import json
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID


def to_jsonable(value: Any) -> Any:
    """Recursively convert an object graph into JSON-serializable primitives."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, float):
        # Non-money floats are allowed (e.g. Sharpe) but never rounded silently.
        return value
    if isinstance(value, datetime):
        return dt_to_iso(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, dict):
        return {str(k): to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [to_jsonable(item) for item in value]
    if hasattr(value, "to_dict"):  # DomainEvent, MarketSnapshot, dataclasses
        return to_jsonable(value.to_dict())
    return str(value)


def dt_to_iso(dt: datetime) -> str:
    """UTC-aware ISO-8601 with trailing 'Z' (no offset '+00:00')."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def ok_response(data: Any) -> dict:
    """Standard success envelope: {"ok": true, "data": ...}."""
    return {"ok": True, "data": to_jsonable(data)}


def error_response(code: str, message: str, details: Any = None) -> dict:
    """Standard error envelope: {"ok": false, "error": {"code", "message", "details"}}."""
    body = {"code": code, "message": message}
    if details is not None:
        body["details"] = to_jsonable(details)
    return {"ok": False, "error": body}


def dumps(obj: Any) -> str:
    """JSON dump of a jsonable object (used by REST/WS writers)."""
    return json.dumps(to_jsonable(obj), ensure_ascii=False)