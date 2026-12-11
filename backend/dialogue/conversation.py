"""Конвейер ответа Тихона (DESIGN 2.5, 2.7, 2.8).

Ответ на сообщение:
  1. сообщение зрителя сохраняется в базу (до обращения к модели);
  2. вызов 1, анализ (JSON): факты, открытые темы, тон, сигналы, подхватил ли тему, совет к сюжету;
  3. код обновляет настроение, адаптацию, память, совет;
  4. сборка запроса; 5. вызов 2, ответ потоком;
  6. проверка кодом: ремарки, ссылки, повторное приветствие, длина по целым предложениям;
     пусто — одна перегенерация;
  7. ответ сохраняется. Ссылка на новость добавляется кодом отдельной карточкой.

Приветствие при приходе и реплика при молчании идут без шагов 1–3.
Сбой анализа не мешает ответу. Сбой модели оставляет сообщение зрителя в базе
со статусом undelivered и показывает «стрим лагает».

Все сценарии — генераторы событий для SSE:
  {"type": "status", "state": "reading"|"typing"|"lag"}
  {"type": "token", "text": "..."}
  {"type": "done", "message": {...}}
  {"type": "error", "text": "..."}
"""
from __future__ import annotations

import json
import logging
import random
import re
import threading
from typing import Iterator

from backend.character.style_adaptation import BOUNDS, DEFAULTS, KNOWN_SIGNALS, TOPIC_NAMES, TOPICS, Adaptation, sample_length, style_notes
from backend.clock import Clock, human_datetime, human_elapsed, stream_age
from backend.storage.database import Database
from backend.external_services.language_model import LLMClient, LLMError, RateLimited
from backend.viewer_memory.memory import Memory
from backend.character.mood import MoodEngine, describe, pose
from backend.external_services.moscow_news import NewsService, news_card
from backend.dialogue.prompt_builder import PromptContext, build_messages, length_settings
from backend.character.life_stories import Stories
from backend.dialogue.reply_cleanup import clean_text, stream_sentences
from backend.character.idle_topics import ROLL_SECONDS, choose_topic, should_speak

log = logging.getLogger(__name__)

HISTORY_MESSAGES = 10
MAX_SILENCE_SECONDS = 360        # страховка: не дольше ~6 минут тишины
LONG_ABSENCE_SECONDS = 3 * 86400
LAG_TEXT = "Стрим лагает… переподключаюсь. Напиши ещё раз чуть позже."
AWAY_TEXT = "Тихон ушёл за чаем. Скоро вернётся, напиши ему чуть позже."
TONES = {"thanks": "viewer_thanks", "praise": "viewer_praise", "rude": "viewer_rude",
         "sad": "viewer_sad", "happy": "viewer_happy"}

ANALYSIS_SYSTEM = """Ты анализируешь сообщение зрителя в чате стрима. Стример — Тихон (домовой, играет в Minecraft).
Верни только JSON такого вида:
{"facts": [], "open_topics": [], "closed_topic_ids": [], "tone": "neutral", "signals": [],
 "topic_taken": null, "asks_news": false, "asks_domovoy": "no", "advice": null}
Правила:
- facts: новые устойчивые факты о зрителе, коротко, от третьего лица («у зрителя есть кошка Мурка»). Только то, что он сказал о себе. Уже известные не повторяй. Если представился, пиши «зритель представился Димой». Временное состояние («кот заболел», «устал сегодня») — не факт, а открытая тема.
- open_topics: события и временные состояния из жизни зрителя, о которых стоит спросить потом («спросить, как прошло собеседование в пятницу», «кот болеет — спросить, поправился ли»). Вопросы зрителя к Тихону (про игру, Леру, память, стрим) сюда не пиши никогда.
- closed_topic_ids: id открытых тем, на которые зритель уже ответил.
- tone: одно из neutral, thanks, praise, rude, sad, happy. rude — только оскорбление или явная грубость; вопрос, даже прямой, это neutral. praise — только похвала Тихону.
- signals: явные просьбы зрителя о манере общения, только если он прямо просит. Допустимые значения:
  shorter (короче), longer (подробнее), talk_less (реже заговаривать самому), talk_more (чаще),
  simpler_words (проще, без старинных слов), more_old_words (больше старинных слов),
  less_grumble (меньше ворчать), less_topic:X или more_topic:X, где X одно из game, life, news, memories, ai.
- topic_taken: если перед этим Тихон сам поднял тему — true, если зритель её подхватил, false, если проигнорировал или сменил; иначе null.
- asks_news: true, если зритель в новом сообщении спрашивает про новости или что нового в городе.
- asks_domovoy: "no"; "soft", если зритель спрашивает или намекает, не домовой ли Тихон (не волшебник ли, не нечисть ли); "hard", если требует ответить прямо и честно или настаивает после уклончивого ответа.
signals, asks_news и tone определяй только по новому сообщению зрителя, не по истории.
- advice: если зритель советует Тихону, как поступить в одной из ситуаций ниже, {"plot_id": "...", "option": "..."}; иначе null."""


