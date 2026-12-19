"""FastAPI application. In production the same process serves the built web app, so cookies
stay first-party and SameSite=Lax holds."""

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from maunam.api.routes import (
    admin,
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
from maunam.api.security import SecurityMiddleware
from maunam.config import get_settings

settings = get_settings()

app = FastAPI(
    title="Maunam API",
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

app.add_middleware(SecurityMiddleware)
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
    ],
)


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


@app.get("/api/health", include_in_schema=False)
def health() -> dict[str, str]:
    return {"status": "ok"}


# ----------------------------------------------------------------- web app (production build)
WEB_DIST = Path(__file__).resolve().parent.parent / "web"
if WEB_DIST.exists():
    app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        candidate = (WEB_DIST / path).resolve()
        if path and candidate.is_file() and WEB_DIST in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(WEB_DIST / "index.html")
