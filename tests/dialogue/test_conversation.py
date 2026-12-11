import json
import random

import pytest

from backend.clock import FakeClock
from backend.storage.database import Database
from backend.dialogue.conversation import LAG_TEXT, Tikhon
from backend.external_services.language_model import LLMError

NOON = 1_796_896_800.0  # 2026-12-09 12:00 МСК


class FakeLLM:
    def __init__(self, analysis=None, reply="Ну, держись. Я тут сарай строю. Крыша кривая. Зато своя. Вот так.",
                 fail_analysis=False, fail_stream=False, empty_first=False):
        self.analysis = analysis if analysis is not None else {}
        self.reply = reply
        self.fail_analysis = fail_analysis
        self.fail_stream = fail_stream
        self.empty_first = empty_first
        self.calls = []

    def chat(self, messages, max_tokens=300, temperature=0.8, json_mode=False):
        self.calls.append(("analysis" if json_mode else "chat", messages))
        if json_mode:
            if self.fail_analysis:
                raise LLMError("analysis down")
            return json.dumps(self.analysis, ensure_ascii=False)
        return "Ладно, давай заново. Всё хорошо."

    def stream(self, messages, max_tokens=300, temperature=0.8):
        self.calls.append(("stream", messages))
        if self.fail_stream:
            raise LLMError("model down")
        text = "(молчит)" if self.empty_first else self.reply
        for i in range(0, len(text), 4):
            yield text[i:i + 4]


def make(tmp_path, **kw):
    db = Database(str(tmp_path / "t.db"))
    llm = FakeLLM(**kw)
    t = Tikhon(db, llm, clock=FakeClock(NOON), rng=random.Random(1))
    vid = db.create_viewer("Вася")
    return db, llm, t, vid


def run(gen):
    return list(gen)


def test_reply_order_and_saved(tmp_path):
    db, llm, t, vid = make(tmp_path, analysis={"facts": ["у зрителя есть кошка Мурка"], "tone": "thanks"})
    events = run(t.reply(vid, "спасибо! у меня кошка Мурка"))
    types = [e["type"] for e in events]
    assert types[0] == "status" and events[0]["state"] == "reading"
    assert "typing" in [e.get("state") for e in events]
    assert types[-1] == "done" and "token" in types
    assert [c[0] for c in llm.calls] == ["analysis", "stream"]
    msgs = db.recent_messages(vid, 10)
    assert [m["role"] for m in msgs] == ["viewer", "tikhon"]
    assert msgs[0]["status"] == "ok"
    assert db.facts(vid)[0]["source_message_id"] == msgs[0]["id"]
    assert any(r["cause"] for r in db.mood_log() if r["viewer_id"] == vid)
    assert "".join(e["text"] for e in events if e["type"] == "token") == events[-1]["message"]["content"]


def test_viewer_message_saved_before_model(tmp_path):
    db, llm, t, vid = make(tmp_path)
    gen = t.reply(vid, "привет")
    first = next(gen)
    assert first["state"] == "reading"
    assert db.recent_messages(vid, 5)[0]["content"] == "привет"
    run(gen)


def test_analysis_failure_does_not_block_reply(tmp_path):
    db, llm, t, vid = make(tmp_path, fail_analysis=True)
    events = run(t.reply(vid, "как дела"))
    assert events[-1]["type"] == "done"
    assert db.facts(vid) == []


def test_model_failure_keeps_message_undelivered(tmp_path):
    db, llm, t, vid = make(tmp_path, fail_stream=True)
    events = run(t.reply(vid, "ау"))
    assert events[-1]["type"] == "error" and "lag" in [e.get("state") for e in events]
    msgs = db.recent_messages(vid, 5)
    assert msgs[0]["content"] == "ау" and msgs[0]["status"] == "undelivered"
    assert msgs[-1]["role"] == "service" and msgs[-1]["content"] == LAG_TEXT


def test_length_cut_by_whole_sentence_and_no_model_links(tmp_path):
    db, llm, t, vid = make(tmp_path, reply="Раз. Два, вот https://fake.example/news тут. Три. Четыре. Пять. Шесть. Семь.")
    t.adaptation.apply(vid, [("shorter", True)] * 5)
    t.adaptation.db  # noqa
    params = t.adaptation.get(vid)
    params["length"] = {"short": 1.0, "medium": 0.0, "long": 0.0}
    db.save_adaptation(vid, params, [])
    content = run(t.reply(vid, "расскажи"))[-1]["message"]["content"]
    assert content == "Раз."
    params["length"] = {"short": 0.0, "medium": 0.0, "long": 1.0}
    db.save_adaptation(vid, params, [])
    content = run(t.reply(vid, "ещё"))[-1]["message"]["content"]
    assert "http" not in content and content.endswith("Три.")


