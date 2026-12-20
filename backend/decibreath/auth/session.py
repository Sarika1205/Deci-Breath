import secrets

from fastapi import Request, Response
from sqlalchemy.orm import Session

from decibreath.auth.deps import ACCESS_COOKIE, CSRF_COOKIE, REFRESH_COOKIE
from decibreath.auth.tokens import issue_access, issue_refresh
from decibreath.config import get_settings
from decibreath.models import User

REFRESH_PATH = "/api/v1/auth"


def _cookie(
    response: Response, name: str, value: str, max_age: int, *, http_only: bool, path: str = "/"
) -> None:
    s = get_settings()
    response.set_cookie(
        name,
        value,
        max_age=max_age,
        path=path,
        domain=s.cookie_domain,
        secure=s.cookie_secure,
        httponly=http_only,
        samesite="lax",
    )


def start_session(db: Session, response: Response, user: User, request: Request) -> None:
    refresh = issue_refresh(db, user, user_agent=request.headers.get("user-agent"))
    set_cookies(response, issue_access(user), refresh)


def set_cookies(response: Response, access: str, refresh: str) -> None:
    s = get_settings()
    _cookie(response, ACCESS_COOKIE, access, s.access_token_minutes * 60, http_only=True)
    _cookie(
        response,
        REFRESH_COOKIE,
        refresh,
        s.refresh_token_days * 86400,
        http_only=True,
        path=REFRESH_PATH,
    )
    # Readable by our own JS so it can echo it in X-CSRF-Token (double-submit pattern).
    _cookie(
        response,
        CSRF_COOKIE,
        secrets.token_urlsafe(24),
        s.refresh_token_days * 86400,
        http_only=False,
    )


def end_session(response: Response) -> None:
    s = get_settings()
    for name, path in ((ACCESS_COOKIE, "/"), (REFRESH_COOKIE, REFRESH_PATH), (CSRF_COOKIE, "/")):
        response.delete_cookie(
            name, path=path, domain=s.cookie_domain, secure=s.cookie_secure, samesite="lax"
        )
