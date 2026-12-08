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


def load_api_settings() -> ApiSettings:
    return ApiSettings(
        secret_key=_env("APP_SECRET_KEY"),
        workspace_id=_env("WORKSPACE_ID", "default"),
        cors_origins=[o.strip() for o in _env("API_CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()],
        embedded_worker=_env("EMBEDDED_WORKER", "0").lower() in {"1", "true", "yes", "on"},
        auth_required=_env("AUTH_REQUIRED", "1").lower() in {"1", "true", "yes", "on"},
        owner_email=_env("OWNER_EMAIL").lower(),
        free_credits=int(_env("FREE_SIGNUP_CREDITS", "100")),
        cookie_secure=_env("COOKIE_SECURE", "auto").lower(),
    )
