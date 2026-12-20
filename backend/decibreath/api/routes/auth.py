"""Sign-up, sign-in, sessions, email verification, password reset and Google sign-in."""

import base64
import hashlib
import secrets
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from decibreath.api.schemas import (
    EmailIn,
    LoginIn,
    Message,
    RegisterIn,
    ResetIn,
    TokenIn,
    UserOut,
    user_out,
)
from decibreath.auth import tokens
from decibreath.auth.deps import DB, REFRESH_COOKIE, AuthLimit, CurrentUser
from decibreath.auth.passwords import (
    hash_password,
    needs_rehash,
    password_problems,
    verify_password,
)
from decibreath.auth.session import end_session, set_cookies, start_session
from decibreath.auth.users import create_user, find_by_email
from decibreath.config import get_settings
from decibreath.models import User
from decibreath.services import mail
from decibreath.services.audit import audit

router = APIRouter(prefix="/auth", tags=["auth"])

GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
GOOGLE_JWKS = "https://www.googleapis.com/oauth2/v3/certs"
OAUTH_COOKIE = "decibreath_oauth"


def _bad_password(problems: list[str]) -> HTTPException:
    return HTTPException(
        status.HTTP_422_UNPROCESSABLE_ENTITY,
        {
            "detail": "Choose a stronger password.",
            "errors": [{"field": "password", "message": p} for p in problems],
        },
    )


@router.get("/providers")
def providers() -> dict[str, bool]:
    return {"google": bool(get_settings().google_client_id)}


@router.post("/register", status_code=201, response_model=UserOut, dependencies=[AuthLimit])
def register(body: RegisterIn, request: Request, response: Response, db: DB) -> UserOut:
    problems = password_problems(body.password, body.email)
    if problems:
        raise _bad_password(problems)
    if find_by_email(db, body.email):
        # Don't reveal which addresses have accounts: same shape as success, but no session.
        audit(db, "auth.register_existing", request=request)
        db.commit()
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "That email can't be used. Try signing in, or reset your password.",
        )
    user = create_user(db, body.email, body.password, body.display_name)
    user.locale = body.locale
    token = tokens.issue_email_token(db, user, "verify")
    start_session(db, response, user, request)
    audit(db, "auth.register", actor=user.id, request=request)
    db.commit()
    mail.send_verification(user.email, user.display_name, token)
    return user_out(user)


@router.post("/login", response_model=UserOut, dependencies=[AuthLimit])
def login(body: LoginIn, request: Request, response: Response, db: DB) -> UserOut:
    user = find_by_email(db, body.email)
    if user is None or not verify_password(body.password, user.password_hash):
        audit(
            db,
            "auth.login_failed",
            request=request,
            email_hash=hashlib.sha256(body.email.lower().encode()).hexdigest()[:16],
        )
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "That email and password don't match.")
    if user.password_hash and needs_rehash(user.password_hash):
        user.password_hash = hash_password(body.password)
    start_session(db, response, user, request)
    audit(db, "auth.login", actor=user.id, request=request)
    db.commit()
    return user_out(user)


@router.post("/refresh", response_model=UserOut)
def refresh(request: Request, response: Response, db: DB) -> UserOut:
    raw = request.cookies.get(REFRESH_COOKIE)
    if not raw:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session ended. Sign in again.")
    try:
        result = tokens.rotate_refresh(db, raw, request.headers.get("user-agent"))
    except tokens.RefreshError as exc:
        if str(exc) == "token reuse detected":
            audit(db, "auth.refresh_reuse", request=request)
            db.commit()
        end_session(response)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session ended. Sign in again.") from exc
    set_cookies(response, tokens.issue_access(result.user), result.token)
    db.commit()
    return user_out(result.user)


@router.post("/logout", response_model=Message)
def logout(request: Request, response: Response, db: DB) -> Message:
    raw = request.cookies.get(REFRESH_COOKIE)
    if raw:
        tokens.revoke_refresh(db, raw)
        db.commit()
    end_session(response)
    return Message(detail="Signed out.")


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser) -> UserOut:
    return user_out(user)


@router.post("/verify", response_model=UserOut, dependencies=[AuthLimit])
def verify(body: TokenIn, request: Request, db: DB) -> UserOut:
    user = tokens.consume_email_token(db, body.token, "verify")
    if user is None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "This link has expired or was already used."
        )
    user.email_verified_at = user.email_verified_at or tokens.now()
    audit(db, "auth.verified", actor=user.id, request=request)
    db.commit()
    return user_out(user)


@router.post("/verify/resend", response_model=Message, dependencies=[AuthLimit])
def resend(user: CurrentUser, db: DB) -> Message:
    if user.email_verified_at:
        return Message(detail="Your email is already confirmed.")
    token = tokens.issue_email_token(db, user, "verify")
    db.commit()
    mail.send_verification(user.email, user.display_name, token)
    return Message(detail="We sent a new link.")


