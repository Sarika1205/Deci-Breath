"""Administration: roles and the audit trail. Admin accounts only."""

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from pydantic import StringConstraints
from sqlalchemy import or_, select, tuple_

from decibreath.api.pagination import Cursor, Limit, decode_cursor, page
from decibreath.api.schemas import Strict, UserOut, user_out
from decibreath.auth.deps import DB, Admin, WriteLimit
from decibreath.auth.tokens import revoke_all
from decibreath.models import AuditLog, Role, User
from decibreath.services.audit import audit

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/users", response_model=list[UserOut])
def users(
    admin: Admin,
    db: DB,
    response: Response,
    q: Annotated[str | None, Query(max_length=100)] = None,
    role: Role | None = None,
    limit: Limit = None,
    cursor: Cursor = None,
) -> list[UserOut]:
    size = limit or 200  # without `limit`: the first 200, as before pagination existed
    stmt = select(User).order_by(User.created_at.desc(), User.id.desc()).limit(size + 1)
    if cursor:
        at, uid = decode_cursor(cursor, 2)
        try:
            key = (datetime.fromisoformat(at), uuid.UUID(uid))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid cursor.") from exc
        stmt = stmt.where(tuple_(User.created_at, User.id) < tuple_(*key))
    if q:
        like = f"%{q.lower()}%"
        stmt = stmt.where(
            or_(
                User.email.ilike(like), User.display_name.ilike(like), User.organisation.ilike(like)
            )
        )
    if role:
        stmt = stmt.where(User.role == role)
    rows = page(list(db.scalars(stmt).all()), size, response, lambda u: [u.created_at, u.id])
    return [user_out(u) for u in rows]


class RoleIn(Strict):
    role: Role
    organisation: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=160)] | None
    ) = None


@router.patch("/users/{user_id}", response_model=UserOut, dependencies=[WriteLimit])
def set_role(user_id: uuid.UUID, body: RoleIn, admin: Admin, request: Request, db: DB) -> UserOut:
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such user.")
    if target.id == admin.id and body.role != Role.admin:
        raise HTTPException(status.HTTP_409_CONFLICT, "You can't remove your own admin role.")
    if body.role in (Role.official, Role.admin) and target.email_verified_at is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Officials must confirm their email first.")
    previous = target.role
    target.role = body.role
    if body.organisation is not None:
        target.organisation = body.organisation
    revoke_all(db, target)  # new role takes effect at next sign-in; old tokens die now
    audit(
        db,
        "role.changed",
        actor=admin.id,
        target_type="user",
        target_id=str(target.id),
        request=request,
        from_role=previous.value,
        to_role=body.role.value,
    )
    db.commit()
    return user_out(target)


@router.get("/official-requests")
def official_requests(admin: Admin, db: DB) -> list[dict[str, Any]]:
    rows = db.execute(
        select(AuditLog, User)
        .join(User, User.id == AuditLog.actor_id)
        .where(
            AuditLog.action == "role.official_requested",
            User.role.in_([Role.citizen, Role.contributor]),
        )
        .order_by(AuditLog.at.desc())
    ).all()
    return [
        {
            "at": a.at,
            "user": user_out(u).model_dump(mode="json"),
            "organisation": a.meta.get("organisation"),
            "designation": a.meta.get("designation"),
            "note": a.meta.get("note"),
            "email_domain": u.email.split("@")[-1],
        }
        for a, u in rows
    ]


@router.get("/audit")
def audit_log(
    admin: Admin,
    db: DB,
    response: Response,
    action: Annotated[str | None, Query(max_length=64)] = None,
    # Up to 500 (not 100 like other lists): the admin page already asks for 200 at once.
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    cursor: Cursor = None,
) -> list[dict[str, Any]]:
    stmt = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit + 1)
    if action:
        stmt = stmt.where(AuditLog.action.startswith(action))
    if cursor:
        (before,) = decode_cursor(cursor, 1)
        if not isinstance(before, int):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid cursor.")
        stmt = stmt.where(AuditLog.id < before)
    rows = page(list(db.scalars(stmt).all()), limit, response, lambda a: [a.id])
    return [
        {
            "id": a.id,
            "at": a.at,
            "actor_id": a.actor_id,
            "action": a.action,
            "target_type": a.target_type,
            "target_id": a.target_id,
            "ip": a.ip,
            "meta": a.meta,
        }
        for a in rows
    ]
