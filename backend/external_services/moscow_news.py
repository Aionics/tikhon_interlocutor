"""Новости Москвы из RSS.

Источники: mos.ru (официальные городские, берём всё) и m24.ru (много всего,
оставляем только московское и мирное: город, транспорт, культура...).
Новости кэшируются в базе и обновляются раз в NEWS_REFRESH_MINUTES.
При сбое сети используются сохранённые, а если их нет, пример из файла.
Ссылку в сообщение подставляет код из этих данных, не модель.
"""
from __future__ import annotations

import json
import logging
import re
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from pathlib import Path

import httpx

from backend.storage.database import Database

log = logging.getLogger(__name__)

FEEDS = {
    "mos.ru": "https://www.mos.ru/rss",
    "m24.ru": "https://www.m24.ru/rss.xml",
}
SAMPLE_PATH = Path(__file__).with_name("news_sample.json")
USER_AGENT = "Mozilla/5.0 (compatible; tikhon-stream/0.1)"

M24_ALLOWED = {
    "город", "транспорт", "культура", "общество", "образование", "экология",
    "наука", "животные", "медицина", "технологии", "спорт", "погода", "досуг",
}
MOSCOW_RE = re.compile(
    r"москв|московск|столиц|подмосков|\bметро|\bмэр\b|мэра\b|собянин|кузьмин|\bмцд\b|\bмцк\b|\bпарк(е|а|ах|ов|и|ом)?\b",
    re.I)
RETRY_AFTER_FAILURE_SECONDS = 5 * 60
FOREIGN_PREFIX_RE = re.compile(r"^[A-Za-z][\w .&'-]{1,30}:\s")   # «Daily Mail: ...», «TMZ: ...»


def _text(el: ET.Element, tag: str) -> str:
    return (el.findtext(tag) or "").strip()


def _ts(raw: str) -> float | None:
    try:
        return parsedate_to_datetime(raw).timestamp() if raw else None
    except (TypeError, ValueError):
        return None


def parse_feed(xml_text: str, source: str) -> list[dict]:
    root = ET.fromstring(xml_text)
    items = []
    for it in root.iter("item"):
        title, link = _text(it, "title"), _text(it, "link")
        if not title or not link.startswith("http"):
            continue
        items.append({
            "guid": _text(it, "guid") or _text(it, "id") or link,
            "source": source,
            "title": re.sub(r"\s+", " ", title),
            "link": link,
            "summary": re.sub(r"\s+", " ", _text(it, "description"))[:400] or None,
            "category": _text(it, "category").lower(),
            "published_at": _ts(_text(it, "pubDate")),
        })
    return items


def is_moscow_peaceful(item: dict) -> bool:
    """Фильтр m24: только московское и не политика/происшествия/светское."""
    if item["source"] == "mos.ru":
        return "/news/" in item["link"]   # афиша и билеты — не новости
    if item.get("category") not in M24_ALLOWED:
        return False
    if FOREIGN_PREFIX_RE.match(item["title"]):
        return False
    return bool(MOSCOW_RE.search(item["title"] + " " + (item.get("summary") or "")))


def load_sample() -> list[dict]:
    data = json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))
    return [dict(it, source=it.get("source", "пример")) for it in data]


class NewsService:
    def __init__(self, db: Database, refresh_minutes: float = 45, enabled: bool = True,
                 http: httpx.Client | None = None):
        self.db = db
        self.clock = db.clock
        self.refresh_seconds = max(30, min(60, refresh_minutes)) * 60   # не реже раза в час и не чаще раза в 30 мин
        self.enabled = enabled
        self.http = http
        self.last_error: str | None = None

    def _get(self, url: str) -> str:
        if self.http is not None:
            r = self.http.get(url, headers={"User-Agent": USER_AGENT}, timeout=15)
        else:
            r = httpx.get(url, headers={"User-Agent": USER_AGENT}, timeout=15, follow_redirects=True)
        r.raise_for_status()
        return r.text

    def refresh(self, force: bool = False) -> int:
        """Обновить ленты, если пора. Возвращает число новых новостей."""
        last = float(self.db.get_world("news_fetched_at") or 0)
        if not force and self.clock.now() - last < self.refresh_seconds:
            return 0
        added, errors = 0, []
        if self.enabled:
            for source, url in FEEDS.items():
                try:
                    items = [i for i in parse_feed(self._get(url), source) if is_moscow_peaceful(i)]
                    added += self.db.upsert_news(items)
                except Exception as exc:  # сеть, разметка
                    errors.append(f"{source}: {exc}")
                    log.warning("news feed %s failed: %s", source, exc)
        self.last_error = "; ".join(errors) or None
        if not self.db.latest_news(1):
            self.db.upsert_news(load_sample(), is_sample=True)
        stamp = self.clock.now()
        if errors and len(errors) == len(FEEDS):  # всё упало: попробуем снова скоро
            stamp -= max(0, self.refresh_seconds - RETRY_AFTER_FAILURE_SECONDS)
        self.db.set_world("news_fetched_at", repr(stamp))
        return added

    def available(self, viewer_id: int | None = None, limit: int = 5) -> list[dict]:
        """Свежие новости, сначала настоящие; уже обсуждённые с этим зрителем пропускаются."""
        rows = self.db.latest_news(limit=40, include_sample=False) or self.db.latest_news(limit=40)
        seen = self.db.news_discussed(viewer_id) if viewer_id is not None else set()
        out = [dict(r) for r in rows if r["id"] not in seen]
        # сначала официальные городские (mos.ru), потом остальные; внутри — по свежести (порядок из базы)
        out.sort(key=lambda r: 0 if r["source"] == "mos.ru" else 1)
        return out[:limit]

    def status(self) -> str:
        if self.last_error and not self.db.latest_news(1, include_sample=False):
            return "новости не грузятся"
        return "ok"


def news_card(row: dict) -> dict:
    """Блок ссылки для чата: источник, заголовок, дата, ссылка (только из RSS)."""
    return {"news_id": row["id"], "source": row["source"], "title": row["title"],
            "link": row["link"], "published_at": row.get("published_at"), "sample": bool(row.get("is_sample"))}
