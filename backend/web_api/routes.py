"""Веб-API стрима и раздача интерфейса (frontend/).

Учётки: список, создать (или войти по нику), открыть. Чат: приветствие, сообщение,
реплика при молчании — потоком SSE (события status / token / done / error / away).
Кадр стрима и вкладка «О стриме»: stream_state.py. Сброс настроек общения, удаление факта.
"""
from __future__ import annotations

import json
import logging
from typing import Iterator

from fastapi import FastAPI, HTTPException
from fastapi.responses import Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.assembly import build_conversation, warm_up_in_background
from backend.character_texts import SERVICE_MESSAGES
from backend.dialogue.conversation import Conversation
from backend.external_services.moscow_news import news_card
from backend.settings import ROOT, Settings
from backend.web_api.stream_state import about_stream, scene

log = logging.getLogger(__name__)

FRONTEND = ROOT / "frontend"


class NewViewer(BaseModel):
    nickname: str = Field(min_length=1, max_length=32)


class ChatIn(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


def sse(events: Iterator[dict]) -> StreamingResponse:
    def event(ev: dict) -> str:
        return f"event: {ev['type']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"

    def gen():
        try:
            for ev in events:
                yield event(ev)
        except Exception:  # не оставляем клиента без ответа
            log.exception("stream failed")
            yield event({"type": "error", "text": SERVICE_MESSAGES["stream_failed"]})
    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def create_app(settings: Settings | None = None, conversation: Conversation | None = None) -> FastAPI:
    if conversation is None:
        conversation = build_conversation(settings or Settings())
        warm_up_in_background(conversation)
    conv = conversation
    db = conv.db
    app = FastAPI(title="Тихон стримит")
    app.state.conversation = conv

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
        return [dict(v) for v in db.list_viewers()]

    @app.post("/api/viewers")
    def create_viewer(body: NewViewer) -> dict:
        nick = body.nickname.strip()
        if not nick:
            raise HTTPException(422, "пустой ник")
        existing = next((v for v in db.list_viewers() if v["nickname"].lower() == nick.lower()), None)
        if existing is not None:   # вход под прежней учёткой
            return {**dict(existing), "created": False}
        vid = db.create_viewer(nick)
        return {**dict(db.get_viewer(vid)), "created": True}

    @app.get("/api/viewers/{viewer_id}")
    def get_viewer(viewer_id: int) -> dict:
        return dict(viewer_or_404(viewer_id))

    @app.get("/api/viewers/{viewer_id}/messages")
    def messages(viewer_id: int, limit: int = 50) -> list[dict]:
        viewer_or_404(viewer_id)
        out = []
        for r in db.recent_messages(viewer_id, max(1, min(limit, 200))):
            m = dict(r)
            if m.get("news_id"):
                n = db.get_news(m["news_id"])
                m["news"] = news_card(dict(n)) if n else None
            out.append(m)
        return out

    @app.post("/api/viewers/{viewer_id}/greet")
    def greet(viewer_id: int):
        viewer_or_404(viewer_id)
        return sse(conv.greet(viewer_id))

    @app.post("/api/viewers/{viewer_id}/messages")
    def send(viewer_id: int, body: ChatIn):
        viewer_or_404(viewer_id)
        if not body.text.strip():
            raise HTTPException(422, "пустое сообщение")
        return sse(conv.reply(viewer_id, body.text))

    @app.post("/api/viewers/{viewer_id}/idle")
    def idle(viewer_id: int, force: bool = False):
        viewer_or_404(viewer_id)
        gen = conv.idle(viewer_id, force=force)
        if gen is None:
            return Response(status_code=204)
        return sse(gen)

    @app.get("/api/viewers/{viewer_id}/state")
    def state(viewer_id: int) -> dict:
        viewer_or_404(viewer_id)
        return about_stream(conv, viewer_id)

    @app.post("/api/viewers/{viewer_id}/reset")
    def reset(viewer_id: int) -> dict:
        viewer_or_404(viewer_id)
        return {"adaptation": conv.adaptation.reset(viewer_id)}

    @app.delete("/api/viewers/{viewer_id}/facts/{fact_id}")
    def delete_fact(viewer_id: int, fact_id: int) -> dict:
        viewer_or_404(viewer_id)
        if not conv.memory.delete_fact(viewer_id, fact_id):
            raise HTTPException(404, "нет такого факта")
        return {"deleted": fact_id}

    @app.get("/api/scene")
    def scene_state() -> dict:
        return scene(conv)

    @app.middleware("http")
    async def no_stale_frontend(request, call_next):
        # браузер перепроверяет файлы интерфейса при каждой загрузке: после правок не нужен Ctrl+F5
        resp = await call_next(request)
        if request.url.path == "/" or request.url.path.endswith((".js", ".css", ".html", ".png", ".jpg", ".jpeg", ".json")):
            resp.headers["Cache-Control"] = "no-cache"
        return resp

    if FRONTEND.is_dir():
        app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="frontend")
    return app
