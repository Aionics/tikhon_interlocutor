import time

from backend.storage.database import Database
from backend.viewer_memory.facts_and_visits import ViewerMemory


def setup(tmp_path):
    db = Database(str(tmp_path / "t.db"))
    vid = db.create_viewer("Вася")
    return db, vid, ViewerMemory(db)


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
