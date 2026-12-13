# Тихон: сервер и интерфейс в одном образе.
# Сборка: docker compose build   (с поиском по старой переписке: EMBEDDINGS=1, образ станет на несколько ГБ больше)
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /bin/uv

ENV UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

ARG EMBEDDINGS=0
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev $( [ "$EMBEDDINGS" = "1" ] && echo "--extra embeddings" ) \
    && rm -rf /root/.cache

COPY backend ./backend
COPY character_texts ./character_texts
COPY frontend ./frontend

RUN useradd --create-home --uid 1000 tikhon && mkdir -p /app/data && chown tikhon /app/data
USER tikhon

# Внутри контейнера слушаем все интерфейсы; наружу порт открывает docker-compose.yml.
ENV HOST=0.0.0.0 \
    PORT=8000 \
    DB_PATH=/app/data/tikhon.db \
    HF_HOME=/app/data/hf-cache
EXPOSE 8000
VOLUME /app/data

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"

CMD ["python", "-m", "backend"]
