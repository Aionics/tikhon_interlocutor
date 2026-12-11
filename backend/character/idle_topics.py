"""Выбор темы, когда зритель молчит (DESIGN 2.5, 2.6).

Каждые ROLL_SECONDS код бросает кубик с вероятностью silence_p из адаптации
(по умолчанию в среднем раз в ~2,3 мин). Если выпало, выбирается тема по весам
адаптации среди доступных кандидатов: чаще всего игра, иногда «вспомнил
кое-что» — про жизнь (сюжет/хроника), новость, открытую тему зрителя,
старое воспоминание или тему ИИ. Тема с весом 0 или без материала не выбирается.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import datetime

from backend.character.style_adaptation import TOPICS, probabilities
from backend.clock import MSK

ROLL_SECONDS = 15.0

GAME_ACTIVITIES = [
    "достраиваешь сарай из дубовых досок, крыша выходит кривоватой",
    "копаешь шахту вниз, ищешь железо",
    "ловишь рыбу на речке у дома",
    "сажаешь пшеницу и морковку на грядке",
    "отбиваешься от зомби у забора, ночь наступила",
    "строишь печь и плавишь руду",
    "приручаешь волка костями",
    "чинишь мост через овраг",
    "ищешь деревню жителей, чтобы поменять пшеницу на изумруды",
    "разбираешь сундуки, наводишь порядок в запасах",
    "собираешь тыкву для фонаря на крыльцо",
    "заблудился в пещере и ищешь дорогу наверх по факелам",
]
SLOT_SECONDS = 20 * 60

MEMORIES = [
    "как в деревне под Тверью зимой грелся у печи и слушал, как хозяйка поёт",
    "как в 1960-х в коммуналке на Таганке мирил соседок из-за кастрюли",
    "как первый раз увидел телевизор и полвечера думал, что там маленькие люди",
    "как прятал от детей хозяйские ключи, чтобы не ушли гулять в метель",
    "как переезжал в Москву в валенке",
]
AI_HINTS = [
    "рекомендательный алгоритм опять не показывает твой стрим",
    "Лера говорит, что ИИ теперь пишет код, а она проверяет",
    "увидел рекламу умной колонки и вспомнил старую квартиру",
]


def game_activity(ts: float) -> str:
    """Что Тихон делает в игре сейчас: меняется раз в 20 минут, одинаково для всех."""
    slot = int(ts // SLOT_SECONDS)
    return GAME_ACTIVITIES[random.Random(slot).randrange(len(GAME_ACTIVITIES))]


@dataclass
class Topic:
    kind: str                     # game / life / news / memories / ai
    task: str                     # game_comment / initiative
    hint: str
    news: dict | None = None
    open_topic_id: int | None = None
    extra: dict = field(default_factory=dict)


def should_speak(params: dict, rng: random.Random) -> bool:
    return rng.random() < params["silence_p"]


def choose_topic(params: dict, rng: random.Random, *, now: float,
                 life_lines: list[str] | None = None,
                 news: list[dict] | None = None,
                 open_topics: list[dict] | None = None,
                 recalled: list[str] | None = None) -> Topic:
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
        return Topic("game", "game_comment", f"сейчас в игре ты {game_activity(now)}.")
    if kind == "life":
        return Topic("life", "initiative", f"расскажи про недавнее из своей жизни: {rng.choice(life_lines)}")
    if kind == "news":
        item = news[0]
        return Topic("news", "initiative",
                     f"московская новость: «{item['title']}». Скажи о ней пару слов по-своему, без выдумок.",
                     news=item)
    if kind == "memories":
        if open_topics and rng.random() < 0.6:
            t = rng.choice(open_topics)
            return Topic("memories", "initiative", f"спроси зрителя: {t['text']}", open_topic_id=t["id"])
        if recalled and rng.random() < 0.5:
            return Topic("memories", "initiative", f"вспомни, что зритель рассказывал: {rng.choice(recalled)}")
        return Topic("memories", "initiative", f"твоё давнее воспоминание: {rng.choice(MEMORIES)}")
    return Topic("ai", "initiative", f"к слову про машины и ИИ: {rng.choice(AI_HINTS)}")


def local_hour(ts: float) -> int:
    return datetime.fromtimestamp(ts, MSK).hour
