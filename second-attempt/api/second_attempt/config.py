from functools import lru_cache
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from cryptography.fernet import Fernet
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Public on purpose: only ever used when env != "production", where start-up does not require real secrets.
DEV_TOKEN_KEY = "ZGV2ZWxvcG1lbnQtb25seS1rZXktbm90LXNlY3JldCE="
DEV_SESSION_SECRET = "development-only-session-secret"
MIN_SECRET_LENGTH = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SA_", env_file=".env", extra="ignore")

    env: str = "development"                       # "production" refuses insecure defaults
    public_url: str = "http://localhost:8000"
    database_url: str = "sqlite+aiosqlite:///./second_attempt.db"   # postgresql+asyncpg://... in production
    token_key: str = ""                            # Fernet key; required in production
    session_secret: str = ""                       # required in production
    hevy_client_id: str = ""
    hevy_client_secret: str = ""
    hevy_authorize_url: str = "https://hevy.com/oauth/authorize"
    hevy_token_url: str = "https://hevy.com/api/token"
    hevy_api_url: str = "https://api.hevyapp.com"
    model_dir: str = "../models"
    web_dist: str = "../web/dist"
    max_upload_mb: int = 200

    @field_validator("database_url")
    @classmethod
    def _async_driver(cls, url: str) -> str:
        """Hosts hand out postgres://...?sslmode=require; SQLAlchemy + asyncpg need another spelling."""
        parts = urlsplit(url)
        if parts.scheme not in {"postgres", "postgresql"}:
            return url
        query = [("ssl" if k == "sslmode" else k, v) for k, v in parse_qsl(parts.query) if k != "channel_binding"]
        return urlunsplit(parts._replace(scheme="postgresql+asyncpg", query=urlencode(query)))

    @property
    def hevy_configured(self) -> bool:
        return bool(self.hevy_client_id and self.hevy_client_secret)

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def secure_cookies(self) -> bool:
        return self.public_url.startswith("https://")

    @property
    def redirect_uri(self) -> str:
        return f"{self.public_url.rstrip('/')}/api/auth/hevy/callback"

    @property
    def effective_token_key(self) -> str:
        return self.token_key or DEV_TOKEN_KEY

    @property
    def effective_session_secret(self) -> str:
        return self.session_secret or DEV_SESSION_SECRET

    def check(self) -> None:
        """Refuse to boot in production with a configuration that would leak or lose user data."""
        problems = []
        if self.is_production:
            if not self.token_key or self.token_key == DEV_TOKEN_KEY:
                problems.append("SA_TOKEN_KEY is missing")
            if len(self.session_secret) < MIN_SECRET_LENGTH:
                problems.append(f"SA_SESSION_SECRET must have at least {MIN_SECRET_LENGTH} characters")
            if not self.secure_cookies:
                problems.append("SA_PUBLIC_URL must start with https://")
            if not self.database_url.startswith("postgresql"):
                problems.append("SA_DATABASE_URL must point to PostgreSQL")
        try:
            Fernet(self.effective_token_key)
        except ValueError:
            problems.append("SA_TOKEN_KEY is not a valid Fernet key")
        if problems:
            raise RuntimeError("Refusing to start: " + "; ".join(problems))


@lru_cache
def get_settings() -> Settings:
    return Settings()
