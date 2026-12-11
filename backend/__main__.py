"""Запуск: uv run python -m backend"""
import uvicorn

from backend.settings import get_settings

if __name__ == "__main__":
    s = get_settings()
    uvicorn.run("backend.web_api.routes:app", host=s.host, port=s.port, reload=False)