STYLE_RE = re.compile(r"корот|короч|кратк|покороч|подробн|длинн|прощ|прост|словеч|старин|реже|чаще|молч|больше|меньше|не надо|хватит|давай|хочу|можешь|пожалуйста|не говори|не рассказывай", re.I)
REQUEST_RE = re.compile(r"больше|меньше|не надо|хватит|давай|хочу|не хочу|чаще|реже|поменьше|побольше|не говори|не рассказывай", re.I)
DOMOVOY_RE = re.compile(r"домов|нечист|волшебн|колдун", re.I)
INSIST_RE = re.compile(r"\bчестно\b|\bпрямо\b(?! как)|серь[её]зно|признайся|не ври|скажи как есть|никому не скажу", re.I)
DOMOVOY_SOFT = ("Зритель спрашивает, не домовой ли ты. Не признавайся и не отрицай: уклонись неуверенно, "
                "с шуткой или ворчанием («Да ну тебя… Кто ж его знает, кем я был»). Слово «домовой» о себе не говори.")
DOMOVOY_HARD = ("Зритель прямо и настойчиво спрашивает, домовой ли ты. Признайся коротко и неохотно "
                "(«Ладно. Домовой я. Только никому») и попроси не болтать. Не отрицай.")
NEWS_RE = re.compile(r"новост|что нового|что слышно|в городе|в москве|по москве|слышал", re.I)

# Запасное распознавание явных просьб кодом (если модель их пропустила).
_EXPLICIT_RE = [
    (re.compile(r"(по)?короче\b|\bкратко\b|\bменьше (букв|текста|слов)\b", re.I), "shorter"),
    (re.compile(r"\bподробне[ей]\b|\bразвёрнут|\bразвернут|\bбольше расскаж", re.I), "longer"),
    (re.compile(r"\bпроще\b|без (старинных|старых) слов", re.I), "simpler_words"),
    (re.compile(r"не ворчи|меньше ворч|хватит ворч", re.I), "less_grumble"),
    (re.compile(r"(не надо|хватит|не хочу)\b.{0,20}\bновост", re.I), "less_topic:news"),
    (re.compile(r"(не надо|хватит|не хочу)\b.{0,20}\b(ии|нейросет|искусственн)", re.I), "less_topic:ai"),
    (re.compile(r"(помолчи|не болтай|реже говори|говори реже)", re.I), "talk_less"),
]


def explicit_signals(raw, text: str) -> list[str]:
    """Сигналы из анализа (строки или {"less_topic": "news"}) плюс запасные по тексту, без повторов."""
    out: list[str] = []
    items = raw if isinstance(raw, list) else []
    for it in items:
        if isinstance(it, str):
            out.append(it.strip())
        elif isinstance(it, dict):
            out += [f"{k}:{v}" if v not in (None, True, "") else str(k) for k, v in it.items()]
    for rx, sig in _EXPLICIT_RE:
        if text and rx.search(text):
            out.append(sig)
    seen, res = set(), []
    for s in out:
        if s not in seen and (s in KNOWN_SIGNALS or s == "less_grumble"):
            seen.add(s)
            res.append(s)
    return res


