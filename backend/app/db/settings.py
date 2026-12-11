"""Privileged database settings, used only by bootstrap, migrations, seeding and tests.

The API and workers never receive these values: they connect as the restricted eap_app role.
"""

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

_HOST = "localhost:5432/eap"


class DbAdminSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="EAP_", env_file=".env", extra="ignore")

    bootstrap_database_url: SecretStr = SecretStr(f"postgresql://eap:eap_dev_password@{_HOST}")
    migration_database_url: SecretStr = SecretStr(
        f"postgresql+asyncpg://eap_owner:eap_owner_dev_password@{_HOST}"
    )
    platform_database_url: SecretStr = SecretStr(
        f"postgresql+asyncpg://eap_platform_admin:eap_platform_dev_password@{_HOST}"
    )
    db_owner_password: SecretStr = SecretStr("eap_owner_dev_password")
    db_app_password: SecretStr = SecretStr("eap_app_dev_password")
    db_platform_password: SecretStr = SecretStr("eap_platform_dev_password")
