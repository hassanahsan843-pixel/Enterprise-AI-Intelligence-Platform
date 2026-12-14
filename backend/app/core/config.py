import ipaddress
import os
from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_SECRET_KEY = "dev-only-secret-key-change-me-0123456789"  # noqa: S105
# Passwords used by the development stack. None may reach staging or production.
DEV_PASSWORDS = (
    "eap_app_dev_password",
    "eap_dev_password",
    "eap_s3_dev_password",
    "dev_password",
    "demo-Passw0rd-2026",
    "change-me",
)


class OidcProvider(BaseModel):
    tenant_slug: str
    issuer: str
    discovery_url: str | None = None  # when the server reaches the provider differently
    client_id: str
    client_secret: SecretStr
    group_claim: str = "groups"


class Settings(BaseSettings):
    # Secrets can also come from files (Docker and Kubernetes secrets, or a secret manager's
    # CSI driver): one file per setting, named like the variable in lower case.
    model_config = SettingsConfigDict(
        env_prefix="EAP_",
        env_file=".env",
        extra="ignore",
        secrets_dir=os.environ.get("EAP_SECRETS_DIR") or None,
    )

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

    # Keys. secret_key is the root: when the purpose keys below are not set, separate keys
    # are derived from it per purpose (HKDF). Production must set the purpose keys.
    secret_key: SecretStr = SecretStr(DEV_SECRET_KEY)
    # CSRF signing keys, newest first. Older keys are still accepted while sessions roll over.
    csrf_keys: list[SecretStr] = []
    # MFA secret encryption keys by version, and the version new secrets are written with.
    mfa_keys: dict[str, SecretStr] = {}
    mfa_key_id: str = "1"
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
    smtp_starttls: bool = False
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    mail_from: str = "no-reply@eap.example"
    # Identity providers are deployment configuration, never tenant-editable: a tenant
    # must not be able to point the server at arbitrary URLs or secrets.
    oidc_providers: dict[str, OidcProvider] = {}
    max_json_bytes: int = 1_000_000

    # Ingestion.
    max_upload_bytes: int = 100 * 1024 * 1024
    # Per process: past these, new answers or searches get 503 with Retry-After (0 = no limit).
    max_concurrent_answers: int = 32
    max_concurrent_searches: int = 64
    # A query's embedding; past this, search falls back to keywords alone.
    query_embed_timeout_seconds: float = 10.0
    virus_scan: bool = True
    clamav_host: str = "localhost"
    clamav_port: int = 3310
    model_server_url: str = "http://localhost:8100"
    embedding_provider: Literal["http", "fake"] = "http"
    embedding_dim: int = 1024
    ocr_languages: str = "eng"
    # The isolated parser service. Unset, parsers run in a child process of the worker.
    parser_url: str | None = None
    # Where folder connectors may read from, and which buckets S3 connectors may name.
    connector_root: str | None = None
    connector_buckets: list[str] = []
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
    def _deployment_policy(self) -> "Settings":
        problems = deployment_problems(self)
        if problems:
            raise ValueError(
                "Refusing to start with an unsafe configuration:\n- " + "\n- ".join(problems)
            )
        return self

    @property
    def deployed(self) -> bool:
        return self.environment in ("staging", "prod")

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


def _private_host(url: str) -> bool:
    """A host only reachable inside the deployment: a cluster name, or a private address."""
    host = urlsplit(url).hostname or ""
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return "." not in host or host.endswith((".svc", ".cluster.local", ".internal", ".local"))


def _has_dev_password(value: str) -> bool:
    return any(password in value for password in DEV_PASSWORDS)


