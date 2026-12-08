"""FastAPI-приложение: API стрима и раздача интерфейса."""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .config import ROOT

app = FastAPI(title="Тихон стримит")


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


_web = ROOT / "web"
if _web.is_dir():
    app.mount("/", StaticFiles(directory=_web, html=True), name="web")
