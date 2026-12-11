"""Настройки приложения. Все значения берутся из окружения или файла .env, больше ниоткуда."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_float(name: str, default: float) -> float:
    raw = _env(name)
    return float(raw) if raw else default


@dataclass(frozen=True)
class Settings:
    # Модель: любой OpenAI-совместимый сервер (Ollama, Groq, OpenRouter ...)
    llm_base_url: str = field(default_factory=lambda: _env("LLM_BASE_URL", "http://127.0.0.1:11434/v1"))
    llm_api_key: str = field(default_factory=lambda: _env("LLM_API_KEY", "ollama"))
    llm_model: str = field(default_factory=lambda: _env("LLM_MODEL", "gemma4:e4b"))
    # Basic auth перед сервером модели (nginx). Пусто — не используется.
    llm_basic_user: str = field(default_factory=lambda: _env("LLM_BASIC_USER"))
    llm_basic_password: str = field(default_factory=lambda: _env("LLM_BASIC_PASSWORD"))
    llm_timeout: float = field(default_factory=lambda: _env_float("LLM_TIMEOUT", 120.0))
    # Поле отключения «размышлений» модели. Для Ollama/Gemma 4 — "none". Пусто — не передаётся.
    llm_reasoning_effort: str = field(default_factory=lambda: _env("LLM_REASONING_EFFORT", "none"))

    db_path: Path = field(default_factory=lambda: Path(_env("DB_PATH", str(ROOT / "data" / "tikhon.db"))))
    embeddings_model: str = field(default_factory=lambda: _env("EMBEDDINGS_MODEL", "intfloat/multilingual-e5-small"))
    embeddings_enabled: bool = field(default_factory=lambda: _env("EMBEDDINGS_ENABLED", "1") not in ("0", "false", "no"))
    news_refresh_minutes: float = field(default_factory=lambda: _env_float("NEWS_REFRESH_MINUTES", 45.0))
    news_enabled: bool = field(default_factory=lambda: _env("NEWS_ENABLED", "1") not in ("0", "false", "no"))

    host: str = field(default_factory=lambda: _env("HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(_env("PORT", "8000")))

    # Пауза между случаями оценки ответов: у бесплатного Groq лимит 8000 токенов в минуту.
    eval_pause_seconds: float = field(default_factory=lambda: _env_float("EVAL_PAUSE", 20.0))
