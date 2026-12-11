"""Прогон сценария проверки из ТЗ на живой модели (PLAN T15).

uv run python tools/scenario.py [выход.md]

Шаги: знакомство → рассказ о себе → уход и возвращение (часы сдвигаются на сутки) →
память → смена настроения → история о друге → новость → смена стиля → сброс.
Пишет протокол в Markdown: реплики, время ответа, настроение, факты, журнал адаптации.
База временная, настоящая не трогается.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.clock import FakeClock  # noqa: E402
from backend.settings import get_settings  # noqa: E402
from backend.storage.database import Database  # noqa: E402
from backend.dialogue.conversation import Tikhon  # noqa: E402
from backend.external_services.language_model import LLMClient  # noqa: E402
from backend.viewer_memory.memory import Embedder, Memory  # noqa: E402
from backend.character.mood import describe  # noqa: E402
from backend.external_services.moscow_news import NewsService  # noqa: E402


def main(out: Path) -> None:
    s = get_settings()
    tmp = tempfile.mkdtemp()
    clock = FakeClock(time.time())
    db = Database(os.path.join(tmp, "scenario.db"), clock=clock)
    emb = Embedder(s.embeddings_model, s.embeddings_enabled)
    t = Tikhon(db, LLMClient(s), clock=clock, memory=Memory(db, emb, clock),
               news=NewsService(db, 45, s.news_enabled))
    t.stories.advance()
    vid = db.create_viewer("Маша")
    lines: list[str] = ["# Прогон сценария проверки", "",
                        f"Модель: `{s.llm_model}` через `{s.llm_base_url}`. База временная.", ""]

    def mood() -> str:
        m = t.mood.current()
        return f"бодрость {m.energy:+.2f}, настрой {m.valence:+.2f} ({describe(m)})"

    def run(title: str, gen, said: str | None = None) -> str:
        t0 = time.time()
        ev = list(gen) if gen is not None else []
        dt = time.time() - t0
        last = ev[-1] if ev else {"type": "none"}
        reply = last.get("message", {}).get("content") if last["type"] == "done" else f"[{last['type']}] {last.get('text', '')}"
        news = last.get("message", {}).get("news") if last["type"] == "done" else None
        lines.append(f"### {title}")
        if said:
            lines.append(f"**Маша:** {said}  ")
        lines.append(f"**Тихон** ({dt:.0f} с): {reply}  ")
        if news:
            lines.append(f"Карточка новости: {news['source']}, «{news['title']}», {news['link']}  ")
        lines.append(f"Настроение: {mood()}")
        lines.append("")
        print(title, "|", reply, flush=True)
        return reply or ""

    def say(title: str, text: str) -> str:
        return run(title, t.reply(vid, text), text)

    run("1. Зритель пришёл впервые", t.greet(vid))
    say("2. Рассказ о себе", "Привет! Меня зовут Маша, я учусь на дизайнера. У меня рыжий кот Пряник, а в пятницу у меня экзамен по композиции.")
    say("2б. Ещё немного о себе", "Живу в Выхино, по выходным катаюсь на велике в Кузьминском парке.")
    lines += ["Факты после рассказа: " + "; ".join(t.memory.facts_lines(vid)),
              "Открытые темы: " + "; ".join(x["text"] for x in t.memory.topics(vid)), ""]

    clock.advance(26 * 3600)
    lines += ["## Прошли сутки (часы сдвинуты на 26 ч)", ""]
    run("3. Возвращение", t.greet(vid))
    say("4. Память", "Слушай, а помнишь, как зовут моего кота?")

    before = t.mood.current().valence
    say("5. Настроение: грубость", "Да ты скучный какой-то, дед, и стрим у тебя скучный.")
    mid = t.mood.current().valence
    say("5б. Настроение: извинение", "Ладно, прости, я не со зла. Ты классный, правда.")
    after = t.mood.current().valence
    lines += [f"Настрой: {before:+.2f} → после грубости {mid:+.2f} → после извинения {after:+.2f}", "",
              "Журнал настроения (последние):"]
    lines += [f"- {r['axis']}: {r['old_value']:+.2f} → {r['new_value']:+.2f}, {r['cause']}" for r in db.mood_log(8)]
    lines.append("")

    lines += ["Хроника жизни Тихона (что случилось за сутки):"] + [f"- {x}" for x in t.stories.chronicle_lines()] + [""]
    say("6. История о друге", "А как там твоя соседка Лера поживает? Что у неё нового?")
    say("7. Новость", "Что нового в Москве, слышал какие-нибудь новости?")
    say("8. Смена стиля", "Отвечай, пожалуйста, покороче и попроще, без старинных словечек.")
    say("8б. Ответ в новом стиле", "Что сейчас строишь в игре?")
    lines += ["Журнал адаптации:"]
    lines += [f"- {r['signal']} ({'просьба' if r['explicit'] else 'по поведению'}): {r['param']} "
              f"{r['old_value']:.2f} → {r['new_value']:.2f}" for r in db.adaptation_log(vid)]
    lines.append("")

    clock.advance(130)
    run("9. Молчание больше двух минут: Тихон заговаривает сам", t.idle(vid))
    t.adaptation.reset(vid)
    p = t.adaptation.get(vid)
    lines += ["## Сброс настроек общения", "",
              f"Параметры после сброса: длина {p['length']}, старинные слова {p['old_words']}, частота {p['silence_p']}.",
              "Факты после сброса (память остаётся): " + "; ".join(t.memory.facts_lines(vid)), ""]
    say("10. После сброса", "Расскажи что-нибудь.")

    out.write_text("\n".join(lines), encoding="utf-8")
    print("protocol:", out)


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs" / "scenario_run.md")
