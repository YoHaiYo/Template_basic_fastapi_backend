from typing import Annotated

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy.engine import URL


class Settings(BaseSettings):
    """App configuration, read from environment variables and ``.env``."""

    model_config = SettingsConfigDict(env_file=".env")

    DEBUG: bool = False

    # Database - assembled into DATABASE_URL below (asyncpg driver).
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_DB: str = "postgres"
    POSTGRES_USER: str = "postgres"
    POSTGRES_PASSWORD: str  # required environment variable
    POSTGRES_POOL_SIZE: int = 5
    POSTGRES_MAX_OVERFLOW: int = 10
    # asyncpg sslmode: disable | prefer | require | verify-ca | verify-full.
    # Use "disable" for a local server; use "require" or stricter in production.
    POSTGRES_SSL_MODE: str = "prefer"

    # CORS - comma-separated in .env, e.g. "http://localhost:3000,http://localhost:8000".
    # NoDecode stops pydantic-settings from expecting a JSON list.
    ALLOWED_ORIGINS: Annotated[list[str], NoDecode] = []

    ACCESS_TOKEN_LIFESPAN_MIN: int = 15
    REFRESH_TOKEN_LIFESPAN_DAYS: int = 28

    JWT_SECRET: str = ""  # REQUIRED in production (DEBUG=False); see validator below
    JWT_ALGORITHM: str = "HS256"  # optional environement variable with default value

    REDIS_HOST: str = "localhost"
    REDIS_PORT: int = 6379

    # Reject request bodies larger than this (anti memory-exhaustion DoS).
    MAX_REQUEST_BODY_BYTES: int = 1024 * 1024  # 1 MB
    # Default per-IP limit on every /v1 route (requests per minute). Routes can
    # add stricter limits with Depends(RateLimit(...)) - see app/rate_limit.py.
    RATE_LIMIT_PER_MINUTE: int = 120

    # HS256 security rests entirely on this secret's strength; a short/guessable
    # value lets an attacker forge tokens and bypass every downstream control.
    MIN_JWT_SECRET_LENGTH: int = 32

    @field_validator("ALLOWED_ORIGINS", mode="before")
    @classmethod
    def _split_comma_separated(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip("\"'")  # tolerate quotes left by the shell
            # Browsers send origins without a trailing slash, so drop any here.
            return [o.strip().rstrip("/") for o in value.split(",") if o.strip()]
        return value

    @property
    def DATABASE_URL(self) -> str:
        # URL.create escapes special characters in the password (@, :, / ...),
        # which a hand-built f-string would not.
        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.POSTGRES_USER,
            password=self.POSTGRES_PASSWORD,
            host=self.POSTGRES_HOST,
            port=self.POSTGRES_PORT,
            database=self.POSTGRES_DB,
            query={"ssl": self.POSTGRES_SSL_MODE},
        ).render_as_string(hide_password=False)

    @model_validator(mode="after")
    def _require_strong_jwt_secret_in_production(self) -> "Settings":
        # Enforced only outside DEBUG so local/dev stays frictionless; production
        # refuses to boot on a missing or weak secret.
        if not self.DEBUG and len(self.JWT_SECRET) < self.MIN_JWT_SECRET_LENGTH:
            raise ValueError(
                "JWT_SECRET must be set to at least "
                f"{self.MIN_JWT_SECRET_LENGTH} characters when DEBUG is False. "
                'Generate one with: python -c "import secrets; '
                'print(secrets.token_urlsafe(64))"'
            )
        return self


# Shared, import-once settings instance. Import this rather than calling
# Settings() again - each call re-reads and re-parses the .env file.
settings = Settings()  # type: ignore
