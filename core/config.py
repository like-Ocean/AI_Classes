from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import Literal
from pydantic import Field


class Settings(BaseSettings):
    # Environment
    ENV: str = "development"
    DEBUG: bool = False
    CORS_ORIGINS: list[str] = ["http://localhost:3000"]

    # Database
    DB_NAME: str
    DB_USER: str
    DB_PASSWORD: str
    DB_HOST: str = "127.0.0.1"
    DB_PORT: int = 5432

    # Application
    APP_HOST: str = "127.0.0.1"
    APP_PORT: int = 8000
    APP_RELOAD: bool = True
    APP_LOG_LEVEL: str = "DEBUG"
    APP_PROTOCOL: str = "http"
    PASSWORD_RESET_URL: str = "http://localhost:5000/reset-password"

    # Security (JWT)
    SECRET_KEY: str
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    PASSWORD_RESET_TOKEN_EXPIRE_MINUTES: int = 30

    # Admin
    ADMIN_EMAIL: str
    ADMIN_PASSWORD: str

    # File storage
    UPLOAD_DIR: str = "uploads"
    PROCESSED_DIR: str = "processed"
    MAX_FILE_SIZE: int = 100 * 1024 * 1024  # 100MB
    ALLOWED_EXTENSIONS: list = [
        ".pdf", ".doc", ".docx", ".txt", ".md",
        ".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp",
        ".mp4", ".webm", ".avi", ".mov", '.mp3', '.wav',
        ".zip", ".rar", ".pptx"
    ]

    UPLOAD_STAGING_DIR: str = "upload_staging"
    UPLOAD_SESSION_TTL_SECONDS: int = Field(default=86400, ge=60, le=604800)
    UPLOAD_MAX_CHUNK_SIZE: int = Field(default=8 * 1024 * 1024, ge=1, le=100 * 1024 * 1024)
    UPLOAD_CHUNK_TIMEOUT_SECONDS: int = Field(default=120, ge=1, le=3600)
    UPLOAD_LOCK_TIMEOUT_SECONDS: float = Field(default=5, gt=0, le=60)
    UPLOAD_MAX_ACTIVE_SESSIONS: int = Field(default=5, ge=1, le=100)
    UPLOAD_MIN_FREE_BYTES: int = Field(default=128 * 1024 * 1024, ge=0)

    STORAGE_USER_QUOTA_BYTES: int = Field(default=5 * 1024 ** 3, ge=1)
    STORAGE_CLEANUP_ENABLED: bool = True
    STORAGE_CLEANUP_INTERVAL_SECONDS: int = Field(default=3600, ge=60, le=86400)
    STORAGE_ORPHAN_GRACE_SECONDS: int = Field(default=86400, ge=3600, le=2592000)
    STORAGE_CLEANUP_BATCH_SIZE: int = Field(default=200, ge=1, le=10000)

    CODE_RUNNER_URL: str | None = None

    # Persistent PostgreSQL worker queue
    WORKER_ID: str = Field(default="", max_length=128)
    WORKER_CONCURRENCY: int = Field(default=1, ge=1, le=8)
    WORKER_POLL_SECONDS: float = Field(default=1.0, ge=0.1, le=60)
    WORKER_LEASE_SECONDS: int = Field(default=30, ge=15, le=600)
    WORKER_MAX_ATTEMPTS: int = Field(default=3, ge=1, le=10)
    WORKER_RETRY_BASE_SECONDS: int = Field(default=5, ge=1, le=300)
    WORKER_JOB_TIMEOUT: int = Field(default=120, ge=1, le=86400)
    WORKER_SHUTDOWN_GRACE: int = Field(default=20, ge=1, le=300)

    # PPTX -> PDF processing profile; bump the version when rendering changes.
    PRESENTATION_CONVERTER_VERSION: str = Field(default="libreoffice-pdf-v1", max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    LIBREOFFICE_BIN: str = "soffice"
    PRESENTATION_WORK_DIR: str = "processed/.work"
    PRESENTATION_SANDBOX_UID: int | None = Field(default=None, ge=1000)
    PRESENTATION_TIMEOUT_SECONDS: int = Field(default=90, ge=5, le=600)
    PRESENTATION_MAX_SLIDES: int = Field(default=500, ge=1, le=2000)
    PRESENTATION_MAX_OUTPUT_BYTES: int = Field(default=200 * 1024 * 1024, ge=1024)
    PRESENTATION_MIN_FREE_BYTES: int = Field(default=128 * 1024 * 1024, ge=0)

    # Audio/video transcription in a cancellable worker subprocess.
    TRANSCRIPTION_VERSION: str = Field(default="faster-whisper-v1", max_length=64)
    TRANSCRIPTION_MODEL: Literal["tiny", "base", "small"] = "base"
    TRANSCRIPTION_LANGUAGE: Literal["ru", "en", "auto"] = "ru"
    TRANSCRIPTION_MODEL_DIR: str = "worker_models"
    TRANSCRIPTION_WORK_DIR: str = "processed/.work"
    TRANSCRIPTION_SANDBOX_UID: int | None = Field(default=None, ge=1000)
    TRANSCRIPTION_LOCAL_FILES_ONLY: bool = False
    TRANSCRIPTION_TIMEOUT_SECONDS: int = Field(default=1800, ge=5, le=86400)
    TRANSCRIPTION_MAX_DURATION_SECONDS: int = Field(default=3600, ge=1, le=14400)
    TRANSCRIPTION_MAX_SEGMENTS: int = Field(default=10000, ge=1, le=100000)
    TRANSCRIPTION_MAX_TEXT_CHARS: int = Field(default=1000000, ge=1, le=10000000)
    TRANSCRIPTION_MAX_OUTPUT_BYTES: int = Field(default=8 * 1024 * 1024, ge=1024)

    # Explicit, checkpointed lecture summaries. Same profile in API and worker.
    SUMMARY_VERSION: str = Field(default="lecture-summary-v1", min_length=1, max_length=64)
    SUMMARY_LANGUAGE: Literal["ru", "en"] = "ru"
    SUMMARY_CHUNK_CHARS: int = Field(default=6000, ge=100, le=16000)
    SUMMARY_REDUCE_CHARS: int = Field(default=12000, ge=8000, le=32000)
    SUMMARY_MAX_SOURCE_CHARS: int = Field(default=120000, ge=1, le=1000000)
    SUMMARY_MAX_CHUNKS: int = Field(default=32, ge=1, le=128)
    SUMMARY_MAX_REQUESTS: int = Field(default=64, ge=1, le=512)
    SUMMARY_RESPONSE_MAX_TOKENS: int = Field(default=1600, ge=128, le=4000)
    SUMMARY_REQUEST_TIMEOUT_SECONDS: int = Field(default=60, ge=1, le=300)
    SUMMARY_TIMEOUT_SECONDS: int = Field(default=1800, ge=5, le=86400)
    SUMMARY_MAX_OUTPUT_BYTES: int = Field(default=2 * 1024 * 1024, ge=1024)

    # OpenAI-compatible chat providers
    AI_PROVIDER: Literal["timeweb", "openrouter"] = "timeweb"
    TIMEWEB_AGENT_ACCESS_ID: str = ""
    TIMEWEB_API_KEY: str = ""  # Bearer token
    TIMEWEB_BASE_URL: str = "https://agent.timeweb.cloud"
    TIMEWEB_MODEL: str = "deepseek-chat"
    OPENROUTER_API_KEY: str = ""
    OPENROUTER_BASE_URL: str = "https://openrouter.ai/api/v1"
    OPENROUTER_MODEL: str = ""

    # AI Settings
    AI_TIMEOUT: int = 120
    AI_MAX_TOKENS: int = 4000
    AI_TEMPERATURE: float = 0.7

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
    def TIMEWEB_FULL_BASE_URL(self) -> str:
        return f"{self.TIMEWEB_BASE_URL}/api/v1/cloud-ai/agents/{self.TIMEWEB_AGENT_ACCESS_ID}"

    @property
    def DATABASE_URL(self) -> str:
        return f"postgresql+asyncpg://{self.DB_USER}:{self.DB_PASSWORD}@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}"

    @property
    def DATABASE_URL_SYNC(self) -> str:
        return f"postgresql://{self.DB_USER}:{self.DB_PASSWORD}@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}"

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

    model_config = SettingsConfigDict(
        env_file=".env",
        case_sensitive=True,
        extra="ignore"
    )


settings = Settings()