class Tikhon:
    def __init__(self, db: Database, llm: LLMClient, *, clock: Clock | None = None,
                 memory: Memory | None = None, news: NewsService | None = None,
                 rng: random.Random | None = None, embellish_events: bool = False):
        self.db = db
        self.llm = llm
        self.clock = clock or Clock()
        if getattr(db, "clock", None) is None:
            db.clock = self.clock       # одно время для базы и логики
        self.rng = rng or random.Random()
        self.mood = MoodEngine(db, self.clock)
        self.adaptation = Adaptation(db)
        self.memory = memory or Memory(db, None, self.clock)
        self.news = news
        self.stories = Stories(db, self.mood, self.clock, self.rng)
        self.locks: dict[int, threading.Lock] = {}
        self.visits: dict[int, int] = {}
        self.last_activity: dict[int, float] = {}
        self.away_until = 0.0           # упёрлись в лимит модели: Тихон «ушёл за чаем» до этого момента

    def _lock(self, viewer_id: int) -> threading.Lock:
        return self.locks.setdefault(viewer_id, threading.Lock())

    # --- контекст -------------------------------------------------------
    def _history(self, viewer_id: int, exclude_id: int | None = None) -> list[dict]:
        rows = [r for r in self.db.recent_messages(viewer_id, HISTORY_MESSAGES + 1)
                if r["id"] != exclude_id and r["role"] in ("viewer", "tikhon") and r["status"] == "ok"]
        return [{"role": r["role"], "content": r["content"]} for r in rows[-HISTORY_MESSAGES:]]

    def _context(self, viewer_id: int, task: str, length: str, **kw) -> PromptContext:
        viewer = self.db.get_viewer(viewer_id)
        params = self.adaptation.get(viewer_id)
        m = self.mood.current()
        ctx = PromptContext(
            task=task, length=length, viewer_nick=viewer["nickname"] if viewer else "",
            now_text=(f"{human_datetime(self.clock.local())}; ты стримишь уже {stream_age(self.clock.local())} "
                      f"(с весны 2024)"), mood_text=describe(m),
            style_notes=style_notes(params), facts=self.memory.facts_lines(viewer_id),
            open_topics=[t["text"] for t in self.memory.topics(viewer_id)],
            visit_summaries=self.memory.visit_lines(viewer_id),
            chronicle=self.stories.chronicle_lines(limit=6),
        )
        for k, v in kw.items():
            setattr(ctx, k, v)
        return ctx

    def _available_news(self, viewer_id: int) -> list[dict]:
        if self.news is None:
            return []
        try:
            self.news.refresh()
        except Exception as exc:  # новости не критичны
            log.warning("news refresh failed: %s", exc)
        # пример из файла (на случай без сети) модели как реальную новость не отдаём
        return [n for n in self.news.available(viewer_id, limit=3) if not n.get("is_sample")]

    # --- генерация ------------------------------------------------------
    def _generate(self, ctx: PromptContext, strip_greeting: bool) -> Iterator[dict]:
        """Поток ответа с чисткой. Отдаёт события token и в конце {"type": "_text"}."""
        _, max_tokens = length_settings(ctx.length)
        messages = build_messages(ctx)
        parts: list[str] = []
        try:
            keep = not ctx.secret_ok
            for sentence in stream_sentences(self.llm.stream(messages, max_tokens=max_tokens),
                                             ctx.length, strip_greeting, keep):
                parts.append(sentence)
                yield {"type": "token", "text": sentence}
        except LLMError:
            if not parts:
                raise
            log.warning("stream broke after %d sentences, keeping what we have", len(parts))
        text = "".join(parts).strip()
        if not text:  # одна перегенерация
            raw = self.llm.chat(messages, max_tokens=max_tokens, temperature=0.9)
            text = clean_text(raw, ctx.length, strip_greeting, not ctx.secret_ok)
            if text:
                yield {"type": "token", "text": text}
        yield {"type": "_text", "text": text}

    def away_left(self) -> float:
        return max(0.0, self.away_until - self.clock.now())

    def _away(self, viewer_id: int, failed_message_id: int | None, retry_after: float | None = None) -> Iterator[dict]:
        if retry_after:
            self.away_until = max(self.away_until, self.clock.now() + retry_after)
        if failed_message_id is not None:
            self.db.set_message_status(failed_message_id, "undelivered")
        self.db.add_message(viewer_id, "service", AWAY_TEXT, kind="away")
        yield {"type": "away", "text": AWAY_TEXT, "seconds": round(self.away_left()), "message_id": failed_message_id}

    def _speak(self, viewer_id: int, ctx: PromptContext, kind: str, strip_greeting: bool,
               news_item: dict | None = None, failed_message_id: int | None = None) -> Iterator[dict]:
        if self.away_left() > 0:
            yield from self._away(viewer_id, failed_message_id)
            return
        yield {"type": "status", "state": "typing"}
        text = ""
        try:
            for ev in self._generate(ctx, strip_greeting):
                if ev["type"] == "_text":
                    text = ev["text"]
                else:
                    yield ev
        except RateLimited as exc:
            log.warning("rate limited for %.0fs: %s", exc.retry_after, exc)
            yield from self._away(viewer_id, failed_message_id, exc.retry_after)
            return
        except Exception as exc:  # LLMError и всё неожиданное: зритель видит «лаг», сообщение помечено
            log.warning("model failed: %s", exc)
            yield from self._fail(viewer_id, failed_message_id)
            return
        if not text:
            yield from self._fail(viewer_id, failed_message_id)
            return
        news_id = news_item["id"] if news_item else None
        mid = self.db.add_message(viewer_id, "tikhon", text, kind=kind, news_id=news_id)
        self.last_activity[viewer_id] = self.clock.now()
        msg = {"id": mid, "role": "tikhon", "kind": kind, "content": text,
               "news": news_card(news_item) if news_item else None, "pose": pose(self.mood.current())}
        yield {"type": "done", "message": msg}

    def _fail(self, viewer_id: int, failed_message_id: int | None) -> Iterator[dict]:
        yield {"type": "status", "state": "lag"}
        if failed_message_id is not None:
            self.db.set_message_status(failed_message_id, "undelivered")
        self.db.add_message(viewer_id, "service", LAG_TEXT, kind="lag")
        yield {"type": "error", "text": LAG_TEXT, "message_id": failed_message_id}

    # --- сценарии -------------------------------------------------------
    def greet(self, viewer_id: int) -> Iterator[dict]:
        with self._lock(viewer_id):
            prev = self.db.last_visit(viewer_id)
            visit_id = self.db.start_visit(viewer_id)
            self.visits[viewer_id] = visit_id
            self.last_activity[viewer_id] = self.clock.now()
            self.db.touch_viewer(viewer_id, self.clock.now())
            self.memory.summarize_previous_visit(viewer_id, visit_id, self._summarize)
            self.stories.advance()
            now = self.clock.now()
            if prev is None:
                elapsed_text = "Этот зритель у тебя впервые, вы не знакомы."
                since = now - 6 * 3600
                self.mood.apply_signal("viewer_arrived", viewer_id)
            else:
                gap = now - prev["started_at"]
                elapsed_text = f"Этот зритель уже приходил, последний раз {human_elapsed(gap)} назад."
                since = prev["started_at"]
                self.mood.apply_signal("viewer_returned_after_long" if gap > LONG_ABSENCE_SECONDS
                                       else "viewer_arrived", viewer_id)
            ctx = self._context(viewer_id, "greeting", "medium", elapsed_text=elapsed_text,
                                chronicle=self.stories.chronicle_lines(limit=4, since=since),
                                history=self._history(viewer_id)[-4:])
            yield from self._speak(viewer_id, ctx, "greeting", strip_greeting=False)

    def reply(self, viewer_id: int, text: str) -> Iterator[dict]:
        text = text.strip()[:1000]
        with self._lock(viewer_id):
            mid = self.db.add_message(viewer_id, "viewer", text)        # шаг 1: до модели
            self.last_activity[viewer_id] = self.clock.now()
            yield {"type": "status", "state": "reading", "message_id": mid}
            if self.away_left() > 0:                                    # за чаем: модель не дёргаем
                yield from self._away(viewer_id, mid)
                return
            analysis = self._analyze(viewer_id, mid, text)              # шаг 2
            news_item = None
            if analysis is None and explicit_signals(None, text):
                analysis = {}   # анализ упал, но явную просьбу видно и без модели
            if analysis is not None:
                try:
                    self._apply_analysis(viewer_id, mid, analysis, text)  # шаг 3
                except Exception as exc:  # кривой ответ анализа не должен ронять ответ
                    log.warning("applying analysis failed: %s", exc)
                if analysis.get("asks_news") is True and NEWS_RE.search(text):
                    items = self._available_news(viewer_id)
                    news_item = items[0] if items else None
            try:
                self.memory.index_message(mid, text)
            except Exception as exc:  # векторный поиск необязателен
                log.warning("indexing failed: %s", exc)
            recalled = []
            try:
                recalled = self.memory.recall_lines(viewer_id, text, exclude_ids=self._recent_ids(viewer_id))
            except Exception as exc:
                log.warning("recall failed: %s", exc)
            params = self.adaptation.get(viewer_id)
            length = sample_length(params, self.rng)
            if news_item is not None and length == "short":
                length = "medium"       # новость в одно предложение не перескажешь
            ctx = self._context(viewer_id, "reply", length, viewer_message=text,
                                recalled=recalled, news=news_item, history=self._history(viewer_id, exclude_id=mid))
            if (news_item is None and analysis is not None and analysis.get("asks_news") is True
                    and NEWS_RE.search(text)):
                ctx.topic_hint = ("свежих новостей ты сейчас не знаешь. Честно скажи, что ничего не слышал, "
                                  "и не придумывай никаких событий")
            level = self._domovoy_level(viewer_id, text, analysis, mid)
            if level:
                ctx.topic_hint = DOMOVOY_HARD if level == "hard" else DOMOVOY_SOFT
                ctx.secret_ok = True
            yield from self._speak(viewer_id, ctx, "chat", strip_greeting=True, news_item=news_item,
                                   failed_message_id=mid)

    def _domovoy_level(self, viewer_id: int, text: str, analysis: dict | None, mid: int) -> str:
        """Спрашивает ли зритель, не домовой ли Тихон: "", "soft" или "hard" (тогда он признаётся)."""
        said = str((analysis or {}).get("asks_domovoy") or "no").lower()
        by_text = bool(DOMOVOY_RE.search(text))
        if said not in ("soft", "hard") and not by_text:
            return ""
        if said == "hard" or (by_text and INSIST_RE.search(text)):
            return "hard"
        # повторный вопрос после уклончивого ответа — это уже настойчивость
        earlier = [r for r in self.db.recent_messages(viewer_id, 8) if r["role"] == "viewer" and r["id"] != mid]
        if any(DOMOVOY_RE.search(r["content"]) for r in earlier):
            return "hard"
        return "soft"

    def idle(self, viewer_id: int, force: bool = False) -> Iterator[dict] | None:
        """Бросок при молчании. None — Тихон промолчал в этот раз."""
        now = self.clock.now()
        params = dict(self.adaptation.get(viewer_id))
        if pose(self.mood.current()) == "sleepy":
            params["silence_p"] = params["silence_p"] * 0.6        # сонный реже заговаривает
        if viewer_id not in self.last_activity:      # после перезапуска сервера отсчёт с этого момента
            self.last_activity[viewer_id] = now
        silent_for = now - self.last_activity[viewer_id]
        if self.away_left() > 0:
            return None                              # за чаем молчит
        if not force and silent_for < MAX_SILENCE_SECONDS and not should_speak(params, self.rng):
            return None
        return self._idle_speak(viewer_id)

    def _idle_speak(self, viewer_id: int) -> Iterator[dict]:
        with self._lock(viewer_id):
            self.stories.advance()
            params = self.adaptation.get(viewer_id)
            topic = choose_topic(params, self.rng, now=self.clock.now(),
                                 life_lines=self.stories.chronicle_lines(limit=5, since=self.clock.now() - 2 * 86400),
                                 news=self._available_news(viewer_id),
                                 open_topics=self.memory.topics(viewer_id))
            self.db.set_world(f"last_topic:{viewer_id}", topic.kind)
            length = "short" if topic.kind == "game" else sample_length(params, self.rng)
            ctx = self._context(viewer_id, topic.task, length, topic_hint=topic.hint, news=topic.news,
                                history=self._history(viewer_id))
            yield from self._speak(viewer_id, ctx, f"idle_{topic.kind}", strip_greeting=True,
                                   news_item=topic.news)

    # --- анализ ---------------------------------------------------------
    def _recent_ids(self, viewer_id: int) -> set[int]:
        return {r["id"] for r in self.db.recent_messages(viewer_id, HISTORY_MESSAGES + 2)}

    def _analyze(self, viewer_id: int, message_id: int, text: str) -> dict | None:
        topics = self.memory.topics(viewer_id)
        last_topic = self.db.get_world(f"last_topic:{viewer_id}")
        hist = self._history(viewer_id, exclude_id=message_id)[-4:]
        lines = [f"{'Зритель' if h['role'] == 'viewer' else 'Тихон'}: {h['content']}" for h in hist]
        user = "\n".join([
            "Последние сообщения:", *(lines or ["(пусто)"]),
            f"Известные факты о зрителе: {json.dumps(self.memory.facts_lines(viewer_id), ensure_ascii=False)}",
            f"Открытые темы: {json.dumps(topics, ensure_ascii=False)}",
            f"Тему перед этим поднял Тихон: {last_topic or 'нет'}",
            f"Ситуации, где зритель может дать совет: {json.dumps(self.stories.pending_forks(), ensure_ascii=False)}",
            f"Новое сообщение зрителя: {text}",
        ])
        try:
            raw = self.llm.chat([{"role": "system", "content": ANALYSIS_SYSTEM}, {"role": "user", "content": user}],
                                max_tokens=300, temperature=0.1, json_mode=True)
            data = json.loads(re.sub(r"^```(json)?|```$", "", raw.strip()).strip())
            return data if isinstance(data, dict) else None
        except RateLimited as exc:
            self.away_until = max(self.away_until, self.clock.now() + exc.retry_after)
            log.warning("analysis rate limited: %s", exc)
            return None
        except (LLMError, ValueError) as exc:
            log.warning("analysis failed, replying without state update: %s", exc)
            return None

    def _apply_analysis(self, viewer_id: int, message_id: int, a: dict, text: str = "") -> None:
        def strs(key):
            v = a.get(key)
            if isinstance(v, str):
                v = [v]
            if isinstance(v, dict):          # {"имя": "Маша", "кот": "Пряник"}
                v = [v]
            out = []
            for item in v if isinstance(v, list) else []:
                if isinstance(item, dict):   # [{"fact": "..."}] или {"имя": "Маша", ...}
                    vals = [(k, x) for k, x in item.items() if isinstance(x, str) and x.strip()]
                    out += [x.strip() if len(vals) == 1 else f"{k}: {x.strip()}" for k, x in vals]
                elif isinstance(item, str) and item.strip():
                    out.append(item.strip())
            return out

        self.memory.add_facts(viewer_id, strs("facts")[:5], message_id)
        self.memory.add_topics(viewer_id, strs("open_topics")[:3], message_id)
        ids = a.get("closed_topic_ids")
        if isinstance(ids, list):
            self.memory.close_topics(viewer_id, [i for i in ids if isinstance(i, int)])

        tone = a.get("tone")
        if isinstance(tone, str) and tone in TONES:
            self.mood.apply_signal(TONES[tone], viewer_id)

        signals: list[tuple[str, bool]] = []
        for s in explicit_signals(a.get("signals"), text):
            if s == "less_grumble":
                if not re.search(r"ворч", text, re.I):   # модель путает грубость с этой просьбой
                    continue
                self.mood.apply_signal("viewer_asked_less_grumble", viewer_id)
            elif s.startswith(("more_topic", "less_topic")) and not REQUEST_RE.search(text):
                continue    # вопрос «что строишь в игре?» не просьба говорить об игре больше
            elif not STYLE_RE.search(text):
                continue    # модель тянет просьбу из истории; в новом сообщении её нет
            elif s in KNOWN_SIGNALS and not s.startswith(("topic_taken", "topic_ignored")):
                signals.append((s, True))
        last_topic = self.db.get_world(f"last_topic:{viewer_id}")
        taken = a.get("topic_taken")
        if last_topic in TOPICS and isinstance(taken, bool):
            signals.append((f"topic_taken:{last_topic}" if taken else f"topic_ignored:{last_topic}", False))
            self.mood.apply_signal("viewer_engaged" if taken else "viewer_ignored_topic", viewer_id)
        if last_topic:
            self.db.set_world(f"last_topic:{viewer_id}", "")
        if signals:
            self.adaptation.apply(viewer_id, signals)

        adv = a.get("advice")
        if isinstance(adv, dict) and isinstance(adv.get("plot_id"), str) and isinstance(adv.get("option"), str):
            self.stories.set_advice(adv["plot_id"], adv["option"])

    def _summarize(self, transcript: str) -> str:
        return self.llm.chat([
            {"role": "system", "content": "Кратко перескажи разговор в 1–2 предложениях: что зритель рассказал о себе "
                                          "и о чём договорились. Без оценок."},
            {"role": "user", "content": transcript}], max_tokens=120, temperature=0.3)

    # --- для «О стриме» -------------------------------------------------
    def state(self, viewer_id: int) -> dict:
        m = self.mood.current()
        return {
            "mood": {"energy": round(m.energy, 3), "valence": round(m.valence, 3), "text": describe(m), "pose": pose(m)},
            "away_seconds": round(self.away_left()),
            "adaptation": self.adaptation.get(viewer_id),
            "defaults": DEFAULTS,
            "bounds": {k: list(v) for k, v in BOUNDS.items()},
            "topic_names": TOPIC_NAMES,
            "adaptation_log": [dict(r) for r in self.db.adaptation_log(viewer_id)[:20]],
            "facts": [dict(r) for r in self.db.facts(viewer_id)],
            "open_topics": self.memory.topics(viewer_id),
            "chronicle": self.stories.chronicle_lines(limit=10),
            "plots": self.stories.plots_summary(),
            "mood_log": [dict(r) for r in self.db.mood_log(15)],
            "news_status": self.news.status() if self.news else "off",
            "roll_seconds": ROLL_SECONDS,
        }
