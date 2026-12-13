"""Разговор Тихона со зрителем (DESIGN 2.5, 2.7, 2.8): приветствие, ответ, реплика при молчании.

Ответ на сообщение:
  1. сообщение зрителя сохраняется в базу (до обращения к модели);
  2–3. разбор сообщения и обновление состояния (message_analysis.py);
  4. сборка запроса (prompt_builder.py);
  5–7. ответ потоком, чистка, сохранение, сбои (speaking.py, reply_cleanup.py).
Приветствие при приходе и реплика при молчании идут без шагов 1–3.

Все сценарии — генераторы событий для SSE:
  {"type": "status", "state": "reading"|"typing"|"lag"}
  {"type": "token", "text": "одно целое предложение"}
  {"type": "done", "message": {...}}
  {"type": "error", "text": "..."}
  {"type": "away", "text": "...", "seconds": N}
"""
from __future__ import annotations

import logging
import random
import threading
from typing import Iterator

from backend.character.idle_topics import choose_topic, should_speak
from backend.character.life_stories import Stories
from backend.character.mood import MoodEngine, describe, pose
from backend.character.style_adaptation import Adaptation, sample_length, style_notes
from backend.character_texts import ANALYSIS, REPLY
from backend.clock import human_datetime, human_elapsed, season, stream_age
from backend.dialogue.message_analysis import MessageAnalysis, asks_news, explicit_signals
from backend.dialogue.prompt_builder import PromptContext
from backend.dialogue.speaking import Speaker
from backend.external_services.language_model import LLMClient, RateLimited
from backend.external_services.moscow_news import NewsService
from backend.storage.database import Database
from backend.viewer_memory.conversation_search import ConversationSearch
from backend.viewer_memory.facts_and_visits import ViewerMemory

log = logging.getLogger(__name__)

HISTORY_MESSAGES = 10
MAX_SILENCE_SECONDS = 360        # страховка: не дольше ~6 минут тишины
LONG_ABSENCE_SECONDS = 3 * 86400
SECTION = REPLY["section"]


