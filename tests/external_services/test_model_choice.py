import json

import httpx
from fastapi.testclient import TestClient

from backend.clock import FakeClock
from backend.dialogue.conversation import Conversation
from backend.external_services.language_model import LLMClient, split_basic_auth
from backend.external_services.model_choice import ModelChoice
from backend.settings import Settings
from backend.storage.database import Database
from backend.web_api.routes import create_app
from tests.fakes import NOON

ENV = dict(llm_base_url="http://env-host/v1", llm_api_key="", llm_model="env-model", llm_basic_user="",
           llm_basic_password="", llm_timeout=5.0, llm_reasoning_effort="none",
           embeddings_enabled=False, news_enabled=False)


def _completion(text):
    return {"id": "x", "object": "chat.completion", "created": 0, "model": "m",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}]}


def setup(tmp_path):
    seen = []

    def handler(req):
        seen.append({"url": str(req.url), "auth": req.headers.get("authorization"), **json.loads(req.content)})
        return httpx.Response(200, json=_completion("ok"))

    settings = Settings(db_path=tmp_path / "t.db", **ENV)
    db = Database(str(tmp_path / "t.db"), clock=FakeClock(NOON))
    llm = LLMClient(settings, http_client=httpx.Client(transport=httpx.MockTransport(handler)), backoff=0)
    app = create_app(settings, conversation=Conversation(db, llm))
    return TestClient(app), llm, seen, settings, db


def test_split_basic_auth():
    assert split_basic_auth("https://u:p@host:8443/v1") == ("https://host:8443/v1", "u", "p")
    assert split_basic_auth("http://host/v1") == ("http://host/v1", "", "")


def test_env_model_is_listed_and_cannot_be_deleted(tmp_path):
    c, *_ = setup(tmp_path)
    models = c.get("/api/models").json()
    assert models == [{"id": 0, "base_url": "http://env-host/v1", "model": "env-model", "has_key": False,
                       "from_env": True, "active": True}]
    assert c.delete("/api/models/0").status_code == 404


def test_add_selects_and_switches_requests_without_leaking_secrets(tmp_path):
    c, llm, seen, *_ = setup(tmp_path)
    models = c.post("/api/models", json={"base_url": "https://u:p@groq.example/v1", "model": "big",
                                         "api_key": "secret-key", "reasoning_effort": ""}).json()
    added = models[1]
    assert added["active"] and added["has_key"] and added["base_url"] == "https://groq.example/v1"
    assert "secret" not in json.dumps(models) and "u:p" not in json.dumps(models)

    llm.chat([{"role": "user", "content": "hi"}])
    assert seen[-1]["url"].startswith("https://groq.example/v1") and seen[-1]["model"] == "big"
    assert seen[-1]["auth"] == "Basic dTpw" and "reasoning_effort" not in seen[-1]

    c.post("/api/models/0/select")
    llm.chat([{"role": "user", "content": "hi"}])
    assert seen[-1]["url"].startswith("http://env-host/v1") and seen[-1]["model"] == "env-model"


def test_choice_survives_restart_and_delete_falls_back_to_env(tmp_path):
    c, llm, seen, settings, db = setup(tmp_path)
    mid = c.post("/api/models", json={"base_url": "http://other/v1", "model": "x"}).json()[1]["id"]
    fresh = LLMClient(settings)
    ModelChoice(db, fresh, settings).apply()
    assert fresh.model == "x" and fresh.base_url == "http://other/v1"
    models = c.delete(f"/api/models/{mid}").json()
    assert [m["id"] for m in models] == [0] and models[0]["active"] and llm.model == "env-model"


def test_bad_address_is_rejected(tmp_path):
    c, *_ = setup(tmp_path)
    assert c.post("/api/models", json={"base_url": "ftp://x", "model": "m"}).status_code == 422
    assert c.post("/api/models/99/select").status_code == 404
