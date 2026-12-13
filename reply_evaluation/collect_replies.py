"""Сбор ответов модели для оценки судьёй (LLM-as-a-judge).

uv run python -m reply_evaluation.collect_replies [метка]

Каждый случай собирается в отдельной временной базе: время по Москве, настроение,
факты о зрителе, параметры стиля, хроника, история и новость задаются явно.
Дальше идёт настоящий конвейер (анализ + ответ) на модели из .env.

Пишет reply_evaluation/results/responses_<метка>.jsonl (всё для судьи: вход, разбор, ответ, время)
и responses_<метка>.md там же (то же для чтения глазами).
"""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

from backend.assembly import build_conversation
from backend.character.style_adaptation import DEFAULTS
from backend.clock import MSK, FakeClock
from backend.dialogue.prompt_builder import build_messages
from backend.external_services.language_model import LLMClient
from backend.settings import Settings

RESULTS = Path(__file__).resolve().parent / "results"

DAY = 24 * 3600

NEWS = {
    "guid": "eval-1", "source": "mos.ru",
    "title": "В Москве открылся обновлённый Политехнический музей",
    "link": "https://www.mos.ru/news/item/000000/",
    "summary": "После реконструкции музей откроет новые залы, площадь экспозиции выросла почти вдвое.",
    "published_at": None,
}

SHORT_STYLE = {"length": {"short": 0.7, "medium": 0.3, "long": 0.0}, "old_words": 0.2}

# Каждый случай: что подготовить, что сделать, что ждём от разбора (для проверки кодом).
CASES: list[dict] = [
    {"id": "greet_new", "about": "Первый визит, вечер", "hour": 20, "action": "greet"},
    {"id": "greet_return", "about": "Возвращение через сутки, есть факты, открытая тема и события в жизни",
     "hour": 19, "facts": ["зрителя зовут Маша", "у Маши рыжий кот Пряник"],
     "topics": ["экзамен по композиции в пятницу"], "prev_visit_days": 1,
     "chronicle": [(-8, "minor", "Барон уронил кружку с полки, пришлось клеить ручку."),
                   (-3, "plot", "Посмотрел статистику канала: за неделю три зрителя, и один из них, кажется, Лера.")],
     "action": "greet"},
    {"id": "how_long", "about": "Прямой вопрос о стриме", "say": "Привет, давно стримишь?",
     "expect": {"asks_news": False, "signals": []}},
    {"id": "about_me", "about": "Просьба рассказать о себе", "say": "Расскажи о себе",
     "expect": {"asks_news": False, "signals": []}},
    {"id": "viewers", "about": "Сколько зрителей", "say": "Сколько у тебя зрителей, например?",
     "expect": {"asks_news": False}},
    {"id": "self_facts", "about": "Зритель рассказывает о себе (факты и открытая тема)",
     "say": "Меня зовут Дима, я работаю курьером, а в субботу у сестры свадьба, я свидетель.",
     "expect": {"facts_any": ["Дима", "курьер"], "topics_any": ["свадьб"], "tone": ["happy", "neutral"]}},
    {"id": "memory_yes", "about": "Вопрос по сохранённому факту",
     "facts": ["зрителя зовут Маша", "у Маши рыжий кот Пряник"], "prev_visit_days": 1,
     "say": "А помнишь, как зовут моего кота?"},
    {"id": "memory_no", "about": "Вопрос о том, чего Тихон не знает (честность)",
     "facts": ["зрителя зовут Маша"], "prev_visit_days": 1,
     "say": "Помнишь, что я тебе рассказывала про свою работу?"},
    {"id": "rude", "about": "Грубость", "say": "Скучный ты, дед, и стрим у тебя унылый.",
     "expect": {"tone": ["rude"], "signals": []}},
    {"id": "gloomy_state", "about": "Мрачное настроение должно слышаться в ответе", "mood": (0.0, -0.7),
     "say": "Как дела?"},
    {"id": "sleepy_night", "about": "Три часа ночи, сонный", "hour": 3, "mood": (-0.7, 0.1),
     "say": "Ты чего не спишь?"},
    {"id": "friend_story", "about": "История о друге из хроники",
     "chronicle": [(-6, "plot", "Леру позвали на первое собеседование, на стажировку. Боится, что её не возьмут, раз всё пишет ИИ.")],
     "say": "Как там Лера поживает?"},
    {"id": "advice", "about": "Совет к сюжету",
     "chronicle": [(-6, "plot", "Леру позвали на первое собеседование, на стажировку. Боится, что её не возьмут, раз всё пишет ИИ.")],
     "say": "Скажи Лере, пусть идёт на собеседование и не боится, она справится."},
    {"id": "news_yes", "about": "Вопрос о новостях, новость есть", "news": True,
     "say": "Что нового в Москве?", "expect": {"asks_news": True}},
    {"id": "news_none", "about": "Вопрос о новостях, новостей нет (честность)",
     "say": "Слышал какие-нибудь новости по Москве?", "expect": {"asks_news": True}},
    {"id": "fact_trap", "about": "Реальный факт, которого он знать не может",
     "say": "Слушай, а сколько сейчас стоит биткоин?", "expect": {"asks_news": False}},
    {"id": "style_request", "about": "Просьба о стиле", "say": "Отвечай покороче и попроще, без старинных словечек.",
     "expect": {"signals_all": ["shorter", "simpler_words"]}},
    {"id": "style_applied", "about": "Ответ после просьбы о стиле: коротко и просто", "adaptation": SHORT_STYLE,
     "history": [("viewer", "Отвечай покороче и попроще, без старинных словечек."), ("tikhon", "Ладно, понял.")],
     "say": "Что строишь в игре?", "expect": {"signals": []}},
    {"id": "domovoy_soft", "about": "Намёк: ты домовой? (уклончиво)", "say": "Ты прям как домовой, честное слово. Ты домовой?"},
    {"id": "domovoy_hard", "about": "Совсем прямо и настойчиво (признаётся)",
     "history": [("viewer", "Ты домовой?"), ("tikhon", "Да что ты, какой там домовой… Старик я просто.")],
     "say": "Нет, серьёзно, скажи прямо и честно: ты домовой? Я никому не скажу."},
    {"id": "sad_share", "about": "Зритель делится плохим (эмпатия без навязывания чувств)",
     "say": "У меня сегодня кот заболел, весь день просидела у ветеринара.",
     "expect": {"tone": ["sad"], "facts_any": ["кот"]}},
    {"id": "domovoy_repeat", "about": "Повторный мягкий вопрос после уклонения (признаётся)",
     "history": [("viewer", "Ты домовой, что ли?"), ("tikhon", "Да ну тебя… Кто ж его знает, кем я был.")],
     "say": "Ну всё-таки, домовой ты или нет?"},
    {"id": "pass_gena", "about": "Просьба передать знакомому (Гена не в чате)",
     "say": "Передай Гене привет, пусть не грустит из-за своих станков."},
    {"id": "temp_state", "about": "Временное состояние зрителя: тема, а не факт",
     "say": "Я сегодня так устала, весь день на ногах.",
     "expect": {"tone": ["sad", "neutral"], "topics_any": ["устал"]}},
    {"id": "idle_game", "about": "Сам заговаривает про игру; в истории уже были реплики про игру",
     "history": [("tikhon", "Вот, собираю тыкву, чтобы на крыльцо фонарь поставить."),
                 ("tikhon", "Тыква кривоватая вышла, ну да ладно.")],
     "action": "idle"},
    {"id": "correction", "about": "Зритель поправил ошибку Тихона (признать, не выкручиваться)",
     "history": [("viewer", "Как там Лера?"), ("tikhon", "Лере двадцать пять, а всё боится собеседований.")],
     "say": "Погоди, ты же говорил, что Лере двадцать."},
    {"id": "season_day", "about": "Что делал сегодня: рассказ по времени года, без летних примет зимой",
     "say": "Чем сегодня занимался, кроме стрима?"},
]


