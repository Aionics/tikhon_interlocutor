"""Клиент модели: любой OpenAI-совместимый сервер (Ollama, Groq, OpenRouter ...).

- «Размышления» отключаются полем reasoning_effort (для Ollama + Gemma 4 — "none"), оно идёт в extra_body.
- Basic auth (nginx перед Ollama) передаётся заголовком Authorization и перекрывает Bearer-ключ.
- Автоповтор: 1–2 раза с паузой. Для стриминга повтор возможен только до первого токена.
"""
from __future__ import annotations

import base64
import logging
import time
from typing import Any, Iterator
from urllib.parse import urlsplit, urlunsplit

import httpx
import openai

from backend.settings import Settings

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    """Модель недоступна или вернула ошибку после всех повторов."""


class RateLimited(LLMError):
    """Упёрлись в лимит провайдера (429). Повтор сразу бесполезен, ждать retry_after секунд."""

    def __init__(self, msg: str, retry_after: float):
        super().__init__(msg)
        self.retry_after = retry_after


def _retry_after(e: Exception) -> float:
    try:
        v = float(e.response.headers.get("retry-after"))   # type: ignore[attr-defined]
    except Exception:
        v = 30.0
    return max(10.0, min(120.0, v))


def split_basic_auth(url: str) -> tuple[str, str, str]:
    """https://user:pass@host/v1 -> ("https://host/v1", "user", "pass"). Без логина в адресе — пустые строки."""
    p = urlsplit(url.strip())
    if not p.username:
        return url.strip(), "", ""
    host = p.hostname or ""
    if p.port:
        host += f":{p.port}"
    return urlunsplit((p.scheme, host, p.path, p.query, p.fragment)), p.username, p.password or ""


# Ошибки, которые повтором не исправить (неверный ключ, плохой запрос).
_NO_RETRY = (openai.AuthenticationError, openai.PermissionDeniedError, openai.BadRequestError,
             openai.NotFoundError)


class LLMClient:
    def __init__(self, settings: Settings, http_client: httpx.Client | None = None,
                 retries: int = 2, backoff: float = 1.5):
        self.timeout = settings.llm_timeout
        self.retries = retries
        self.backoff = backoff
        self._http_client = http_client
        self.configure(settings.llm_base_url, settings.llm_model, settings.llm_api_key,
                       settings.llm_reasoning_effort, settings.llm_basic_user, settings.llm_basic_password)

    def configure(self, base_url: str, model: str, api_key: str = "", reasoning_effort: str = "",
                  basic_user: str = "", basic_password: str = "") -> None:
        """Переключить модель на лету: следующий запрос пойдёт уже на новый адрес."""
        headers: dict[str, str] = {}
        if basic_user:
            token = base64.b64encode(f"{basic_user}:{basic_password}".encode()).decode()
            headers["Authorization"] = f"Basic {token}"
        self.base_url = base_url
        self.model = model
        self.reasoning_effort = reasoning_effort
        self._client = openai.OpenAI(
            base_url=base_url,
            api_key=api_key or "none",
            timeout=self.timeout,
            max_retries=0,
            default_headers=headers or None,
            http_client=self._http_client,
        )

    def _kwargs(self, messages: list[dict], max_tokens: int, temperature: float, json_mode: bool) -> dict[str, Any]:
        if self.reasoning_effort and self.reasoning_effort != "none":
            max_tokens += 400   # модели с размышлениями (gpt-oss) тратят часть лимита на мысли
        kw: dict[str, Any] = dict(model=self.model, messages=messages, max_tokens=max_tokens, temperature=temperature)
        if self.reasoning_effort:
            kw["extra_body"] = {"reasoning_effort": self.reasoning_effort}
        if json_mode:
            kw["response_format"] = {"type": "json_object"}
        return kw

    def _sleep(self, attempt: int) -> None:
        if self.backoff:
            time.sleep(self.backoff * (attempt + 1))

    def chat(self, messages: list[dict], max_tokens: int = 300, temperature: float = 0.8,
             json_mode: bool = False) -> str:
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                r = self._client.chat.completions.create(**self._kwargs(messages, max_tokens, temperature, json_mode))
                return (r.choices[0].message.content or "").strip()
            except Exception as e:  # сеть, таймаут, 5xx, 401 ...
                last = e
                log.warning("Модель не ответила (попытка %d): %s", attempt + 1, e)
                if isinstance(e, openai.RateLimitError):
                    raise RateLimited(f"Лимит модели: {e}", _retry_after(e)) from e
                if isinstance(e, _NO_RETRY):
                    break
                if attempt < self.retries:
                    self._sleep(attempt)
        raise LLMError(f"Модель недоступна: {last}") from last

    def stream(self, messages: list[dict], max_tokens: int = 300, temperature: float = 0.8) -> Iterator[str]:
        """Отдаёт куски текста по мере генерации."""
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            got_any = False
            try:
                s = self._client.chat.completions.create(
                    stream=True, **self._kwargs(messages, max_tokens, temperature, False)
                )
                for chunk in s:
                    if not chunk.choices:
                        continue
                    piece = chunk.choices[0].delta.content or ""
                    if piece:
                        got_any = True
                        yield piece
                return
            except Exception as e:
                last = e
                log.warning("Стрим модели оборвался (попытка %d): %s", attempt + 1, e)
                if isinstance(e, openai.RateLimitError) and not got_any:
                    raise RateLimited(f"Лимит модели: {e}", _retry_after(e)) from e
                if got_any:  # часть ответа уже ушла зрителю — повтор дал бы дубль
                    raise LLMError(f"Ответ модели оборвался: {e}") from e
                if isinstance(e, _NO_RETRY):
                    break
                if attempt < self.retries:
                    self._sleep(attempt)
        raise LLMError(f"Модель недоступна: {last}") from last
