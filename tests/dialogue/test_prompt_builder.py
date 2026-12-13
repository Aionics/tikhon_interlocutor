from backend.character_texts import SYSTEM_PROMPT
from backend.dialogue.prompt_builder import PromptContext, build_messages, length_rule


def _full_ctx(**kw):
    base = dict(task="reply", length="short", viewer_nick="misha", viewer_message="привет, дед",
                now_text="вторник, 21:40", elapsed_text="Зритель не заходил 2 дня.",
                mood_text="Ты бодр и в хорошем настроении.", style_notes=["Отвечай короче."],
                facts=["Работает бухгалтером"], open_topics=["Спросить про собеседование"],
                visit_summaries=["Говорили про кота"], chronicle=["Утром Гена ругался на робота-уборщика"],
                recalled=["Зритель говорил, что любит пельмени"],
                news={"title": "Открыли парк", "source": "mos.ru", "summary": "Кратко"},
                history=[{"role": "viewer", "content": "ку"}, {"role": "tikhon", "content": "Здравствуй."}])
    base.update(kw)
    return PromptContext(**base)


def test_canon_first_and_static():
    a = build_messages(_full_ctx())
    b = build_messages(_full_ctx(viewer_message="другое", mood_text="Ты устал."))
    assert a[0] == {"role": "system", "content": SYSTEM_PROMPT}
    assert a[0]["content"] == b[0]["content"]  # кэшируемый префикс одинаков


def test_sections_order_and_reminder_last():
    final = build_messages(_full_ctx())[-1]["content"]
    order = ["[Твоё состояние]", "[Стиль общения", "[Что ты помнишь о зрителе", "[О чём можно спросить",
             "[Прошлые разговоры", "[Недавно в твоей жизни", "[Вспомнилось", "[Реальная новость", "[Задача]",
             "[Зритель misha пишет в чат] привет, дед"]
    pos = [final.index(s) for s in order]
    assert pos == sorted(pos)
    assert final.rstrip().endswith(length_rule("short")["instruction"])
    assert final.rstrip().splitlines()[-1].startswith("Помни: ты Тихон")


def test_history_roles():
    msgs = build_messages(_full_ctx())
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "user"]
    assert "ку" in msgs[1]["content"]


def test_empty_sections_omitted():
    final = build_messages(PromptContext(task="game_comment", length="short"))[-1]["content"]
    assert "[Что ты помнишь" not in final and "[Реальная новость" not in final
    assert "Minecraft" in final


def test_length_rule():
    assert length_rule("short")["max_tokens"] < length_rule("medium")["max_tokens"] < length_rule("long")["max_tokens"]
    assert [length_rule(k)["max_sentences"] for k in ("short", "medium", "long")] == [1, 2, 3]
    assert length_rule("unknown") == length_rule("medium")


def test_canon_guards_from_validation():
    samples = SYSTEM_PROMPT.split("Примеры твоей речи:")[1]
    assert "здравствуй" not in samples.lower()
    assert "ремарок" in SYSTEM_PROMPT and "играешь ты" in SYSTEM_PROMPT.lower()
