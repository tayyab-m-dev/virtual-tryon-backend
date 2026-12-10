from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import hash_password, verify_password
from app.models.user import User
from app.schemas.auth import RegisterRequest


class AuthConflictError(Exception):
    """Raised when a username or email is already registered."""


class InvalidCredentialsError(Exception):
    """Generic authentication failure (unknown email or wrong password)."""


# A precomputed Argon2id hash of a throwaway value, used to equalize timing for
# unknown accounts so login does not reveal whether an email exists.
_DUMMY_HASH = hash_password("dummy-password-for-timing-defense")


def register_user(db: Session, payload: RegisterRequest) -> User:
    """Create a user with a hashed password. Raises AuthConflictError on duplicate."""
    existing = db.scalar(
        select(User).where(
            (User.username == payload.username) | (User.email == payload.email)
        )
    )
    if existing is not None:
        raise AuthConflictError("username or email already registered")

    user = User(
        username=payload.username,
        email=payload.email,
        password_hash=hash_password(payload.password),
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        # Concurrent insert won the unique constraint race.
        db.rollback()
        raise AuthConflictError("username or email already registered") from exc
    db.refresh(user)
    return user


def authenticate_user(db: Session, email: str, password: str) -> User:
    """Verify credentials or raise InvalidCredentialsError (generic)."""
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        # Perform a dummy verify to reduce timing-based account enumeration.
        verify_password(password, _DUMMY_HASH)
        raise InvalidCredentialsError("invalid email or password")

    if not verify_password(password, user.password_hash):
        raise InvalidCredentialsError("invalid email or password")
    return user