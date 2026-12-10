import pytest
from pydantic import ValidationError

from app.core.config import Settings

# A clearly-fake, test-only strong secret (>=32 chars, not a known placeholder).
_STRONG_SECRET = "test-only-not-a-real-secret-0123456789abcdef"


def _prod(**overrides):
    """Build a production Settings without reading the real .env or OS secrets."""
    base = dict(
        _env_file=None,
        ENVIRONMENT="production",
        SECRET_KEY=_STRONG_SECRET,
        DEBUG=False,
        BACKEND_CORS_ORIGINS=["https://app.example.com"],
    )
    base.update(overrides)
    return Settings(**base)


def test_development_config_works():
    s = Settings(_env_file=None, ENVIRONMENT="development")
    assert s.ENVIRONMENT == "development"
    assert s.DEBUG is False  # safe global default
    # Convenient dev default secret is allowed outside production.
    assert s.SECRET_KEY


def test_testing_config_works():
    s = Settings(_env_file=None, ENVIRONMENT="testing")
    assert s.ENVIRONMENT == "testing"


def test_environment_is_normalized():
    # Messy casing/spacing must normalize to "production" and then be validated.
    s = _prod(ENVIRONMENT="  PRODUCTION ")
    assert s.ENVIRONMENT == "production"


def test_production_rejects_missing_secret():
    with pytest.raises(ValidationError):
        _prod(SECRET_KEY="")


def test_production_rejects_placeholder_secret():
    # The insecure default must be rejected in production.
    with pytest.raises(ValidationError):
        _prod(SECRET_KEY="your-super-secret-key-change-in-production-min-32-chars")


def test_production_rejects_short_secret():
    with pytest.raises(ValidationError):
        _prod(SECRET_KEY="too-short")


def test_production_rejects_debug_true():
    with pytest.raises(ValidationError):
        _prod(DEBUG=True)


def test_production_rejects_wildcard_cors():
    with pytest.raises(ValidationError):
        _prod(BACKEND_CORS_ORIGINS=["*"])


def test_production_accepts_valid_config():
    s = _prod()
    assert s.ENVIRONMENT == "production"
    assert s.DEBUG is False
    assert "*" not in s.BACKEND_CORS_ORIGINS


def test_production_error_does_not_leak_secret():
    with pytest.raises(ValidationError) as exc:
        _prod(DEBUG=True)  # valid secret, but DEBUG invalid
    assert _STRONG_SECRET not in str(exc.value)


def test_development_allows_placeholder_secret():
    # Dev convenience: the placeholder default must NOT raise outside production.
    s = Settings(_env_file=None, ENVIRONMENT="development")
    assert s.SECRET_KEY == "your-super-secret-key-change-in-production-min-32-chars"


# --------------------------------------------------------------------------- #
# Phase A.1: environment allow-list + production CORS hardening
# --------------------------------------------------------------------------- #
def test_unsupported_environment_rejected():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, ENVIRONMENT="staging")


def test_production_rejects_empty_cors():
    with pytest.raises(ValidationError):
        _prod(BACKEND_CORS_ORIGINS=[])


def test_production_rejects_localhost_origin():
    with pytest.raises(ValidationError):
        _prod(BACKEND_CORS_ORIGINS=["http://localhost:3000"])


def test_production_rejects_ipv4_loopback_origin():
    with pytest.raises(ValidationError):
        _prod(BACKEND_CORS_ORIGINS=["http://127.0.0.1:3000"])


def test_production_rejects_ipv6_loopback_origin():
    with pytest.raises(ValidationError):
        _prod(BACKEND_CORS_ORIGINS=["http://[::1]:3000"])


def test_production_accepts_valid_nonlocal_origin():
    s = _prod(BACKEND_CORS_ORIGINS=["https://app.example.com"])
    assert s.BACKEND_CORS_ORIGINS == ["https://app.example.com"]


def test_development_and_testing_still_work():
    dev = Settings(_env_file=None, ENVIRONMENT="development")
    test = Settings(_env_file=None, ENVIRONMENT="testing")
    assert dev.ENVIRONMENT == "development"
    assert test.ENVIRONMENT == "testing"
    # Loopback defaults remain valid outside production.
    assert "http://localhost:3000" in dev.BACKEND_CORS_ORIGINS