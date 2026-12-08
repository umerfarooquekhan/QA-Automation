"""config.py - central settings, loaded from .env (see .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent
DATA_DIR = ROOT_DIR / "data"

load_dotenv(ROOT_DIR / ".env")


def _env(name: str, default: str = "") -> str:
    value = os.getenv(name)
    return value.strip() if value and value.strip() else default


@dataclass(frozen=True)
class LLMSettings:
    api_key: str
    base_url: str
    main_model: str
    light_model: str
    timeout_s: float
    max_retries: int
    thinking: bool
    vision_model: str = "deepseek-flash"   # the model that may look at screenshots


@dataclass(frozen=True)
class MongoSettings:
    uri: str
    db_name: str


def load_llm_settings() -> LLMSettings:
    return LLMSettings(
        api_key=_env("DEEPSEEK_API_KEY"),
        base_url=_env("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"),
        main_model=_env("DEEPSEEK_MAIN_MODEL", "deepseek-v4-pro"),
        light_model=_env("DEEPSEEK_LIGHT_MODEL", "deepseek-v4-flash"),
        timeout_s=float(_env("LLM_TIMEOUT_SECONDS", "120")),
        max_retries=int(_env("LLM_MAX_RETRIES", "3")),
        thinking=_env("DEEPSEEK_THINKING", "off").lower() in {"on", "true", "1", "yes"},
        vision_model=_env("DEEPSEEK_VISION_MODEL", "deepseek-flash"),
    )


def load_mongo_settings() -> MongoSettings:
    return MongoSettings(
        uri=_env("MONGODB_URI", "mongodb://localhost:27017"),
        db_name=_env("MONGODB_DB", "qa_platform"),
    )