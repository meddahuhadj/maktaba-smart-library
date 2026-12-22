from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', env_file_encoding='utf-8', extra='ignore')

    app_name: str = 'Maktaba API'
    database_url: str = 'sqlite:///./maktaba.db'
    pwa_dir: str = ''
    session_cookie: str = 'maktaba_session'
    session_days: int = 7
    cover_dir: str = './data/covers'
    admin_username: str = ''
    admin_password: str = ''
    gemini_api_key: str = ''
    cors_origins: str = ''
    cookie_secure: bool = False

    @field_validator('database_url')
    @classmethod
    def _normalize_database_url(cls, value: str) -> str:
        # Render/Heroku fournissent postgres://... mais seul psycopg (v3) est installé
        for prefix in ('postgres://', 'postgresql://'):
            if value.startswith(prefix):
                return 'postgresql+psycopg://' + value[len(prefix):]
        return value

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(',') if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
