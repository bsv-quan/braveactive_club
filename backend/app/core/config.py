"""Application settings loaded from environment variables (or backend/.env)."""

from functools import lru_cache
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

INSECURE_DEFAULT_SECRET = "dev-only-insecure-secret-change-me"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: str = "development"  # "development" | "production"

    # --- Database ---
    database_url: str = "postgresql+asyncpg://braveactive:braveactive@localhost:5432/braveactive"

    # --- Security ---
    secret_key: str = INSECURE_DEFAULT_SECRET
    # Origins allowed to call the API from a browser (CORS + Origin check + WebSocket).
    frontend_origins: Annotated[list[str], NoDecode] = ["http://localhost:3000"]
    # Public base URL of the frontend, used to build links inside emails.
    frontend_base_url: str = "http://localhost:3000"
    app_public_url: str = ""
    cookie_secure: bool = False  # Must be True behind HTTPS (production).
    session_ttl_days: int = 7
    password_reset_ttl_minutes: int = 30
    # Only enable when running behind a trusted reverse proxy that sets X-Forwarded-For.
    trust_proxy_headers: bool = False
    admin_emails: Annotated[list[str], NoDecode] = []
    cron_secret: str = ""

    # --- ERP OAuth SSO ---
    erp_public_url: str = ""
    erp_internal_url: str = ""
    sso_client_id: str = ""
    sso_client_secret: str = ""
    sso_redirect_uri: str = ""
    sso_allow_email_linking: bool = True

    # --- AI-assisted community content ---
    openai_api_key: str = ""
    openai_model: str = "gpt-4.1-mini"
    slack_webhook_url: str = ""
    slack_all_webhook_url: str = ""

    # --- Mail (Gmail SMTP: smtp.gmail.com:587 + an app password) ---
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_use_starttls: bool = True
    mail_from: str = ""

    # --- Uploads ---
    upload_dir: Path = Path("uploads")
    max_upload_mb: int = 5

    @field_validator("frontend_origins", "admin_emails", mode="before")
    @classmethod
    def split_csv(cls, value):
        """Allow comma separated values in .env files."""
        if isinstance(value, str) and not value.strip().startswith("["):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @property
    def is_production(self) -> bool:
        return self.environment.lower() == "production"

    @property
    def mail_enabled(self) -> bool:
        return bool(self.smtp_host and self.smtp_user and self.smtp_password)

    @model_validator(mode="after")
    def apply_url_defaults(self):
        if not self.erp_internal_url and self.erp_public_url:
            self.erp_internal_url = self.erp_public_url
        if not self.app_public_url:
            callback = urlsplit(self.sso_redirect_uri)
            self.app_public_url = (
                f"{callback.scheme}://{callback.netloc}/"
                if callback.scheme and callback.netloc
                else f"{self.frontend_base_url.rstrip('/')}/"
            )
        elif not self.app_public_url.endswith("/"):
            self.app_public_url = f"{self.app_public_url}/"
        return self

    @property
    def sso_enabled(self) -> bool:
        return all(
            (
                self.erp_public_url,
                self.erp_internal_url,
                self.sso_client_id,
                self.sso_client_secret,
                self.sso_redirect_uri,
            )
        )

    def validate_for_runtime(self) -> None:
        """Refuse to boot in production with unsafe defaults."""
        if self.is_production:
            if self.secret_key == INSECURE_DEFAULT_SECRET or len(self.secret_key) < 32:
                raise RuntimeError("SECRET_KEY must be set to a random value (>= 32 chars) in production.")
            if not self.cookie_secure:
                raise RuntimeError("COOKIE_SECURE must be true in production (HTTPS only).")
        if self.sso_enabled:
            for name, value in (
                ("ERP_PUBLIC_URL", self.erp_public_url),
                ("ERP_INTERNAL_URL", self.erp_internal_url),
                ("SSO_REDIRECT_URI", self.sso_redirect_uri),
                ("APP_PUBLIC_URL", self.app_public_url),
            ):
                parsed = urlsplit(value)
                local_http = (
                    not self.is_production
                    and parsed.scheme == "http"
                    and parsed.hostname in {"localhost", "127.0.0.1"}
                )
                if parsed.scheme != "https" and not local_http:
                    raise RuntimeError(f"{name} must use HTTPS, except for localhost during development.")
                if not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
                    raise RuntimeError(f"{name} must be a valid absolute URL without credentials or a fragment.")
                if parsed.query:
                    raise RuntimeError(f"{name} must not contain query parameters.")
                if name in {"ERP_PUBLIC_URL", "ERP_INTERNAL_URL"} and parsed.path not in ("", "/"):
                    raise RuntimeError(f"{name} must be a base URL without a path.")
                if name == "SSO_REDIRECT_URI" and (
                    parsed.path not in {"/sso/callback", "/api/auth/sso/callback"} or parsed.query
                ):
                    raise RuntimeError(
                        "SSO_REDIRECT_URI must point to a supported SSO callback without query parameters."
                    )
            callback_host = urlsplit(self.sso_redirect_uri).netloc.lower()
            app_url = urlsplit(self.app_public_url)
            app_host = app_url.netloc.lower()
            callback_url = urlsplit(self.sso_redirect_uri)
            if (
                callback_host != app_host
                or callback_url.scheme != app_url.scheme
                or app_url.path != "/"
                or app_url.query
                or app_url.fragment
            ):
                raise RuntimeError(
                    "SSO_REDIRECT_URI and APP_PUBLIC_URL must use the same origin; "
                    "APP_PUBLIC_URL must be an origin with a trailing slash."
                )


@lru_cache
def get_settings() -> Settings:
    return Settings()
