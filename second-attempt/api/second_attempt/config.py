from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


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

    @property
    def hevy_configured(self) -> bool:
        return bool(self.hevy_client_id and self.hevy_client_secret)


@lru_cache
def get_settings() -> Settings:
    return Settings()
