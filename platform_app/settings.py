"""Environment-backed settings for the hosting platform."""

import os
from dataclasses import dataclass
from pathlib import Path

from platform_app.compose_secrets import key_value


@dataclass(frozen=True)
class Settings:
    public_base_url: str
    master_encryption_key: str | None
    jwt_secret_key: str | None
    master_bot_token: str | None
    data_dir: Path
    admin_init_username: str
    admin_init_password: str | None
    default_registration_mode: str
    default_max_bots: int
    dispatcher_workers: int
    host: str
    port: int

    @property
    def platform_db_path(self) -> Path:
        return self.data_dir / "platform.db"

    def validate_secrets(self):
        if not self.master_encryption_key:
            raise ValueError("MASTER_ENCRYPTION_KEY must be configured")
        if not self.jwt_secret_key:
            raise ValueError("JWT_SECRET_KEY must be configured")


def get_settings() -> Settings:
    """Read settings at call time so tests and app factories can isolate environments."""
    return Settings(
        public_base_url=os.getenv("PUBLIC_BASE_URL", "http://localhost:8080").rstrip("/"),
        master_encryption_key=key_value("MASTER_ENCRYPTION_KEY"),
        jwt_secret_key=key_value("JWT_SECRET_KEY"),
        master_bot_token=os.getenv("MASTER_BOT_TOKEN") or None,
        data_dir=Path(os.getenv("DATA_DIR", "./data")).expanduser().resolve(),
        admin_init_username=os.getenv("ADMIN_INIT_USERNAME", "admin"),
        admin_init_password=os.getenv("ADMIN_INIT_PASSWORD") or None,
        default_registration_mode=os.getenv("DEFAULT_REGISTRATION_MODE", "invite_only"),
        default_max_bots=int(os.getenv("DEFAULT_MAX_BOTS_PER_USER", "3")),
        dispatcher_workers=max(1, int(os.getenv("DISPATCHER_WORKERS", "12"))),
        host=os.getenv("HOST", "0.0.0.0"),
        port=int(os.getenv("PORT", "8080")),
    )
