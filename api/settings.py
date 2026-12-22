"""api/settings.py - settings for the API and worker, read from the same .env as Phase 1 (see .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass

import config  # noqa: F401  (importing it loads .env)


def _env(name: str, default: str = "") -> str:
    value = os.getenv(name)
    return value.strip() if value and value.strip() else default


@dataclass(frozen=True)
class ApiSettings:
    secret_key: str            # Fernet key that encrypts run passwords at rest
    workspace_id: str          # single workspace in v1; every new document carries it
    cors_origins: list[str]
    embedded_worker: bool = False   # API starts `python -m api.worker` itself (dev convenience)
    auth_required: bool = False     # accounts: every request needs a logged-in user (on by default via .env)
    owner_email: str = ""           # this account keeps the data made before accounts existed
    free_credits: int = 0           # credits every new account starts with
    cookie_secure: str = "auto"     # session cookie only over HTTPS: auto (when the request is https) / 1 / 0
    # --- abuse limits (0 = no limit) and email verification
    signup_ip_limit: int = 0        # new accounts per IP address per day
    assistant_hourly_limit: int = 0  # assistant messages per workspace per hour (each costs AI calls, no credits)
    trust_proxy: bool = False       # read the visitor's IP from X-Forwarded-For (only behind your own reverse proxy)
    email_verification: bool = False  # a new account works (and gets its free credits) after the emailed link
    app_url: str = "http://localhost:5173"   # the web app's address, for links in emails
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    # --- a workspace only tests sites it has confirmed as its own (api/services/sites.py)
    site_verification: bool = False
    demo_hosts: tuple[str, ...] = ()   # public practice sites that need no confirmation
    max_waiting_jobs: int = 0          # explorations + test runs one workspace may have queued or running (0 = no limit)


_DEFAULT_DEMO_HOSTS = ("saucedemo.com,opensource-demo.orangehrmlive.com,parabank.parasoft.com,"
                       "the-internet.herokuapp.com,demo.playwright.dev,practicetestautomation.com,"
                       "automationexercise.com,demoqa.com")


def _on(name: str, default: str) -> bool:
    return _env(name, default).lower() in {"1", "true", "yes", "on"}


def load_api_settings() -> ApiSettings:
    cors = [o.strip() for o in _env("API_CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()]
    smtp_host = _env("SMTP_HOST")
    return ApiSettings(
        signup_ip_limit=int(_env("SIGNUPS_PER_IP_PER_DAY", "5")),
        assistant_hourly_limit=int(_env("ASSISTANT_MESSAGES_PER_HOUR", "60")),
        trust_proxy=_on("TRUST_PROXY", "0"),
        # on as soon as an SMTP server is configured; EMAIL_VERIFICATION=0 turns it off
        email_verification=bool(smtp_host) and _on("EMAIL_VERIFICATION", "1"),
        app_url=_env("APP_URL", cors[0] if cors else "http://localhost:5173"),
        smtp_host=smtp_host, smtp_port=int(_env("SMTP_PORT", "587")), smtp_user=_env("SMTP_USER"),
        smtp_password=_env("SMTP_PASSWORD"), smtp_from=_env("SMTP_FROM"),
        # on with accounts (a public service); a single local workspace tests its own sites anyway
        site_verification=_on("AUTH_REQUIRED", "1") and _on("SITE_VERIFICATION", "1"),
        max_waiting_jobs=int(_env("MAX_JOBS_PER_WORKSPACE", "6")) if _on("AUTH_REQUIRED", "1") else 0,
        demo_hosts=tuple(h.strip().lower() for h in _env("DEMO_HOSTS", _DEFAULT_DEMO_HOSTS).split(",") if h.strip()),
        secret_key=_env("APP_SECRET_KEY"),
        workspace_id=_env("WORKSPACE_ID", "default"),
        cors_origins=[o.strip() for o in _env("API_CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()],
        embedded_worker=_env("EMBEDDED_WORKER", "0").lower() in {"1", "true", "yes", "on"},
        auth_required=_env("AUTH_REQUIRED", "1").lower() in {"1", "true", "yes", "on"},
        owner_email=_env("OWNER_EMAIL").lower(),
        free_credits=int(_env("FREE_SIGNUP_CREDITS", "100")),
        cookie_secure=_env("COOKIE_SECURE", "auto").lower(),
    )
