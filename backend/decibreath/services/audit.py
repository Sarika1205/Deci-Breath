import uuid
from typing import Any

from fastapi import Request
from sqlalchemy.orm import Session

from decibreath.models import AuditLog


def client_ip(request: Request | None) -> str | None:
    return request.client.host if request and request.client else None


def audit(
    db: Session,
    action: str,
    *,
    actor: uuid.UUID | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    request: Request | None = None,
    **meta: Any,
) -> None:
    """Append-only security/accountability record. Never store secrets or raw tokens here."""
    db.add(
        AuditLog(
            actor_id=actor,
            action=action,
            target_type=target_type,
            target_id=target_id,
            ip=client_ip(request),
            meta=meta,
        )
    )
