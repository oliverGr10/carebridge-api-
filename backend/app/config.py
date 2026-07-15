"""
ICN Backend — Configuración centralizada.

Usa pydantic-settings para leer variables de entorno con validación de tipos.
Patrón: Single Source of Truth para toda configuración del sistema.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuración de la aplicación, leída desde variables de entorno."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )

    app_name: str = "ICN API"
    app_version: str = "0.1.0"
    debug: bool = False
    environment: str = "development"  # development | staging | production

    database_url: str
    database_echo: bool = False

    jwt_secret: str
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = 15
    jwt_refresh_token_expire_days: int = 7

    allowed_origins: list[str] = ["http://localhost:3000"]
    rate_limit_per_minute: int = 60
    max_login_attempts: int = 5
    lockout_duration_minutes: int = 15

    storage_backend: str = "supabase"  # supabase | local | s3
    supabase_url: str = ""
    supabase_service_key: str = ""
    supabase_storage_bucket: str = "staff-documents"
    supabase_images_bucket: str = "site-images"

    resend_api_key: str = ""
    email_from: str = "ICN <noreply@icn.pe>"
    frontend_url: str = "http://localhost:3000"  # Para construir links de reset

    # Vacío = push simulado (solo logs), mismo comportamiento que antes de
    # integrar FCM — así el entorno local/CI no necesita el secreto para correr.
    firebase_credentials_path: str = ""

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache
def get_settings() -> Settings:
    """Singleton de configuración (cacheado por lru_cache)."""
    return Settings()  # type: ignore[call-arg]
