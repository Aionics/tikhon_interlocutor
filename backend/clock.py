"""Время мира Тихона: реальное московское время (в тестах и прогонах подменяется FakeClock)
и как его называть словами."""
from __future__ import annotations

import time
from datetime import datetime
from zoneinfo import ZoneInfo

MSK = ZoneInfo("Europe/Moscow")


class Clock:
    def now(self) -> float:
        return time.time()

    def local(self, ts: float | None = None) -> datetime:
        return datetime.fromtimestamp(self.now() if ts is None else ts, MSK)


class FakeClock(Clock):
    def __init__(self, ts: float):
        self.ts = ts

    def now(self) -> float:
        return self.ts

    def advance(self, seconds: float) -> None:
        self.ts += seconds


WEEKDAYS = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]


def human_elapsed(seconds: float) -> str:
    m = seconds / 60
    if m < 2:
        return "только что"
    if m < 60:
        return f"{int(m)} мин"
    h = m / 60
    if h < 24:
        return f"{int(h)} ч"
    d = int(h // 24)
    return f"{d} дн"


MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября",
          "октября", "ноября", "декабря"]
STREAM_START = (2024, 4)      # весна 2024: переехал в Кузьминки и начал стримить


SEASONS = ["winter", "winter", "spring", "spring", "spring", "summer", "summer", "summer",
           "autumn", "autumn", "autumn", "winter"]


def season(dt: datetime) -> str:
    """Время года по месяцу: winter / spring / summer / autumn."""
    return SEASONS[dt.month - 1]


def human_datetime(dt: datetime) -> str:
    """Полная дата для модели: без года она путает сроки."""
    return f"{WEEKDAYS[dt.weekday()]}, {dt.day} {MONTHS[dt.month - 1]} {dt.year} года, {dt:%H:%M} по Москве"


def _plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    return few if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else many


def stream_age(dt: datetime) -> str:
    """Сколько Тихон уже стримит, словами: считает код, а не модель."""
    months = max(0, (dt.year - STREAM_START[0]) * 12 + dt.month - STREAM_START[1])
    y, m = divmod(months, 12)
    parts = []
    if y:
        parts.append(f"{y} {_plural(y, 'год', 'года', 'лет')}")
    if m:
        parts.append(f"{m} {_plural(m, 'месяц', 'месяца', 'месяцев')}")
    return " и ".join(parts) or "меньше месяца"
