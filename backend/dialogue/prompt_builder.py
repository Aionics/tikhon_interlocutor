"""Сборка запроса к модели для реплики Тихона (DESIGN 2.7, шаг 4).

Порядок неизменен:
1. system: биография и правила (character_texts/system_prompt.md), побайтно одинаковые между
   вызовами — для кэша на сервере модели;
2. история чата последними репликами (как диалог);
3. итоговое сообщение: состояние, память, хроника, вспомненное, новость, задача, реплика зрителя
   и в самом конце короткое напоминание о характере (маленькие модели сильнее слушают последнее).
Слова блоков — в character_texts/reply_instructions.toml.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from backend.character_texts import REPLY, SYSTEM_PROMPT

SECTION = REPLY["section"]


@dataclass
class PromptContext:
    task: str = "reply"
    length: str = "medium"
    viewer_nick: str = ""
    viewer_message: str = ""
    now_text: str = ""
    elapsed_text: str = ""
    mood_text: str = ""
    style_notes: list[str] = field(default_factory=list)
    facts: list[str] = field(default_factory=list)
    open_topics: list[str] = field(default_factory=list)
    visit_summaries: list[str] = field(default_factory=list)
    chronicle: list[str] = field(default_factory=list)
    recalled: list[str] = field(default_factory=list)
    news: dict | None = None
    topic_hint: str = ""
    secret_ok: bool = False     # зритель спросил про домового: слово можно, фильтр тайны выключен
    history: list[dict] = field(default_factory=list)  # [{"role": "viewer"|"tikhon", "content": str}]


def length_rule(length: str) -> dict:
    """{"instruction", "max_sentences", "max_tokens"} для short / medium / long."""
    return REPLY["length"].get(length, REPLY["length"]["medium"])


def _section(title: str, lines: list[str]) -> str:
    lines = [l for l in lines if l]
    if not lines:
        return ""
    return f"[{title}]\n" + "\n".join(f"- {l}" for l in lines)


def _viewer_says(nick: str, text: str) -> str:
    return SECTION["viewer_says"].format(nick=nick, text=text)


def build_messages(ctx: PromptContext) -> list[dict]:
    msgs: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]

    for h in ctx.history:
        role = "assistant" if h["role"] == "tikhon" else "user"
        content = h["content"] if role == "assistant" else _viewer_says(ctx.viewer_nick, h["content"])
        # подряд идущие реплики одной стороны склеиваются, повторы выкидываются:
        # маленькая модель путается в цепочках из нескольких assistant подряд
        if msgs[-1]["role"] == role:
            if content not in msgs[-1]["content"]:
                msgs[-1]["content"] += "\n" + content
        else:
            msgs.append({"role": role, "content": content})

    parts: list[str] = []
    state = [ctx.now_text and SECTION["now"].format(now=ctx.now_text), ctx.elapsed_text, ctx.mood_text]
    parts.append(_section(SECTION["state"], state))
    parts.append(_section(SECTION["style"], ctx.style_notes))
    facts = list(ctx.facts) + ([SECTION["facts_nothing_else"]] if ctx.task == "reply" else [])
    if ctx.task == "reply" and not ctx.facts:
        facts = [SECTION["facts_nothing"]]
    parts.append(_section(SECTION["facts"].format(nick=ctx.viewer_nick).strip(), facts))
    parts.append(_section(SECTION["open_topics"], ctx.open_topics))
    parts.append(_section(SECTION["visits"], ctx.visit_summaries))
    parts.append(_section(SECTION["chronicle"], ctx.chronicle))
    parts.append(_section(SECTION["recalled"], ctx.recalled))
    if ctx.news:
        n = ctx.news
        parts.append(_section(SECTION["news"], [
            SECTION["news_line"].format(title=n.get("title", ""), source=n.get("source", "")), n.get("summary") or ""]))
    task = REPLY["task"].get(ctx.task, REPLY["task"]["reply"])
    if ctx.topic_hint:
        task += (SECTION["topic"] if ctx.task != "reply" else SECTION["important"]).format(hint=ctx.topic_hint)
    parts.append(f"[{SECTION['task']}]\n{task}")
    if ctx.task == "reply" and ctx.viewer_message:
        parts.append(_viewer_says(ctx.viewer_nick, ctx.viewer_message))
    parts.append(REPLY["reminder"].format(length=length_rule(ctx.length)["instruction"]))

    final = "\n\n".join(p for p in parts if p)
    if msgs[-1]["role"] == "user":
        msgs[-1]["content"] += "\n\n" + final
    else:
        msgs.append({"role": "user", "content": final})
    return msgs
