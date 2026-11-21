"""
api.rest.handler — JSON BaseHTTPRequestHandler wrapper (v1.6, plan C.1/I.1-#4).

Single error choke point:
    - auth: every path except /health requires `Authorization: Bearer <token>`
    - body: capped at MAX_BODY_BYTES -> 413 envelope
    - dispatch: router -> ApiError -> envelope; anything unexpected -> 500
      ERR_INTERNAL with a generic body (details only in server logs)
"""

import json
from http.server import BaseHTTPRequestHandler
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, urlsplit

from api.auth import check_token
from api.rest.router import ApiError

MAX_BODY_BYTES = 16 * 1024


def make_request_handler(router, ctx, config) -> type:
    """Build a handler class bound to one server's router/context/config."""
    # Aliases avoid the class-body scoping quirk: `router = router` would
    # resolve RHS inside the class namespace and raise NameError.
    request_router, request_ctx, request_config = router, ctx, config

    class JsonRequestHandler(BaseHTTPRequestHandler):
        router = request_router
        ctx = request_ctx
        config = request_config
        server_version = "QuantumTradeAPI/1.6"

        # ── entry points ────────────────────────────────────────────────────

        def do_GET(self) -> None:  # noqa: N802 (http.server API)
            self._handle()

        def do_POST(self) -> None:  # noqa: N802 (http.server API)
            self._handle()

        def do_HEAD(self) -> None:  # noqa: N802 (http.server API)
            self._handle(head_only=True)

        def log_message(self, format: str, *args: Any) -> None:
            # Silence BaseHTTPRequestHandler's stderr noise; opt-in below.
            if getattr(self.config, "log_requests", False):
                super().log_message(format, *args)

        # ── core ────────────────────────────────────────────────────────────

        def _send_json(self, status: int, payload: Dict[str, Any],
                       extra_headers: Optional[Dict[str, str]] = None) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            for name, value in (extra_headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _handle(self, head_only: bool = False) -> None:
            method = self.command
            split = urlsplit(self.path)
            path = split.path
            query: Dict[str, Any] = {
                k: v[-1] if v else "" for k, v in parse_qs(split.query).items()
            }

            body = self._read_body()
            if body is None:
                return

            # Auth boundary: /health stays public; everything else needs a token.
            if path != "/health":
                if not self._authenticated():
                    self._send_json(
                        401,
                        {"ok": False, "error": {"code": "ERR_UNAUTHORIZED",
                                                "message": "Missing or invalid API token"}},
                        extra_headers={"WWW-Authenticate": 'Bearer realm="quantumtrade"'},
                    )
                    return

            # JSON body (POST): parsed and merged into the params dict so
            # handlers keep the (ctx, params) contract. Body keys win.
            params = query
            if body:
                try:
                    parsed = json.loads(body.decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    self._send_json(
                        400,
                        {"ok": False, "error": {"code": "ERR_VALIDATION",
                                                "message": "Request body must be valid JSON"}},
                    )
                    return
                if not isinstance(parsed, dict):
                    self._send_json(
                        400,
                        {"ok": False, "error": {"code": "ERR_VALIDATION",
                                                "message": "JSON body must be an object"}},
                    )
                    return
                params = {**query, **parsed}

            handler = self.router.dispatch(method, path)
            if handler is None:
                if self.router.has_path(path):
                    allowed = [m for m, p in self.router.routes() if p == path]
                    self._send_json(
                        405,
                        {"ok": False, "error": {"code": "ERR_METHOD_NOT_ALLOWED",
                                                "message": f"Method {method} not allowed for {path}"}},
                        extra_headers={"Allow": ", ".join(sorted(allowed))},
                    )
                else:
                    self._send_json(
                        404,
                        {"ok": False, "error": {"code": "ERR_NOT_FOUND",
                                                "message": f"Unknown route: {method} {path}"}},
                    )
                return

            try:
                data = handler(self.ctx, params)
            except ApiError as err:
                self._send_json(err.status, {
                    "ok": False,
                    "error": {"code": err.code, "message": err.message,
                              **({"details": err.details} if err.details is not None else {})},
                })
                return
            except Exception as err:  # noqa: BLE001 — single error choke point
                self.log_message("ERROR %s %s -> %s: %r", method, path,
                                 type(err).__name__, err)
                self._send_json(500, {
                    "ok": False,
                    "error": {"code": "ERR_INTERNAL", "message": "Internal server error"},
                })
                return

            # Handlers may return (status_code, data) to control the HTTP code.
            if (isinstance(data, tuple) and len(data) == 2
                    and isinstance(data[0], int) and isinstance(data[1], dict)):
                status_code, payload = data
            else:
                status_code, payload = 200, data
            self._send_json(status_code, {"ok": True, "data": payload})

        def _authenticated(self) -> bool:
            header = self.headers.get("Authorization", "")
            if not header.startswith("Bearer "):
                return False
            provided = header[len("Bearer "):].strip()
            return check_token(self.config.token, provided)

        def _read_body(self) -> Optional[bytes]:
            """Read request body within cap. Returns None if a 413 was sent."""
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length > MAX_BODY_BYTES:
                self._send_json(413, {
                    "ok": False,
                    "error": {"code": "ERR_PAYLOAD_TOO_LARGE",
                              "message": f"Request body exceeds {MAX_BODY_BYTES} bytes"},
                })
                return None
            return self.rfile.read(length) if length > 0 else b""

    return JsonRequestHandler