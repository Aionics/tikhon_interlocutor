"""FastAPI-приложение: API стрима и раздача интерфейса (PLAN T12).

Учётки: список, создать (или войти по нику), открыть. Чат: приветствие,
сообщение, реплика при молчании — потоком SSE (события status/token/done/error).
«О стриме»: состояние Тихона и зрителя, сброс настроек общения, удаление факта.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Iterator

from fastapi import FastAPI, HTTPException
from fastapi.responses import Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.clock import Clock, human_now
from backend.settings import ROOT, Settings, get_settings
from backend.storage.database import Database
from backend.dialogue.conversation import Tikhon
from backend.external_services.language_model import LLMClient
from backend.viewer_memory.memory import Embedder, Memory
from backend.character.mood import pose
from backend.external_services.moscow_news import NewsService
from backend.character.idle_topics import game_activity

log = logging.getLogger(__name__)


class NewViewer(BaseModel):
    nickname: str = Field(min_length=1, max_length=32)


class ChatIn(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


def sse(events: Iterator[dict]) -> StreamingResponse:
    def gen():
        try:
            for ev in events:
                yield f"event: {ev['type']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
        except Exception as exc:  # не оставляем клиента без ответа
            log.exception("stream failed")
            yield f"event: error\ndata: {json.dumps({'type': 'error', 'text': 'Стрим лагает… напиши ещё раз чуть позже.'}, ensure_ascii=False)}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _row(r) -> dict:
    return dict(r) if r is not None else None


def create_app(settings: Settings | None = None, tikhon: Tikhon | None = None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(title="Тихон стримит")

    if tikhon is None:
        settings.db_path.parent.mkdir(parents=True, exist_ok=True)
        db = Database(str(settings.db_path))
        clock = Clock()
        embedder = Embedder(settings.embeddings_model, settings.embeddings_enabled)
        tikhon = Tikhon(db, LLMClient(settings), clock=clock, memory=Memory(db, embedder, clock),
                        news=NewsService(db, int(settings.news_refresh_minutes), settings.news_enabled))
        # модель эмбеддингов и новости грузим заранее в фоне, чтобы не ждать на первом сообщении
        threading.Thread(target=lambda: (embedder.available, tikhon.news.refresh()), daemon=True).start()
    app.state.tikhon = tikhon
    db = tikhon.db

    def viewer_or_404(viewer_id: int):
        v = db.get_viewer(viewer_id)
        if v is None:
            raise HTTPException(404, "нет такого зрителя")
        return v

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.get("/api/viewers")
    def viewers() -> list[dict]:
        return [_row(v) for v in db.list_viewers()]

    @app.post("/api/viewers")
    def create_viewer(body: NewViewer) -> dict:
        nick = body.nickname.strip()
        if not nick:
            raise HTTPException(422, "пустой ник")
        existing = next((v for v in db.list_viewers() if v["nickname"].lower() == nick.lower()), None)
        if existing is not None:   # вход под прежней учёткой
            return {**_row(existing), "created": False}
        vid = db.create_viewer(nick)
        return {**_row(db.get_viewer(vid)), "created": True}

    @app.get("/api/viewers/{viewer_id}")
    def get_viewer(viewer_id: int) -> dict:
        return _row(viewer_or_404(viewer_id))

    @app.get("/api/viewers/{viewer_id}/messages")
    def messages(viewer_id: int, limit: int = 50) -> list[dict]:
        viewer_or_404(viewer_id)
        out = []
        for r in db.recent_messages(viewer_id, max(1, min(limit, 200))):
            m = _row(r)
            if m.get("news_id"):
                n = db.get_news(m["news_id"])
                m["news"] = {"source": n["source"], "title": n["title"], "link": n["link"],
                             "published_at": n["published_at"], "sample": bool(n["is_sample"])} if n else None
            out.append(m)
        return out

    @app.post("/api/viewers/{viewer_id}/greet")
    def greet(viewer_id: int):
        viewer_or_404(viewer_id)
        return sse(tikhon.greet(viewer_id))

    @app.post("/api/viewers/{viewer_id}/messages")
    def send(viewer_id: int, body: ChatIn):
        viewer_or_404(viewer_id)
        if not body.text.strip():
            raise HTTPException(422, "пустое сообщение")
        return sse(tikhon.reply(viewer_id, body.text))

    @app.post("/api/viewers/{viewer_id}/idle")
    def idle(viewer_id: int, force: bool = False):
        viewer_or_404(viewer_id)
        gen = tikhon.idle(viewer_id, force=force)
        if gen is None:
            return Response(status_code=204)
        return sse(gen)

    @app.get("/api/viewers/{viewer_id}/state")
    def state(viewer_id: int) -> dict:
        viewer_or_404(viewer_id)
        return tikhon.state(viewer_id)

    @app.post("/api/viewers/{viewer_id}/reset")
    def reset(viewer_id: int) -> dict:
        viewer_or_404(viewer_id)
        return {"adaptation": tikhon.adaptation.reset(viewer_id)}

    @app.delete("/api/viewers/{viewer_id}/facts/{fact_id}")
    def delete_fact(viewer_id: int, fact_id: int) -> dict:
        viewer_or_404(viewer_id)
        if not tikhon.memory.delete_fact(viewer_id, fact_id):
            raise HTTPException(404, "нет такого факта")
        return {"deleted": fact_id}

    @app.get("/api/scene")
    def scene() -> dict:
        """Общее состояние кадра: время, поза, что в игре."""
        now = tikhon.clock.now()
        m = tikhon.mood.current()
        return {"now": now, "now_text": human_now(tikhon.clock.local()), "pose": pose(m),
                "energy": round(m.energy, 3), "valence": round(m.valence, 3),
                "game": game_activity(now), "server_time": time.time(),
                "away_seconds": round(tikhon.away_left())}

    @app.middleware("http")
    async def no_stale_frontend(request, call_next):
        # браузер перепроверяет js/css/html при каждой загрузке: после правок не нужен Ctrl+F5
        resp = await call_next(request)
        if request.url.path == "/" or request.url.path.endswith((".js", ".css", ".html", ".png", ".jpg", ".jpeg")):
            resp.headers["Cache-Control"] = "no-cache"
        return resp

    frontend = ROOT / "frontend"
    if frontend.is_dir():
        app.mount("/", StaticFiles(directory=frontend, html=True), name="frontend")
    return app


def __getattr__(name: str):
    # uvicorn backend.web_api.routes:app — приложение создаётся лениво, чтобы тесты не трогали настоящую базу
    if name == "app":
        global app
        app = create_app()
        return app
    raise AttributeError(name)
