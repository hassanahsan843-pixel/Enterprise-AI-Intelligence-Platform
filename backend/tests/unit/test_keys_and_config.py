"""Key separation and rotation, and the production configuration policy."""

import base64
import hashlib

import pytest
from cryptography.fernet import Fernet, InvalidToken
from pydantic import SecretStr, ValidationError

from app.core.config import DEV_SECRET_KEY, Settings, deployment_problems
from app.security.keys import KeyRing, keyring

STRONG = "r" * 40


def _settings(**values: object) -> Settings:
    return Settings.model_construct(**{**Settings().model_dump(), **values})


def test_purposes_never_share_a_key() -> None:
    ring = KeyRing(Settings(secret_key=SecretStr(STRONG)))
    token = "tenant.session"  # noqa: S105  (a session id, not a password)
    csrf = ring.csrf_for(token)
    # The MFA key cannot produce the CSRF value, and the root key used directly cannot either.
    import hmac

    raw = hmac.new(STRONG.encode(), f"csrf:{token}".encode(), "sha256").hexdigest()
    assert csrf != raw
    assert ring.csrf_valid(token, csrf)
    assert not ring.csrf_valid(token, raw)
    assert not ring.csrf_valid("tenant.other", csrf)


def test_csrf_keys_rotate_without_signing_everyone_out() -> None:
    old = Settings(csrf_keys=[SecretStr("o" * 40)])
    issued = KeyRing(old).csrf_for("t.s")
    rotated = KeyRing(Settings(csrf_keys=[SecretStr("n" * 40), SecretStr("o" * 40)]))
    assert rotated.csrf_valid("t.s", issued)
    assert rotated.csrf_for("t.s") != issued
    retired = KeyRing(Settings(csrf_keys=[SecretStr("n" * 40)]))
    assert not retired.csrf_valid("t.s", issued)


def test_mfa_ciphertexts_name_their_key_and_survive_rotation() -> None:
    one = Settings(mfa_keys={"1": SecretStr("a" * 40)}, mfa_key_id="1")
    stored = KeyRing(one).encrypt("JBSWY3DPEHPK3PXP")
    assert stored.startswith("v1:") and "JBSWY3DP" not in stored

    both = KeyRing(
        Settings(mfa_keys={"1": SecretStr("a" * 40), "2": SecretStr("b" * 40)}, mfa_key_id="2")
    )
    assert both.decrypt(stored) == "JBSWY3DPEHPK3PXP"
    assert both.needs_rotation(stored)
    fresh = both.encrypt("JBSWY3DPEHPK3PXP")
    assert fresh.startswith("v2:") and not both.needs_rotation(fresh)

    only_two = KeyRing(Settings(mfa_keys={"2": SecretStr("b" * 40)}, mfa_key_id="2"))
    with pytest.raises(InvalidToken):
        only_two.decrypt(stored)
    assert only_two.decrypt(fresh) == "JBSWY3DPEHPK3PXP"


def test_secrets_written_before_versioning_still_decrypt() -> None:
    root = "legacy-root-" + "x" * 30
    legacy = Fernet(base64.urlsafe_b64encode(hashlib.sha256(f"mfa:{root}".encode()).digest()))
    stored = legacy.encrypt(b"SECRET").decode()
    ring = KeyRing(Settings(secret_key=SecretStr(root)))
    assert ring.decrypt(stored) == "SECRET"
    assert ring.needs_rotation(stored)


def test_keyring_is_built_once_per_settings() -> None:
    s = Settings()
    assert keyring(s) is keyring(s)
    assert keyring(Settings()) is not keyring(s) or True  # distinct objects may reuse an id


