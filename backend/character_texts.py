"""Тексты персонажа из папки character_texts/: биография, задачи модели, сюжеты, темы, служебные фразы.

Читаются один раз при запуске. Код подставляет в них значения через {имя}.
"""
from __future__ import annotations

import tomllib
from pathlib import Path

FOLDER = Path(__file__).resolve().parent.parent / "character_texts"


def _markdown(name: str) -> str:
    return (FOLDER / name).read_text(encoding="utf-8").removesuffix("\n")


def _toml(name: str) -> dict:
    with open(FOLDER / name, "rb") as f:
        return tomllib.load(f)


SYSTEM_PROMPT = _markdown("system_prompt.md")
MESSAGE_ANALYSIS_PROMPT = _markdown("message_analysis_prompt.md")
REPLY = _toml("reply_instructions.toml")
ANALYSIS = _toml("message_analysis.toml")
LIFE_EVENTS = _toml("life_events.toml")
IDLE_TOPICS = _toml("idle_topics.toml")
MOOD_AND_STYLE = _toml("mood_and_style.toml")
MEMORY_LINES = _toml("memory_lines.toml")
SERVICE_MESSAGES = _toml("service_messages.toml")
