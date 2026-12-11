"""Разбор сообщения зрителя (DESIGN 2.7, шаги 2–3): первый вызов модели и обновление состояния.

Модель возвращает JSON: факты, открытые темы, тон, просьбы о стиле, подхватил ли тему, совет к сюжету,
спрашивает ли про новости и про домового. Код проверяет каждое поле по самому сообщению
(модель тянет просьбы из истории и путает вопрос с просьбой) и обновляет память, настроение,
подстройку стиля и сюжеты. Сбой разбора не мешает ответу.
"""
from __future__ import annotations

import json
import logging
import re

from backend.character.life_stories import Stories
from backend.character.mood import MoodEngine
from backend.character.style_adaptation import KNOWN_SIGNALS, TOPICS, Adaptation
from backend.character_texts import ANALYSIS, MESSAGE_ANALYSIS_PROMPT
from backend.external_services.language_model import LLMClient, LLMError, RateLimited
from backend.storage.database import Database
from backend.viewer_memory.facts_and_visits import ViewerMemory

log = logging.getLogger(__name__)

TONES = {"thanks": "viewer_thanks", "praise": "viewer_praise", "rude": "viewer_rude",
         "sad": "viewer_sad", "happy": "viewer_happy"}

STYLE_RE = re.compile(r"корот|короч|кратк|покороч|подробн|длинн|прощ|прост|словеч|старин|реже|чаще|молч|больше|меньше|не надо|хватит|давай|хочу|можешь|пожалуйста|не говори|не рассказывай", re.I)
REQUEST_RE = re.compile(r"больше|меньше|не надо|хватит|давай|хочу|не хочу|чаще|реже|поменьше|побольше|не говори|не рассказывай", re.I)
DOMOVOY_RE = re.compile(r"домов|нечист|волшебн|колдун", re.I)
INSIST_RE = re.compile(r"\bчестно\b|\bпрямо\b(?! как)|серь[её]зно|признайся|не ври|скажи как есть|никому не скажу", re.I)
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
    """Сигналы из разбора (строки или {"less_topic": "news"}) плюс запасные по тексту, без повторов."""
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


def asks_news(analysis: dict | None, text: str) -> bool:
    return analysis is not None and analysis.get("asks_news") is True and bool(NEWS_RE.search(text))


def _strings(a: dict, key: str) -> list[str]:
    """Поле разбора как список строк: модель присылает строку, список или словарь."""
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


class MessageAnalysis:
    def __init__(self, db: Database, llm: LLMClient, memory: ViewerMemory, mood: MoodEngine,
                 adaptation: Adaptation, stories: Stories):
        self.db = db
        self.llm = llm
        self.memory = memory
        self.mood = mood
        self.adaptation = adaptation
        self.stories = stories

    def analyze(self, message_id: int, text: str, viewer_id: int, history: list[dict]) -> dict | None:
        """Первый вызов модели. None — разбор не удался. RateLimited пробрасывается: Тихону пора за чаем."""
        lines = [f"{ANALYSIS['viewer'] if h['role'] == 'viewer' else ANALYSIS['tikhon']}: {h['content']}"
                 for h in history]
        last_topic = self.db.get_world(f"last_topic:{viewer_id}")
        user = "\n".join([
            ANALYSIS["recent"], *(lines or [ANALYSIS["empty"]]),
            ANALYSIS["facts"].format(facts=json.dumps(self.memory.facts_lines(viewer_id), ensure_ascii=False)),
            ANALYSIS["open_topics"].format(topics=json.dumps(self.memory.topics(viewer_id), ensure_ascii=False)),
            ANALYSIS["last_topic"].format(topic=last_topic or ANALYSIS["no_topic"]),
            ANALYSIS["forks"].format(forks=json.dumps(self.stories.pending_forks(), ensure_ascii=False)),
            ANALYSIS["message"].format(text=text),
        ])
        try:
            raw = self.llm.chat([{"role": "system", "content": MESSAGE_ANALYSIS_PROMPT},
                                 {"role": "user", "content": user}],
                                max_tokens=300, temperature=0.1, json_mode=True)
            data = json.loads(re.sub(r"^```(json)?|```$", "", raw.strip()).strip())
            return data if isinstance(data, dict) else None
        except RateLimited:
            raise
        except (LLMError, ValueError) as exc:
            log.warning("analysis failed, replying without state update: %s", exc)
            return None

    def apply(self, viewer_id: int, message_id: int, a: dict, text: str = "") -> None:
        """Шаг 3: код обновляет память, настроение, подстройку стиля и совет к сюжету."""
        self.memory.add_facts(viewer_id, _strings(a, "facts")[:5], message_id)
        self.memory.add_topics(viewer_id, _strings(a, "open_topics")[:3], message_id)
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

    def domovoy_level(self, viewer_id: int, text: str, analysis: dict | None, message_id: int) -> str:
        """Спрашивает ли зритель, не домовой ли Тихон: "", "soft" или "hard" (тогда он признаётся)."""
        said = str((analysis or {}).get("asks_domovoy") or "no").lower()
        by_text = bool(DOMOVOY_RE.search(text))
        if said not in ("soft", "hard") and not by_text:
            return ""
        if said == "hard" or (by_text and INSIST_RE.search(text)):
            return "hard"
        # повторный вопрос после уклончивого ответа — это уже настойчивость
        earlier = [r for r in self.db.recent_messages(viewer_id, 8) if r["role"] == "viewer" and r["id"] != message_id]
        if any(DOMOVOY_RE.search(r["content"]) for r in earlier):
            return "hard"
        return "soft"
