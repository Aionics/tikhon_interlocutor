"""Адаптация стиля под зрителя (DESIGN.md 2.6). Всё хранится отдельно для каждого зрителя.

Параметры имеют начальные значения и границы; за границы не выходят, поэтому личность не стирается.
Сигналы приходят из анализа сообщения: явные (фразы «покороче», «не надо про новости») меняют
параметр крупным шагом, неявные (подхватил тему, проигнорировал тему) — маленьким.
Каждое изменение пишется в журнал «сигнал → параметр: было → стало». Сброс возвращает начальные
значения и не трогает память о зрителе.
"""
from __future__ import annotations

import copy
import random
from dataclasses import dataclass

from backend.storage.database import Database

TOPICS = ["game", "life", "news", "memories", "ai"]
TOPIC_NAMES = {"game": "игра", "life": "жизнь и друзья", "news": "новости", "memories": "воспоминания",
               "ai": "тема ИИ"}
LENGTHS = ["short", "medium", "long"]

DEFAULTS: dict = {
    "silence_p": 0.11,  # вероятность реплики на каждом 15-секундном броске; среднее ожидание 15/p ≈ 2,3 мин
    "length": {"short": 0.30, "medium": 0.55, "long": 0.15},
    "topics": {"game": 0.45, "life": 0.25, "news": 0.12, "memories": 0.12, "ai": 0.06},
    "old_words": 0.5,
}

# Границы: (минимум, максимум). Игра не уходит в ноль: он стример.
BOUNDS: dict[str, tuple[float, float]] = {
    "silence_p": (0.05, 0.25),
    "length.short": (0.05, 0.85),
    "length.medium": (0.05, 0.85),
    "length.long": (0.0, 0.6),
    "topics.game": (0.15, 1.0),
    "topics.life": (0.0, 1.0),
    "topics.news": (0.0, 1.0),
    "topics.memories": (0.0, 1.0),
    "topics.ai": (0.0, 0.5),
    "old_words": (0.2, 0.8),
}

EXPLICIT_STEP = 1.0
IMPLICIT_STEP = 0.2  # неявный сигнал в 5 раз слабее явного

# Сигнал → список (параметр, изменение при явном сигнале)
_RULES: dict[str, list[tuple[str, float]]] = {
    "shorter": [("length.short", +0.20), ("length.medium", -0.05), ("length.long", -0.15)],
    "longer": [("length.short", -0.15), ("length.medium", +0.05), ("length.long", +0.15)],
    "talk_less": [("silence_p", -0.04)],
    "talk_more": [("silence_p", +0.04)],
    "simpler_words": [("old_words", -0.20)],
    "more_old_words": [("old_words", +0.20)],
}
for _t in TOPICS:
    _RULES[f"less_topic:{_t}"] = [(f"topics.{_t}", -0.20)]
    _RULES[f"more_topic:{_t}"] = [(f"topics.{_t}", +0.20)]
    _RULES[f"topic_taken:{_t}"] = [(f"topics.{_t}", +0.20)]      # обычно приходит как неявный
    _RULES[f"topic_ignored:{_t}"] = [(f"topics.{_t}", -0.20)]    # обычно приходит как неявный

KNOWN_SIGNALS = set(_RULES)

SIGNAL_NAMES = {
    "shorter": "просьба отвечать короче", "longer": "просьба отвечать подробнее",
    "talk_less": "просьба реже заговаривать самому", "talk_more": "просьба чаще заговаривать",
    "simpler_words": "просьба говорить проще", "more_old_words": "нравятся старинные словечки",
}


def signal_name(sig: str) -> str:
    if sig in SIGNAL_NAMES:
        return SIGNAL_NAMES[sig]
    kind, _, topic = sig.partition(":")
    t = TOPIC_NAMES.get(topic, topic)
    return {"less_topic": f"просьба меньше про {t}", "more_topic": f"просьба больше про {t}",
            "topic_taken": f"зритель подхватил тему «{t}»",
            "topic_ignored": f"зритель не подхватил тему «{t}»"}.get(kind, sig)


