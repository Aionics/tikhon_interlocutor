"""Память о зрителе (DESIGN 2.4).

- Факты и открытые темы: список, извлекает модель на шаге анализа, код
  дедуплицирует и хранит с датой и id исходного сообщения. Факты видны и стираются.
- Сводки прошлых визитов: короткий пересказ визита (моделью, а без неё — кодом).
- Векторный поиск по старой переписке: multilingual-e5-small + sqlite-vec.
  Модель эмбеддингов необязательна: без неё приложение работает и пишет
  предупреждение, поиск просто ничего не находит.
"""
from __future__ import annotations

import logging
import re
import threading
from typing import Callable

from backend.clock import human_elapsed
from backend.storage.database import Database

log = logging.getLogger(__name__)

EMBED_DIM = 384
MIN_RECALL_CHARS = 12          # короткие «ага», «да» не индексируем
MAX_RECALL_DISTANCE = 0.61     # L2 по нормированным векторам e5: похожее 0.45–0.61, несвязанное 0.63–0.75
RECALL_GAP = 0.03              # берём только найденное не дальше лучшего на столько


class Embedder:
    """Ленивая обёртка над sentence-transformers. e5 требует префиксы query:/passage:."""

    def __init__(self, model_name: str = "intfloat/multilingual-e5-small", enabled: bool = True):
        self.model_name = model_name
        self.enabled = enabled
        self._model = None
        self._failed = False
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return self.enabled and not self._failed and self._load() is not None

    def _load(self):
        if self._model is not None or self._failed or not self.enabled:
            return self._model
        with self._lock:
            if self._model is None and not self._failed:
                try:
                    from sentence_transformers import SentenceTransformer
                    self._model = SentenceTransformer(self.model_name, device="cpu")
                except Exception as exc:  # нет пакета, нет сети, нет модели
                    self._failed = True
                    log.warning("Эмбеддинги отключены (%s): поиск по старой переписке не работает.", exc)
        return self._model

    def embed(self, texts: list[str], kind: str = "passage") -> list[list[float]] | None:
        model = self._load()
        if model is None:
            return None
        prefix = "query: " if kind == "query" else "passage: "
        vecs = model.encode([prefix + t for t in texts], normalize_embeddings=True)
        return [list(map(float, v)) for v in vecs]


def _norm(text: str) -> str:
    return re.sub(r"[^\w ]+", "", text.lower()).strip()


class Memory:
    def __init__(self, db: Database, embedder: Embedder | None = None, clock=None):
        self.db = db
        self.embedder = embedder
        self.clock = clock

    def _now(self) -> float:
        import time
        return self.clock.now() if self.clock else time.time()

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
        """Сводка прошлого визита (если её ещё нет). Вызывается при новом приходе зрителя."""
        prev = self.db.last_visit(viewer_id, before_id=current_visit_id)
        if prev is None or prev["summary"]:
            return None
        cur = self.db.query_one("SELECT started_at FROM visits WHERE id = ?", (current_visit_id,))
        msgs = [m for m in self.db.messages_between(viewer_id, prev["started_at"], cur["started_at"] if cur else None)
                if m["role"] in ("viewer", "tikhon") and m["status"] == "ok"]
        if not msgs:
            summary = "Зритель заглянул ненадолго, почти не разговаривали."
        else:
            transcript = "\n".join(("Зритель: " if m["role"] == "viewer" else "Тихон: ") + m["content"][:300]
                                   for m in msgs[-30:])
            summary = None
            if summarizer is not None:
                try:
                    summary = (summarizer(transcript) or "").strip()[:500] or None
                except Exception as exc:
                    log.warning("visit summary by model failed: %s", exc)
            if summary is None:  # запасной вариант: что говорил зритель
                said = [m["content"][:80] for m in msgs if m["role"] == "viewer"][:3]
                summary = ("Зритель говорил: " + "; ".join(said)) if said else "Говорил в основном Тихон."
        self.db.set_visit_summary(prev["id"], summary)
        return summary

    def visit_lines(self, viewer_id: int, limit: int = 3) -> list[str]:
        now = self._now()
        return [f"{human_elapsed(now - r['started_at'])} назад: {r['summary']}"
                for r in reversed(self.db.visit_summaries(viewer_id, limit))]

    # --- векторы --------------------------------------------------------
    def index_message(self, message_id: int, text: str) -> bool:
        if self.embedder is None or not self.db.vec_enabled or len(text.strip()) < MIN_RECALL_CHARS:
            return False
        vecs = self.embedder.embed([text], kind="passage")
        if not vecs:
            return False
        self.db.add_vector(message_id, vecs[0])
        return True

    def recall(self, viewer_id: int, text: str, k: int = 3, exclude_ids: set[int] | None = None,
               max_distance: float = MAX_RECALL_DISTANCE) -> list[dict]:
        if self.embedder is None or not self.db.vec_enabled or not text.strip():
            return []
        vecs = self.embedder.embed([text], kind="query")
        if not vecs:
            return []
        rows = self.db.search_vectors(viewer_id, vecs[0], k=k, exclude_ids=exclude_ids)
        if not rows:
            return []
        best = rows[0]["distance"]
        return [{"id": r["id"], "text": r["content"], "created_at": r["created_at"], "distance": r["distance"]}
                for r in rows if r["distance"] <= max_distance and r["distance"] <= best + RECALL_GAP]

    def recall_lines(self, viewer_id: int, text: str, exclude_ids: set[int] | None = None) -> list[str]:
        now = self._now()
        return [f"{human_elapsed(now - r['created_at'])} назад зритель писал: «{r['text'][:200]}»"
                for r in self.recall(viewer_id, text, exclude_ids=exclude_ids)]
