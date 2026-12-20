"""Which address is the caller? Used by per-IP rate limits and the audit log.

uvicorn runs with `--forwarded-allow-ips` (env `FORWARDED_ALLOW_IPS`, default `*` because Render's
proxy has no fixed address). With `*` uvicorn takes the *leftmost* X-Forwarded-For entry, which
the client itself can write. With `TRUSTED_PROXIES=N` (N >= 1) this middleware instead takes the
N-th entry from the right: proxies append, so the entries a client forged sit further left and
are ignored. N = number of proxies that append to the header in front of the app (see
docs/operations.md). 0 keeps uvicorn's choice (the historical behaviour).
"""

from starlette.types import ASGIApp, Receive, Scope, Send


def client_from_forwarded(header_values: list[str], hops: int) -> str | None:
    entries = [e.strip() for v in header_values for e in v.split(",") if e.strip()]
    if hops < 1 or not entries:
        return None
    return entries[-hops] if len(entries) >= hops else entries[0]


class ClientIpMiddleware:
    def __init__(self, app: ASGIApp, hops: int) -> None:
        self.app = app
        self.hops = hops

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and self.hops > 0:
            values = [v.decode("latin-1") for k, v in scope["headers"] if k == b"x-forwarded-for"]
            host = client_from_forwarded(values, self.hops)
            if host:
                port = scope["client"][1] if scope.get("client") else 0
                scope["client"] = (host, port)
        await self.app(scope, receive, send)