def test_empty_reply_regenerated_once(tmp_path):
    db, llm, t, vid = make(tmp_path, empty_first=True)
    events = run(t.reply(vid, "эй"))
    assert events[-1]["type"] == "done" and events[-1]["message"]["content"] == "Ладно, давай заново."
    assert [c[0] for c in llm.calls].count("chat") == 1


def test_news_link_only_from_rss(tmp_path):
    db, llm, t, vid = make(tmp_path, analysis={"asks_news": True})

    class News:
        def refresh(self): pass
        def status(self): return "ok"
        def available(self, viewer_id, limit=3):
            return [dict(db.get_news(nid))]

    db.upsert_news([{"guid": "g1", "source": "mos.ru", "title": "Открыли каток", "link": "https://www.mos.ru/news/item/1/"}])
    nid = db.latest_news(1)[0]["id"]
    t.news = News()
    done = run(t.reply(vid, "что нового в городе?"))[-1]
    assert done["message"]["news"]["link"] == "https://www.mos.ru/news/item/1/"
    assert db.recent_messages(vid, 5)[-1]["news_id"] == nid
    assert "Открыли каток" in llm.calls[-1][1][-1]["content"]


def test_greeting_first_and_return(tmp_path):
    db, llm, t, vid = make(tmp_path)
    ev = run(t.greet(vid))
    assert ev[-1]["type"] == "done" and ev[-1]["message"]["kind"] == "greeting"
    assert "впервые" in llm.calls[-1][1][-1]["content"]
    run(t.reply(vid, "пока"))
    t.clock.advance(2 * 86400)
    run(t.greet(vid))
    prompt = llm.calls[-1][1][-1]["content"]
    assert "уже приходил" in prompt and "назад" in prompt
    assert db.visit_summaries(vid)  # прошлый визит пересказан


def test_signals_and_topic_taken_update_adaptation(tmp_path):
    db, llm, t, vid = make(tmp_path, analysis={"signals": ["shorter", "bogus", "less_grumble"], "topic_taken": True})
    db.set_world(f"last_topic:{vid}", "news")
    before = t.adaptation.get(vid)
    run(t.reply(vid, "покороче, и не ворчи"))
    after = t.adaptation.get(vid)
    assert after["length"]["short"] > before["length"]["short"]
    assert after["topics"]["news"] > before["topics"]["news"]
    log = db.adaptation_log(vid)
    assert any(r["signal"] == "shorter" and r["explicit"] for r in log)
    assert any(r["signal"] == "topic_taken:news" and not r["explicit"] for r in log)
    assert any("ворч" in r["cause"] for r in db.mood_log())


def test_idle_roll_and_silence_guard(tmp_path):
    db, llm, t, vid = make(tmp_path)
    t.last_activity[vid] = t.clock.now()
    t.rng = random.Random(0)
    spoke = sum(t.idle(vid) is not None for _ in range(200))
    assert 5 < spoke < 60
    t.clock.advance(370)
    gen = t.idle(vid)
    assert gen is not None
    ev = run(gen)
    assert ev[-1]["type"] == "done" and ev[-1]["message"]["kind"].startswith("idle_")
    assert db.get_world(f"last_topic:{vid}")


def test_viewers_isolated(tmp_path):
    db, llm, t, vid = make(tmp_path, analysis={"facts": ["у зрителя есть собака"]})
    other = db.create_viewer("Петя")
    run(t.reply(vid, "у меня собака"))
    llm.analysis = {}
    run(t.reply(other, "привет"))
    prompt = llm.calls[-1][1][-1]["content"]
    assert "собака" not in prompt and db.facts(other) == []


def test_explicit_signals_normalized_and_fallback():
    from backend.dialogue.conversation import explicit_signals
    assert explicit_signals([{"less_topic": "news"}, "shorter", "bogus"], "") == ["less_topic:news", "shorter"]
    assert explicit_signals([], "отвечай покороче, пожалуйста") == ["shorter"]
    assert explicit_signals(None, "хватит про новости и не ворчи") == ["less_grumble", "less_topic:news"]
    assert explicit_signals(None, "как дела?") == []


def test_explicit_fallback_when_analysis_fails(tmp_path):
    db, llm, t, vid = make(tmp_path, fail_analysis=True)
    run(t.reply(vid, "давай покороче"))
    assert any(r["signal"] == "shorter" for r in db.adaptation_log(vid))


def test_bad_analysis_types_and_unexpected_errors(tmp_path):
    db, llm, t, vid = make(tmp_path, analysis={"tone": ["a"], "facts": "x", "signals": [5, None], "advice": "y"})
    assert run(t.reply(vid, "привет"))[-1]["type"] == "done"

    class Boom(FakeLLM):
        def stream(self, *a, **k):
            raise ValueError("unexpected")
    db2, _, t2, vid2 = make(tmp_path / "b")
    t2.llm = Boom()
    ev = run(t2.reply(vid2, "ау"))
    assert ev[-1]["type"] == "error" and db2.recent_messages(vid2, 5)[0]["status"] == "undelivered"


