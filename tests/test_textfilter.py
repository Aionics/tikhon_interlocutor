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
