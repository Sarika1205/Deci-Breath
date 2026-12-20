"""Access tokens (short-lived JWT) and refresh tokens (opaque, rotating, reuse-detecting)."""

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from decibreath.config import get_settings
from decibreath.models import ApiKey, EmailToken, RefreshToken, User

ALGORITHM = "HS256"


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def now() -> datetime:
    return datetime.now(UTC)


# ----------------------------------------------------------------- access


def issue_access(user: User) -> str:
    s = get_settings()
    iat = now()
    claims = {
        "sub": str(user.id),
        "role": user.role.value,
        "ver": user.token_version,
        "iss": s.jwt_issuer,
        "iat": iat,
        "exp": iat + timedelta(minutes=s.access_token_minutes),
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(claims, s.jwt_secret.get_secret_value(), algorithm=ALGORITHM)


def decode_access(token: str) -> dict[str, Any]:
    s = get_settings()
    claims: dict[str, Any] = jwt.decode(
        token,
        s.jwt_secret.get_secret_value(),
        algorithms=[ALGORITHM],
        issuer=s.jwt_issuer,
        options={"require": ["sub", "exp", "iat", "iss", "ver"]},
    )
    return claims


# ----------------------------------------------------------------- refresh


@dataclass
class RefreshResult:
    user: User
    token: str


def issue_refresh(
    db: Session, user: User, family: uuid.UUID | None = None, user_agent: str | None = None
) -> str:
    raw = secrets.token_urlsafe(48)
    db.add(
        RefreshToken(
            user_id=user.id,
            family_id=family or uuid.uuid4(),
            token_hash=sha256(raw),
            expires_at=now() + timedelta(days=get_settings().refresh_token_days),
            user_agent=(user_agent or "")[:255],
        )
    )
    return raw


class RefreshError(Exception):
    pass


def rotate_refresh(db: Session, raw: str, user_agent: str | None = None) -> RefreshResult:
    """Exchange a refresh token for a new one. Presenting an already-used token revokes the
    whole family: someone has a copy, so every session descended from it is ended."""
    row = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == sha256(raw)))
    if row is None:
        raise RefreshError("unknown token")
    if row.revoked_at is not None:
        db.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == row.family_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now())
        )
        db.commit()
        raise RefreshError("token reuse detected")
    if row.expires_at <= now():
        raise RefreshError("expired")
    user = db.get(User, row.user_id)
    if user is None:
        raise RefreshError("no user")
    row.revoked_at = now()
    token = issue_refresh(db, user, family=row.family_id, user_agent=user_agent)
    return RefreshResult(user, token)


def revoke_refresh(db: Session, raw: str) -> None:
    row = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == sha256(raw)))
    if row is not None:
        db.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == row.family_id)
            .values(revoked_at=now())
        )


def revoke_all(db: Session, user: User) -> None:
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now())
    )
    user.token_version += 1  # invalidates outstanding access tokens too


# ----------------------------------------------------------------- email links


def issue_email_token(db: Session, user: User, purpose: str) -> str:
    s = get_settings()
    ttl = (
        timedelta(hours=s.email_token_hours)
        if purpose == "verify"
        else timedelta(minutes=s.reset_token_minutes)
    )
    raw = secrets.token_urlsafe(32)
    db.add(
        EmailToken(user_id=user.id, purpose=purpose, token_hash=sha256(raw), expires_at=now() + ttl)
    )
    return raw


def consume_email_token(db: Session, raw: str, purpose: str) -> User | None:
    row = db.scalar(
        select(EmailToken).where(
            EmailToken.token_hash == sha256(raw), EmailToken.purpose == purpose
        )
    )
    if row is None or row.used_at is not None or row.expires_at <= now():
        return None
    row.used_at = now()
    return db.get(User, row.user_id)


# ----------------------------------------------------------------- API keys

API_KEY_PREFIX = "mnm_"


def issue_api_key(db: Session, user: User, name: str) -> tuple[ApiKey, str]:
    public = secrets.token_hex(4)
    secret = secrets.token_urlsafe(32)
    raw = f"{API_KEY_PREFIX}{public}_{secret}"
    key = ApiKey(user_id=user.id, name=name, prefix=public, key_hash=sha256(raw))
    db.add(key)
    return key, raw


def lookup_api_key(db: Session, raw: str) -> ApiKey | None:
    if not raw.startswith(API_KEY_PREFIX):
        return None
    key = db.scalar(
        select(ApiKey).where(ApiKey.key_hash == sha256(raw), ApiKey.revoked_at.is_(None))
    )
    if key is not None:
        key.last_used_at = now()
    return key