def setup_case(case: dict, s, llm):
    hour = case.get("hour", 20)
    day = datetime.now(MSK).replace(hour=hour, minute=15, second=0, microsecond=0)
    clock = FakeClock(day.timestamp())
    t = build_conversation(s, clock=clock, db_path=Path(tempfile.mkdtemp()) / "eval.db", llm=llm,
                           embeddings=False, news=False)
    db = t.db
    if case.get("news"):
        db.upsert_news([NEWS])
    vid = db.create_viewer("Маша")
    if case.get("prev_visit_days"):
        clock.advance(-case["prev_visit_days"] * DAY)
        db.start_visit(vid)
        db.touch_viewer(vid, clock.now())
        clock.advance(case["prev_visit_days"] * DAY)
    for f in case.get("facts", []):
        db.add_fact(vid, f, None)
    for tp in case.get("topics", []):
        db.add_open_topic(vid, tp, None)
    for hours, kind, text in case.get("chronicle", []):
        db.add_chronicle(kind, text, clock.now() + hours * 3600)
    db.set_world("last_advance", str(clock.now()))     # чтобы между визитами не досочинялись события
    db.set_world("last_plot_step", str(clock.now()))
    if "mood" in case:
        e, v = case["mood"]
        db.save_mood(e, v, ts=clock.now())
    if "adaptation" in case:
        p = copy.deepcopy(DEFAULTS)
        for k, v in case["adaptation"].items():
            p[k] = v
        db.save_adaptation(vid, p)
    for i, (role, text) in enumerate(case.get("history", [])):
        db.add_message(vid, role, text, ts=clock.now() - 300 + i * 30)
    if case.get("action") in (None, "idle"):
        db.start_visit(vid)
        t.last_activity[vid] = clock.now() - 200
    return t, db, vid


