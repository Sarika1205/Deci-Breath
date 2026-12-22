"""Request-level security: who is calling, are they allowed, are they within their rate limit."""

import uuid
from collections.abc import Callable
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from decibreath.auth.tokens import decode_access, lookup_api_key
from decibreath.config import get_settings
from decibreath.db import get_db
from decibreath.models import ApiKey, Role, User
from decibreath.services import ratelimit

ACCESS_COOKIE = "decibreath_at"
REFRESH_COOKIE = "decibreath_rt"
CSRF_COOKIE = "decibreath_csrf"
CSRF_HEADER = "x-csrf-token"

DB = Annotated[Session, Depends(get_db)]


def _bearer(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    return auth[7:].strip() if auth.lower().startswith("bearer ") else None


def optional_user(request: Request, db: DB) -> User | None:
    token = request.cookies.get(ACCESS_COOKIE) or _bearer(request)
    if not token:
        return None
    try:
        claims = decode_access(token)
    except jwt.PyJWTError:
        return None
    user = db.get(User, uuid.UUID(claims["sub"]))
    if user is None or user.token_version != claims["ver"]:
        return None
    return user


OptionalUser = Annotated[User | None, Depends(optional_user)]


def current_user(user: OptionalUser) -> User:
    if user is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Sign in to continue.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def verified_user(user: CurrentUser) -> User:
    if user.email_verified_at is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Confirm your email address first.")
    return user


VerifiedUser = Annotated[User, Depends(verified_user)]

# Role hierarchy: each role can do everything the roles below it can.
_RANK = {Role.citizen: 0, Role.contributor: 1, Role.official: 2, Role.admin: 3}


def require_role(minimum: Role) -> Callable[[User], User]:
    def check(user: VerifiedUser) -> User:
        if _RANK[user.role] < _RANK[minimum]:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "Your account doesn't have access to this."
            )
        return user

    return check


Contributor = Annotated[User, Depends(require_role(Role.contributor))]
Official = Annotated[User, Depends(require_role(Role.official))]
Admin = Annotated[User, Depends(require_role(Role.admin))]


# ------------------------------------------------------------------ rate limits


def _identity(request: Request) -> str:
    """Signed-in callers are limited per account, everyone else per IP."""
    token = request.cookies.get(ACCESS_COOKIE) or _bearer(request)
    if token:
        try:
            return f"u:{decode_access(token)['sub']}"
        except jwt.PyJWTError:
            pass
    return f"ip:{request.client.host if request.client else 'unknown'}"


def rate_limit(bucket: str, setting: str) -> Callable[[Request, Response], None]:
    def check(request: Request, response: Response) -> None:
        limit, window = getattr(get_settings(), setting)
        v = ratelimit.hit(f"{bucket}:{_identity(request)}", limit, window)
        response.headers["X-RateLimit-Limit"] = str(v.limit)
        response.headers["X-RateLimit-Remaining"] = str(v.remaining)
        response.headers["X-RateLimit-Reset"] = str(v.reset_in)
        if not v.allowed:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "Too many requests. Please wait a moment.",
                headers={"Retry-After": str(v.reset_in)},
            )

    return check


AuthLimit = Depends(rate_limit("auth", "rate_auth"))
WriteLimit = Depends(rate_limit("write", "rate_write"))
ReadLimit = Depends(rate_limit("read", "rate_anon"))


def api_key(request: Request, response: Response, db: DB) -> ApiKey:
    """Public read-only API: `X-API-Key: mnm_…` header, 60 requests/minute per key."""
    raw = request.headers.get("x-api-key", "")
    key = lookup_api_key(db, raw) if raw else None
    if key is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing or invalid X-API-Key header.")
    db.commit()
    limit, window = get_settings().rate_public_api
    v = ratelimit.hit(f"apikey:{key.id}", limit, window)
    response.headers["X-RateLimit-Limit"] = str(v.limit)
    response.headers["X-RateLimit-Remaining"] = str(v.remaining)
    response.headers["X-RateLimit-Reset"] = str(v.reset_in)
    if not v.allowed:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Rate limit exceeded.",
            headers={"Retry-After": str(v.reset_in)},
        )
    return key


ApiKeyAuth = Annotated[ApiKey, Depends(api_key)]
