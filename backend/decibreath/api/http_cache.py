"""HTTP caching policy for the API, applied in one place.

* Routes that may be cached say so themselves with `Cache-Control` (see `public_cache`).
* Anything under /api/ that says nothing gets `private, no-store`, and account, admin, dashboard
  and complaint routes can never be marked public, so a forgotten header fails closed.
* Cacheable 200 GET responses get a weak ETag (hash of the body, unless the route set one) and
  `If-None-Match` revalidation answers 304 without a body. The handler still runs (it enforces
  rate limits and API keys); what is saved is the transfer, which matters on mobile data.
"""

import hashlib
import json
import threading
from collections.abc import Callable, Hashable
from typing import Any

from fastapi import Response
from fastapi.encoders import jsonable_encoder
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

NO_STORE = "private, no-store"
PRIVATE_PREFIXES = (
    "/api/v1/auth",
    "/api/v1/me",
    "/api/v1/admin",
    "/api/v1/dashboard",
    "/api/v1/complaints",
)


def public_cache(response: Response, max_age: int = 300, swr: int = 3600) -> None:
    """Shared caches and browsers may keep this for `max_age` s, then serve it stale while
    revalidating for up to `swr` s more. Use only for data that is the same for every caller."""
    response.headers["Cache-Control"] = f"public, max-age={max_age}, stale-while-revalidate={swr}"


def private_cache(response: Response, max_age: int = 60, swr: int = 300) -> None:
    """Browser-only caching: for responses gated by an API key or account."""
    response.headers["Cache-Control"] = f"private, max-age={max_age}, stale-while-revalidate={swr}"


def _etag_matches(if_none_match: str, etag: str) -> bool:
    if if_none_match.strip() == "*":
        return True
    bare = etag.removeprefix("W/")
    return any(t.strip().removeprefix("W/") == bare for t in if_none_match.split(","))


class HttpCacheMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "") if scope["type"] == "http" else ""
        if not path.startswith("/api/"):
            await self.app(scope, receive, send)
            return
        method = scope.get("method", "GET")
        if_none_match = Headers(scope=scope).get("if-none-match")
        private_path = path.startswith(PRIVATE_PREFIXES)
        start: Message | None = None
        chunks: list[bytes] = []

        async def send_wrapper(message: Message) -> None:
            nonlocal start
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                cc = headers.get("cache-control", "")
                if not cc or (private_path and "public" in cc):
                    headers["cache-control"] = cc = NO_STORE
                # GET only: a HEAD body is empty, so hashing it would give the wrong ETag.
                cacheable = method == "GET" and message["status"] == 200 and "no-store" not in cc
                if not cacheable:
                    await send(message)
                    return
                start = message  # hold the start until the body is complete
                return
            if start is None:
                await send(message)
                return
            chunks.append(message.get("body", b""))
            if message.get("more_body", False):
                return
            body = b"".join(chunks)
            headers = MutableHeaders(scope=start)
            etag = headers.get("etag")
            if etag is None:
                etag = f'W/"{hashlib.blake2b(body, digest_size=16).hexdigest()}"'
                headers["etag"] = etag
            if if_none_match and _etag_matches(if_none_match, etag):
                for name in ("content-length", "content-type", "content-encoding"):
                    if name in headers:
                        del headers[name]
                start["status"] = 304
                await send(start)
                await send({"type": "http.response.body", "body": b""})
                return
            await send(start)
            await send({"type": "http.response.body", "body": body})

        await self.app(scope, receive, send_wrapper)


# ------------------------------------------------------------------ rendered-response cache


class RenderedCache:
    """In-process cache of encoded JSON bodies for responses that are a pure function of a key
    (for map data: the city's current model run). Bounded by total bytes, oldest evicted first.

    Every caller of a city's hotspots or cells gets the same bytes until a new run is built, so
    encoding them once instead of per request is the largest CPU saving on a 0.1 CPU instance.
    """

    def __init__(self, max_bytes: int = 32 * 1024 * 1024) -> None:
        self.max_bytes = max_bytes
        self._items: dict[Hashable, tuple[bytes, str]] = {}
        self._size = 0
        self._lock = threading.Lock()

    def get_or_build(self, key: Hashable, build: Callable[[], Any]) -> tuple[bytes, str]:
        with self._lock:
            hit = self._items.get(key)
        if hit is not None:
            return hit
        body = json.dumps(
            jsonable_encoder(build()), ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode()
        etag = f'W/"{hashlib.blake2b(body, digest_size=16).hexdigest()}"'
        with self._lock:
            if key not in self._items and len(body) <= self.max_bytes:
                self._items[key] = (body, etag)
                self._size += len(body)
                while self._size > self.max_bytes:
                    old = self._items.pop(next(iter(self._items)))
                    self._size -= len(old[0])
        return body, etag

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._size = 0


rendered = RenderedCache()


def cached_json(response: Response, key: Hashable, build: Callable[[], Any]) -> Response:
    """A JSON response from the rendered cache, carrying the headers already set on `response`
    (rate-limit and Cache-Control headers from dependencies and the route)."""
    body, etag = rendered.get_or_build(key, build)
    out = Response(content=body, media_type="application/json")
    for name, value in response.headers.items():
        if name not in ("content-length", "content-type"):
            out.headers[name] = value
    out.headers["etag"] = etag
    return out
