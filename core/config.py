from pathlib import Path

from pydantic import field_validator

from .media_config import MediaSettings


class Settings(MediaSettings):
    # Application
    APP_HOST: str = "127.0.0.1"
    APP_PORT: int = 8000
    APP_RELOAD: bool = True
    APP_LOG_LEVEL: str = "DEBUG"
    APP_PROTOCOL: str = "http"
    PASSWORD_RESET_URL: str = "http://localhost:5000/reset-password"

    CODE_RUNNER_URL: str | None = None

    @field_validator("CODE_RUNNER_URL")
    @classmethod
    def resolve_runner_url(cls, value: str | None) -> str | None:
        if value and value.strip():
            return value.strip()
        return "http://runner-relay:18102" if Path("/.dockerenv").exists() else None

    # Security (JWT)
    SECRET_KEY: str
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    PASSWORD_RESET_TOKEN_EXPIRE_MINUTES: int = 30

    # Admin
    ADMIN_EMAIL: str
    ADMIN_PASSWORD: str

    # Ollama (для локальных моделей, если нужно)
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_MODEL: str = "qwen2.5:3b"

    # Email notifications (optional)
    MAIL_USERNAME: str = ""
    MAIL_PASSWORD: str = ""
    MAIL_FROM: str = ""
    MAIL_PORT: int = 587
    MAIL_SERVER: str = ""
    MAIL_STARTTLS: bool = True
    MAIL_SSL_TLS: bool = False
    USE_CREDENTIALS: bool = True

    @property
    def EFFECTIVE_SMTP_HOST(self) -> str:
        return self.MAIL_SERVER

    @property
    def EFFECTIVE_SMTP_PORT(self) -> int:
        return self.MAIL_PORT

    @property
    def EFFECTIVE_SMTP_USERNAME(self) -> str:
        return self.MAIL_USERNAME

    @property
    def EFFECTIVE_SMTP_PASSWORD(self) -> str:
        return self.MAIL_PASSWORD

    @property
    def EFFECTIVE_SMTP_FROM_EMAIL(self) -> str:
        return self.MAIL_FROM

    @property
    def EFFECTIVE_SMTP_USE_TLS(self) -> bool:
        return self.MAIL_STARTTLS

    @property
    def EFFECTIVE_SMTP_USE_SSL(self) -> bool:
        return self.MAIL_SSL_TLS


settings = Settings()
