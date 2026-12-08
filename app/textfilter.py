"""Проверка и чистка ответа модели кодом (DESIGN 2.7 шаг 6).

- ремарки в скобках и звёздочках убираем: «(вздыхает)», «*смотрит в окно*»;
- ссылки из текста модели убираем: ссылку подставляет только код из новостей;
- повторное «ну здравствуй» в начале, если разговор уже идёт, убираем;
- длина: не больше N целых предложений.
Потоковая версия режет текст на предложения по мере генерации, поэтому то,
что видит зритель, совпадает с тем, что сохраняется.
"""
from __future__ import annotations

import re
from typing import Iterable, Iterator

MAX_SENTENCES = {"short": 1, "medium": 3, "long": 5}

_PAREN = re.compile(r"\s*\([^()]{0,120}\)")
_STARS = re.compile(r"\s*\*[^*]{1,120}\*")
_URL = re.compile(r"(https?://\S+|www\.\S+)", re.I)
_SPEAKER = re.compile(r"^\s*(тихон|tikhon)\s*:\s*", re.I)
_GREETING = re.compile(r"^\s*(ну\s*,?\s*)?(здравствуй(те)?|привет(ствую)?|здорово|добр(ый|ое|ой)\s+(день|вечер|утро|ночи))"
                       r"(\s*,?\s*(голубчик|милок|дружок|друг))?\s*[,!.…]*\s*", re.I)
_SENT_END = re.compile(r"(?<=[.!?…])[»\")]*\s+")


def clean_sentence(s: str, *, strip_greeting: bool = False) -> str:
    s = _SPEAKER.sub("", s)
    s = _PAREN.sub("", s)
    s = _STARS.sub("", s)
    s = _URL.sub("", s)
    s = s.replace("**", "").replace("#", "")
    if strip_greeting:
        s = _GREETING.sub("", s)
    s = re.sub(r"\s{2,}", " ", s).strip(" \t\n-–—")
    if s and s[0].islower() and strip_greeting:
        s = s[0].upper() + s[1:]
    # предложение из одних знаков препинания не нужно
    return s if re.search(r"\w", s) else ""


def split_sentences(text: str) -> list[str]:
    return [p.strip() for p in _SENT_END.split(text.strip()) if p.strip()]


def clean_text(text: str, length: str = "medium", strip_greeting: bool = False) -> str:
    return "".join(stream_sentences([text], length, strip_greeting)).strip()


def stream_sentences(chunks: Iterable[str], length: str = "medium",
                     strip_greeting: bool = False) -> Iterator[str]:
    """Принимает куски текста от модели, отдаёт очищенные целые предложения (с пробелом)."""
    limit = MAX_SENTENCES.get(length, 3)
    buf = ""
    emitted = 0
    first = True

    def emit(raw: str):
        nonlocal emitted, first
        s = clean_sentence(raw, strip_greeting=strip_greeting and first)
        if s:
            first = False
            emitted += 1
            return ("" if emitted == 1 else " ") + s
        return None

    for chunk in chunks:
        buf += chunk
        parts = _SENT_END.split(buf)
        if len(parts) < 2:
            continue
        *done, buf = parts
        for raw in done:
            if emitted >= limit:
                return
            out = emit(raw)
            if out:
                yield out
        if emitted >= limit:
            return
    if buf.strip() and emitted < limit:
        out = emit(buf)
        if out:
            # незаконченное предложение без точки оставляем как есть, если оно не обрублено
            yield out
