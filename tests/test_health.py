from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def make(tmp_path):
    s = Settings(db_path=tmp_path / "t.db", embeddings_enabled=False, news_enabled=False)
    return TestClient(create_app(s))


def test_health(tmp_path):
    r = make(tmp_path).get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_index_served(tmp_path):
    r = make(tmp_path).get("/")
    assert r.status_code == 200
    assert "<html" in r.text
