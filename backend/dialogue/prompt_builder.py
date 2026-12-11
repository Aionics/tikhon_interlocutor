"""Сборка запроса к модели (DESIGN.md 2.7, шаг 4).

Порядок неизменен:
1. system: канон (побайтно одинаковый между вызовами — для кэша на сервере модели);
2. история чата последними репликами (как диалог);
3. итоговое сообщение: состояние, память, хроника, вспомненное, новость, задача, реплика зрителя
   и в самом конце короткое напоминание о характере (маленькие модели сильнее слушают последнее).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from backend.dialogue.canon import CANON, REMINDER

LENGTHS = {
    "short": ("Ответь одним коротким предложением, до 10 слов.", 60),
    "medium": ("Ответь одним-двумя короткими предложениями, в каждом до 12 слов.", 100),
    "long": ("Ответь тремя короткими предложениями, не больше, в каждом до 12 слов.", 160),
}

TASKS = {
    "reply": "Ответь зрителю на его последнее сообщение в чате. Если он спросил — сначала прямо ответь на вопрос.",
    "greeting": ("Зритель только что зашёл на стрим. Поздоровайся. Если вы уже знакомы, вспомни его. "
                 "Если с прошлого раза что-то произошло в твоей жизни, коротко расскажи об этом."),
    "game_comment": "Зритель молчит. Коротко прокомментируй, что сейчас происходит у тебя в игре (Minecraft). Скажи что-то новое, не повторяй свои прошлые фразы.",
    "initiative": ("Зритель молчит. Ты сам заговариваешь, будто вдруг вспомнил кое-что: начни со слов "
                   "вроде «О, вспомнил…» или «Кстати…» и подними тему ниже."),
}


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


def _section(title: str, lines: list[str]) -> str:
    lines = [l for l in lines if l]
    if not lines:
        return ""
    return f"[{title}]\n" + "\n".join(f"- {l}" for l in lines)


def length_settings(length: str) -> tuple[str, int]:
    return LENGTHS.get(length, LENGTHS["medium"])


def build_messages(ctx: PromptContext) -> list[dict]:
    msgs: list[dict] = [{"role": "system", "content": CANON}]

    for h in ctx.history:
        role = "assistant" if h["role"] == "tikhon" else "user"
        content = h["content"] if role == "assistant" else f"[Зритель {ctx.viewer_nick} пишет в чат] {h['content']}"
        # подряд идущие реплики одной стороны склеиваются, повторы выкидываются:
        # маленькая модель путается в цепочках из нескольких assistant подряд
        if msgs[-1]["role"] == role:
            if content not in msgs[-1]["content"]:
                msgs[-1]["content"] += "\n" + content
        else:
            msgs.append({"role": role, "content": content})

    parts: list[str] = []
    state = [ctx.now_text and f"Сейчас: {ctx.now_text}", ctx.elapsed_text, ctx.mood_text]
    parts.append(_section("Твоё состояние", state))
    parts.append(_section("Стиль общения с этим зрителем", ctx.style_notes))
    facts = list(ctx.facts) + (["больше ты о нём ничего не знаешь; если спросит о другом — честно скажи, что не помнишь"]
                               if ctx.task == "reply" else [])
    if ctx.task == "reply" and not ctx.facts:
        facts = ["ты о нём пока ничего не знаешь; если спросит, помнишь ли что-то, — честно скажи, что не помнишь"]
    parts.append(_section(f"Что ты помнишь о зрителе {ctx.viewer_nick}".strip(), facts))
    parts.append(_section("О чём можно спросить зрителя (это твои вопросы к нему, а не факты о нём)", ctx.open_topics))
    parts.append(_section("Прошлые разговоры с ним", ctx.visit_summaries))
    parts.append(_section("Недавно в твоей жизни (это уже случилось, не противоречь этому)", ctx.chronicle))
    parts.append(_section("Вспомнилось из прошлых разговоров", ctx.recalled))
    if ctx.news:
        n = ctx.news
        parts.append(_section("Реальная новость (говори только то, что здесь есть; ссылку добавят сами)",
                              [f"{n.get('title', '')} — источник {n.get('source', '')}",
                               n.get("summary") or ""]))
    task = TASKS.get(ctx.task, TASKS["reply"])
    if ctx.topic_hint:
        task += f" Тема: {ctx.topic_hint}" if ctx.task != "reply" else f" Важно: {ctx.topic_hint}"
    parts.append(f"[Задача]\n{task}")
    if ctx.task == "reply" and ctx.viewer_message:
        parts.append(f"[Зритель {ctx.viewer_nick} пишет в чат] {ctx.viewer_message}")
    length_text, _ = length_settings(ctx.length)
    parts.append(REMINDER.format(length=length_text))

    final = "\n\n".join(p for p in parts if p)
    if msgs[-1]["role"] == "user":
        msgs[-1]["content"] += "\n\n" + final
    else:
        msgs.append({"role": "user", "content": final})
    return msgs
