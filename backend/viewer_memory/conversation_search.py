"""Поиск по старой переписке со зрителем (DESIGN 2.4): multilingual-e5-small + sqlite-vec.

Модель эмбеддингов необязательна: без неё приложение работает и пишет предупреждение,
поиск просто ничего не находит.
"""
from __future__ import annotations

import logging
import threading

from backend.character_texts import MEMORY_LINES
from backend.clock import human_elapsed
from backend.storage.database import Database

log = logging.getLogger(__name__)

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


class ConversationSearch:
    def __init__(self, db: Database, embedder: Embedder | None = None):
        self.db = db
        self.embedder = embedder
        self.clock = db.clock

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
        now = self.clock.now()
        return [MEMORY_LINES["recalled"].format(ago=human_elapsed(now - r["created_at"]), text=r["text"][:200])
                for r in self.recall(viewer_id, text, exclude_ids=exclude_ids)]
