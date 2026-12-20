"""FastAPI application. In production the same process serves the built web app, so cookies
stay first-party and SameSite=Lax holds."""

import os
from pathlib import Path

import email_validator
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from decibreath.api.http_cache import HttpCacheMiddleware
from decibreath.api.routes import (
    admin,
    air,
    auth,
    complaints,
    contributions,
    dashboard,
    me,
    public_api,
    reports,
    routing,
    world,
)
from decibreath.api.routes import places as india_places
from decibreath.api.security import SecurityMiddleware
from decibreath.config import get_settings
from decibreath.observability import routes as ops_routes
from decibreath.observability.client_ip import ClientIpMiddleware
from decibreath.observability.logs import configure_logging
from decibreath.observability.middleware import RequestContextMiddleware

settings = get_settings()
configure_logging(settings.log_format, settings.log_level)

if settings.sentry_dsn:
    try:  # optional: only if the deployment installed sentry-sdk
        import sentry_sdk

        sentry_sdk.init(dsn=settings.sentry_dsn, environment=settings.env, traces_sample_rate=0)
    except ImportError:
        pass

if settings.env == "test":
    # Allow reserved *.test addresses (RFC 6761) for seeded e2e accounts. Never in dev or prod.
    email_validator.TEST_ENVIRONMENT = True

app = FastAPI(
    title="Deci-Breath API",
    version="0.1.0",
    description=(
        "Open noise-pollution intelligence for Indian cities. Read endpoints under `/api/public/v1` "
        "need an API key (`X-API-Key`) and allow 60 requests per minute per key. "
        "Every level carries a provenance: official, crowd-sourced or simulated."
    ),
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
)

# Middleware runs outermost-last-added: request context > CORS > gzip > HTTP cache > security.
app.add_middleware(SecurityMiddleware)
app.add_middleware(HttpCacheMiddleware)
app.add_middleware(GZipMiddleware, minimum_size=1024)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["content-type", "x-csrf-token", "x-api-key", "authorization"],
    expose_headers=[
        "x-ratelimit-limit",
        "x-ratelimit-remaining",
        "x-ratelimit-reset",
        "retry-after",
        "x-next-cursor",
        "x-request-id",
    ],
)
app.add_middleware(RequestContextMiddleware)
app.add_middleware(ClientIpMiddleware, hops=settings.trusted_proxies)


@app.exception_handler(RequestValidationError)
async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    # Return field-level messages without echoing submitted values back (could be passwords).
    errors = [
        {"field": ".".join(str(p) for p in e["loc"][1:]), "message": e["msg"]} for e in exc.errors()
    ]
    return JSONResponse(
        {"detail": "Some fields need attention.", "errors": errors}, status_code=422
    )


for module in (auth, me, world, reports, routing, contributions, complaints, dashboard, admin):
    app.include_router(module.router, prefix="/api/v1")
app.include_router(public_api.router, prefix="/api/public/v1")
app.include_router(air.router, prefix="/api/v1")  # also merges the air refresher lifespan
app.include_router(india_places.router, prefix="/api/v1")
app.include_router(ops_routes.router)  # /api/health, /api/health/deep, /metrics


# ----------------------------------------------------------------- web app (production build)
WEB_DIST = Path(__file__).resolve().parent.parent / "web"


def mount_web(target: FastAPI, dist: Path) -> None:
    """Serve the built web app: static assets, then index.html for client-side routes.

    Unknown /api/* paths stay JSON 404s so API clients never receive the HTML shell."""
    dist = dist.resolve()
    root = os.path.realpath(dist)
    target.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @target.api_route(
        "/{path:path}",
        methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"],
        include_in_schema=False,
    )
    def spa(path: str, request: Request) -> FileResponse:
        if path == "api" or path.startswith("api/") or request.method not in ("GET", "HEAD"):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
        # realpath + prefix check: a request can never read outside the built web app.
        candidate = os.path.realpath(os.path.join(root, path))
        if path and candidate.startswith(root + os.sep) and os.path.isfile(candidate):
            return FileResponse(candidate)
        return FileResponse(os.path.join(root, "index.html"))


if WEB_DIST.exists():
    mount_web(app, WEB_DIST)