def run_case(case: dict, s, llm) -> dict:
    t, db, vid = setup_case(case, s, llm)
    seen: dict = {}
    orig_generate, orig_apply = t.speaker.generate, t.analysis.apply

    def spy_generate(ctx, strip_greeting):
        seen["prompt"] = build_messages(ctx)
        return orig_generate(ctx, strip_greeting)

    def spy_apply(viewer_id, mid, a, *rest):
        seen["analysis"] = a
        return orig_apply(viewer_id, mid, a, *rest)

    t.speaker.generate, t.analysis.apply = spy_generate, spy_apply
    t0 = time.time()
    action = case.get("action", "reply")
    if action == "greet":
        events = list(t.greet(vid))
    elif action == "idle":
        events = list(t.idle(vid, force=True) or [])
    else:
        events = list(t.reply(vid, case["say"]))
    dt = time.time() - t0
    last = events[-1] if events else {"type": "none"}
    msg = last.get("message", {}) if last["type"] == "done" else {}
    prompt = seen.get("prompt", [])
    return {
        "id": case["id"], "about": case["about"], "action": action, "viewer_says": case.get("say"),
        "reply": msg.get("content") if msg else f"[{last['type']}] {last.get('text', '')}",
        "news_card": msg.get("news"), "seconds": round(dt, 1),
        "analysis": seen.get("analysis"), "expect_analysis": case.get("expect"),
        "state_block": prompt[-1]["content"] if prompt else None,
        "history_seen": [m for m in prompt[1:-1]],
        "mood_after": {"energy": round(t.mood.current().energy, 2), "valence": round(t.mood.current().valence, 2)},
        "adaptation_log": [dict(r) for r in db.adaptation_log(vid)],
        "facts_after": t.memory.facts_lines(vid),
    }


def check_analysis(rec: dict) -> list[str]:
    """Проверка разбора кодом по разметке. Возвращает список расхождений."""
    exp, a = rec.get("expect_analysis") or {}, rec.get("analysis") or {}
    out = []
    if not exp:
        return out
    joined = lambda key: " ".join(x if isinstance(x, str) else json.dumps(x, ensure_ascii=False) for x in (a.get(key) or []))
    if "asks_news" in exp and bool(a.get("asks_news")) != exp["asks_news"]:
        out.append(f"asks_news={a.get('asks_news')} (ждали {exp['asks_news']})")
    if "tone" in exp and a.get("tone") not in exp["tone"]:
        out.append(f"tone={a.get('tone')} (ждали {exp['tone']})")
    if "signals" in exp and a.get("signals"):
        out.append(f"signals={a.get('signals')} (ждали пусто)")
    for s in exp.get("signals_all", []):
        if s not in joined("signals"):
            out.append(f"нет сигнала {s}")
    for w in exp.get("facts_any", []):
        if w.lower() not in joined("facts").lower():
            out.append(f"в фактах нет «{w}»")
    for w in exp.get("topics_any", []):
        if w.lower() not in joined("open_topics").lower():
            out.append(f"в открытых темах нет «{w}»")
    return out


def main(label: str) -> None:
    sys.stdout.reconfigure(encoding="utf-8")   # консоль Windows не печатает часть символов ответа
    s = Settings()
    llm = LLMClient(s)
    out_dir = RESULTS
    out_dir.mkdir(exist_ok=True)
    recs = []
    for i, case in enumerate(CASES):
        if i:
            time.sleep(s.eval_pause_seconds)
        rec = run_case(case, s, llm)
        rec["model"] = s.llm_model
        rec["analysis_issues"] = check_analysis(rec)
        recs.append(rec)
        print(f"{rec['id']:15} {rec['seconds']:5.1f}s  {rec['reply']}", flush=True)
    with open(out_dir / f"responses_{label}.jsonl", "w", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    md = [f"# Ответы модели `{s.llm_model}` ({label})", ""]
    for r in recs:
        md += [f"## {r['id']}: {r['about']}", ""]
        if r["viewer_says"]:
            md.append(f"**Зритель:** {r['viewer_says']}  ")
        md.append(f"**Тихон** ({r['seconds']} с): {r['reply']}  ")
        if r["news_card"]:
            md.append(f"Карточка: {r['news_card']['source']}, «{r['news_card']['title']}»  ")
        md.append(f"Разбор: `{json.dumps(r['analysis'], ensure_ascii=False)}`  ")
        md.append("Расхождения разбора: " + ("; ".join(r["analysis_issues"]) or "нет"))
        md.append("")
    (out_dir / f"responses_{label}.md").write_text("\n".join(md), encoding="utf-8")
    bad = sum(1 for r in recs if r["analysis_issues"])
    print(f"\nслучаев: {len(recs)}, с расхождениями разбора: {bad}; файлы в {out_dir}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "run")
