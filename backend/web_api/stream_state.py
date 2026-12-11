"""Что браузер показывает помимо чата: кадр стрима (общий для всех) и вкладка «О стриме» (для зрителя)."""
from __future__ import annotations

from backend.character.idle_topics import ROLL_SECONDS, game_activity
from backend.character.mood import describe, pose
from backend.character.style_adaptation import BOUNDS, DEFAULTS, TOPIC_NAMES
from backend.dialogue.conversation import Conversation


def scene(conv: Conversation) -> dict:
    """Поза, настроение, занятие в игре, пауза «за чаем» и как часто бросать кубик при молчании."""
    m = conv.mood.current()
    return {"pose": pose(m), "energy": round(m.energy, 3), "valence": round(m.valence, 3),
            "game": game_activity(conv.clock.now()), "away_seconds": round(conv.away_left()),
            "roll_seconds": ROLL_SECONDS}


def about_stream(conv: Conversation, viewer_id: int) -> dict:
    """Вкладка «О стриме»: что изменило настроение и подстройку, что Тихон помнит, его жизнь."""
    m = conv.mood.current()
    return {
        "mood": {"energy": round(m.energy, 3), "valence": round(m.valence, 3), "text": describe(m), "pose": pose(m)},
        "away_seconds": round(conv.away_left()),
        "adaptation": conv.adaptation.get(viewer_id),
        "defaults": DEFAULTS,
        "bounds": {k: list(v) for k, v in BOUNDS.items()},
        "topic_names": TOPIC_NAMES,
        "adaptation_log": [dict(r) for r in conv.db.adaptation_log(viewer_id)[:20]],
        "facts": [dict(r) for r in conv.db.facts(viewer_id)],
        "open_topics": conv.memory.topics(viewer_id),
        "chronicle": conv.stories.chronicle_lines(limit=10),
        "plots": conv.stories.plots_summary(),
        "mood_log": [dict(r) for r in conv.db.mood_log(15)],
        "news_status": conv.news.status() if conv.news else "off",
    }
