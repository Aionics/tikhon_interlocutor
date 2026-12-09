from app.textfilter import clean_text, stream_sentences


def test_strips_stage_directions_urls_speaker():
    t = "Тихон: (вздыхает) Ну что ж, *смотрит в окно* погода дрянь. Глянь https://evil.example/x тут."
    assert clean_text(t, "long") == "Ну что ж, погода дрянь. Глянь тут."


def test_greeting_removed_only_when_asked():
    t = "Ну здравствуй, голубчик! Я тут сарай достраиваю."
    assert clean_text(t, "long", strip_greeting=True) == "Я тут сарай достраиваю."
    assert clean_text(t, "long").startswith("Ну здравствуй")


def test_length_limit_whole_sentences():
    t = "Раз. Два! Три? Четыре… Пять. Шесть."
    assert clean_text(t, "short") == "Раз."
    assert clean_text(t, "medium") == "Раз. Два! Три?"
    assert clean_text(t, "long") == "Раз. Два! Три? Четыре… Пять."


def test_streaming_matches_full_and_stops_early():
    text = "Первое предложение. Второе, подлиннее! Третье? Четвёртое."
    chunks = [text[i:i + 3] for i in range(0, len(text), 3)]
    consumed = []

    def gen():
        for c in chunks:
            consumed.append(c)
            yield c

    out = "".join(stream_sentences(gen(), "medium"))
    assert out == clean_text(text, "medium") == "Первое предложение. Второе, подлиннее! Третье?"
    assert len(consumed) < len(chunks)       # дальше не читаем, модель можно не ждать


def test_only_directions_gives_empty():
    assert clean_text("(молчит) *кивает*", "medium") == ""


def test_adversarial_from_validation():
    assert clean_text("Т.е. так. Да.", "short") == "Т.е. так."
    assert clean_text("Это, т.е. сарай. Крыша кривая. Зато своя.", "medium") == "Это, т.е. сарай. Крыша кривая. Зато своя."
    assert clean_text("Ул. Ленина, д. 5. Там живу. Хорошо.", "short") == "Ул. Ленина, д. 5."
    assert clean_text("Ну... не знаю. Может, да.", "short") == "Ну... не знаю."
    assert clean_text("«Стой.» И пошёл.", "long") == "«Стой.» И пошёл."
    assert clean_text("Привет (вздыхает (громко)) мир.", "long") == "Привет мир."
    assert clean_text("Ну [вздыхает] ладно _тихо_ всё.", "long") == "Ну ладно всё."
    assert clean_text("Здорово, что ты пришёл.", "long", strip_greeting=True) == "Здорово, что ты пришёл."
    assert clean_text("Глянь на evil.com/path и t.me/chan, там [тут](https://x.ru).", "long") == "Глянь на и, там тут."


def test_assistant_phrases_removed():
    out = clean_text("Сарай строю. Если что-нибудь понадобится, дай знать. Удачной подготовки!", "long", True)
    assert out == "Сарай строю."
    assert clean_text("Удачно вышло, гляжу.", "long", True) == "Удачно вышло, гляжу."


def test_cut_tail_dropped_after_full_sentence():
    assert "".join(stream_sentences(iter(["Собираю ресурсы. А Барон опять на"]), "long", False)) == "Собираю ресурсы."


def test_more_assistant_variants():
    assert clean_text("Не знаю я. Если понадобится что‑нибудь конкретное, советую заглянуть в ресурс.", "long", True) == "Не знаю я."


def test_secret_sentence_dropped_only_when_asked_not():
    t = "С весны двадцать четвёртого стримлю. Я всё тот же старый домовой, только в блоках. Зомби мешают."
    assert clean_text(t, "long", True, keep_secret=True) == "С весны двадцать четвёртого стримлю. Зомби мешают."
    assert "домовой" in clean_text(t, "long", True, keep_secret=False)
    assert clean_text("Домашние дела, сам знаешь.", "long", True, keep_secret=True) == "Домашние дела, сам знаешь."
