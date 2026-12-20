"""Your account: roles you can opt into, API keys, your data, and deleting all of it."""

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, StringConstraints
from sqlalchemy import delete, select, update

from decibreath.api.schemas import Message, Name, Password, Strict, UserOut, user_out
from decibreath.auth import tokens
from decibreath.auth.deps import DB, AuthLimit, CurrentUser, VerifiedUser, WriteLimit
from decibreath.auth.passwords import verify_password
from decibreath.auth.session import end_session
from decibreath.config import get_settings
from decibreath.models import ApiKey, AuditLog, Complaint, Measurement, Role, User
from decibreath.services.audit import audit

router = APIRouter(prefix="/me", tags=["account"])


class ProfileIn(Strict):
    display_name: Name | None = None
    locale: Literal["en"] | None = None


@router.patch("", response_model=UserOut, dependencies=[WriteLimit])
def update_profile(body: ProfileIn, user: CurrentUser, db: DB) -> UserOut:
    if body.display_name is not None:
        user.display_name = body.display_name
    if body.locale is not None:
        user.locale = body.locale
    db.commit()
    return user_out(user)


class ContributorIn(Strict):
    understands_uncalibrated: Literal[True]
    agrees_location_fuzzing: Literal[True]


@router.post("/contributor", response_model=UserOut, dependencies=[WriteLimit])
def become_contributor(_: ContributorIn, user: VerifiedUser, request: Request, db: DB) -> UserOut:
    if user.role == Role.citizen:
        user.role = Role.contributor
        audit(db, "role.contributor_optin", actor=user.id, request=request)
        db.commit()
    return user_out(user)


class OfficialRequestIn(Strict):
    organisation: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=3, max_length=160)
    ]
    designation: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)
    ]
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=600)] = ""


@router.post(
    "/official-request", status_code=202, response_model=Message, dependencies=[WriteLimit]
)
def request_official(
    body: OfficialRequestIn, user: VerifiedUser, request: Request, db: DB
) -> Message:
    if user.role in (Role.official, Role.admin):
        return Message(detail="Your account already has official access.")
    user.organisation = body.organisation
    audit(
        db,
        "role.official_requested",
        actor=user.id,
        target_type="user",
        target_id=str(user.id),
        request=request,
        designation=body.designation,
        note=body.note,
        organisation=body.organisation,
    )
    db.commit()
    return Message(
        detail="Request sent. An administrator will check your organisation and email domain."
    )


# ----------------------------------------------------------------- API keys


class ApiKeyIn(Strict):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class ApiKeyOut(BaseModel):
    id: int
    name: str
    prefix: str
    created_at: datetime
    last_used_at: datetime | None


class ApiKeyCreated(ApiKeyOut):
    key: str


@router.get("/api-keys", response_model=list[ApiKeyOut])
def list_keys(user: VerifiedUser, db: DB) -> list[ApiKeyOut]:
    rows = db.scalars(
        select(ApiKey)
        .where(ApiKey.user_id == user.id, ApiKey.revoked_at.is_(None))
        .order_by(ApiKey.id)
    ).all()
    return [
        ApiKeyOut(
            id=k.id,
            name=k.name,
            prefix=k.prefix,
            created_at=k.created_at,
            last_used_at=k.last_used_at,
        )
        for k in rows
    ]


@router.post("/api-keys", status_code=201, response_model=ApiKeyCreated, dependencies=[WriteLimit])
def create_key(body: ApiKeyIn, user: VerifiedUser, request: Request, db: DB) -> ApiKeyCreated:
    active = db.scalars(
        select(ApiKey.id).where(ApiKey.user_id == user.id, ApiKey.revoked_at.is_(None))
    ).all()
    if len(active) >= 5:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "You can have up to 5 active keys. Revoke one first."
        )
    key, raw = tokens.issue_api_key(db, user, body.name)
    db.flush()
    audit(
        db,
        "apikey.created",
        actor=user.id,
        target_type="api_key",
        target_id=str(key.id),
        request=request,
    )
    db.commit()
    return ApiKeyCreated(
        id=key.id,
        name=key.name,
        prefix=key.prefix,
        created_at=key.created_at,
        last_used_at=None,
        key=raw,
    )


@router.delete("/api-keys/{key_id}", response_model=Message, dependencies=[WriteLimit])
def revoke_key(key_id: int, user: VerifiedUser, request: Request, db: DB) -> Message:
    n = db.execute(  # type: ignore[attr-defined]
        update(ApiKey)
        .where(ApiKey.id == key_id, ApiKey.user_id == user.id, ApiKey.revoked_at.is_(None))
        .values(revoked_at=tokens.now())
    ).rowcount
    if not n:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such key.")
    audit(
        db,
        "apikey.revoked",
        actor=user.id,
        target_type="api_key",
        target_id=str(key_id),
        request=request,
    )
    db.commit()
    return Message(detail="Key revoked.")


# ----------------------------------------------------------------- your data


@router.get("/export")
def export(user: CurrentUser, db: DB) -> dict[str, Any]:
    complaints = db.scalars(select(Complaint).where(Complaint.user_id == user.id)).all()
    n_readings = len(
        db.scalars(select(Measurement.id).where(Measurement.contributor_id == user.id)).all()
    )
    return {
        "account": user_out(user).model_dump(mode="json"),
        "complaints": [
            {
                "id": str(c.id),
                "category": c.category.value,
                "description": c.description,
                "occurred_at": c.occurred_at.isoformat(),
                "case_id": c.case_id,
                "has_photo": bool(c.photo_path),
            }
            for c in complaints
        ],
        "readings_contributed": n_readings,
        "note": "Reading locations were snapped to a 100 m grid before storage; exact positions were never kept.",
    }


class DeleteIn(Strict):
    password: Password | None = None
    confirm: Literal["delete my account"]


@router.delete("", response_model=Message, dependencies=[AuthLimit])
def delete_account(
    body: DeleteIn, user: CurrentUser, request: Request, response: Response, db: DB
) -> Message:
    """Deletes the account, every contributed reading and every complaint photo. Complaints stay in
    their public case as anonymous reports (category, place, time), so a case isn't erased by one person."""
    if user.password_hash and not verify_password(body.password or "", user.password_hash):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "That password isn't right.")
    upload_dir = get_settings().upload_dir
    for c in db.scalars(select(Complaint).where(Complaint.user_id == user.id)).all():
        if c.photo_path:
            (upload_dir / c.photo_path).unlink(missing_ok=True)
        c.photo_path = None
        c.photo_sha256 = None
        c.description = ""
        c.user_id = None
    db.execute(delete(Measurement).where(Measurement.contributor_id == user.id))
    db.execute(update(AuditLog).where(AuditLog.actor_id == user.id).values(actor_id=None))
    audit(db, "account.deleted", request=request)
    db.execute(delete(User).where(User.id == user.id))
    db.commit()
    end_session(response)
    return Message(detail="Your account and your data have been deleted.")