def test_analysis_guards_from_live_run(tmp_path):
    db, llm, t, vid = make(tmp_path, analysis={"facts": [{"fact": "у зрителя есть кот Пряник"}], "asks_news": True,
                                              "signals": ["less_grumble"]})
    done = run(t.reply(vid, "да ты скучный какой-то"))[-1]
    assert db.facts(vid)[0]["text"] == "у зрителя есть кот Пряник"
    assert done["message"]["news"] is None                   # про новости не спрашивали
    assert not any("ворч" in r["cause"] for r in db.mood_log())


def test_topic_signal_needs_request_wording(tmp_path):
    db, llm, t, vid = make(tmp_path, analysis={"signals": ["more_topic:game"], "asks_news": True})
    run(t.reply(vid, "Что сейчас строишь в игре?"))
    assert db.adaptation_log(vid) == []
    assert "не грузятся" not in llm.calls[-1][1][-1]["content"]
    llm.analysis = {"signals": ["more_topic:game"]}
    run(t.reply(vid, "давай больше про игру"))
    assert any(r["signal"] == "more_topic:game" for r in db.adaptation_log(vid))


def test_style_signal_not_taken_from_history(tmp_path):
    db, llm, t, vid = make(tmp_path, analysis={"signals": ["shorter"]})
    run(t.reply(vid, "Что сейчас строишь в игре?"))
    assert db.adaptation_log(vid) == []
    run(t.reply(vid, "отвечай покороче"))
    assert db.adaptation_log(vid)


def _task(llm):
    return llm.calls[-1][1][-1]["content"]


def test_domovoy_soft_then_hard(tmp_path):
    db, llm, t, vid = make(tmp_path, analysis={"asks_domovoy": "soft"})
    run(t.reply(vid, "Ты прям как домовой. Ты домовой?"))
    assert "Не признавайся" in _task(llm)
    llm.analysis = {}
    run(t.reply(vid, "Ну скажи, ты домовой?"))          # повтор после уклонения
    assert "Признайся" in _task(llm)


def test_domovoy_hard_by_wording_and_none(tmp_path):
    db, llm, t, vid = make(tmp_path, analysis={})
    run(t.reply(vid, "Скажи честно и прямо: ты домовой?"))
    assert "Признайся" in _task(llm)
    run(t.reply(vid, "Что строишь?"))
    assert "домов" not in _task(llm).split("[Задача]")[1]


def test_sample_news_never_given_to_model(tmp_path):
    db, llm, t, vid = make(tmp_path, analysis={"asks_news": True})
    db.upsert_news([{"guid": "s1", "source": "пример", "title": "Почистили пруды", "link": "https://x", "summary": ""}],
                   is_sample=True)
    done = run(t.reply(vid, "Что нового в Москве?"))[-1]
    assert done["message"]["news"] is None
    assert "Почистили пруды" not in _task(llm) and "не придумывай" in _task(llm)


def test_state_has_year_and_stream_age(tmp_path):
    db, llm, t, vid = make(tmp_path, analysis={})
    run(t.reply(vid, "привет"))
    assert "года," in _task(llm) and "стримишь уже" in _task(llm)


def test_soft_question_with_chestnoe_slovo_is_soft(tmp_path):
    db, llm, t, vid = make(tmp_path, analysis={"asks_domovoy": "soft"})
    run(t.reply(vid, "Ты прям как домовой, честное слово. Ты домовой?"))
    assert "Не признавайся" in _task(llm)


def test_rate_limit_sends_tikhon_for_tea(tmp_path):
    from backend.dialogue.conversation import AWAY_TEXT
    from backend.external_services.language_model import RateLimited

    class Limited(FakeLLM):
        def stream(self, *a, **k):
            raise RateLimited("429", 40)
            yield ""
    db, _, t, vid = make(tmp_path)
    t.llm = Limited()
    ev = run(t.reply(vid, "привет"))
    assert ev[-1]["type"] == "away" and ev[-1]["seconds"] == 40
    assert ev[-1]["text"] == AWAY_TEXT
    assert db.recent_messages(vid, 5)[0]["status"] == "undelivered"
    assert t.state(vid)["away_seconds"] == 40
    # пока он за чаем, модель не дёргаем и сам он не заговаривает
    t.llm = FakeLLM()
    ev = run(t.reply(vid, "ты тут?"))
    assert ev[-1]["type"] == "away" and t.llm.calls == []
    assert t.idle(vid, force=True) is None
    # вернулся
    t.clock.advance(41)
    assert run(t.reply(vid, "ну что?"))[-1]["type"] == "done"
