"""Время мира Тихона: реальное московское время. В тестах подменяется."""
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


def human_now(dt: datetime) -> str:
    return f"{WEEKDAYS[dt.weekday()]}, {dt:%H:%M} по Москве"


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
