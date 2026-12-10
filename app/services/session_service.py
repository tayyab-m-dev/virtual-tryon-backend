import hashlib
import hmac
import secrets

from sqlalchemy.orm import Session

from app.models.tryon_session import TryOnSession
from app.models.user import User


def generate_guest_token() -> str:
    """Return a fresh raw guest token (shown to the caller exactly once)."""
    return secrets.token_urlsafe(32)


def hash_guest_token(token: str) -> str:
    """Return the SHA-256 hex digest stored on the session (never the raw token)."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def verify_guest_token(token: str, stored_hash: str | None) -> bool:
    """Constant-time check of a raw token against the stored digest."""
    if not stored_hash:
        return False
    return hmac.compare_digest(hash_guest_token(token), stored_hash)


def authorize_session(
    session: TryOnSession,
    current_user: User | None,
    guest_token: str | None,
) -> bool:
    """Return True only if the caller owns the session.

    - Registered-user session: requires the matching authenticated user.
    - Guest session: requires a valid guest token.
    A session UUID alone is never sufficient.
    """
    if session.user_id is not None:
        return current_user is not None and session.user_id == current_user.id
    # Guest session: only an unauthenticated caller with a valid guest token.
    if current_user is not None:
        return False
    return verify_guest_token(guest_token or "", session.guest_token_hash)