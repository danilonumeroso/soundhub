"""Validated application configuration."""

from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Runtime settings loaded from the environment or a local .env file."""

    model_config = SettingsConfigDict(
        env_prefix="SOUNDHUB_",
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: str = "development"
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    data_dir: Path = PROJECT_ROOT / "data"
    media_root: Path = Path.home() / "Music" / "SoundHub"

    @field_validator("media_root")
    @classmethod
    def validate_media_root(cls, value: Path) -> Path:
        value = value.expanduser()
        if not value.is_absolute():
            raise ValueError("media_root must be an absolute path")
        return value
    log_level: str = "info"
    engine_socket_path: Path | None = None
    engine_schema_path: Path = PROJECT_ROOT / "contracts" / "v1" / "schema.json"
    snapcast_jsonrpc_url: str | None = None
    wled_url: str | None = None
    wled_music_preset: int = Field(default=1, ge=1, le=250)
    frontend_origin: str | None = None
    # Music is leveled to this integrated loudness (LUFS) so tracks sound equally loud; "off" disables it.
    loudness_target_lufs: float | None = -16.0

    @field_validator("loudness_target_lufs", mode="before")
    @classmethod
    def validate_loudness_target(cls, value):
        if value is None or (isinstance(value, str) and value.strip().lower() in {"", "off", "none"}):
            return None
        return value

    @field_validator("loudness_target_lufs")
    @classmethod
    def check_loudness_range(cls, value):
        if value is not None and not -35.0 <= value <= -8.0:
            raise ValueError("loudness_target_lufs must be between -35 and -8")
        return value

    # No authentication exists yet: true lets any host on the network send control commands.
    allow_lan: bool = False
    # Built frontend (vite `dist`) served by the API itself on the same origin; unset in development.
    frontend_dist: Path | None = None

    @field_validator("frontend_dist", mode="before")
    @classmethod
    def validate_frontend_dist(cls, value):
        if value is None or value == "":
            return None
        return value

    @field_validator("frontend_origin")
    @classmethod
    def validate_frontend_origin(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return None
        message = "frontend_origin must be a loopback HTTP origin without a path"
        try:
            parsed = urlsplit(value)
            port = parsed.port
        except ValueError:
            raise ValueError(message) from None
        if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
                or parsed.username is not None or parsed.password is not None
                or parsed.path or parsed.query or parsed.fragment
                or any(character.isspace() for character in value)
                or value != f"http://{parsed.netloc}" or parsed.netloc.endswith(":")
                or (port is not None and not 1 <= port <= 65535)):
            raise ValueError(message)
        return value

    @field_validator("environment")
    @classmethod
    def validate_environment(cls, value: str) -> str:
        allowed = {"development", "test", "production"}
        normalized = value.strip().lower()
        if normalized not in allowed:
            raise ValueError(f"environment must be one of: {', '.join(sorted(allowed))}")
        return normalized

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"critical", "error", "warning", "info", "debug"}:
            raise ValueError("log_level must be a standard Python logging level")
        return normalized

    @field_validator("snapcast_jsonrpc_url")
    @classmethod
    def validate_snapcast_endpoint(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        parsed = urlsplit(value)
        if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
                or parsed.username is not None or parsed.password is not None
                or parsed.path != "/jsonrpc" or parsed.query or parsed.fragment):
            raise ValueError("snapcast_jsonrpc_url must be a loopback HTTP /jsonrpc endpoint")
        return value


@lru_cache
def get_settings() -> Settings:
    """Return the process settings, parsed once at startup."""

    return Settings()