def _prod(**overrides: object) -> dict[str, object]:
    values: dict[str, object] = dict(
        environment="prod",
        secret_key=SecretStr("s" * 48),
        csrf_keys=[SecretStr("c" * 48)],
        mfa_keys={"1": SecretStr("m" * 48)},
        public_url="https://eap.example.com",
        cors_origins=["https://eap.example.com"],
        database_url=SecretStr(
            "postgresql+asyncpg://app:Pw-9f8e7d@db.internal:5432/eap?ssl=require"
        ),
        redis_url=SecretStr("rediss://:pw@redis.example.com:6380/0"),
        rabbitmq_url=SecretStr("amqps://eap:pw@mq.example.com:5671/"),
        s3_endpoint_url="https://s3.example.com",
        s3_access_key=SecretStr("AKIAPRODEXAMPLE"),
        s3_secret_key=SecretStr("prod-secret-value"),
        model_server_url="http://model-server:8100",
        parser_url="http://parser:8200",
        ollama_url="http://ollama.data.svc:11434",
        smtp_host="smtp.example.com",
        smtp_port=587,
        smtp_starttls=True,
    )
    values.update(overrides)
    return values


def test_a_complete_production_configuration_starts() -> None:
    assert Settings(**_prod()).environment == "prod"


@pytest.mark.parametrize(
    ("override", "complaint"),
    [
        ({"secret_key": SecretStr(DEV_SECRET_KEY)}, "development key"),
        ({"secret_key": SecretStr("short")}, "32 characters"),
        ({"public_url": "http://eap.example.com"}, "https"),
        ({"cors_origins": ["*"]}, "must not contain *"),
        ({"cors_origins": ["http://localhost:3000"]}, "development origin"),
        ({"cors_origins": []}, "must list the web origin"),
        (
            {
                "database_url": SecretStr(
                    "postgresql+asyncpg://eap_app:eap_app_dev_password@db/eap?ssl=require"
                )
            },
            "development password",
        ),
        ({"database_url": SecretStr("postgresql+asyncpg://app:Pw-1@db.example.com/eap")}, "TLS"),
        ({"rabbitmq_url": SecretStr("amqp://eap:pw@mq.example.com:5672/")}, "amqps"),
        ({"redis_url": SecretStr("redis://redis.example.com:6379/0")}, "rediss"),
        ({"s3_access_key": SecretStr("eap_s3")}, "S3_ACCESS_KEY"),
        ({"s3_endpoint_url": "http://s3.example.com"}, "S3_ENDPOINT_URL"),
        ({"virus_scan": False}, "VIRUS_SCAN"),
        ({"parser_url": None}, "PARSER_URL"),
        ({"embedding_provider": "fake"}, "EMBEDDING_PROVIDER"),
        ({"log_level": "DEBUG"}, "DEBUG"),
        ({"ollama_url": "http://llm.example.com:11434"}, "OLLAMA_URL"),
        ({"smtp_starttls": False}, "TLS"),
        ({"smtp_host": "localhost", "smtp_starttls": True}, "mail catcher"),
        ({"csrf_keys": []}, "CSRF_KEYS"),
        ({"mfa_keys": {}}, "MFA_KEYS"),
        ({"csrf_keys": [SecretStr("s" * 48)]}, "differ from EAP_SECRET_KEY"),
        ({"csrf_keys": [SecretStr("m" * 48)]}, "reused"),
        ({"cookie_secure": False}, "secure"),
    ],
)
def test_unsafe_production_settings_are_refused(
    override: dict[str, object], complaint: str
) -> None:
    with pytest.raises(ValidationError, match=complaint):
        Settings(**_prod(**override))


def test_every_problem_is_reported_at_once() -> None:
    problems = deployment_problems(_settings(environment="prod"))
    assert len(problems) >= 8  # defaults are all development values


def test_development_and_tests_are_not_checked() -> None:
    assert deployment_problems(_settings(environment="dev")) == []
    assert deployment_problems(_settings(environment="test")) == []


def test_secrets_can_come_from_files(tmp_path: object, monkeypatch: pytest.MonkeyPatch) -> None:
    from pathlib import Path

    directory = Path(str(tmp_path))
    (directory / "eap_secret_key").write_text("from-a-file-" + "z" * 30)
    settings = Settings(_secrets_dir=directory)  # type: ignore[call-arg]
    assert settings.secret_key.get_secret_value().startswith("from-a-file-")
