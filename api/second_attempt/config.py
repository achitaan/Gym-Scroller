from functools import lru_cache
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from cryptography.fernet import Fernet
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Public on purpose: only ever used when env != "production", where start-up does not require real secrets.
DEV_TOKEN_KEY = "ZGV2ZWxvcG1lbnQtb25seS1rZXktbm90LXNlY3JldCE="
DEV_SESSION_SECRET = "development-only-session-secret"
MIN_SECRET_LENGTH = 32
HEVY_URLS = {"hevy_authorize_url": "https://hevy.com/oauth/authorize", "hevy_token_url": "https://hevy.com/api/token",
             "hevy_api_url": "https://api.hevyapp.com"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SA_", env_file=".env", extra="ignore")

    env: Literal["development", "production"] = "development"       # "production" refuses insecure defaults
    public_url: str = "http://localhost:8000"
    database_url: str = "sqlite+aiosqlite:///./second_attempt.db"   # postgresql+asyncpg://... in production
    token_key: str = ""                            # Fernet keys, newest first, comma separated; required in production
    session_secret: str = ""                       # required in production
    hevy_client_id: str = ""
    hevy_client_secret: str = ""
    hevy_authorize_url: str = HEVY_URLS["hevy_authorize_url"]
    hevy_token_url: str = HEVY_URLS["hevy_token_url"]
    hevy_api_url: str = HEVY_URLS["hevy_api_url"]
    model_dir: str = "../models"
    web_dist: str = "../web/dist"
    max_upload_mb: int = 200
    # AI apps that may receive data derived from Hevy, once the user agrees. Hevy's developer terms (clause 5) ask
    # that the provider does not reuse it. Add "chatgpt" only after Hevy has approved that.
    ai_training_apps: str = "claude"
    trusted_proxies: int = 1                       # reverse proxies in front of this server, for the client address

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
    def mcp_url(self) -> str:
        """The address users paste into Claude or ChatGPT, and the OAuth resource every AI token is bound to."""
        return f"{self.public_url.rstrip('/')}/mcp"

    @property
    def ai_training_kinds(self) -> list[str]:
        return [kind for kind in ("claude", "chatgpt", "other") if kind in self.ai_training_apps.lower().split(",")]

    @property
    def token_keys(self) -> list[str]:
        return [key.strip() for key in self.token_key.split(",") if key.strip()] or [DEV_TOKEN_KEY]

    @property
    def effective_session_secret(self) -> str:
        return self.session_secret or DEV_SESSION_SECRET

    def check(self) -> None:
        """Refuse to boot with a configuration that would leak or lose user data."""
        problems = []
        # A public server that forgot SA_ENV=production must not encrypt real tokens with the key printed above.
        if self.is_production or (self.secure_cookies and self.hevy_configured):
            if DEV_TOKEN_KEY in self.token_keys:
                problems.append("SA_TOKEN_KEY is missing")
            if len(self.session_secret) < MIN_SECRET_LENGTH:
                problems.append(f"SA_SESSION_SECRET must have at least {MIN_SECRET_LENGTH} characters")
        if self.is_production:
            if not self.secure_cookies:
                problems.append("SA_PUBLIC_URL must start with https://")
            if not self.database_url.startswith("postgresql"):
                problems.append("SA_DATABASE_URL must point to PostgreSQL")
            # Any other address would receive the client secret and the users' tokens.
            problems += [f"SA_{name.upper()} must be {url}" for name, url in HEVY_URLS.items()
                         if getattr(self, name) != url]
        try:
            for key in self.token_keys:
                Fernet(key)
        except ValueError:
            problems.append("SA_TOKEN_KEY is not a valid Fernet key")
        if problems:
            raise RuntimeError("Refusing to start: " + "; ".join(problems))


@lru_cache
def get_settings() -> Settings:
    return Settings()
