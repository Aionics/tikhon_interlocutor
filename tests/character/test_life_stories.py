import json
import random
from datetime import datetime

from backend.clock import FakeClock, MSK
from backend.storage.database import Database
from backend.character.mood import MoodEngine
from backend.character.life_stories import PLOTS, PLOTS_BY_ID, Fork, Stories

NOON = datetime(2026, 12, 9, 12, 0, tzinfo=MSK).timestamp()


def make(tmp_path, seed=1, ts=NOON):
    db = Database(str(tmp_path / "t.db"))
    clock = FakeClock(ts)
    mood = MoodEngine(db, clock)
    return db, clock, mood, Stories(db, mood, clock, random.Random(seed))


def test_first_call_and_quiet_period_produce_nothing(tmp_path):
    db, clock, mood, st = make(tmp_path)
    assert st.advance() == []
    clock.advance(9 * 60)
    assert st.advance() == []
    assert db.chronicle() == []


def test_minor_events_after_an_hour_with_mood_and_chronicle(tmp_path):
    db, clock, mood, st = make(tmp_path)
    st.advance()
    clock.advance(2 * 3600)
    ev = st.advance()
    assert 1 <= len(ev) <= 3 and all(e.kind == "minor" for e in ev)
    assert len(db.chronicle()) == len(ev)
    assert len([r for r in db.mood_log() if r["cause_kind"] == "event"]) >= 1
    assert all(NOON <= e.happened_at <= clock.now() for e in ev)


def test_plot_step_only_after_three_hours(tmp_path):
    db, clock, mood, st = make(tmp_path)
    st.advance()
    for _ in range(5):
        clock.advance(30 * 60)
        assert all(e.kind == "minor" for e in st.advance())
    clock.advance(31 * 60)
    kinds = [e.kind for e in st.advance()]
    assert kinds.count("plot") == 1


def test_stages_forward_and_fork_outcome_fixed(tmp_path):
    db, clock, mood, st = make(tmp_path, seed=7)
    st.advance()
    seen: dict[str, int] = {}
    outcomes: dict[str, dict] = {}
    for _ in range(40):
        clock.advance(24 * 3600)
        st.advance()
        for p in PLOTS:
            stage, out = st.plot_stage(p.id)
            assert stage >= seen.get(p.id, 0)
            seen[p.id] = stage
            for k, v in outcomes.get(p.id, {}).items():
                assert out[k] == v
            outcomes[p.id] = out
    assert all(st.is_done(p.id) for p in PLOTS)
    for p in PLOTS:
        forks = [i for i, s in enumerate(p.stages) if isinstance(s, Fork)]
        assert set(outcomes[p.id]) == {str(i) for i in forks}


def test_viewer_advice_decides_fork(tmp_path):
    db, clock, mood, st = make(tmp_path)
    assert st.set_advice("old_flat", "help")
    assert not st.set_advice("old_flat", "nonsense")
    db.save_plot("old_flat", 2, None)
    for p in PLOTS:
        if p.id != "old_flat":
            db.save_plot(p.id, len(p.stages), None)
    st.advance()
    clock.advance(4 * 3600)
    st.advance()
    assert st.plot_stage("old_flat")[1] == {"2": "help"}


def test_no_events_at_night(tmp_path):
    night = datetime(2026, 12, 9, 1, 30, tzinfo=MSK).timestamp()
    db, clock, mood, st = make(tmp_path, ts=night)
    st.advance()
    clock.advance(4 * 3600)  # 1:30 -> 5:30, всё время спит
    assert [e for e in st.advance() if e.kind == "minor"] == []


def test_embellish_used_and_failure_falls_back(tmp_path):
    db, clock, mood, st = make(tmp_path)
    st.embellish = lambda t: "Деталь: " + t
    st.advance(); clock.advance(2 * 3600)
    assert all(e.text.startswith("Деталь: ") for e in st.advance())
    def boom(t):
        raise RuntimeError("model down")
    st.embellish = boom
    clock.advance(2 * 3600)
    ev = st.advance()
    assert ev and not any(e.text.startswith("Деталь") for e in ev)


def test_prompt_helpers(tmp_path):
    db, clock, mood, st = make(tmp_path)
    st.advance(); clock.advance(5 * 3600)
    st.advance(); clock.advance(600)
    lines = st.chronicle_lines()
    assert lines and all("назад:" in l for l in lines)
    assert len(st.plots_summary()) == 3
    assert {f["plot_id"] for f in st.pending_forks()} == {"channel", "lera", "old_flat"}


def test_night_gap_has_no_events_even_for_plots(tmp_path):
    night = datetime(2026, 12, 9, 1, 0, tzinfo=MSK).timestamp()
    db, clock, mood, st = make(tmp_path, ts=night)
    st.advance()
    db.set_world("last_plot_step", repr(night - 10 * 3600))
    clock.advance(5.9 * 3600)  # 1:00 -> 6:54
    assert st.advance() == []
    clock.advance(3 * 3600)    # до 9:54: теперь шаг сюжета днём
    ev = st.advance()
    assert any(e.kind == "plot" for e in ev)
    for seed in range(30):
        st.rng = random.Random(seed)
        for e in ev:
            assert datetime.fromtimestamp(e.happened_at, MSK).hour not in range(1, 7)
