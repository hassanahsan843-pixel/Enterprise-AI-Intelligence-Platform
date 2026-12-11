from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_SECRET_KEY = "dev-only-secret-key-change-me-0123456789"  # noqa: S105


class OidcProvider(BaseModel):
    tenant_slug: str
    issuer: str
    discovery_url: str | None = None  # when the server reaches the provider differently
    client_id: str
    client_secret: SecretStr
    group_claim: str = "groups"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="EAP_", env_file=".env", extra="ignore")

    environment: Literal["dev", "test", "staging", "prod"] = "dev"
    log_level: str = "INFO"
    cors_origins: list[str] = ["http://localhost:3000"]

    database_url: SecretStr = SecretStr(
        "postgresql+asyncpg://eap_app:eap_app_dev_password@localhost:5432/eap"
    )
    redis_url: SecretStr = SecretStr("redis://localhost:6379/0")
    rabbitmq_url: SecretStr = SecretStr("amqp://eap:eap_dev_password@localhost:5672/")

    s3_endpoint_url: str | None = "http://localhost:8333"
    s3_access_key: SecretStr = SecretStr("eap_s3")
    s3_secret_key: SecretStr = SecretStr("eap_s3_dev_password")
    s3_region: str = "us-east-1"
    bucket_originals: str = "eap-originals"
    bucket_derived: str = "eap-derived"
    bucket_quarantine: str = "eap-quarantine"
    bucket_exports: str = "eap-exports"

    readiness_timeout_seconds: float = 3.0

    # Authentication. secret_key signs CSRF values and encrypts MFA secrets.
    secret_key: SecretStr = SecretStr(DEV_SECRET_KEY)
    public_url: str = "http://localhost:3000"
    cookie_secure: bool | None = None
    session_absolute_hours: int = 12
    session_idle_minutes: int = 30
    login_attempts_per_minute: int = 5
    requests_per_minute: int = 300  # per signed-in user
    lockout_threshold: int = 10
    check_breached_passwords: bool = False
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    mail_from: str = "no-reply@eap.example"
    # Identity providers are deployment configuration, never tenant-editable: a tenant
    # must not be able to point the server at arbitrary URLs or secrets.
    oidc_providers: dict[str, OidcProvider] = {}
    max_json_bytes: int = 1_000_000

    # Ingestion.
    max_upload_bytes: int = 100 * 1024 * 1024
    virus_scan: bool = True
    clamav_host: str = "localhost"
    clamav_port: int = 3310
    model_server_url: str = "http://localhost:8100"
    embedding_provider: Literal["http", "fake"] = "http"
    embedding_dim: int = 1024
    ocr_languages: str = "eng"
    parser_timeout_seconds: int = 120
    parser_memory_mb: int = 1536
    chunk_max_tokens: int = 400
    chunk_overlap_tokens: int = 50

    # Retrieval. The reranker is off until its model has been downloaded.
    reranker: Literal["off", "http"] = "off"
    rerank_timeout_seconds: float = 30.0
    rerank_threshold: float = 0.05
    similarity_threshold: float = 0.53  # calibrated on the golden set

    # Answer generation. External providers are used only when a key is configured.
    ollama_url: str = "http://localhost:11434"
    llm_context_window: int = 8192
    openai_url: str = "https://api.openai.com/v1"
    openai_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    citation_support_threshold: float = 0.5
    chat_messages_per_minute: int = 20

    @field_validator("openai_api_key", "anthropic_api_key", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        return value or None

    @model_validator(mode="after")
    def _require_real_secret(self) -> "Settings":
        if self.environment in ("staging", "prod"):
            if self.secret_key.get_secret_value() == DEV_SECRET_KEY:
                raise ValueError("EAP_SECRET_KEY must be set outside development")
            if self.cookie_secure is False:
                raise ValueError("Session cookies must be secure outside development")
        return self

    @property
    def secure_cookies(self) -> bool:
        if self.cookie_secure is not None:
            return self.cookie_secure
        return self.environment in ("staging", "prod")

    @property
    def buckets(self) -> list[str]:
        return [
            self.bucket_originals,
            self.bucket_derived,
            self.bucket_quarantine,
            self.bucket_exports,
        ]


@lru_cache
def get_settings() -> Settings:
    return Settings()
