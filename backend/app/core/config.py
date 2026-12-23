"""Configuración centralizada y segura de Quorix."""

from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
DEFAULT_SQLITE_URL = f"sqlite:///{BACKEND_DIR / 'quorix_dev.db'}"


class Settings(BaseSettings):
    """Define y valida las variables de entorno del sistema."""

    app_name: str = "Quorix API"
    app_env: str = "development"
    log_level: str = "INFO"
    secret_key: str = "cambiar-en-produccion-por-clave-robusta-de-32-chars"
    database_url: str = DEFAULT_SQLITE_URL

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
