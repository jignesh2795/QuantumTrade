"""
api.rest.router — method + path dispatch table (v1.6, plan C/I).

Handlers are thin: `Handler(ctx, query) -> Any` returning JSONable data.
Errors are raised as ApiError; the HTTP wrapper converts them to the
standard error envelope. No domain logic lives here.
"""

from typing import TYPE_CHECKING, Any, Callable, Optional

if TYPE_CHECKING:
    from api.rest.context import ApiContext

Handler = Callable[["ApiContext", dict], Any]


class ApiError(Exception):
    """Raised by route handlers; wrapper turns it into the error envelope."""

    def __init__(self, status: int, code: str, message: str,
                 details: Any = None) -> None:
        self.status = status
        self.code = code
        self.message = message
        self.details = details
        super().__init__(f"{code}: {message}")


class Router:
    """Exact (METHOD, path) -> handler table with 404/405 disambiguation."""

    def __init__(self) -> None:
        self._routes: dict[tuple[str, str], Handler] = {}

    def register(self, method: str, path: str, handler: Handler) -> None:
        self._routes[(method.upper(), path)] = handler

    def dispatch(self, method: str, path: str) -> Optional[Handler]:
        """Return the handler for (method, path) or None."""
        return self._routes.get((method.upper(), path))

    def has_path(self, path: str) -> bool:
        """True when any method is registered for the path (-> 405 vs 404)."""
        return any(route_path == path for _, route_path in self._routes)

    def routes(self) -> set[tuple[str, str]]:
        return set(self._routes)