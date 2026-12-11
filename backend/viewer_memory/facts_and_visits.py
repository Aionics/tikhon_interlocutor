"""Что Тихон помнит о зрителе (DESIGN 2.4): факты, открытые темы и пересказы прошлых визитов.

Факты и открытые темы извлекает модель на шаге разбора сообщения; здесь они очищаются
от повторов и хранятся с датой и id исходного сообщения. Факты видны зрителю и стираются им.
Пересказ визита делает модель, а без неё код. Поиск по старой переписке — conversation_search.py.
"""
from __future__ import annotations

import logging
import re
from typing import Callable

from backend.character_texts import MEMORY_LINES
from backend.clock import human_elapsed
from backend.storage.database import Database

log = logging.getLogger(__name__)


def _norm(text: str) -> str:
    return re.sub(r"[^\w ]+", "", text.lower()).strip()


class ViewerMemory:
    def __init__(self, db: Database):
        self.db = db
        self.clock = db.clock

    # --- факты и темы ---------------------------------------------------
    def add_facts(self, viewer_id: int, facts: list[str], source_message_id: int | None) -> list[int]:
        existing = {_norm(r["text"]) for r in self.db.facts(viewer_id)}
        ids = []
        for f in facts:
            f = (f or "").strip()
            n = _norm(f)
            if len(n) < 3 or n in existing or any(n in e or e in n for e in existing if len(e) > 8):
                continue
            ids.append(self.db.add_fact(viewer_id, f[:200], source_message_id))
            existing.add(n)
        return ids

    def add_topics(self, viewer_id: int, topics: list[str], source_message_id: int | None) -> list[int]:
        existing = {_norm(r["text"]) for r in self.db.open_topics(viewer_id)}
        ids = []
        for t in topics:
            t = (t or "").strip()
            n = _norm(t)
            if len(n) < 3 or n in existing:
                continue
            ids.append(self.db.add_open_topic(viewer_id, t[:200], source_message_id))
            existing.add(n)
        return ids

    def close_topics(self, viewer_id: int, topic_ids: list[int]) -> None:
        mine = {r["id"] for r in self.db.open_topics(viewer_id)}
        for tid in topic_ids:
            if tid in mine:
                self.db.close_topic(tid, viewer_id)

    def delete_fact(self, viewer_id: int, fact_id: int) -> bool:
        return self.db.delete_fact(viewer_id, fact_id)

    def facts_lines(self, viewer_id: int) -> list[str]:
        return [r["text"] for r in self.db.facts(viewer_id)]

    def topics(self, viewer_id: int) -> list[dict]:
        return [{"id": r["id"], "text": r["text"]} for r in self.db.open_topics(viewer_id)]

    # --- визиты ---------------------------------------------------------
    def summarize_previous_visit(self, viewer_id: int, current_visit_id: int,
                                 summarizer: Callable[[str], str] | None = None) -> str | None:
        """Пересказ прошлого визита (если его ещё нет). Вызывается при новом приходе зрителя."""
        prev = self.db.last_visit(viewer_id, before_id=current_visit_id)
        if prev is None or prev["summary"]:
            return None
        cur = self.db.get_visit(current_visit_id)
        msgs = [m for m in self.db.messages_between(viewer_id, prev["started_at"], cur["started_at"] if cur else None)
                if m["role"] in ("viewer", "tikhon") and m["status"] == "ok"]
        if not msgs:
            summary = MEMORY_LINES["visit_empty"]
        else:
            transcript = "\n".join((MEMORY_LINES["transcript_viewer"] if m["role"] == "viewer"
                                    else MEMORY_LINES["transcript_tikhon"]) + m["content"][:300] for m in msgs[-30:])
            summary = None
            if summarizer is not None:
                try:
                    summary = (summarizer(transcript) or "").strip()[:500] or None
                except Exception as exc:
                    log.warning("visit summary by model failed: %s", exc)
            if summary is None:  # запасной вариант: что говорил зритель
                said = [m["content"][:80] for m in msgs if m["role"] == "viewer"][:3]
                summary = (MEMORY_LINES["visit_viewer_said"].format(said="; ".join(said)) if said
                           else MEMORY_LINES["visit_tikhon_talked"])
        self.db.set_visit_summary(prev["id"], summary)
        return summary

    def visit_lines(self, viewer_id: int, limit: int = 3) -> list[str]:
        now = self.clock.now()
        return [MEMORY_LINES["visit"].format(ago=human_elapsed(now - r["started_at"]), summary=r["summary"])
                for r in reversed(self.db.visit_summaries(viewer_id, limit))]