def deployment_problems(s: "Settings") -> list[str]:
    """Everything that makes a staging or production configuration unsafe. Development and
    test are not checked: they run on one machine with the example values."""
    if not s.deployed:
        return []
    prod = s.environment == "prod"
    problems: list[str] = []

    def need(condition: bool, message: str) -> None:
        if not condition:
            problems.append(message)

    root = s.secret_key.get_secret_value()
    need(root != DEV_SECRET_KEY, "EAP_SECRET_KEY is the development key")
    need(len(root) >= 32, "EAP_SECRET_KEY must be at least 32 characters")
    need(s.cookie_secure is not False, "session cookies must be secure (EAP_COOKIE_SECURE)")
    need(s.public_url.startswith("https://"), "EAP_PUBLIC_URL must use https")
    need(bool(s.cors_origins), "EAP_CORS_ORIGINS must list the web origin")
    for origin in s.cors_origins:
        need(origin != "*", "EAP_CORS_ORIGINS must not contain *")
        need(origin.startswith("https://"), f"CORS origin {origin} must use https")
        need(
            (urlsplit(origin).hostname or "") not in ("localhost", "127.0.0.1"),
            f"CORS origin {origin} is a development origin",
        )

    for name, secret in (
        ("EAP_DATABASE_URL", s.database_url),
        ("EAP_REDIS_URL", s.redis_url),
        ("EAP_RABBITMQ_URL", s.rabbitmq_url),
        ("EAP_S3_SECRET_KEY", s.s3_secret_key),
    ):
        need(
            not _has_dev_password(secret.get_secret_value()), f"{name} uses a development password"
        )
    need(s.s3_access_key.get_secret_value() != "eap_s3", "EAP_S3_ACCESS_KEY is the development key")
    if s.s3_endpoint_url:
        need(
            s.s3_endpoint_url.startswith("https://") or _private_host(s.s3_endpoint_url),
            "EAP_S3_ENDPOINT_URL must use https unless it is inside the cluster",
        )

    need(s.virus_scan, "EAP_VIRUS_SCAN cannot be off")
    need(bool(s.parser_url), "EAP_PARSER_URL must point at the isolated parser service")
    need(s.embedding_provider != "fake", "EAP_EMBEDDING_PROVIDER cannot be fake")
    need(s.log_level.upper() != "DEBUG", "EAP_LOG_LEVEL DEBUG can write sensitive data to logs")
    for name, url in (
        ("EAP_MODEL_SERVER_URL", s.model_server_url),
        ("EAP_OLLAMA_URL", s.ollama_url),
    ):
        need(
            url.startswith("https://") or _private_host(url),
            f"{name} sends document text in clear over a public network",
        )
    need(
        s.smtp_starttls or s.smtp_port == 465 or _private_host(f"smtp://{s.smtp_host}"),
        "mail to a public SMTP server must use TLS (EAP_SMTP_STARTTLS)",
    )
    need(s.smtp_host != "localhost" or not prod, "EAP_SMTP_HOST is the development mail catcher")

    if prod:
        # Production keeps every key apart and stores transport securely.
        need(bool(s.csrf_keys), "EAP_CSRF_KEYS must be set in production")
        need(bool(s.mfa_keys), "EAP_MFA_KEYS must be set in production")
        need(s.mfa_key_id in s.mfa_keys or not s.mfa_keys, "EAP_MFA_KEY_ID names no key")
        keys = [k.get_secret_value() for k in s.csrf_keys] + [
            k.get_secret_value() for k in s.mfa_keys.values()
        ]
        need(all(len(k) >= 32 for k in keys), "every CSRF and MFA key needs 32+ characters")
        need(root not in keys, "purpose keys must differ from EAP_SECRET_KEY")
        need(len(set(keys)) == len(keys), "a key is reused for two purposes")
        database = s.database_url.get_secret_value()
        need(
            "ssl=" in database or "sslmode=" in database,
            "EAP_DATABASE_URL must require TLS (ssl=require)",
        )
        need(
            s.rabbitmq_url.get_secret_value().startswith("amqps://")
            or _private_host(s.rabbitmq_url.get_secret_value()),
            "EAP_RABBITMQ_URL must use amqps outside the cluster",
        )
        need(
            s.redis_url.get_secret_value().startswith("rediss://")
            or _private_host(s.redis_url.get_secret_value()),
            "EAP_REDIS_URL must use rediss outside the cluster",
        )
    return problems


@lru_cache
def get_settings() -> Settings:
    return Settings()
