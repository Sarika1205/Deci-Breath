"""HTTP-level hardening: security headers, origin checks and double-submit CSRF."""

import hmac
from collections.abc import Awaitable, Callable

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from decibreath.auth.deps import ACCESS_COOKIE, CSRF_COOKIE, CSRF_HEADER, REFRESH_COOKIE
from decibreath.config import get_settings

UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
# Endpoints that do not act on an existing session, so a forged request gains nothing.
CSRF_EXEMPT = {
    "/api/v1/auth/login",
    "/api/v1/auth/register",
    "/api/v1/auth/password/forgot",
    "/api/v1/auth/password/reset",
    "/api/v1/auth/verify",
}

CSP = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob: https://tiles.openfreemap.org",
        "font-src 'self' data:",
        "connect-src 'self' https://tiles.openfreemap.org https://routing.openstreetmap.de https://photon.komoot.io https://nominatim.openstreetmap.org",
        "worker-src 'self' blob:",
        "frame-ancestors 'none'",
        "base-uri 'self'",
        "form-action 'self' https://accounts.google.com",
    ]
)


class SecurityMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        settings = get_settings()
        if request.method in UNSAFE and request.url.path.startswith("/api/"):
            origin = request.headers.get("origin")
            allowed = {*settings.cors_origins, settings.public_web_url, settings.public_api_url}
            if origin and origin not in allowed:
                return JSONResponse({"detail": "Cross-origin request refused."}, status_code=403)
            uses_cookie_session = (
                ACCESS_COOKIE in request.cookies or REFRESH_COOKIE in request.cookies
            )
            if uses_cookie_session and request.url.path not in CSRF_EXEMPT:
                cookie = request.cookies.get(CSRF_COOKIE, "")
                header = request.headers.get(CSRF_HEADER, "")
                if not cookie or not hmac.compare_digest(cookie, header):
                    return JSONResponse(
                        {"detail": "Missing or invalid CSRF token. Reload and try again."},
                        status_code=403,
                    )

        response = await call_next(request)
        h = response.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        h.setdefault(
            "Permissions-Policy", "camera=(), geolocation=(self), microphone=(self), payment=()"
        )
        h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        h.setdefault("Content-Security-Policy", CSP)
        if settings.is_prod:
            h.setdefault("Strict-Transport-Security", "max-age=63072000; includeSubDomains")
        if request.url.path.startswith("/api/v1/auth") or request.url.path.startswith("/api/v1/me"):
            h["Cache-Control"] = "no-store"
        return response
