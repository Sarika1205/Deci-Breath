"""Shared response/request models. Inputs are strict: unknown fields are rejected."""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints

from decibreath.models import Role

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Password = Annotated[str, StringConstraints(min_length=1, max_length=256)]
Lat = Annotated[float, Field(ge=-90, le=90)]
Lon = Annotated[float, Field(ge=-180, le=180)]
ProvenanceLabel = Literal["official", "crowd", "simulated"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    email: str
    display_name: str
    role: Role
    organisation: str | None
    email_verified: bool
    locale: str
    created_at: datetime
    # False for accounts made with Google sign-in only: deleting them needs no password.
    has_password: bool = True


def user_out(u: object) -> UserOut:
    return UserOut.model_validate(
        {
            **{
                k: getattr(u, k)
                for k in (
                    "id",
                    "email",
                    "display_name",
                    "role",
                    "organisation",
                    "locale",
                    "created_at",
                )
            },
            "email_verified": getattr(u, "email_verified_at", None) is not None,
            "has_password": getattr(u, "password_hash", None) is not None,
        }
    )


class Message(BaseModel):
    detail: str


class RegisterIn(Strict):
    email: EmailStr
    password: Password
    display_name: Name
    locale: Literal["en"] = "en"


class LoginIn(Strict):
    email: EmailStr
    password: Password


class TokenIn(Strict):
    token: Annotated[str, StringConstraints(min_length=10, max_length=200)]


class EmailIn(Strict):
    email: EmailStr


class ResetIn(Strict):
    token: Annotated[str, StringConstraints(min_length=10, max_length=200)]
    password: Password
