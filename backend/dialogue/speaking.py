"""Тихон говорит (DESIGN 2.7, шаги 5–7; 2.8): поток ответа модели, чистка, сохранение, сбои.

Ответ идёт потоком; каждое целое очищенное предложение уходит в браузер отдельным событием token.
Пустой ответ — одна перегенерация. Сбой модели оставляет сообщение зрителя в базе со статусом
undelivered и показывает «стрим лагает». Лимит провайдера (429) — Тихон «ушёл за чаем»
до конца паузы и модель в это время не вызывается.
"""
from __future__ import annotations

import logging
from typing import Iterator

from backend.character.mood import MoodEngine, pose
from backend.character_texts import SERVICE_MESSAGES
from backend.dialogue.prompt_builder import PromptContext, build_messages, length_rule
from backend.dialogue.reply_cleanup import stream_sentences
from backend.external_services.language_model import LLMClient, LLMError, RateLimited
from backend.external_services.moscow_news import news_card
from backend.storage.database import Database

log = logging.getLogger(__name__)


class Speaker:
    def __init__(self, db: Database, llm: LLMClient, mood: MoodEngine):
        self.db = db
        self.llm = llm
        self.mood = mood
        self.clock = db.clock
        self.away_until = 0.0           # упёрлись в лимит модели: Тихон «ушёл за чаем» до этого момента

    def away_left(self) -> float:
        return max(0.0, self.away_until - self.clock.now())

    def go_away(self, retry_after: float) -> None:
        self.away_until = max(self.away_until, self.clock.now() + retry_after)

    def generate(self, ctx: PromptContext, strip_greeting: bool) -> Iterator[dict]:
        """Поток ответа с чисткой. Отдаёт события token и в конце {"type": "_text"}."""
        rule = length_rule(ctx.length)
        messages = build_messages(ctx)
        keep_secret = not ctx.secret_ok
        parts: list[str] = []
        try:
            for sentence in stream_sentences(self.llm.stream(messages, max_tokens=rule["max_tokens"]),
                                             rule["max_sentences"], strip_greeting, keep_secret):
                parts.append(sentence)
                yield {"type": "token", "text": sentence}
        except LLMError:
            if not parts:
                raise
            log.warning("stream broke after %d sentences, keeping what we have", len(parts))
        if not parts:  # одна перегенерация
            raw = self.llm.chat(messages, max_tokens=rule["max_tokens"], temperature=0.9)
            for sentence in stream_sentences([raw], rule["max_sentences"], strip_greeting, keep_secret):
                parts.append(sentence)
                yield {"type": "token", "text": sentence}
        yield {"type": "_text", "text": "".join(parts).strip()}

    def speak(self, viewer_id: int, ctx: PromptContext, kind: str, strip_greeting: bool,
              news_item: dict | None = None, failed_message_id: int | None = None) -> Iterator[dict]:
        if self.away_left() > 0:
            yield from self.away(viewer_id, failed_message_id)
            return
        yield {"type": "status", "state": "typing"}
        text = ""
        try:
            for ev in self.generate(ctx, strip_greeting):
                if ev["type"] == "_text":
                    text = ev["text"]
                else:
                    yield ev
        except RateLimited as exc:
            log.warning("rate limited for %.0fs: %s", exc.retry_after, exc)
            self.go_away(exc.retry_after)
            yield from self.away(viewer_id, failed_message_id)
            return
        except Exception as exc:  # LLMError и всё неожиданное: зритель видит «лаг», сообщение помечено
            log.warning("model failed: %s", exc)
            yield from self.fail(viewer_id, failed_message_id)
            return
        if not text:
            yield from self.fail(viewer_id, failed_message_id)
            return
        news_id = news_item["id"] if news_item else None
        mid = self.db.add_message(viewer_id, "tikhon", text, kind=kind, news_id=news_id)
        msg = {"id": mid, "role": "tikhon", "kind": kind, "content": text,
               "news": news_card(news_item) if news_item else None, "pose": pose(self.mood.current())}
        yield {"type": "done", "message": msg}

    def away(self, viewer_id: int, failed_message_id: int | None) -> Iterator[dict]:
        if failed_message_id is not None:
            self.db.set_message_status(failed_message_id, "undelivered")
        text = SERVICE_MESSAGES["away"]
        self.db.add_message(viewer_id, "service", text, kind="away")
        yield {"type": "away", "text": text, "seconds": round(self.away_left()), "message_id": failed_message_id}

    def fail(self, viewer_id: int, failed_message_id: int | None) -> Iterator[dict]:
        yield {"type": "status", "state": "lag"}
        if failed_message_id is not None:
            self.db.set_message_status(failed_message_id, "undelivered")
        text = SERVICE_MESSAGES["lag"]
        self.db.add_message(viewer_id, "service", text, kind="lag")
        yield {"type": "error", "text": text, "message_id": failed_message_id}
