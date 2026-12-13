"""Выбор языковой модели из интерфейса: список адресов, добавить, выбрать, удалить.

Модель из .env всегда в списке под номером 0 и не удаляется. Добавленные хранятся в базе
вместе с ключом. Наружу ключ и пароль из адреса не отдаются, только признак «ключ есть».
Выбор переживает перезапуск: при старте включается сохранённая модель.
"""
from __future__ import annotations

from backend.external_services.language_model import split_basic_auth
from backend.settings import Settings
from backend.storage.database import Database

ENV_ID = 0
ACTIVE_KEY = "active_model"


class ModelChoice:
    def __init__(self, db: Database, llm, settings: Settings):
        self.db = db
        self.llm = llm
        self.settings = settings

    @property
    def active_id(self) -> int:
        raw = self.db.get_world(ACTIVE_KEY, str(ENV_ID))
        active = int(raw) if raw and raw.isdigit() else ENV_ID
        return active if active == ENV_ID or self.db.get_model_endpoint(active) else ENV_ID

    def entries(self) -> list[dict]:
        s = self.settings
        out = [{"id": ENV_ID, "base_url": split_basic_auth(s.llm_base_url)[0], "model": s.llm_model,
                "has_key": bool(s.llm_api_key and s.llm_api_key != "ollama"), "from_env": True}]
        for r in self.db.model_endpoints():
            out.append({"id": r["id"], "base_url": split_basic_auth(r["base_url"])[0], "model": r["model"],
                        "has_key": bool(r["api_key"]), "from_env": False})
        active = self.active_id
        for e in out:
            e["active"] = e["id"] == active
        return out

    def add(self, base_url: str, model: str, api_key: str = "", reasoning_effort: str = "") -> int:
        return self.db.add_model_endpoint(base_url.strip(), model.strip(), api_key.strip(), reasoning_effort.strip())

    def select(self, endpoint_id: int) -> bool:
        if endpoint_id != ENV_ID and self.db.get_model_endpoint(endpoint_id) is None:
            return False
        self.db.set_world(ACTIVE_KEY, str(endpoint_id))
        self.apply()
        return True

    def remove(self, endpoint_id: int) -> bool:
        if endpoint_id == ENV_ID or self.db.get_model_endpoint(endpoint_id) is None:
            return False
        was_active = self.active_id == endpoint_id
        self.db.delete_model_endpoint(endpoint_id)
        if was_active:
            self.select(ENV_ID)
        return True

    def apply(self) -> None:
        """Переключить клиент модели на выбранную. Подделанной модели в тестах переключать нечего."""
        configure = getattr(self.llm, "configure", None)
        if configure is None:
            return
        s = self.settings
        r = self.db.get_model_endpoint(self.active_id) if self.active_id != ENV_ID else None
        if r is None:
            configure(s.llm_base_url, s.llm_model, s.llm_api_key, s.llm_reasoning_effort,
                      s.llm_basic_user, s.llm_basic_password)
            return
        url, user, password = split_basic_auth(r["base_url"])
        configure(url, r["model"], r["api_key"], r["reasoning_effort"], user, password)
