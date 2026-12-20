import logging
import os

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from decibreath.auth.passwords import hash_password, password_problems
from decibreath.auth.tokens import now
from decibreath.db import new_session
from decibreath.models import Role, User

log = logging.getLogger(__name__)


def normalise_email(email: str) -> str:
    return email.strip().lower()


def find_by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(func.lower(User.email) == normalise_email(email)))


def create_user(
    db: Session,
    email: str,
    password: str | None,
    display_name: str,
    role: Role = Role.citizen,
    *,
    verified: bool = False,
    organisation: str | None = None,
) -> User:
    user = User(
        email=normalise_email(email),
        password_hash=hash_password(password) if password else None,
        display_name=display_name.strip()[:80] or "Resident",
        role=role,
        organisation=organisation,
        email_verified_at=now() if verified else None,
    )
    db.add(user)
    db.flush()
    return user


def create_user_cli(
    email: str, password: str, role: str, name: str, organisation: str | None
) -> None:
    problems = password_problems(password, email)
    if problems:
        raise SystemExit("; ".join(problems))
    with new_session() as db:
        if find_by_email(db, email):
            raise SystemExit("A user with that email already exists.")
        create_user(db, email, password, name, Role(role), verified=True, organisation=organisation)
        db.commit()
    print(f"Created {role} {email}")


def ensure_bootstrap_admin() -> None:
    email = os.environ.get("BOOTSTRAP_ADMIN_EMAIL")
    password = os.environ.get("BOOTSTRAP_ADMIN_PASSWORD")
    if not email or not password:
        return
    with new_session() as db:
        if find_by_email(db, email) is None:
            create_user(db, email, password, "Administrator", Role.admin, verified=True)
            db.commit()
            log.info("bootstrap admin created")
