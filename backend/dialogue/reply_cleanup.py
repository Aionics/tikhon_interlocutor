"""Проверка и чистка ответа модели кодом (DESIGN 2.7 шаг 6).

- ремарки в скобках и звёздочках убираем: «(вздыхает)», «*смотрит в окно*»;
- ссылки из текста модели убираем: ссылку подставляет только код из новостей;
- повторное «ну здравствуй» в начале, если разговор уже идёт, убираем;
- фразы ассистента и (если о домовом не спрашивали) фразы, выдающие тайну, выкидываем целиком;
- длина: не больше max_sentences целых предложений (reply_instructions.toml).
Текст режется на предложения по мере генерации. Каждое предложение уходит в браузер
отдельным событием и там становится отдельным сообщением, поэтому то, что видит зритель,
совпадает с тем, что сохраняется, а браузеру не нужно резать текст самому.
"""
from __future__ import annotations

import re
from typing import Iterable, Iterator

_PAREN = re.compile(r"\s*(\([^()]{0,160}\)|\[[^\[\]]{0,160}\])")
_STARS = re.compile(r"\s*(\*[^*]{1,120}\*|(?<!\w)_[^_]{1,120}_(?!\w))")
_MDLINK = re.compile(r"\[([^\]]{1,80})\]\([^)]*\)")
_URL = re.compile(r"(https?://\S+|www\.\S+|\b[\w-]+\.(ru|рф|com|org|net|me|io|su|info|tv)\b(/[^\s,;!?)]*)?)", re.I)
_SPEAKER = re.compile(r"^\s*(тихон|tikhon)\s*:\s*", re.I)
_GREETING = re.compile(r"^\s*((ну|да|ох|ах|эх|ой)\s*,?\s*)?(здравствуй(те)?|привет(ствую)?|добр(ый|ое|ой)\s+(день|вечер|утро|ночи))"
                       r"(\s*,?\s*(голубчик|милок|дружок|друг))?\s*[,!.…]*\s*", re.I)
_BOUNDARY = re.compile(r"[.!?…]+[»\"')\]]*\s+")
ABBREV = {"т.е", "т.д", "т.п", "т.к", "т.н", "напр", "ул", "д", "г", "гг", "им", "др", "пр", "см", "стр",
          "руб", "коп", "тыс", "млн", "млрд", "ок", "проф", "акад", "св", "кв", "пос", "обл", "р", "мин", "сек"}


def _is_boundary(text: str, m: re.Match) -> bool:
    """Конец предложения, если дальше заглавная/цифра/кавычка и перед точкой не сокращение."""
    nxt = text[m.end():m.end() + 1]
    if not nxt:          # что дальше, ещё не пришло: решим, когда придёт
        return False
    punct = m.group(0).strip()
    if not (nxt.isupper() or nxt.isdigit() or nxt in "«\"—–-("):
        return False
    if punct.startswith(".") and not punct.startswith("..."):
        word = re.search(r"([\w.]+)$", text[:m.start()])
        raw = word.group(1) if word else ""
        w = raw.lower()
        # одиночная заглавная — инициал («А. С. Пушкин»); «я.», «и.» — обычные слова в конце фразы
        if w in ABBREV or (len(raw) == 1 and raw.isupper()) or re.fullmatch(r"\d+", w) and len(w) <= 2 and nxt.isdigit():
            return False
    return True


def _split(text: str) -> tuple[list[str], str]:
    """Целые предложения и хвост, который ещё может дописаться."""
    out, start = [], 0
    for m in _BOUNDARY.finditer(text):
        if _is_boundary(text, m):
            out.append(text[start:m.end()].strip())
            start = m.end()
    return out, text[start:]


SECRET_RE = re.compile(r"домов|нечист|колдов|волшебств|маги[яюи]|чар[ыа]", re.I)

_ASSISTANT = re.compile(
    r"если[^.!?]{0,25}понадоб|если[^.!?]{0,15}нужно,? пиши|дай(те)? (мне )?знать|помогу,? чем смогу"
    r"|советую (заглянуть|обратиться|посмотреть)"
    r"|\bобращайся\b|^удач(и|ной|ного)\b[^.!?]{0,30}[.!?]*$|надеюсь, тебе (понравится|будет интересно)"
    r"|спасибо, что (поделил|рассказал)", re.I)


def clean_sentence(s: str, *, strip_greeting: bool = False) -> str:
    s = _SPEAKER.sub("", s)
    s = _MDLINK.sub(r"\1", s)
    for _ in range(4):           # вложенные скобки снимаем по слоям
        new = _PAREN.sub("", s)
        if new == s:
            break
        s = new
    s = _STARS.sub("", s)
    s = _URL.sub("", s)
    s = re.sub(r"\s+([,.!?…:;])", r"\1", s)
    s = s.replace("**", "").replace("#", "")
    if strip_greeting:
        s = _GREETING.sub("", s)
    s = re.sub(r"\s{2,}", " ", s).strip(" \t\n-–—")
    if s and s[0].islower() and strip_greeting:
        s = s[0].upper() + s[1:]
    # фразы ассистента Тихону не свойственны: такое предложение выкидываем целиком
    if _ASSISTANT.search(s):
        return ""
    # предложение из одних знаков препинания не нужно
    return s if re.search(r"\w", s) else ""


def stream_sentences(chunks: Iterable[str], max_sentences: int = 2,
                     strip_greeting: bool = False, keep_secret: bool = False) -> Iterator[str]:
    """Принимает куски текста от модели, отдаёт очищенные целые предложения (второе и дальше — с пробелом)."""
    limit = max_sentences
    buf = ""
    emitted = 0
    first = True

    def emit(raw: str):
        nonlocal emitted, first
        s = clean_sentence(raw, strip_greeting=strip_greeting and first)
        if s and keep_secret and SECRET_RE.search(s):
            s = ""     # о домовом не спрашивали: фразу, где он себя выдал, зритель не увидит
        if s:
            first = False
            emitted += 1
            return ("" if emitted == 1 else " ") + s
        return None

    for chunk in chunks:
        buf += chunk
        done, buf = _split(buf)
        # граница на самом конце буфера ещё не ясна (может прийти «т.е.» или строчная буква)
        for raw in done:
            if emitted >= limit:
                return
            out = emit(raw)
            if out:
                yield out
        if emitted >= limit:
            return
    tail = buf.strip()
    # хвост без знака конца обрублен лимитом токенов: если что-то уже сказано, его не показываем
    if tail and emitted < limit and (emitted == 0 or tail[-1] in ".!?…»\""):
        out = emit(buf)
        if out:
            # незаконченное предложение без точки оставляем как есть, если оно не обрублено
            yield out