@router.post("/password/forgot", status_code=202, response_model=Message, dependencies=[AuthLimit])
def forgot(body: EmailIn, request: Request, db: DB) -> Message:
    user = find_by_email(db, body.email)
    if user is not None:
        token = tokens.issue_email_token(db, user, "reset")
        audit(db, "auth.reset_requested", actor=user.id, request=request)
        db.commit()
        mail.send_reset(user.email, token)
    return Message(detail="If that address has an account, a reset link is on its way.")


@router.post("/password/reset", response_model=Message, dependencies=[AuthLimit])
def reset(body: ResetIn, request: Request, response: Response, db: DB) -> Message:
    user = tokens.consume_email_token(db, body.token, "reset")
    if user is None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "This link has expired or was already used."
        )
    problems = password_problems(body.password, user.email)
    if problems:
        db.rollback()
        raise _bad_password(problems)
    user.password_hash = hash_password(body.password)
    user.email_verified_at = user.email_verified_at or tokens.now()  # they proved inbox access
    tokens.revoke_all(db, user)
    audit(db, "auth.password_reset", actor=user.id, request=request)
    db.commit()
    end_session(response)
    return Message(detail="Password changed. Every other session has been signed out.")


# ----------------------------------------------------------------- Google (OIDC, PKCE + state)


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )
    return verifier, challenge


@router.get("/google/start", include_in_schema=False)
def google_start() -> RedirectResponse:
    s = get_settings()
    if not s.google_client_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Google sign-in is not configured.")
    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(24)
    verifier, challenge = _pkce()
    params = {
        "client_id": s.google_client_id,
        "redirect_uri": f"{s.public_api_url}/api/v1/auth/google/callback",
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    resp = RedirectResponse(f"{GOOGLE_AUTH}?{urlencode(params)}", status_code=302)
    resp.set_cookie(
        OAUTH_COOKIE,
        f"{state}.{nonce}.{verifier}",
        max_age=600,
        httponly=True,
        secure=s.cookie_secure,
        samesite="lax",
        path="/api/v1/auth/google",
    )
    return resp


def _verify_google_id_token(id_token: str, nonce: str) -> dict[str, Any]:
    s = get_settings()
    key = jwt.PyJWKClient(GOOGLE_JWKS).get_signing_key_from_jwt(id_token)
    claims: dict[str, Any] = jwt.decode(
        id_token,
        key.key,
        algorithms=["RS256"],
        audience=s.google_client_id,
        issuer=["https://accounts.google.com", "accounts.google.com"],
    )
    if claims.get("nonce") != nonce:
        raise jwt.InvalidTokenError("nonce mismatch")
    return claims


@router.get("/google/callback", include_in_schema=False)
def google_callback(request: Request, db: DB, code: str = "", state: str = "") -> RedirectResponse:
    s = get_settings()
    fail = RedirectResponse(f"{s.public_web_url}/signin?error=google", status_code=302)
    stored = request.cookies.get(OAUTH_COOKIE, "")
    parts = stored.split(".")
    if len(parts) != 3 or not code or not secrets.compare_digest(parts[0], state):
        return fail
    _, nonce, verifier = parts
    try:
        tok = httpx.post(
            GOOGLE_TOKEN,
            timeout=10,
            data={
                "code": code,
                "client_id": s.google_client_id,
                "client_secret": s.google_client_secret.get_secret_value()
                if s.google_client_secret
                else "",
                "redirect_uri": f"{s.public_api_url}/api/v1/auth/google/callback",
                "grant_type": "authorization_code",
                "code_verifier": verifier,
            },
        )
        tok.raise_for_status()
        claims = _verify_google_id_token(tok.json()["id_token"], nonce)
    except (httpx.HTTPError, jwt.PyJWTError, KeyError):
        return fail
    if not claims.get("email_verified"):
        return fail
    user = db.scalar(select(User).where(User.google_sub == claims["sub"])) or find_by_email(
        db, claims["email"]
    )
    if user is None:
        user = create_user(
            db, claims["email"], None, claims.get("name") or "Resident", verified=True
        )
    elif user.google_sub is None:
        if user.email_verified_at is None:
            # Someone pre-registered this address without proving ownership: Google just did.
            user.password_hash = None
        user.email_verified_at = user.email_verified_at or tokens.now()
    user.google_sub = claims["sub"]
    resp = RedirectResponse(f"{s.public_web_url}/", status_code=302)
    start_session(db, resp, user, request)
    resp.delete_cookie(OAUTH_COOKIE, path="/api/v1/auth/google")
    audit(db, "auth.login_google", actor=user.id, request=request)
    db.commit()
    return resp
