// «Языковая модель» на вкладке «О стриме»: выбрать из добавленных, добавить адрес, удалить.
// Ключ уходит на сервер один раз и обратно не показывается.
import { api } from "./api.js";
import { el } from "./dom.js";

const label = (m) => `${m.model} · ${m.base_url}${m.from_env ? " (из .env)" : ""}`;

export async function renderModels(root) {
  let models;
  try { models = await (await api("/api/models")).json(); } catch (_) { root.textContent = "Список моделей не загрузился."; return; }
  root.innerHTML = "";
  root.append(el("h3", "", "Языковая модель"));

  const row = el("div", "model-row");
  const select = el("select");
  select.setAttribute("aria-label", "Выбранная модель");
  models.forEach((m) => {
    const o = el("option", "", label(m));
    o.value = m.id; o.selected = m.active;
    select.append(o);
  });
  select.onchange = async () => {
    await api(`/api/models/${select.value}/select`, { method: "POST" });
    renderModels(root);
  };
  const del = el("button", "", "✕");
  del.title = "Удалить эту модель из списка";
  del.disabled = models.find((m) => m.active)?.from_env;
  del.onclick = async () => {
    if (!confirm("Удалить эту модель из списка?")) return;
    await api(`/api/models/${select.value}`, { method: "DELETE" });
    renderModels(root);
  };
  row.append(select, del);
  root.append(row);

  const form = el("form", "model-form");
  const field = (name, placeholder, type = "text") => {
    const i = el("input"); i.name = name; i.placeholder = placeholder; i.type = type; i.autocomplete = "off";
    form.append(i); return i;
  };
  const url = field("base_url", "Адрес: https://api.groq.com/openai/v1");
  url.required = true;
  const model = field("model", "Модель: openai/gpt-oss-120b");
  model.required = true;
  field("api_key", "Ключ (если нужен)", "password");
  field("reasoning_effort", "Размышления: пусто, или none для Gemma в Ollama");
  const err = el("div", "muted");
  const add = el("button", "", "Добавить и выбрать");
  add.type = "submit";
  form.append(add, err);
  form.onsubmit = async (e) => {
    e.preventDefault();
    const body = Object.fromEntries(new FormData(form));
    try {
      await api("/api/models", { method: "POST", body: JSON.stringify(body) });
      renderModels(root);
    } catch (_) { err.textContent = "Не добавилось: адрес должен начинаться с http:// или https://."; }
  };
  root.append(form);
}
