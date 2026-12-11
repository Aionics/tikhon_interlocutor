import copy
import random
from collections import Counter

from backend.character.style_adaptation import DEFAULTS, probabilities
from backend.character.idle_topics import GAME_ACTIVITIES, choose_topic, game_activity, should_speak

NOW = 1_800_000_000.0
FULL = dict(life_lines=["вчера был у Гены"], news=[{"id": 1, "title": "Открыли каток", "link": "https://x"}],
            open_topics=[{"id": 5, "text": "как прошло собеседование"}], recalled=["у него кошка"])


def counts(params, n=1000, seed=0, **kw):
    rng = random.Random(seed)
    return Counter(choose_topic(params, rng, now=NOW, **kw).kind for _ in range(n))


def test_distribution_matches_weights():
    c = counts(DEFAULTS, n=1000, **FULL)
    p = probabilities(DEFAULTS, "topics")
    for k, v in p.items():
        assert abs(c[k] / 1000 - v) < 0.05, (k, c[k], v)
    assert c.most_common(1)[0][0] == "game"


def test_zero_weight_never_chosen_and_missing_material_skipped():
    params = copy.deepcopy(DEFAULTS)
    params["topics"]["news"] = 0.0
    c = counts(params, **FULL)
    assert c["news"] == 0
    c2 = counts(DEFAULTS)                       # нет сюжетов и новостей
    assert c2["news"] == 0 and c2["life"] == 0 and c2["game"] > 0


def test_topic_payloads():
    rng = random.Random(3)
    kinds = {}
    for _ in range(300):
        t = choose_topic(DEFAULTS, rng, now=NOW, **FULL)
        kinds.setdefault(t.kind, t)
    assert kinds["game"].task == "game_comment" and "в игре" in kinds["game"].hint
    assert kinds["news"].news["id"] == 1 and kinds["news"].task == "initiative"
    assert all(t.task == "initiative" for k, t in kinds.items() if k != "game")


def test_silence_roll_mean_interval():
    rng = random.Random(1)
    waits, w = [], 0
    while len(waits) < 3000:
        w += 5
        if should_speak(DEFAULTS, rng):
            waits.append(w); w = 0
    mean = sum(waits) / len(waits)
    assert 30 <= mean <= 60


def test_game_activity_stable_within_slot_and_changes():
    assert game_activity(NOW) == game_activity(NOW + 60)
    seen = {game_activity(NOW + i * 20 * 60) for i in range(50)}
    assert len(seen) > 5 and seen <= set(GAME_ACTIVITIES)
