from datetime import datetime

import pytest

from backend.clock import MSK, FakeClock
from backend.storage.database import Database
from backend.character.mood import Mood, MoodEngine, describe, energy_base, pose


def ts(h, m=0):
    return datetime(2026, 12, 9, h, m, tzinfo=MSK).timestamp()


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "m.db")
    yield d
    d.close()


def _with_clock(db, clock):
    db.clock = clock
    return db


def test_bounds_and_log(db):
    eng = MoodEngine(_with_clock(db, FakeClock(ts(14))))
    eng.current()
    for _ in range(20):
        eng.apply_signal("viewer_rude", viewer_id=None)
    m = eng.current()
    assert -1.0 <= m.valence <= 1.0 and -1.0 <= m.energy <= 1.0
    assert m.valence == -1.0
    log = db.mood_log(100)
    assert log and all({"axis", "old_value", "new_value", "cause"} <= set(r.keys()) for r in log)
    assert any(r["cause"] == "зритель нагрубил" for r in log)


def test_every_change_logged(db):
    eng = MoodEngine(_with_clock(db, FakeClock(ts(14))))
    m0 = eng.current()
    m1 = eng.apply(0.0, 0.3, "Лера принесла пирожки", "event")
    last = db.mood_log(1)[0]
    assert last["axis"] == "valence" and last["cause"] == "Лера принесла пирожки"
    assert last["old_value"] == pytest.approx(m0.valence) and last["new_value"] == pytest.approx(m1.valence)


def test_decay_to_baseline(db):
    clock = FakeClock(ts(14))
    eng = MoodEngine(_with_clock(db, clock))
    eng.current()
    eng.apply(0, -0.8, "плохая новость", "event")
    v_after = eng.current().valence
    clock.advance(6 * 3600)
    v_later = eng.current().valence
    assert v_later > v_after
    assert abs(v_later - 0.1) < abs(v_after - 0.1) / 4
    assert any(r["cause_kind"] == "time" for r in db.mood_log(10))


def test_night_lower_energy():
    assert energy_base(3) < energy_base(13)
    assert energy_base(23) < energy_base(15)


def test_night_engine(db):
    clock = FakeClock(ts(3))
    m = MoodEngine(_with_clock(db, clock)).current()
    assert m.energy < -0.45 and pose(m) == "sleepy"


def test_pose_and_describe():
    assert pose(Mood(0.2, 0.6, 0)) == "happy"
    assert pose(Mood(0.2, -0.5, 0)) == "gloomy"
    assert pose(Mood(-0.6, 0.6, 0)) == "sleepy"
    assert pose(Mood(0.1, 0.1, 0)) == "normal"
    assert "ворчишь" in describe(Mood(0.0, -0.6, 0))
    assert "спать" in describe(Mood(-0.7, 0.0, 0))


def test_energy_base_is_smooth():
    from backend.character.mood import energy_base
    vals = [energy_base(h / 60) for h in range(24 * 60 + 1)]
    assert max(abs(a - b) for a, b in zip(vals, vals[1:])) < 0.01
    assert energy_base(3.5) < -0.5 and energy_base(13) > 0.25
