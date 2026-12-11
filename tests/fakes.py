"""Подделки для тестов: модель без сети и фиксированное время."""
import json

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
