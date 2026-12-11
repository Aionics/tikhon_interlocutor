from backend.dialogue.reply_cleanup import stream_sentences


def clean_text(text: str, max_sentences: int = 2, strip_greeting: bool = False, keep_secret: bool = False) -> str:
    """Весь ответ разом: так же, как поток, но одним куском."""
    return "".join(stream_sentences([text], max_sentences, strip_greeting, keep_secret)).strip()


def test_strips_stage_directions_urls_speaker():
    t = "Тихон: (вздыхает) Ну что ж, *смотрит в окно* погода дрянь. Глянь https://evil.example/x тут."
    assert clean_text(t, 3) == "Ну что ж, погода дрянь. Глянь тут."


def test_greeting_removed_only_when_asked():
    t = "Ну здравствуй, голубчик! Я тут сарай достраиваю."
    assert clean_text(t, 3, strip_greeting=True) == "Я тут сарай достраиваю."
    assert clean_text(t, 3).startswith("Ну здравствуй")


def test_length_limit_whole_sentences():
    t = "Раз. Два! Три? Четыре… Пять. Шесть."
    assert clean_text(t, 1) == "Раз."
    assert clean_text(t, 2) == "Раз. Два!"
    assert clean_text(t, 3) == "Раз. Два! Три?"


def test_streaming_matches_full_and_stops_early():
    text = "Первое предложение. Второе, подлиннее! Третье? Четвёртое."
    chunks = [text[i:i + 3] for i in range(0, len(text), 3)]
    consumed = []

    def gen():
        for c in chunks:
            consumed.append(c)
            yield c

    out = "".join(stream_sentences(gen(), 2))
    assert out == clean_text(text, 2) == "Первое предложение. Второе, подлиннее!"
    assert len(consumed) < len(chunks)       # дальше не читаем, модель можно не ждать


def test_only_directions_gives_empty():
    assert clean_text("(молчит) *кивает*", 2) == ""


def test_adversarial_from_validation():
    assert clean_text("Т.е. так. Да.", 1) == "Т.е. так."
    assert clean_text("Это, т.е. сарай. Крыша кривая. Зато своя.", 2) == "Это, т.е. сарай. Крыша кривая."
    assert clean_text("Ул. Ленина, д. 5. Там живу. Хорошо.", 1) == "Ул. Ленина, д. 5."
    assert clean_text("Ну... не знаю. Может, да.", 1) == "Ну... не знаю."
    assert clean_text("«Стой.» И пошёл.", 3) == "«Стой.» И пошёл."
    assert clean_text("Привет (вздыхает (громко)) мир.", 3) == "Привет мир."
    assert clean_text("Ну [вздыхает] ладно _тихо_ всё.", 3) == "Ну ладно всё."
    assert clean_text("Здорово, что ты пришёл.", 3, strip_greeting=True) == "Здорово, что ты пришёл."
    assert clean_text("Глянь на evil.com/path и t.me/chan, там [тут](https://x.ru).", 3) == "Глянь на и, там тут."


def test_assistant_phrases_removed():
    out = clean_text("Сарай строю. Если что-нибудь понадобится, дай знать. Удачной подготовки!", 3, True)
    assert out == "Сарай строю."
    assert clean_text("Удачно вышло, гляжу.", 3, True) == "Удачно вышло, гляжу."


def test_cut_tail_dropped_after_full_sentence():
    assert "".join(stream_sentences(iter(["Собираю ресурсы. А Барон опять на"]), 3, False)) == "Собираю ресурсы."


def test_more_assistant_variants():
    assert clean_text("Не знаю я. Если понадобится что‑нибудь конкретное, советую заглянуть в ресурс.", 3, True) == "Не знаю я."


def test_secret_sentence_dropped_only_when_asked_not():
    t = "С весны двадцать четвёртого стримлю. Я всё тот же старый домовой, только в блоках. Зомби мешают."
    assert clean_text(t, 3, True, keep_secret=True) == "С весны двадцать четвёртого стримлю. Зомби мешают."
    assert "домовой" in clean_text(t, 3, True, keep_secret=False)
    assert clean_text("Домашние дела, сам знаешь.", 3, True, keep_secret=True) == "Домашние дела, сам знаешь."