class Conversation:
    def __init__(self, db: Database, llm: LLMClient, *, search: ConversationSearch | None = None,
                 news: NewsService | None = None, rng: random.Random | None = None):
        self.db = db
        self.llm = llm
        self.clock = db.clock           # одно время для базы и логики
        self.rng = rng or random.Random()
        self.mood = MoodEngine(db)
        self.adaptation = Adaptation(db)
        self.memory = ViewerMemory(db)
        self.search = search or ConversationSearch(db)
        self.news = news
        self.stories = Stories(db, self.mood, self.rng)
        self.analysis = MessageAnalysis(db, llm, self.memory, self.mood, self.adaptation, self.stories)
        self.speaker = Speaker(db, llm, self.mood)
        self.locks: dict[int, threading.Lock] = {}
        self.last_activity: dict[int, float] = {}

    def _lock(self, viewer_id: int) -> threading.Lock:
        return self.locks.setdefault(viewer_id, threading.Lock())

    def away_left(self) -> float:
        return self.speaker.away_left()

    # --- контекст -------------------------------------------------------
    def _history(self, viewer_id: int, exclude_id: int | None = None) -> list[dict]:
        rows = [r for r in self.db.recent_messages(viewer_id, HISTORY_MESSAGES + 1)
                if r["id"] != exclude_id and r["role"] in ("viewer", "tikhon") and r["status"] == "ok"]
        return [{"role": r["role"], "content": r["content"]} for r in rows[-HISTORY_MESSAGES:]]

    def _context(self, viewer_id: int, task: str, length: str, **kw) -> PromptContext:
        viewer = self.db.get_viewer(viewer_id)
        params = self.adaptation.get(viewer_id)
        local = self.clock.local()
        ctx = PromptContext(
            task=task, length=length, viewer_nick=viewer["nickname"] if viewer else "",
            now_text=SECTION["now_value"].format(datetime=human_datetime(local), stream_age=stream_age(local),
                                                 season=REPLY["season"][season(local)]),
            mood_text=describe(self.mood.current()),
            style_notes=style_notes(params), facts=self.memory.facts_lines(viewer_id),
            open_topics=[t["text"] for t in self.memory.topics(viewer_id)],
            visit_summaries=self.memory.visit_lines(viewer_id),
            chronicle=self.stories.chronicle_lines(limit=6),
        )
        for k, v in kw.items():
            setattr(ctx, k, v)
        return ctx

    def _available_news(self, viewer_id: int) -> list[dict]:
        if self.news is None:
            return []
        try:
            self.news.refresh()
        except Exception as exc:  # новости не критичны
            log.warning("news refresh failed: %s", exc)
        # пример из файла (на случай без сети) модели как реальную новость не отдаём
        return [n for n in self.news.available(viewer_id, limit=3) if not n.get("is_sample")]

    def _speak(self, viewer_id: int, ctx: PromptContext, kind: str, strip_greeting: bool,
               news_item: dict | None = None, failed_message_id: int | None = None) -> Iterator[dict]:
        for ev in self.speaker.speak(viewer_id, ctx, kind, strip_greeting, news_item, failed_message_id):
            if ev["type"] == "done":
                self.last_activity[viewer_id] = self.clock.now()
            yield ev

    def _summarize_visit(self, transcript: str) -> str:
        return self.llm.chat([{"role": "system", "content": ANALYSIS["visit_summary"]},
                              {"role": "user", "content": transcript}], max_tokens=120, temperature=0.3)

    # --- приветствие ----------------------------------------------------
    def greet(self, viewer_id: int) -> Iterator[dict]:
        with self._lock(viewer_id):
            prev = self.db.last_visit(viewer_id)
            visit_id = self.db.start_visit(viewer_id)
            self.last_activity[viewer_id] = self.clock.now()
            self.db.touch_viewer(viewer_id, self.clock.now())
            self.memory.summarize_previous_visit(viewer_id, visit_id, self._summarize_visit)
            self.stories.advance()
            now = self.clock.now()
            if prev is None:
                elapsed_text = SECTION["first_visit"]
                since = now - 6 * 3600
                self.mood.apply_signal("viewer_arrived", viewer_id)
            else:
                gap = now - prev["started_at"]
                elapsed_text = SECTION["returning_visit"].format(elapsed=human_elapsed(gap))
                since = prev["started_at"]
                self.mood.apply_signal("viewer_returned_after_long" if gap > LONG_ABSENCE_SECONDS
                                       else "viewer_arrived", viewer_id)
            ctx = self._context(viewer_id, "greeting", "medium", elapsed_text=elapsed_text,
                                chronicle=self.stories.chronicle_lines(limit=4, since=since),
                                history=self._history(viewer_id)[-4:])
            yield from self._speak(viewer_id, ctx, "greeting", strip_greeting=False)

    # --- ответ на сообщение ---------------------------------------------
    def reply(self, viewer_id: int, text: str) -> Iterator[dict]:
        text = text.strip()[:1000]
        with self._lock(viewer_id):
            mid = self.db.add_message(viewer_id, "viewer", text)        # шаг 1: до модели
            self.last_activity[viewer_id] = self.clock.now()
            yield {"type": "status", "state": "reading", "message_id": mid}
            if self.away_left() > 0:                                    # за чаем: модель не дёргаем
                yield from self.speaker.away(viewer_id, mid)
                return
            try:                                                        # шаг 2
                analysis = self.analysis.analyze(mid, text, viewer_id, self._history(viewer_id, exclude_id=mid)[-4:])
            except RateLimited as exc:
                log.warning("analysis rate limited: %s", exc)
                self.speaker.go_away(exc.retry_after)
                analysis = None
            news_item = None
            if analysis is None and explicit_signals(None, text):
                analysis = {}   # разбор упал, но явную просьбу видно и без модели
            if analysis is not None:
                try:
                    self.analysis.apply(viewer_id, mid, analysis, text)  # шаг 3
                except Exception as exc:  # кривой ответ разбора не должен ронять ответ
                    log.warning("applying analysis failed: %s", exc)
                if asks_news(analysis, text):
                    items = self._available_news(viewer_id)
                    news_item = items[0] if items else None
            try:
                self.search.index_message(mid, text)
            except Exception as exc:  # поиск по переписке необязателен
                log.warning("indexing failed: %s", exc)
            recalled = []
            try:
                recalled = self.search.recall_lines(viewer_id, text, exclude_ids=self._recent_ids(viewer_id))
            except Exception as exc:
                log.warning("recall failed: %s", exc)
            length = sample_length(self.adaptation.get(viewer_id), self.rng)
            if news_item is not None and length == "short":
                length = "medium"       # новость в одно предложение не перескажешь
            ctx = self._context(viewer_id, "reply", length, viewer_message=text,
                                recalled=recalled, news=news_item, history=self._history(viewer_id, exclude_id=mid))
            if news_item is None and asks_news(analysis, text):
                ctx.topic_hint = REPLY["hint"]["no_news"]
            level = self.analysis.domovoy_level(viewer_id, text, analysis, mid)
            if level:
                ctx.topic_hint = REPLY["hint"]["domovoy_hard" if level == "hard" else "domovoy_soft"]
                ctx.secret_ok = True
            yield from self._speak(viewer_id, ctx, "chat", strip_greeting=True, news_item=news_item,
                                   failed_message_id=mid)

    def _recent_ids(self, viewer_id: int) -> set[int]:
        return {r["id"] for r in self.db.recent_messages(viewer_id, HISTORY_MESSAGES + 2)}

    # --- реплика при молчании -------------------------------------------
    def idle(self, viewer_id: int, force: bool = False) -> Iterator[dict] | None:
        """Бросок при молчании. None — Тихон промолчал в этот раз."""
        now = self.clock.now()
        params = dict(self.adaptation.get(viewer_id))
        if pose(self.mood.current()) == "sleepy":
            params["silence_p"] = params["silence_p"] * 0.6        # сонный реже заговаривает
        if viewer_id not in self.last_activity:      # после перезапуска сервера отсчёт с этого момента
            self.last_activity[viewer_id] = now
        silent_for = now - self.last_activity[viewer_id]
        if self.away_left() > 0:
            return None                              # за чаем молчит
        if not force and silent_for < MAX_SILENCE_SECONDS and not should_speak(params, self.rng):
            return None
        return self._idle_speak(viewer_id)

    def _idle_speak(self, viewer_id: int) -> Iterator[dict]:
        with self._lock(viewer_id):
            self.stories.advance()
            params = self.adaptation.get(viewer_id)
            topic = choose_topic(params, self.rng, now=self.clock.now(),
                                 life_lines=self.stories.chronicle_lines(limit=5, since=self.clock.now() - 2 * 86400),
                                 news=self._available_news(viewer_id),
                                 open_topics=self.memory.topics(viewer_id))
            self.db.set_world(f"last_topic:{viewer_id}", topic.kind)
            length = "short" if topic.kind == "game" else sample_length(params, self.rng)
            ctx = self._context(viewer_id, topic.task, length, topic_hint=topic.hint, news=topic.news,
                                history=self._history(viewer_id))
            yield from self._speak(viewer_id, ctx, f"idle_{topic.kind}", strip_greeting=True,
                                   news_item=topic.news)
