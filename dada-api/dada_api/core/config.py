"""Application configuration loaded from dotenv and environment variables."""

import logging
import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

PACKAGE_ROOT = Path(__file__).resolve().parents[2]


def resolve_env_file() -> Path | None:
    """Return the dotenv file path to use when one is available."""
    explicit_env_file = os.getenv("DADA_ENV_FILE")
    if explicit_env_file:
        return Path(explicit_env_file)

    candidate_paths = (
        Path.cwd() / ".env",
        PACKAGE_ROOT / ".env",
    )
    for candidate_path in candidate_paths:
        if candidate_path.exists():
            return candidate_path

    return None


class Settings(BaseSettings):
    """Runtime settings for the DADA API."""

    app_name: str = "DADA API"
    api_v1_prefix: str = "/api/v1"
    environment: str = "development"
    log_level: str = "INFO"
    log_file: Path | None = None
    log_max_bytes: int = Field(default=10 * 1024 * 1024, gt=0)
    log_backup_count: int = Field(default=5, ge=0)
    cors_origins: str = "http://localhost:5173"
    database_url: str | None = None
    postgres_host: str = "localhost"
    postgres_host_port: int = 5432
    postgres_user: str = "dada"
    postgres_password: SecretStr = Field(default=SecretStr("dada"), repr=False)
    postgres_db: str = "dada"
    redis_url: str | None = None
    redis_host: str = "localhost"
    redis_host_port: int = 6379
    redis_db: int = Field(default=0, ge=0)
    readiness_timeout_seconds: float = Field(default=2.0, gt=0, le=30)
    cursor_secret_key: SecretStr | None = Field(default=None, repr=False)
    supported_image_media_types: str = (
        "image/jpeg,image/png,image/webp,image/heic,image/heif"
    )
    max_file_bytes: int = Field(default=100 * 1024 * 1024, gt=0)
    max_project_files: int = Field(default=100_000, gt=0)
    upload_chunk_bytes: int = Field(default=8 * 1024 * 1024, gt=0)
    ingestion_workers: int = Field(default=4, ge=1, le=32)
    upload_session_ttl_hours: int = Field(default=24, gt=0)
    max_import_file_bytes: int = Field(default=50 * 1024 * 1024, gt=0)
    media_root: Path = Path("var/media")
    upload_parts_root: Path = Path("var/upload-parts")
    realtime_transport: str = "websocket"
    consensus_standard_timeout_seconds: int = Field(default=300, ge=60, le=3600)
    consensus_mask_timeout_seconds: int = Field(default=900, ge=60, le=3600)
    consensus_standard_memory_bytes: int = Field(default=1024**3, gt=0)
    consensus_mask_memory_bytes: int = Field(default=4 * 1024**3, gt=0)
    learning_timeout_seconds: int = Field(default=86_400, ge=60, le=7 * 86_400)
    assistance_timeout_seconds: int = Field(default=30, ge=1, le=300)
    jwt_secret_key: SecretStr = Field(
        default=SecretStr("change-this-development-secret"),
        repr=False,
    )
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60
    refresh_token_expire_days: int = Field(default=14, gt=0)
    refresh_cookie_secure: bool = True
    refresh_cookie_samesite: str = "lax"
    seed_admin_username: str | None = None
    seed_admin_display_name: str | None = None
    seed_admin_password: SecretStr | None = Field(default=None, repr=False)
    seed_service_username: str | None = None
    seed_service_password: SecretStr | None = Field(default=None, repr=False)

    model_config = SettingsConfigDict(
        env_prefix="DADA_",
        env_file=resolve_env_file(),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    def sqlalchemy_database_url(self) -> str | URL:
        """Return the SQLAlchemy database URL.

        Explicit runtime ``DADA_DATABASE_URL`` values are returned as-is for
        managed deployments. Local development settings use ``URL.create`` so
        string representations mask the password by default.
        """
        if self.database_url:
            return self.database_url

        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_host_port,
            database=self.postgres_db,
        )

    def redis_connection_url(self) -> str:
        """Return the configured Redis URL or build it from the endpoint settings."""
        return (
            self.redis_url
            or f"redis://{self.redis_host}:{self.redis_host_port}/{self.redis_db}"
        )

    @property
    def allowed_cors_origins(self) -> list[str]:
        """Return normalized configured browser origins."""
        return [
            origin.strip() for origin in self.cors_origins.split(",") if origin.strip()
        ]

    @property
    def image_media_types(self) -> list[str]:
        """Return normalized advertised image media types."""
        return [
            media_type.strip().lower()
            for media_type in self.supported_image_media_types.split(",")
            if media_type.strip()
        ]

    @property
    def effective_cursor_secret(self) -> str:
        """Return the dedicated cursor secret or fall back to the JWT secret."""
        if self.cursor_secret_key is not None:
            return self.cursor_secret_key.get_secret_value()
        return self.jwt_secret_key.get_secret_value()

    @field_validator("log_level")
    @classmethod
    def normalize_log_level(cls, value: str) -> str:
        """Normalize and validate the Python logging level."""
        normalized = value.strip().upper()
        if normalized not in logging.getLevelNamesMapping():
            raise ValueError("log_level must be a valid Python logging level")
        return normalized

    @field_validator("media_root", "upload_parts_root", "log_file")
    @classmethod
    def resolve_local_path(cls, value: Path | None) -> Path | None:
        """Resolve local paths relative to the API package root.

        GNU Make preserves quotes when it includes a dotenv file, while dotenv
        parsers treat them as syntax. Accept a matching outer quote pair so a
        value exported by ``make`` resolves to the same path as a value loaded
        directly from ``.env``.

        Resolving is unconditional so that the containment check guarding every
        storage path compares two paths in the same canonical form.
        """
        if value is None:
            return None
        raw = str(value).strip()
        if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in {'"', "'"}:
            raw = raw[1:-1]
        normalized = Path(raw)
        return (
            normalized if normalized.is_absolute() else PACKAGE_ROOT / normalized
        ).resolve()

    @field_validator("refresh_cookie_samesite")
    @classmethod
    def normalize_cookie_samesite(cls, value: str) -> str:
        """Normalize and validate the refresh cookie SameSite policy."""
        normalized = value.strip().lower()
        if normalized not in {"lax", "strict", "none"}:
            raise ValueError("refresh_cookie_samesite must be lax, strict, or none")
        return normalized

    @field_validator("environment")
    @classmethod
    def normalize_environment(cls, value: str) -> str:
        """Normalize and validate the deployment environment name."""
        normalized = value.strip().lower()
        if normalized not in {"development", "test", "staging", "production"}:
            raise ValueError(
                "environment must be development, test, staging, or production"
            )
        return normalized

    def model_post_init(self, _: object) -> None:
        """Validate settings that depend on multiple values."""
        if self.seed_service_username is None:
            self.seed_service_username = self.postgres_user

        if self.media_root == self.upload_parts_root:
            raise RuntimeError(
                "DADA_MEDIA_ROOT and DADA_UPLOAD_PARTS_ROOT must differ so that "
                "purging unpromoted upload parts can never reach promoted media."
            )

        if (
            self.environment == "production"
            and self.jwt_secret_key.get_secret_value()
            == "change-this-development-secret"
        ):
            raise RuntimeError("DADA_JWT_SECRET_KEY must be set in production.")
        if self.environment == "production" and any(
            "localhost" in origin for origin in self.allowed_cors_origins
        ):
            raise RuntimeError(
                "DADA_CORS_ORIGINS must not contain localhost in production."
            )


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
