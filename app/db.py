"""SQLite-хранилище всего состояния: переписка, память о зрителе, адаптация, настроение, хроника, новости, векторы.

Всё, что относится к зрителю, привязано к viewer_id. Жизнь Тихона (настроение, хроника, сюжеты) общая.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

log = logging.getLogger(__name__)

EMBED_DIM = 384  # multilingual-e5-small

SCHEMA = """
CREATE TABLE IF NOT EXISTS viewers (
    id INTEGER PRIMARY KEY,
    nickname TEXT NOT NULL UNIQUE,
    created_at REAL NOT NULL,
    last_seen_at REAL
);

CREATE TABLE IF NOT EXISTS visits (
    id INTEGER PRIMARY KEY,
    viewer_id INTEGER NOT NULL REFERENCES viewers(id),
    started_at REAL NOT NULL,
    ended_at REAL,
    summary TEXT
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    viewer_id INTEGER NOT NULL REFERENCES viewers(id),
    role TEXT NOT NULL CHECK (role IN ('viewer', 'tikhon', 'service')),
    kind TEXT NOT NULL DEFAULT 'chat',
    content TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'ok',
    news_id INTEGER REFERENCES news(id),
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_messages_viewer ON messages(viewer_id, id);

CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY,
    viewer_id INTEGER NOT NULL REFERENCES viewers(id),
    text TEXT NOT NULL,
    source_message_id INTEGER REFERENCES messages(id),
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS open_topics (
    id INTEGER PRIMARY KEY,
    viewer_id INTEGER NOT NULL REFERENCES viewers(id),
    text TEXT NOT NULL,
    source_message_id INTEGER REFERENCES messages(id),
    created_at REAL NOT NULL,
    closed_at REAL
);

CREATE TABLE IF NOT EXISTS adaptation (
    viewer_id INTEGER PRIMARY KEY REFERENCES viewers(id),
    params TEXT NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS adaptation_log (
    id INTEGER PRIMARY KEY,
    viewer_id INTEGER NOT NULL REFERENCES viewers(id),
    signal TEXT NOT NULL,
    param TEXT NOT NULL,
    old_value REAL,
    new_value REAL,
    explicit INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS mood (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    energy REAL NOT NULL,
    valence REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS mood_log (
    id INTEGER PRIMARY KEY,
    axis TEXT NOT NULL,
    old_value REAL NOT NULL,
    new_value REAL NOT NULL,
    cause TEXT NOT NULL,
    cause_kind TEXT NOT NULL,
    viewer_id INTEGER,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS chronicle (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('minor', 'plot')),
    plot_id TEXT,
    stage INTEGER,
    text TEXT NOT NULL,
    happened_at REAL NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS plot_state (
    plot_id TEXT PRIMARY KEY,
    stage INTEGER NOT NULL,
    outcome TEXT,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS world (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS news (
    id INTEGER PRIMARY KEY,
    guid TEXT NOT NULL UNIQUE,
    source TEXT NOT NULL,
    title TEXT NOT NULL,
    link TEXT NOT NULL,
    summary TEXT,
    published_at REAL,
    fetched_at REAL NOT NULL,
    is_sample INTEGER NOT NULL DEFAULT 0
);
"""


def now() -> float:
    return time.time()


class Database:
    """Одно соединение SQLite под блокировкой. Методы короткие и синхронные."""

    def _now(self) -> float:
        return self.clock.now() if self.clock is not None else now()

    def __init__(self, path: Path | str, clock=None):
        self.clock = clock          # объект с .now(); по умолчанию системное время
        self.path = Path(path) if str(path) != ":memory:" else path
        if isinstance(self.path, Path):
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._sp = 0
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        if isinstance(self.path, Path):
            self.conn.execute("PRAGMA journal_mode = WAL")
        self.vec_enabled = self._load_vec()
        self.init_schema()

    # --- инфраструктура -------------------------------------------------
    def _load_vec(self) -> bool:
        try:
            import sqlite_vec

            self.conn.enable_load_extension(True)
            sqlite_vec.load(self.conn)
            self.conn.enable_load_extension(False)
            return True
        except Exception as e:  # расширение недоступно — работаем без векторного поиска
            log.warning("sqlite-vec недоступен, векторный поиск отключён: %s", e)
            return False

    def init_schema(self) -> None:
        with self._lock:
            self.conn.executescript(SCHEMA)
            if self.vec_enabled:
                self.conn.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS message_vectors USING vec0("
                    f"viewer_id integer partition key, embedding float[{EMBED_DIM}])"
                )

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """Транзакция: всё внутри либо записано, либо откатано.

        Вложенный вызов внутри открытой транзакции становится SAVEPOINT.
        """
        with self._lock:
            if self.conn.in_transaction:
                self._sp += 1
                name = f"sp{self._sp}"
                self.conn.execute(f"SAVEPOINT {name}")
                try:
                    yield self.conn
                except BaseException:
                    self.conn.execute(f"ROLLBACK TO {name}")
                    self.conn.execute(f"RELEASE {name}")
                    raise
                else:
                    self.conn.execute(f"RELEASE {name}")
                return
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self.conn
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            else:
                self.conn.execute("COMMIT")

    def query(self, sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self.conn.execute(sql, params).fetchall()

    def query_one(self, sql: str, params: tuple | dict = ()) -> sqlite3.Row | None:
        with self._lock:
            return self.conn.execute(sql, params).fetchone()

    def tables(self) -> list[str]:
        return [r["name"] for r in self.query("SELECT name FROM sqlite_master WHERE type IN ('table') ORDER BY name")]

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    # --- зрители --------------------------------------------------------
    def create_viewer(self, nickname: str) -> int:
        with self.tx() as c:
            cur = c.execute("INSERT INTO viewers(nickname, created_at) VALUES (?, ?)", (nickname, self._now()))
            return int(cur.lastrowid)

    def get_viewer(self, viewer_id: int) -> sqlite3.Row | None:
        return self.query_one("SELECT * FROM viewers WHERE id = ?", (viewer_id,))

    def list_viewers(self) -> list[sqlite3.Row]:
        return self.query("SELECT * FROM viewers ORDER BY COALESCE(last_seen_at, created_at) DESC")

    def touch_viewer(self, viewer_id: int, ts: float | None = None) -> None:
        with self.tx() as c:
            c.execute("UPDATE viewers SET last_seen_at = ? WHERE id = ?", (ts or self._now(), viewer_id))

    # --- визиты ---------------------------------------------------------
    def start_visit(self, viewer_id: int) -> int:
        with self.tx() as c:
            cur = c.execute("INSERT INTO visits(viewer_id, started_at) VALUES (?, ?)", (viewer_id, self._now()))
            return int(cur.lastrowid)

    def last_visit(self, viewer_id: int, before_id: int | None = None) -> sqlite3.Row | None:
        if before_id is None:
            return self.query_one("SELECT * FROM visits WHERE viewer_id = ? ORDER BY id DESC LIMIT 1", (viewer_id,))
        return self.query_one(
            "SELECT * FROM visits WHERE viewer_id = ? AND id < ? ORDER BY id DESC LIMIT 1", (viewer_id, before_id)
        )

    def set_visit_summary(self, visit_id: int, summary: str) -> None:
        with self.tx() as c:
            c.execute("UPDATE visits SET summary = ?, ended_at = ? WHERE id = ?", (summary, self._now(), visit_id))

    def visit_summaries(self, viewer_id: int, limit: int = 3) -> list[sqlite3.Row]:
        return self.query(
            "SELECT * FROM visits WHERE viewer_id = ? AND summary IS NOT NULL ORDER BY id DESC LIMIT ?",
            (viewer_id, limit),
        )

    # --- сообщения ------------------------------------------------------
    def add_message(
        self,
        viewer_id: int,
        role: str,
        content: str,
        kind: str = "chat",
        status: str = "ok",
        news_id: int | None = None,
        ts: float | None = None,
    ) -> int:
        """Сохраняет сообщение отдельной транзакцией (до любых вызовов модели)."""
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO messages(viewer_id, role, kind, content, status, news_id, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (viewer_id, role, kind, content, status, news_id, ts or self._now()),
            )
            return int(cur.lastrowid)

    def set_message_status(self, message_id: int, status: str) -> None:
        with self.tx() as c:
            c.execute("UPDATE messages SET status = ? WHERE id = ?", (status, message_id))

    def update_message_content(self, message_id: int, content: str) -> None:
        with self.tx() as c:
            c.execute("UPDATE messages SET content = ? WHERE id = ?", (content, message_id))

    def recent_messages(self, viewer_id: int, limit: int = 12) -> list[sqlite3.Row]:
        rows = self.query(
            "SELECT * FROM messages WHERE viewer_id = ? ORDER BY id DESC LIMIT ?", (viewer_id, limit)
        )
        return list(reversed(rows))

    def messages_since(self, viewer_id: int, since_id: int = 0) -> list[sqlite3.Row]:
        return self.query("SELECT * FROM messages WHERE viewer_id = ? AND id > ? ORDER BY id", (viewer_id, since_id))

    # --- факты и открытые темы -----------------------------------------
    def add_fact(self, viewer_id: int, text: str, source_message_id: int | None) -> int:
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO facts(viewer_id, text, source_message_id, created_at) VALUES (?, ?, ?, ?)",
                (viewer_id, text, source_message_id, self._now()),
            )
            return int(cur.lastrowid)

    def facts(self, viewer_id: int) -> list[sqlite3.Row]:
        return self.query("SELECT * FROM facts WHERE viewer_id = ? ORDER BY id", (viewer_id,))

    def delete_fact(self, viewer_id: int, fact_id: int) -> bool:
        with self.tx() as c:
            cur = c.execute("DELETE FROM facts WHERE id = ? AND viewer_id = ?", (fact_id, viewer_id))
            return cur.rowcount > 0

    def messages_between(self, viewer_id: int, start: float, end: float | None = None) -> list[sqlite3.Row]:
        if end is None:
            return self.query("SELECT * FROM messages WHERE viewer_id = ? AND created_at >= ? ORDER BY id",
                              (viewer_id, start))
        return self.query("SELECT * FROM messages WHERE viewer_id = ? AND created_at >= ? AND created_at < ?"
                          " ORDER BY id", (viewer_id, start, end))

    def add_open_topic(self, viewer_id: int, text: str, source_message_id: int | None) -> int:
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO open_topics(viewer_id, text, source_message_id, created_at) VALUES (?, ?, ?, ?)",
                (viewer_id, text, source_message_id, self._now()),
            )
            return int(cur.lastrowid)

    def open_topics(self, viewer_id: int) -> list[sqlite3.Row]:
        return self.query(
            "SELECT * FROM open_topics WHERE viewer_id = ? AND closed_at IS NULL ORDER BY id", (viewer_id,)
        )

    def close_topic(self, topic_id: int, viewer_id: int | None = None) -> None:
        with self.tx() as c:
            if viewer_id is None:
                c.execute("UPDATE open_topics SET closed_at = ? WHERE id = ?", (self._now(), topic_id))
            else:
                c.execute("UPDATE open_topics SET closed_at = ? WHERE id = ? AND viewer_id = ?",
                          (self._now(), topic_id, viewer_id))

    # --- адаптация ------------------------------------------------------
    def get_adaptation(self, viewer_id: int) -> dict[str, Any] | None:
        row = self.query_one("SELECT params FROM adaptation WHERE viewer_id = ?", (viewer_id,))
        return json.loads(row["params"]) if row else None

    def save_adaptation(self, viewer_id: int, params: dict[str, Any], log_entries: list[dict] | None = None) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO adaptation(viewer_id, params, updated_at) VALUES (?, ?, ?)"
                " ON CONFLICT(viewer_id) DO UPDATE SET params = excluded.params, updated_at = excluded.updated_at",
                (viewer_id, json.dumps(params, ensure_ascii=False), self._now()),
            )
            for e in log_entries or []:
                c.execute(
                    "INSERT INTO adaptation_log(viewer_id, signal, param, old_value, new_value, explicit, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (viewer_id, e["signal"], e["param"], e.get("old"), e.get("new"), int(e.get("explicit", 0)), self._now()),
                )

    def adaptation_log(self, viewer_id: int, limit: int = 50) -> list[sqlite3.Row]:
        return self.query(
            "SELECT * FROM adaptation_log WHERE viewer_id = ? ORDER BY id DESC LIMIT ?", (viewer_id, limit)
        )

    # --- настроение (общее) ---------------------------------------------
    def get_mood(self) -> sqlite3.Row | None:
        return self.query_one("SELECT * FROM mood WHERE id = 1")

    def save_mood(self, energy: float, valence: float, log_entries: list[dict] | None = None, ts: float | None = None) -> None:
        t = ts or self._now()
        with self.tx() as c:
            c.execute(
                "INSERT INTO mood(id, energy, valence, updated_at) VALUES (1, ?, ?, ?)"
                " ON CONFLICT(id) DO UPDATE SET energy = excluded.energy, valence = excluded.valence,"
                " updated_at = excluded.updated_at",
                (energy, valence, t),
            )
            for e in log_entries or []:
                c.execute(
                    "INSERT INTO mood_log(axis, old_value, new_value, cause, cause_kind, viewer_id, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (e["axis"], e["old"], e["new"], e["cause"], e["cause_kind"], e.get("viewer_id"), t),
                )

    def mood_log(self, limit: int = 30) -> list[sqlite3.Row]:
        return self.query("SELECT * FROM mood_log ORDER BY id DESC LIMIT ?", (limit,))

    # --- хроника и сюжеты (общие) --------------------------------------
    def add_chronicle(self, kind: str, text: str, happened_at: float, plot_id: str | None = None,
                      stage: int | None = None) -> int:
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO chronicle(kind, plot_id, stage, text, happened_at, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (kind, plot_id, stage, text, happened_at, self._now()),
            )
            return int(cur.lastrowid)

    def chronicle(self, limit: int = 20, since: float | None = None) -> list[sqlite3.Row]:
        if since is None:
            rows = self.query("SELECT * FROM chronicle ORDER BY happened_at DESC, id DESC LIMIT ?", (limit,))
        else:
            rows = self.query(
                "SELECT * FROM chronicle WHERE happened_at > ? ORDER BY happened_at DESC, id DESC LIMIT ?",
                (since, limit),
            )
        return list(reversed(rows))

    def get_plot(self, plot_id: str) -> sqlite3.Row | None:
        return self.query_one("SELECT * FROM plot_state WHERE plot_id = ?", (plot_id,))

    def save_plot(self, plot_id: str, stage: int, outcome: str | None) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO plot_state(plot_id, stage, outcome, updated_at) VALUES (?, ?, ?, ?)"
                " ON CONFLICT(plot_id) DO UPDATE SET stage = excluded.stage, outcome = excluded.outcome,"
                " updated_at = excluded.updated_at",
                (plot_id, stage, outcome, self._now()),
            )

    def get_world(self, key: str, default: str | None = None) -> str | None:
        row = self.query_one("SELECT value FROM world WHERE key = ?", (key,))
        return row["value"] if row else default

    def set_world(self, key: str, value: str) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO world(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    # --- новости --------------------------------------------------------
    def upsert_news(self, items: list[dict], is_sample: bool = False) -> int:
        added = 0
        with self.tx() as c:
            for it in items:
                cur = c.execute(
                    "INSERT OR IGNORE INTO news(guid, source, title, link, summary, published_at, fetched_at, is_sample)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (it["guid"], it["source"], it["title"], it["link"], it.get("summary"), it.get("published_at"),
                     self._now(), int(is_sample)),
                )
                added += cur.rowcount
        return added

    def latest_news(self, limit: int = 10, include_sample: bool = True) -> list[sqlite3.Row]:
        where = "" if include_sample else "WHERE is_sample = 0"
        return self.query(
            f"SELECT * FROM news {where} ORDER BY COALESCE(published_at, fetched_at) DESC LIMIT ?", (limit,)
        )

    def get_news(self, news_id: int) -> sqlite3.Row | None:
        return self.query_one("SELECT * FROM news WHERE id = ?", (news_id,))

    def news_discussed(self, viewer_id: int) -> set[int]:
        rows = self.query("SELECT DISTINCT news_id FROM messages WHERE viewer_id = ? AND news_id IS NOT NULL",
                          (viewer_id,))
        return {int(r["news_id"]) for r in rows}

    # --- векторы --------------------------------------------------------
    def add_vector(self, message_id: int, vector: list[float]) -> None:
        if not self.vec_enabled:
            return
        import sqlite_vec

        with self.tx() as c:
            row = c.execute("SELECT viewer_id FROM messages WHERE id = ?", (message_id,)).fetchone()
            if row is None:
                return
            c.execute("DELETE FROM message_vectors WHERE rowid = ?", (message_id,))
            c.execute("INSERT INTO message_vectors(rowid, viewer_id, embedding) VALUES (?, ?, ?)",
                      (message_id, row["viewer_id"], sqlite_vec.serialize_float32(vector)))

    def search_vectors(self, viewer_id: int, vector: list[float], k: int = 4,
                       exclude_ids: set[int] | None = None) -> list[sqlite3.Row]:
        """Ближайшие сообщения этого зрителя (KNN внутри раздела viewer_id)."""
        if not self.vec_enabled:
            return []
        import sqlite_vec

        exclude_ids = exclude_ids or set()
        rows = self.query(
            "SELECT m.*, v.distance FROM (SELECT rowid, distance FROM message_vectors"
            " WHERE embedding MATCH ? AND k = ? AND viewer_id = ?) v JOIN messages m ON m.id = v.rowid"
            " ORDER BY v.distance",
            (sqlite_vec.serialize_float32(vector), k + len(exclude_ids), viewer_id),
        )
        return [r for r in rows if r["id"] not in exclude_ids][:k]
