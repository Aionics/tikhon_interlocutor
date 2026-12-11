import hashlib
import logging
import math
import time

import pytest

from backend.storage.database import Database
from backend.viewer_memory.memory import EMBED_DIM, Embedder, Memory


class FakeEmbedder:
    """Мешок слов по хэшу: тексты с общими словами близки."""
    available = True

    def embed(self, texts, kind="passage"):
        out = []
        for t in texts:
            v = [0.0] * EMBED_DIM
            for w in t.lower().split():
                w = w.strip(".,!?")[:5]
                v[int(hashlib.md5(w.encode()).hexdigest(), 16) % EMBED_DIM] += 1
            n = math.sqrt(sum(x * x for x in v)) or 1
            out.append([x / n for x in v])
        return out


def setup(tmp_path, emb=None):
    db = Database(str(tmp_path / "t.db"))
    vid = db.create_viewer("Вася")
    return db, vid, Memory(db, emb)


def test_facts_dated_with_source_and_dedup(tmp_path):
    db, vid, mem = setup(tmp_path)
    mid = db.add_message(vid, "viewer", "у меня есть кошка Мурка")
    ids = mem.add_facts(vid, ["У зрителя есть кошка Мурка", "у зрителя есть кошка мурка!", ""], mid)
    assert len(ids) == 1
    row = db.facts(vid)[0]
    assert row["source_message_id"] == mid and row["created_at"] > 0
    assert mem.delete_fact(vid, ids[0]) and mem.facts_lines(vid) == []


def test_topics_open_close_per_viewer(tmp_path):
    db, vid, mem = setup(tmp_path)
    other = db.create_viewer("Петя")
    [tid] = mem.add_topics(vid, ["спросить, как прошло собеседование"], None)
    mem.close_topics(other, [tid])            # чужая тема не закрывается
    assert len(mem.topics(vid)) == 1
    mem.close_topics(vid, [tid])
    assert mem.topics(vid) == []


def test_visit_summary_by_model_and_fallback(tmp_path):
    db, vid, mem = setup(tmp_path)
    v1 = db.start_visit(vid)
    db.add_message(vid, "viewer", "привет, я завтра иду к зубному")
    db.add_message(vid, "tikhon", "ох, держись")
    time.sleep(0.01)
    v2 = db.start_visit(vid)
    seen = {}
    s = mem.summarize_previous_visit(vid, v2, lambda tr: seen.setdefault("tr", tr) and "Зритель шёл к зубному.")
    assert s == "Зритель шёл к зубному." and "зубному" in seen["tr"]
    assert mem.summarize_previous_visit(vid, v2) is None          # уже есть
    time.sleep(0.01)
    db.add_message(vid, "viewer", "сегодня было скучно")
    time.sleep(0.01)
    v3 = db.start_visit(vid)
    def boom(tr):
        raise RuntimeError("down")
    assert "скучно" in mem.summarize_previous_visit(vid, v3, boom)
    assert len(mem.visit_lines(vid)) == 2


def test_vector_recall_with_fake_embedder(tmp_path):
    db, vid, mem = setup(tmp_path, FakeEmbedder())
    other = db.create_viewer("Петя")
    if not db.vec_enabled:
        pytest.skip("sqlite-vec недоступен")
    a = db.add_message(vid, "viewer", "моя кошка Мурка опять разбила вазу")
    b = db.add_message(vid, "viewer", "вчера ездил на дачу копать картошку")
    c = db.add_message(other, "viewer", "моя кошка Мурка опять разбила вазу")
    for m, t in ((a, "моя кошка Мурка опять разбила вазу"), (b, "вчера ездил на дачу копать картошку"),
                 (c, "моя кошка Мурка опять разбила вазу")):
        assert mem.index_message(m, t)
    assert not mem.index_message(a, "ага")
    hits = mem.recall(vid, "как там кошка Мурка", max_distance=2.0)
    assert len(hits) >= 1
    assert hits[0]["id"] == a and all(h["id"] != c for h in hits)
    assert mem.recall(vid, "как там кошка Мурка", exclude_ids={a}, max_distance=2.0)[0]["id"] == b
    assert mem.recall_lines(vid, "моя кошка Мурка опять разбила вазу")


def test_without_embeddings_app_works_and_warns(tmp_path, caplog, monkeypatch):
    import builtins
    real = builtins.__import__

    def fake_import(name, *a, **k):
        if name.startswith("sentence_transformers"):
            raise ImportError("no module")
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    emb = Embedder()
    db, vid, mem = setup(tmp_path, emb)
    with caplog.at_level(logging.WARNING):
        assert emb.available is False
    assert "Эмбеддинги отключены" in caplog.text
    mid = db.add_message(vid, "viewer", "длинное сообщение про кошку Мурку")
    assert mem.index_message(mid, "длинное сообщение про кошку Мурку") is False
    assert mem.recall(vid, "кошка") == []


def _st_available():
    try:
        import sentence_transformers  # noqa: F401
        return True
    except Exception:
        return False


@pytest.mark.skipif(not _st_available(), reason="sentence-transformers не установлен")
def test_real_e5_finds_semantically_close_russian(tmp_path):
    emb = Embedder()
    if not emb.available:
        pytest.skip("модель эмбеддингов не загрузилась")
    db, vid, mem = setup(tmp_path, emb)
    texts = ["у меня завтра собеседование на работу, очень волнуюсь",
             "купил новый велосипед, катаюсь по парку",
             "моя бабушка печёт отличные пироги с капустой"]
    ids = []
    for t in texts:
        ids.append(db.add_message(vid, "viewer", t))
        mem.index_message(ids[-1], t)
    hits = mem.recall(vid, "как прошло интервью с работодателем?")
    assert hits and hits[0]["id"] == ids[0]
    assert mem.recall(vid, "какая погода на Марсе") == []