def _get(params: dict, path: str) -> float:
    a, _, b = path.partition(".")
    return params[a][b] if b else params[a]


def _set(params: dict, path: str, value: float) -> None:
    a, _, b = path.partition(".")
    if b:
        params[a][b] = value
    else:
        params[a] = value


def _clamp(path: str, v: float) -> float:
    lo, hi = BOUNDS[path]
    return round(max(lo, min(hi, v)), 4)


@dataclass
class Change:
    signal: str
    param: str
    old: float
    new: float
    explicit: bool


class Adaptation:
    def __init__(self, db: Database):
        self.db = db

    def get(self, viewer_id: int) -> dict:
        stored = self.db.get_adaptation(viewer_id)
        params = copy.deepcopy(DEFAULTS)
        if stored:
            for path in BOUNDS:
                try:
                    _set(params, path, _clamp(path, float(_get(stored, path))))
                except (KeyError, TypeError, ValueError):
                    pass
        return params

    def apply(self, viewer_id: int, signals: list[tuple[str, bool]]) -> list[Change]:
        """signals: [(имя сигнала, явный?)]. Неизвестные сигналы игнорируются."""
        params = self.get(viewer_id)
        changes: list[Change] = []
        for sig, explicit in signals:
            for path, delta in _RULES.get(sig, []):
                step = EXPLICIT_STEP if explicit else IMPLICIT_STEP
                old = _get(params, path)
                new = _clamp(path, old + delta * step)
                if new != old:
                    _set(params, path, new)
                    changes.append(Change(sig, path, old, new, explicit))
        if changes:
            self.db.save_adaptation(viewer_id, params, [
                dict(signal=c.signal, param=c.param, old=c.old, new=c.new, explicit=c.explicit) for c in changes
            ])
        return changes

    def reset(self, viewer_id: int) -> dict:
        params = copy.deepcopy(DEFAULTS)
        old = self.get(viewer_id)
        entries = []
        for path in BOUNDS:
            if _get(old, path) != _get(params, path):
                entries.append(dict(signal="reset", param=path, old=_get(old, path), new=_get(params, path),
                                    explicit=True))
        if not entries:  # нажатие сброса видно в журнале, даже если менять нечего
            entries.append(dict(signal="reset", param="*", old=0.0, new=0.0, explicit=True))
        self.db.save_adaptation(viewer_id, params, entries)
        return params


def probabilities(params: dict, group: str) -> dict[str, float]:
    """Веса группы (length/topics) хранятся как веса; здесь — нормированные вероятности."""
    w = {k: max(0.0, v) for k, v in params[group].items()}
    total = sum(w.values())
    if total <= 0:
        return {k: 1.0 / len(w) for k in w}
    return {k: v / total for k, v in w.items()}


def sample_length(params: dict, rng: random.Random | None = None) -> str:
    rng = rng or random
    w = [max(0.0, params["length"][k]) for k in LENGTHS]
    return rng.choices(LENGTHS, weights=w)[0] if sum(w) > 0 else "medium"


def mean_silence_seconds(params: dict, roll_every: float = 15.0) -> float:
    return roll_every / params["silence_p"]


def style_notes(params: dict) -> list[str]:
    """Подсказки к запросу: только отличия от обычного стиля."""
    notes = []
    d = DEFAULTS
    if params["old_words"] < d["old_words"] - 0.1:
        notes.append("Зритель просил говорить проще: поменьше старинных словечек, но характер сохраняй.")
    elif params["old_words"] > d["old_words"] + 0.1:
        notes.append("Зрителю нравятся твои старинные словечки, можно их чуть больше.")
    for t in TOPICS:
        if params["topics"][t] <= max(0.02, BOUNDS[f"topics.{t}"][0]) and t != "game":
            notes.append(f"Не заводи разговор про {TOPIC_NAMES[t]}: зритель просил. Если он сам спросит — отвечай.")
    if params["length"]["short"] > d["length"]["short"] + 0.15:
        notes.append("Зритель любит короткие ответы.")
    if params["length"]["long"] > d["length"]["long"] + 0.1:
        notes.append("Зритель любит подробные ответы.")
    return notes
