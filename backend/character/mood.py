"""Настроение Тихона (DESIGN.md 2.3). Общее для всех зрителей.

Две оси в [-1, 1]:
- energy (бодрость): сонный … бодрый; база зависит от времени суток по Москве;
- valence (настроение): мрачный … довольный; база чуть выше нуля.

Двигают: события жизни (хроника), разговор (сигналы анализа), время суток, новости.
Каждое изменение пишется в журнал (ось, было, стало, причина). Со временем значения плавно
возвращаются к базе (экспоненциально, без записи в журнал, если сдвиг мал).
Ворчливость — не отдельный параметр: она следует из настроения.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from backend.clock import Clock
from backend.storage.database import Database

VALENCE_BASE = 0.1
VALENCE_HALF_LIFE_H = 2.0
ENERGY_HALF_LIFE_H = 1.0
DECAY_LOG_THRESHOLD = 0.15

# Реакции на сигналы разговора: (бодрость, настроение)
SIGNALS: dict[str, tuple[float, float, str]] = {
    "viewer_arrived": (0.10, 0.20, "зритель пришёл на стрим"),
    "viewer_returned_after_long": (0.10, 0.25, "зритель вернулся после долгого перерыва"),
    "viewer_thanks": (0.0, 0.15, "зритель поблагодарил"),
    "viewer_praise": (0.05, 0.20, "зритель похвалил"),
    "viewer_rude": (0.05, -0.30, "зритель нагрубил"),
    "viewer_sad": (0.0, -0.10, "зрителю плохо, Тихон переживает"),
    "viewer_happy": (0.05, 0.10, "у зрителя радость"),
    "viewer_ignored_topic": (0.0, -0.05, "зритель не подхватил тему"),
    "viewer_asked_less_grumble": (0.0, -0.08, "попросили меньше ворчать, немного задело"),
    "viewer_engaged": (0.05, 0.05, "зритель живо поддержал разговор"),
}


def clamp(x: float) -> float:
    return max(-1.0, min(1.0, x))


def energy_base(hour: float) -> float:
    """База бодрости по времени суток: ночью низко, днём высоко."""
    # Гладкая кривая: минимум около 4:00, максимум около 13:00.
    v = 0.35 * math.cos((hour - 13.0) / 24.0 * 2 * math.pi) - 0.05
    # Плавный ночной провал (гауссиана с центром в 3:30), без скачков на часах.
    d = min(abs(hour - 3.5), 24 - abs(hour - 3.5))
    v -= 0.35 * math.exp(-(d / 1.8) ** 2)
    return clamp(v)


@dataclass
class Mood:
    energy: float
    valence: float
    updated_at: float


class MoodEngine:
    def __init__(self, db: Database, clock: Clock | None = None):
        self.db = db
        self.clock = clock or Clock()

    def _base(self, ts: float) -> tuple[float, float]:
        dt = self.clock.local(ts)
        return energy_base(dt.hour + dt.minute / 60), VALENCE_BASE

    def current(self) -> Mood:
        """Текущее настроение с учётом возврата к базе за прошедшее время (сохраняется)."""
        now = self.clock.now()
        row = self.db.get_mood()
        if row is None:
            e, v = self._base(now)
            self.db.save_mood(e, v, [], ts=now)
            return Mood(e, v, now)
        e0, v0, t0 = row["energy"], row["valence"], row["updated_at"]
        dt_h = max(0.0, (now - t0) / 3600)
        if dt_h < 1 / 60:
            return Mood(e0, v0, t0)
        eb, vb = self._base(now)
        e = eb + (e0 - eb) * 0.5 ** (dt_h / ENERGY_HALF_LIFE_H)
        v = vb + (v0 - vb) * 0.5 ** (dt_h / VALENCE_HALF_LIFE_H)
        entries = []
        if abs(e - e0) >= DECAY_LOG_THRESHOLD:
            entries.append(dict(axis="energy", old=e0, new=e, cause="время суток и отдых", cause_kind="time"))
        if abs(v - v0) >= DECAY_LOG_THRESHOLD:
            entries.append(dict(axis="valence", old=v0, new=v, cause="со временем успокоился", cause_kind="time"))
        self.db.save_mood(clamp(e), clamp(v), entries, ts=now)
        return Mood(clamp(e), clamp(v), now)

    def apply(self, d_energy: float, d_valence: float, cause: str, cause_kind: str,
              viewer_id: int | None = None) -> Mood:
        m = self.current()
        e, v = clamp(m.energy + d_energy), clamp(m.valence + d_valence)
        entries = []
        if abs(e - m.energy) > 1e-9:
            entries.append(dict(axis="energy", old=m.energy, new=e, cause=cause, cause_kind=cause_kind,
                                viewer_id=viewer_id))
        if abs(v - m.valence) > 1e-9:
            entries.append(dict(axis="valence", old=m.valence, new=v, cause=cause, cause_kind=cause_kind,
                                viewer_id=viewer_id))
        self.db.save_mood(e, v, entries, ts=self.clock.now())
        return Mood(e, v, self.clock.now())

    def apply_signal(self, signal: str, viewer_id: int | None = None) -> Mood | None:
        if signal not in SIGNALS:
            return None
        de, dv, cause = SIGNALS[signal]
        return self.apply(de, dv, cause, "conversation", viewer_id)


def describe(m: Mood) -> str:
    """Настроение для модели: не ярлык, а как себя вести (ярлык модель просто повторяет вслух)."""
    e, v = m.energy, m.valence
    if e < -0.55:
        es = "ты сам очень хочешь спать: зеваешь, говоришь вяло и медленно, жалуешься, что глаза слипаются"
    elif e < -0.2:
        es = "ты вялый, чуть сонный, говоришь неторопливо"
    elif e < 0.35:
        es = "бодрость обычная"
    else:
        es = "ты бодрый и оживлённый, говоришь охотно"
    if v < -0.5:
        vs = ("ты мрачен: отвечаешь отрывисто и сердито, ворчишь заметно больше обычного, "
              "жалуешься на день, но зрителя не обижаешь")
    elif v < -0.15:
        vs = "ты не в духе: суховат, ворчишь чаще, на шутки отвечаешь без улыбки"
    elif v < 0.35:
        vs = "ты спокоен, ворчишь как обычно, по-доброму"
    elif v < 0.65:
        vs = "ты в хорошем настроении: ворчишь мало и беззлобно, охотно шутишь"
    else:
        vs = "ты в отличном настроении: почти не ворчишь, радуешься мелочам"
    return f"{es}; {vs}. Слово «настроение» вслух не говори, просто веди себя так."


def pose(m: Mood) -> str:
    """Поза на картинке: normal | happy | gloomy | sleepy."""
    if m.energy < -0.45:
        return "sleepy"
    if m.valence < -0.3:
        return "gloomy"
    if m.valence > 0.4:
        return "happy"
    return "normal"
