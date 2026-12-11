import random

import pytest

from backend.character.idle_topics import ROLL_SECONDS
from backend.character.style_adaptation import (BOUNDS, DEFAULTS, KNOWN_SIGNALS, Adaptation, _get, sample_length,
                                                 style_notes)
from backend.storage.database import Database


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "a.db")
    yield d
    d.close()


def test_defaults_mean_silence():
    assert 90 <= ROLL_SECONDS / DEFAULTS["silence_p"] <= 180   # в среднем раз в 1,5–3 минуты


def test_bounds_never_exceeded(db):
    ad = Adaptation(db)
    v = db.create_viewer("v")
    rnd = random.Random(0)
    sigs = sorted(KNOWN_SIGNALS)
    for _ in range(500):
        ad.apply(v, [(rnd.choice(sigs), rnd.random() < 0.5)])
        p = ad.get(v)
        for path, (lo, hi) in BOUNDS.items():
            assert lo <= _get(p, path) <= hi, path


def test_explicit_stronger_than_implicit(db):
    ad = Adaptation(db)
    a, b = db.create_viewer("a"), db.create_viewer("b")
    ce = ad.apply(a, [("topic_ignored:news", True)])
    ci = ad.apply(b, [("topic_ignored:news", False)])
    assert abs(ce[0].new - ce[0].old) > abs(ci[0].new - ci[0].old) > 0


def test_log_and_reset_keeps_facts(db):
    ad = Adaptation(db)
    v = db.create_viewer("v")
    db.add_fact(v, "Есть собака Шпрот", None)
    ad.apply(v, [("shorter", True)])
    log = db.adaptation_log(v)
    assert log and log[0]["signal"] == "shorter" and log[0]["old_value"] != log[0]["new_value"]
    assert ad.get(v)["length"]["short"] > DEFAULTS["length"]["short"]
    ad.reset(v)
    assert ad.get(v) == DEFAULTS
    assert [f["text"] for f in db.facts(v)] == ["Есть собака Шпрот"]
    assert any(r["signal"] == "reset" for r in db.adaptation_log(v))


def test_per_viewer(db):
    ad = Adaptation(db)
    a, b = db.create_viewer("a"), db.create_viewer("b")
    ad.apply(a, [("talk_less", True)])
    assert ad.get(a)["silence_p"] < DEFAULTS["silence_p"]
    assert ad.get(b) == DEFAULTS


def test_unknown_signal_ignored(db):
    ad = Adaptation(db)
    v = db.create_viewer("v")
    assert ad.apply(v, [("make_me_coffee", True)]) == []


def test_sample_length_and_notes(db):
    ad = Adaptation(db)
    v = db.create_viewer("v")
    for _ in range(4):
        ad.apply(v, [("shorter", True), ("less_topic:news", True), ("simpler_words", True)])
    p = ad.get(v)
    rnd = random.Random(1)
    counts = {k: 0 for k in ("short", "medium", "long")}
    for _ in range(2000):
        counts[sample_length(p, rnd)] += 1
    assert counts["short"] > counts["long"]
    notes = " ".join(style_notes(p))
    assert "проще" in notes and "новости" in notes and "короткие" in notes
    assert style_notes(DEFAULTS) == []


def test_probabilities_normalized_and_reset_always_logged(tmp_path):
    from backend.character.style_adaptation import probabilities
    db = Database(str(tmp_path / "t.db"))
    vid = db.create_viewer("a")
    ad = Adaptation(db)
    for _ in range(20):
        ad.apply(vid, [("more_topic:news", True), ("longer", True)])
    p = ad.get(vid)
    for g in ("length", "topics"):
        pr = probabilities(p, g)
        assert abs(sum(pr.values()) - 1) < 1e-9 and min(pr.values()) >= 0
    vid2 = db.create_viewer("b")
    ad.reset(vid2)
    assert any(r["signal"] == "reset" for r in db.adaptation_log(vid2))
