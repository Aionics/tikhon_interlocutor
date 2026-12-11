"""Единственное место, где из настроек собирается Тихон со всеми службами.

Его используют веб-сервер, прогон сценария проверки и сбор ответов для оценки.
Тесты собирают Conversation сами, с подделанной моделью.
"""
from __future__ import annotations

import random
import threading
from pathlib import Path

from backend.clock import Clock
from backend.dialogue.conversation import Conversation
from backend.external_services.language_model import LLMClient
from backend.external_services.moscow_news import NewsService
from backend.settings import Settings
from backend.storage.database import Database
from backend.viewer_memory.conversation_search import ConversationSearch, Embedder


def build_conversation(settings: Settings, *, clock: Clock | None = None, db_path: Path | str | None = None,
                       llm: LLMClient | None = None, embeddings: bool | None = None, news: bool | None = None,
                       rng: random.Random | None = None) -> Conversation:
    """embeddings и news по умолчанию берутся из настроек; прогоны передают их явно."""
    clock = clock or Clock()
    db = Database(db_path or settings.db_path, clock=clock)
    use_embeddings = settings.embeddings_enabled if embeddings is None else embeddings
    embedder = Embedder(settings.embeddings_model) if use_embeddings else None
    news_service = NewsService(db, settings.news_refresh_minutes, settings.news_enabled if news is None else news)
    return Conversation(db, llm or LLMClient(settings), search=ConversationSearch(db, embedder),
                        news=news_service, rng=rng)


def warm_up_in_background(conv: Conversation) -> None:
    """Модель эмбеддингов и новости грузятся заранее, чтобы не ждать на первом сообщении."""
    def load() -> None:
        if conv.search.embedder is not None:
            conv.search.embedder.available
        if conv.news is not None:
            conv.news.refresh()
    threading.Thread(target=load, daemon=True).start()
