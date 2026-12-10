import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.security import decode_access_token
from app.database.connection import get_db
from app.models.user import User

# auto_error=False so we can emit a consistent 401 with WWW-Authenticate header.
_bearer = HTTPBearer(auto_error=False)

_CREDENTIALS_EXC = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="could not validate credentials",
    headers={"WWW-Authenticate": "Bearer"},
)


def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User:
    if creds is None or creds.scheme.lower() != "bearer" or not creds.credentials:
        raise _CREDENTIALS_EXC
    return _user_from_credentials(creds, db)


def get_current_admin(
    user: User = Depends(get_current_user),
) -> User:
    """Require an authenticated administrator.

    Reuses get_current_user for all JWT validation (401 on missing/invalid),
    then rejects authenticated non-admins with 403.
    """
    if not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="administrator privileges required",
        )
    return user


def get_current_user_optional(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User | None:
    """Return the user if a valid Bearer token is present, else None.

    A missing Authorization header yields None (guest). Any PRESENT but
    non-Bearer, empty, or credential-less Authorization header raises 401 and is
    never downgraded to guest. Invalid/expired Bearer tokens also raise 401.
    """
    if creds is None:
        # HTTPBearer(auto_error=False) collapses non-Bearer / empty / malformed
        # headers to None; a present header must not silently become guest.
        if "Authorization" in request.headers:
            raise _CREDENTIALS_EXC
        return None
    if creds.scheme.lower() != "bearer":
        raise _CREDENTIALS_EXC
    return _user_from_credentials(creds, db)


def _user_from_credentials(
    creds: HTTPAuthorizationCredentials, db: Session
) -> User:
    try:
        payload = decode_access_token(creds.credentials)
    except jwt.PyJWTError:
        raise _CREDENTIALS_EXC

    sub = payload.get("sub")
    if not isinstance(sub, str):
        raise _CREDENTIALS_EXC
    try:
        user_id = int(sub)
    except (TypeError, ValueError):
        raise _CREDENTIALS_EXC

    user = db.get(User, user_id)
    if user is None:
        raise _CREDENTIALS_EXC
    return user