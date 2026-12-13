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

-- Языковые модели, добавленные из интерфейса. Какая выбрана — world.active_model (0 — из .env).
CREATE TABLE IF NOT EXISTS model_endpoints (
    id INTEGER PRIMARY KEY,
    base_url TEXT NOT NULL,
    model TEXT NOT NULL,
    api_key TEXT NOT NULL DEFAULT '',
    reasoning_effort TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
