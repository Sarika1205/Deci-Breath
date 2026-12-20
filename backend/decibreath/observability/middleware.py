"""Outermost ASGI middleware: request id, timing, one log line and metrics per request."""

import logging
import re
import time
import uuid
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from decibreath.observability import metrics
from decibreath.observability.logs import request_id_var

REQUEST_ID_HEADER = "x-request-id"
_VALID_ID = re.compile(r"^[A-Za-z0-9-]{8,64}$")
# Liveness probes and scrapes would drown the request log; they are still counted in metrics.
QUIET_ROUTES = {"/api/health", "/metrics"}

log = logging.getLogger("decibreath.request")


def request_id_from(scope: Scope) -> str:
    """The caller's X-Request-ID if it is safe to echo and log, else a fresh uuid4."""
    for name, value in scope.get("headers", []):
        if name == b"x-request-id":
            candidate = value.decode("latin-1")
            if _VALID_ID.match(candidate):
                return candidate
            break
    return str(uuid.uuid4())


def route_template(scope: Scope) -> str:
    """`/api/v1/cities/{city_id}/summary` for `/api/v1/cities/chennai/summary`.

    The matched route may know only its own suffix (`/cities/{city_id}/summary`) when it lives in
    an included router, so the static prefix is recovered from the real path: substitute the path
    parameters into the suffix and strip that from the end of the request path.
    """
    route: Any = scope.get("route")
    raw = str(scope.get("path", ""))
    fmt = getattr(route, "path_format", None) or getattr(route, "path", None)
    if not isinstance(fmt, str):
        return "/assets/{path}" if raw.startswith("/assets/") else "unmatched"
    concrete = fmt
    for name, value in (scope.get("path_params") or {}).items():
        concrete = concrete.replace("{" + name + "}", str(value))
    if concrete and raw.endswith(concrete):
        return raw[: len(raw) - len(concrete)] + fmt
    return fmt


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        rid = request_id_from(scope)
        token = request_id_var.set(rid)
        started = time.perf_counter()
        status = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = [(k, v) for k, v in message.get("headers", []) if k != b"x-request-id"]
                headers.append((b"x-request-id", rid.encode()))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            elapsed = time.perf_counter() - started
            route = route_template(scope)
            method = scope.get("method", "GET")
            metrics.observe(route, method, status, elapsed)
            if route not in QUIET_ROUTES or status >= 500:
                log.info(
                    "%s %s %s %.1fms",
                    method,
                    route,
                    status,
                    elapsed * 1000,
                    extra={
                        "route": route,
                        "method": method,
                        "status": status,
                        "duration_ms": round(elapsed * 1000, 1),
                    },
                )
            request_id_var.reset(token)
