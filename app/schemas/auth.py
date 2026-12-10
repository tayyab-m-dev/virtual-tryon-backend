import re
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

# Password bounds: long enough to be safe, capped to bound hashing cost.
# Passwords are never stripped or truncated; oversized input is rejected.
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128

# Pragmatic email shape check (avoids an extra email-validator dependency).
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _normalize_email(value: str) -> str:
    """Canonical email form used for BOTH registration and login."""
    return value.strip().lower()


def _validate_email(value: str) -> str:
    normalized = _normalize_email(value)
    if not _EMAIL_RE.match(normalized):
        raise ValueError("invalid email address")
    return normalized


class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=150)
    email: str = Field(max_length=255)
    password: str = Field(
        min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH
    )

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        return _validate_email(v)


class LoginRequest(BaseModel):
    email: str = Field(max_length=255)
    password: str = Field(
        min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH
    )

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        return _validate_email(v)


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: str
    created_at: datetime


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int