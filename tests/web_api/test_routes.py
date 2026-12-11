import json
import random

from fastapi.testclient import TestClient

from backend.clock import FakeClock
from backend.settings import Settings
from backend.storage.database import Database
from backend.dialogue.conversation import Tikhon
from backend.web_api.routes import create_app
from tests.dialogue.test_conversation import NOON, FakeLLM


def setup(tmp_path, **kw):
    db = Database(str(tmp_path / "t.db"))
    llm = FakeLLM(**kw)
    t = Tikhon(db, llm, clock=FakeClock(NOON), rng=random.Random(1))
    app = create_app(Settings(db_path=tmp_path / "t.db", embeddings_enabled=False, news_enabled=False), tikhon=t)
    return TestClient(app), db, llm, t


def events(resp):
    assert resp.headers["content-type"].startswith("text/event-stream")
    out = []
    for block in resp.text.strip().split("\n\n"):
        lines = dict(l.split(": ", 1) for l in block.splitlines())
        ev = json.loads(lines["data"])
        assert lines["event"] == ev["type"]
        out.append(ev)
    return out


def test_viewers_create_list_login(tmp_path):
    c, db, llm, t = setup(tmp_path)
    a = c.post("/api/viewers", json={"nickname": "Вася"}).json()
    assert a["created"] is True
    again = c.post("/api/viewers", json={"nickname": "вася"}).json()
    assert again["id"] == a["id"] and again["created"] is False
    c.post("/api/viewers", json={"nickname": "Петя"})
    assert {v["nickname"] for v in c.get("/api/viewers").json()} == {"Вася", "Петя"}
    assert c.post("/api/viewers", json={"nickname": ""}).status_code == 422
    assert c.get("/api/viewers/999").status_code == 404


def test_greet_and_message_sse(tmp_path):
    c, db, llm, t = setup(tmp_path, analysis={"facts": ["у зрителя есть кошка"]})
    vid = c.post("/api/viewers", json={"nickname": "Вася"}).json()["id"]
    g = events(c.post(f"/api/viewers/{vid}/greet"))
    assert g[0]["type"] == "status" and g[-1]["type"] == "done"
    m = events(c.post(f"/api/viewers/{vid}/messages", json={"text": "у меня кошка"}))
    types = [e["type"] for e in m]
    assert types[0] == "status" and "token" in types and types[-1] == "done"
    hist = c.get(f"/api/viewers/{vid}/messages").json()
    assert [h["role"] for h in hist] == ["tikhon", "viewer", "tikhon"]
    assert c.post(f"/api/viewers/{vid}/messages", json={"text": ""}).status_code == 422


def test_error_event_on_model_failure(tmp_path):
    c, db, llm, t = setup(tmp_path, fail_stream=True)
    vid = c.post("/api/viewers", json={"nickname": "Вася"}).json()["id"]
    ev = events(c.post(f"/api/viewers/{vid}/messages", json={"text": "ау"}))
    assert ev[-1]["type"] == "error"
    hist = c.get(f"/api/viewers/{vid}/messages").json()
    assert hist[0]["status"] == "undelivered" and hist[-1]["role"] == "service"


def test_idle_204_or_stream(tmp_path):
    c, db, llm, t = setup(tmp_path)
    vid = c.post("/api/viewers", json={"nickname": "Вася"}).json()["id"]
    t.last_activity[vid] = t.clock.now()
    codes = set()
    for _ in range(40):
        r = c.post(f"/api/viewers/{vid}/idle")
        codes.add(r.status_code)
    assert codes == {200, 204}
    ev = events(c.post(f"/api/viewers/{vid}/idle?force=true"))
    assert ev[-1]["type"] == "done"


def test_state_reset_and_fact_delete_isolated(tmp_path):
    c, db, llm, t = setup(tmp_path, analysis={"facts": ["у зрителя есть собака"], "signals": ["shorter"]})
    a = c.post("/api/viewers", json={"nickname": "Вася"}).json()["id"]
    b = c.post("/api/viewers", json={"nickname": "Петя"}).json()["id"]
    events(c.post(f"/api/viewers/{a}/messages", json={"text": "у меня собака, отвечай короче"}))
    sa, sb = c.get(f"/api/viewers/{a}/state").json(), c.get(f"/api/viewers/{b}/state").json()
    assert sa["facts"] and not sb["facts"]
    assert sa["adaptation"] != sb["adaptation"] and sa["adaptation_log"]
    assert {"mood", "chronicle", "plots", "news_status"} <= set(sa)
    r = c.post(f"/api/viewers/{a}/reset").json()
    assert r["adaptation"] == sb["adaptation"]
    assert c.get(f"/api/viewers/{a}/state").json()["facts"]            # память осталась
    fid = sa["facts"][0]["id"]
    assert c.delete(f"/api/viewers/{b}/facts/{fid}").status_code == 404  # чужой факт
    assert c.delete(f"/api/viewers/{a}/facts/{fid}").status_code == 200
    assert c.get(f"/api/viewers/{a}/state").json()["facts"] == []


def test_scene(tmp_path):
    c, *_ = setup(tmp_path)
    s = c.get("/api/scene").json()
    assert s["pose"] in {"normal", "happy", "gloomy", "sleepy"} and s["game"] and "Москв" in s["now_text"]
