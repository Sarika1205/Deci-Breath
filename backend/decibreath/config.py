"""Runtime configuration. Every secret comes from the environment; nothing is hard-coded."""

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, SecretStr, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @field_validator("*", mode="before")
    @classmethod
    def _blank_number_is_default(cls, value: Any, info: ValidationInfo) -> Any:
        """A blank number or flag (e.g. "SMTP_PORT=" from an uploaded .env) means "not set".
        Blank text keeps its meaning (REDIS_URL= is "no Redis")."""
        if value == "" and info.field_name:
            default = cls.model_fields[info.field_name].default
            if isinstance(default, (bool, int, float)):
                return default
        return value

    env: Literal["dev", "test", "prod"] = "dev"
    database_url: str = "postgresql+psycopg://decibreath:decibreath@localhost:5433/decibreath"
    redis_url: str | None = "redis://localhost:6380/0"

    # Auth
    jwt_secret: SecretStr = Field(default=SecretStr("dev-only-change-me-dev-only-change-me"))
    jwt_issuer: str = "decibreath"
    access_token_minutes: int = 10
    refresh_token_days: int = 30
    email_token_hours: int = 24
    reset_token_minutes: int = 30

    # Web
    public_web_url: str = "http://localhost:5173"
    public_api_url: str = "http://localhost:8000"
    cors_origins: list[str] = ["http://localhost:5173"]
    cookie_secure: bool = True
    cookie_domain: str | None = None
    # Proxies in front of the app that append to X-Forwarded-For; the client IP for rate limits is
    # the N-th entry from the right. 0 = uvicorn's choice (leftmost, spoofable). See operations.md.
    trusted_proxies: int = 0

    # Google OAuth (optional — the button hides itself when unset)
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None

    # Mail
    smtp_host: str | None = None
    smtp_port: int = 1025
    smtp_user: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from: str = "Deci-Breath <no-reply@decibreath.local>"
    smtp_starttls: bool = False

    # External services (all public, all cached, all identified politely)
    # Identifies the app to OpenStreetMap services as their usage policies ask: application name
    # and project URL (no personal contact details). Library default agents get blocked.
    http_user_agent: str = "Deci-Breath/0.2 (open air and noise data for India; +https://github.com/Sarika1205/Deci-Breath)"
    datagov_api_key: SecretStr | None = None
    overpass_url: str = "https://maps.mail.ru/osm/tools/overpass/api/interpreter"
    nominatim_url: str = "https://nominatim.openstreetmap.org"
    # Fallback address search when Nominatim fails (komoot's public Photon, fair use). Empty: off.
    photon_url: str = "https://photon.komoot.io"
    # Third address search, place names only (Open-Meteo geocoding, GeoNames data, keyless).
    # Empty: off.
    openmeteo_geocode_url: str = "https://geocoding-api.open-meteo.com"
    routing_url: str = "https://routing.openstreetmap.de/routed-foot"
    # Deterministic offline stand-ins for Nominatim and OSRM, for CI and end-to-end tests only.
    # Refused when ENV=prod.
    geocoder: Literal["nominatim", "stub"] = "nominatim"
    router: Literal["osrm", "stub"] = "osrm"

    # Storage
    data_dir: Path = Path("/data")
    upload_max_bytes: int = 6 * 1024 * 1024

    # Rate limits (requests / window seconds)
    rate_auth: tuple[int, int] = (10, 60)
    rate_write: tuple[int, int] = (30, 60)
    rate_public_api: tuple[int, int] = (60, 60)
    rate_anon: tuple[int, int] = (120, 60)

    # Database pool (per process). Free Postgres plans allow ~20-100 connections in total.
    db_pool_size: int = 5
    db_max_overflow: int = 5
    db_pool_timeout_s: int = 10
    db_pool_recycle_s: int = 300
    db_connect_timeout_s: int = 10
    # Server-side cap on any one statement (ms) for the web process; 0 disables. The `decibreath` CLI
    # (bootstrap, pipeline) ignores it: model builds legitimately run long statements.
    db_statement_timeout_ms: int = 15_000

    # Operations
    # Run `decibreath bootstrap` (load + pipeline when the DB is empty) in the background at container
    # start. On by default because the free Render deployment has no other way to fill its DB.
    bootstrap_on_start: bool = True
    log_format: Literal["json", "text"] = "text"
    log_level: str = "INFO"
    # /metrics is 404 unless a token is set; scrapers send `Authorization: Bearer <token>`.
    metrics_token: SecretStr | None = None
    # Optional error reporting; used only if sentry-sdk happens to be installed.
    sentry_dsn: str | None = None

    @model_validator(mode="after")
    def _no_stubs_in_prod(self) -> "Settings":
        if self.env == "prod" and (self.geocoder == "stub" or self.router == "stub"):
            raise ValueError("GEOCODER/ROUTER=stub are for tests only and refused in production")
        return self

    @property
    def is_prod(self) -> bool:
        return self.env == "prod"

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def snapshot_dir(self) -> Path:
        return self.data_dir / "snapshots"

    @property
    def upload_dir(self) -> Path:
        return self.data_dir / "uploads"


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    if settings.is_prod and "dev-only" in settings.jwt_secret.get_secret_value():
        raise RuntimeError("JWT_SECRET must be set in production")
    return settings
