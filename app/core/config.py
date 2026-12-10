
from functools import lru_cache
from ipaddress import ip_address
from typing import List
from urllib.parse import urlsplit

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


# Known insecure placeholder secrets that must never be used in production.
_PLACEHOLDER_SECRETS = frozenset(
    {
        "your-super-secret-key-change-in-production-min-32-chars",
        "changeme",
        "change-me",
        "secret",
        "your-secret-key",
    }
)

# Supported deployment environments.
_ALLOWED_ENVIRONMENTS = frozenset({"development", "testing", "production"})


def _is_loopback_host(host: str) -> bool:
    """True if host is a loopback name/address (localhost, 127.0.0.0/8, ::1)."""
    if host == "localhost":
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    APP_NAME: str = "Virtual Try-On Backend"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = False
    ENVIRONMENT: str = "development"

    HOST: str = "127.0.0.1"
    PORT: int = 8000

    DATABASE_URL: str = "postgresql://postgres:postgres@localhost:5432/virtual_tryon"

    SECRET_KEY: str = "your-super-secret-key-change-in-production-min-32-chars"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30

    BACKEND_CORS_ORIGINS: List[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ]

    MAX_FILE_SIZE_MB: int = 10
    MAX_IMAGE_WIDTH: int = 4096
    MAX_IMAGE_HEIGHT: int = 4096
    MAX_PIXEL_COUNT: int = 16777216
    ALLOWED_EXTENSIONS: List[str] = ["jpg", "jpeg", "png", "webp"]
    ALLOWED_MIME_TYPES: List[str] = [
        "image/jpeg",
        "image/png",
        "image/webp",
    ]

    UPLOAD_DIR: str = "storage/uploads"
    RESULTS_DIR: str = "storage/results"
    TEMP_DIR: str = "storage/temp"
    PRODUCT_IMAGE_DIR: str = "storage/product_images"

    CLAMAV_ENABLED: bool = False
    CLAMAV_HOST: str = "localhost"
    CLAMAV_PORT: int = 3310
    CLAMAV_TIMEOUT: int = 30

    AI_SERVICE_MODE: str = "mock"
    FASHN_API_KEY: str = ""
    FASHN_API_URL: str = "https://api.fashn.ai"

    @field_validator("BACKEND_CORS_ORIGINS", mode="before")
    @classmethod
    def parse_cors_origins(cls, v):
        if isinstance(v, str):
            import json

            try:
                return json.loads(v)
            except json.JSONDecodeError:
                return [origin.strip() for origin in v.split(",")]
        return v

    @field_validator("ALLOWED_EXTENSIONS", "ALLOWED_MIME_TYPES", mode="before")
    @classmethod
    def parse_list_fields(cls, v):
        if isinstance(v, str):
            import json

            try:
                return json.loads(v)
            except json.JSONDecodeError:
                return [item.strip() for item in v.split(",")]
        return v

    @property
    def max_file_size_bytes(self) -> int:
        return self.MAX_FILE_SIZE_MB * 1024 * 1024

    @field_validator("ENVIRONMENT", mode="before")
    @classmethod
    def normalize_environment(cls, v):
        if isinstance(v, str):
            v = v.strip().lower()
        if v not in _ALLOWED_ENVIRONMENTS:
            raise ValueError(
                "ENVIRONMENT must be one of: development, testing, production"
            )
        return v

    @model_validator(mode="after")
    def _enforce_production_hardening(self) -> "Settings":
        """Fail fast on unsafe production configuration.

        Only enforced when ENVIRONMENT == "production"; development and testing
        keep convenient defaults. The secret value is never included in the
        error message.
        """
        if self.ENVIRONMENT != "production":
            return self

        secret = self.SECRET_KEY or ""
        if len(secret) < 32 or secret in _PLACEHOLDER_SECRETS:
            raise ValueError(
                "SECRET_KEY must be explicitly set to a strong value "
                "(at least 32 characters) in production"
            )

        if self.DEBUG:
            raise ValueError("DEBUG must be False in production")

        self._validate_production_cors()
        return self

    def _validate_production_cors(self) -> None:
        """Require explicit, non-loopback, parseable CORS origins in production."""
        origins = self.BACKEND_CORS_ORIGINS

        if not origins:
            raise ValueError(
                "BACKEND_CORS_ORIGINS must not be empty in production"
            )

        for origin in origins:
            candidate = origin.strip()

            if candidate == "*":
                raise ValueError(
                    "wildcard CORS origin '*' is not allowed with credentials in production"
                )

            try:
                parts = urlsplit(candidate)
                host = parts.hostname
            except ValueError as exc:
                raise ValueError(
                    f"invalid CORS origin: {origin!r}"
                ) from exc

            if not parts.scheme or not host:
                raise ValueError(f"invalid CORS origin: {origin!r}")

            if _is_loopback_host(host):
                raise ValueError(
                    f"loopback CORS origin is not allowed in production: {origin!r}"
                )


@lru_cache
def get_settings() -> Settings:
    return Settings()
