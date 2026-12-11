"""О чём Тихон заговаривает сам, когда зритель молчит (DESIGN 2.5, 2.6).

Каждые ROLL_SECONDS браузер просит сервер бросить кубик с вероятностью silence_p из адаптации
(по умолчанию в среднем раз в ~2,3 мин). Если выпало, тема выбирается по весам адаптации
среди доступных: чаще всего игра, иногда «вспомнил кое-что» — про жизнь (хроника), новость,
открытую тему зрителя, своё старое воспоминание или тему ИИ. Тема с весом 0 или без материала
не выбирается. Тексты тем лежат в character_texts/idle_topics.toml.
"""
from __future__ import annotations

import random
from dataclasses import dataclass

from backend.character.style_adaptation import TOPICS, probabilities
from backend.character_texts import IDLE_TOPICS

ROLL_SECONDS = 15.0              # как часто браузер бросает кубик, пока зритель молчит
GAME_SLOT_SECONDS = 20 * 60      # занятие в игре меняется раз в столько

GAME_ACTIVITIES: list[str] = IDLE_TOPICS["game_activities"]
MEMORIES: list[str] = IDLE_TOPICS["memories"]
AI_HINTS: list[str] = IDLE_TOPICS["ai_hints"]
HINT: dict[str, str] = IDLE_TOPICS["hint"]


def game_activity(ts: float) -> str:
    """Что Тихон делает в игре сейчас: одинаково для всех зрителей в пределах слота."""
    slot = int(ts // GAME_SLOT_SECONDS)
    return GAME_ACTIVITIES[random.Random(slot).randrange(len(GAME_ACTIVITIES))]


@dataclass
class Topic:
    kind: str                     # game / life / news / memories / ai
    task: str                     # game_comment / initiative
    hint: str
    news: dict | None = None


def should_speak(params: dict, rng: random.Random) -> bool:
    return rng.random() < params["silence_p"]


def choose_topic(params: dict, rng: random.Random, *, now: float,
                 life_lines: list[str] | None = None,
                 news: list[dict] | None = None,
                 open_topics: list[dict] | None = None) -> Topic:
    """Выбрать тему по весам среди доступных кандидатов."""
    probs = probabilities(params, "topics")
    available = {
        "game": True,
        "life": bool(life_lines),
        "news": bool(news),
        "memories": True,           # свои старые воспоминания есть всегда
        "ai": True,
    }
    keys = [t for t in TOPICS if available[t] and probs[t] > 0]
    if not keys:
        keys = ["game"]
    kind = rng.choices(keys, weights=[probs[k] for k in keys])[0] if len(keys) > 1 else keys[0]

    if kind == "game":
        return Topic("game", "game_comment", HINT["game"].format(activity=game_activity(now)))
    if kind == "life":
        return Topic("life", "initiative", HINT["life"].format(line=rng.choice(life_lines)))
    if kind == "news":
        item = news[0]
        return Topic("news", "initiative", HINT["news"].format(title=item["title"]), news=item)
    if kind == "memories":
        if open_topics and rng.random() < 0.6:
            return Topic("memories", "initiative", HINT["ask_viewer"].format(text=rng.choice(open_topics)["text"]))
        return Topic("memories", "initiative", HINT["memory"].format(memory=rng.choice(MEMORIES)))
    return Topic("ai", "initiative", HINT["ai"].format(hint=rng.choice(AI_HINTS)))
