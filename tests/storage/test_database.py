import random

import pytest

from backend.storage.database import EMBED_DIM, Database


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "t.db")
    yield d
    d.close()


def test_schema_idempotent(tmp_path):
    p = tmp_path / "x.db"
    a = Database(p)
    a.close()
    b = Database(p)  # повторное создание не падает
    names = {r["name"] for r in b.query("SELECT name FROM sqlite_master WHERE type = 'table'")}
    for t in ["viewers", "visits", "messages", "facts", "open_topics", "adaptation", "adaptation_log",
              "mood", "mood_log", "chronicle", "plot_state", "world", "news"]:
        assert t in names
    b.close()


def test_viewer_scoping(db):
    a = db.create_viewer("alice")
    b = db.create_viewer("bob")
    db.add_message(a, "viewer", "привет от алисы")
    db.add_message(b, "viewer", "привет от боба")
    db.add_fact(a, "Любит кошек", None)
    db.add_open_topic(b, "Спросить про экзамен", None)
    db.save_adaptation(a, {"x": 1}, [{"signal": "s", "param": "x", "old": 0, "new": 1, "explicit": True}])

    assert [m["content"] for m in db.recent_messages(a)] == ["привет от алисы"]
    assert [m["content"] for m in db.recent_messages(b)] == ["привет от боба"]
    assert len(db.facts(a)) == 1 and db.facts(b) == []
    assert db.open_topics(a) == [] and len(db.open_topics(b)) == 1
    assert db.get_adaptation(a) == {"x": 1} and db.get_adaptation(b) is None
    assert len(db.adaptation_log(a)) == 1 and db.adaptation_log(b) == []


def test_message_saved_before_failure(db):
    """Сообщение зрителя переживает сбой в последующей операции."""
    v = db.create_viewer("v")
    mid = db.add_message(v, "viewer", "важное сообщение", status="sent")
    with pytest.raises(RuntimeError):
        with db.tx() as c:
            c.execute("INSERT INTO facts(viewer_id, text, created_at) VALUES (?, 'x', 0)", (v,))
            raise RuntimeError("модель упала")
    assert db.facts(v) == []  # откат
    rows = db.recent_messages(v)
    assert len(rows) == 1 and rows[0]["id"] == mid and rows[0]["content"] == "важное сообщение"
    db.set_message_status(mid, "failed")
    assert db.recent_messages(v)[0]["status"] == "failed"


def test_mood_and_log_shared(db):
    db.save_mood(0.1, -0.2, [{"axis": "valence", "old": 0.0, "new": -0.2, "cause": "тест", "cause_kind": "event"}])
    m = db.get_mood()
    assert (m["energy"], m["valence"]) == (0.1, -0.2)
    assert db.mood_log()[0]["cause"] == "тест"


def test_chronicle_plot_world(db):
    db.add_chronicle("minor", "Барон уронил кружку", happened_at=100.0)
    db.add_chronicle("plot", "Лера идёт на собеседование", happened_at=200.0, plot_id="lera", stage=1)
    assert [r["text"] for r in db.chronicle()] == ["Барон уронил кружку", "Лера идёт на собеседование"]
    assert [r["text"] for r in db.chronicle(since=150.0)] == ["Лера идёт на собеседование"]
    db.save_plot("lera", 1, None)
    db.save_plot("lera", 2, "взяли")
    p = db.get_plot("lera")
    assert p["stage"] == 2 and p["outcome"] == "взяли"
    db.set_world("tick", "123")
    assert db.get_world("tick") == "123" and db.get_world("nope", "d") == "d"


def test_news_dedup(db):
    item = {"guid": "g1", "source": "mos.ru", "title": "Т", "link": "https://www.mos.ru/n/1", "published_at": 5.0}
    assert db.upsert_news([item]) == 1
    assert db.upsert_news([item]) == 0
    assert db.latest_news()[0]["link"] == "https://www.mos.ru/n/1"


def test_vectors(db):
    if not db.vec_enabled:
        pytest.skip("sqlite-vec недоступен")
    a = db.create_viewer("a")
    b = db.create_viewer("b")
    rnd = random.Random(1)
    base = [rnd.random() for _ in range(EMBED_DIM)]
    near = [x + 0.001 for x in base]
    far = [rnd.random() for _ in range(EMBED_DIM)]
    m1 = db.add_message(a, "viewer", "близкое")
    m2 = db.add_message(a, "viewer", "далёкое")
    m3 = db.add_message(b, "viewer", "чужое близкое")
    db.add_vector(m1, near)
    db.add_vector(m2, far)
    db.add_vector(m3, base)
    res = db.search_vectors(a, base, k=2)
    assert [r["id"] for r in res][0] == m1  # чужое сообщение не попадает
    assert m3 not in [r["id"] for r in res]


def test_vectors_not_starved_by_other_viewers(db):
    if not db.vec_enabled:
        pytest.skip("sqlite-vec недоступен")
    rnd = random.Random(2)
    base = [rnd.random() for _ in range(EMBED_DIM)]
    a = db.create_viewer("a")
    b = db.create_viewer("b")
    for i in range(40):  # у чужого зрителя много очень близких векторов
        m = db.add_message(b, "viewer", f"чужое {i}")
        db.add_vector(m, [x + 0.0001 * i for x in base])
    mine = []
    for i in range(3):
        m = db.add_message(a, "viewer", f"моё {i}")
        db.add_vector(m, [x + 0.05 * (i + 1) for x in base])
        mine.append(m)
    res = db.search_vectors(a, base, k=3)
    assert [r["id"] for r in res] == mine
    assert len(db.search_vectors(a, base, k=3, exclude_ids={mine[0]})) == 2


def test_nested_tx_is_savepoint(db):
    v = db.create_viewer("v")
    with db.tx():
        db.add_fact(v, "внешний", None)
        with pytest.raises(ValueError):
            with db.tx() as c:
                c.execute("INSERT INTO facts(viewer_id, text, created_at) VALUES (?, 'внутренний', 0)", (v,))
                raise ValueError
    assert [f["text"] for f in db.facts(v)] == ["внешний"]


def test_vec_disabled_fallback(tmp_path, monkeypatch):
    import sqlite_vec

    def boom(conn):
        raise RuntimeError("нет расширения")

    monkeypatch.setattr(sqlite_vec, "load", boom)
    d = Database(tmp_path / "novec.db")
    assert d.vec_enabled is False
    v = d.create_viewer("v")
    m = d.add_message(v, "viewer", "x")
    d.add_vector(m, [0.0] * EMBED_DIM)
    assert d.search_vectors(v, [0.0] * EMBED_DIM) == []
    d.close()


def test_visits(db):
    v = db.create_viewer("v")
    first = db.start_visit(v)
    db.set_visit_summary(first, "говорили про кота")
    second = db.start_visit(v)
    assert db.last_visit(v)["id"] == second
    assert db.last_visit(v, before_id=second)["id"] == first
    assert db.visit_summaries(v)[0]["summary"] == "говорили про кота"
