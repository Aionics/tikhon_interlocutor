"""Запуск: uv run python -m backend"""
import uvicorn

from backend.settings import Settings
from backend.web_api.routes import create_app

if __name__ == "__main__":
    settings = Settings()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port)
