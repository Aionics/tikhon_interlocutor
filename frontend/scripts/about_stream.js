// Вкладка «О стриме»: настроение Тихона и что его изменило, подстройка под зрителя и её журнал,
// что Тихон помнит (можно стереть), его жизнь, сброс настроек общения, выбор языковой модели.
import { api } from "./api.js";
import { addMessage } from "./chat.js";
import { $, el } from "./dom.js";
import { renderModels } from "./model_settings.js";
import { session } from "./session.js";

const PARAM_NAMES = {
  silence_p: "Как часто заговаривает сам",
  "length.short": "Длина: коротко", "length.medium": "Длина: средне", "length.long": "Длина: развёрнуто",
  old_words: "Старинные словечки",
};
const pct = (x, lo, hi) => `${((x - lo) / (hi - lo)) * 100}%`;

function axis(label, left, right, v) {
  const d = el("div", "axis");
  const l = el("div", "lbl");
  l.append(el("span", "", `${label}: ${left}`), el("span", "", right));
  const bar = el("div", "bar");
  bar.append(el("div", "zero"));
  const f = el("div", "fill");
  const x = (v + 1) / 2 * 100;
  f.style.left = `${Math.min(50, x)}%`; f.style.width = `${Math.abs(x - 50)}%`;
  bar.append(f);
  d.append(l, bar);
  return d;
}

function param(name, value, [lo, hi], def) {
  const d = el("div", "param");
  const l = el("div", "lbl");
  l.append(el("span", "", name), el("span", "", `${value.toFixed(2)} (обычно ${def.toFixed(2)}, границы ${lo}–${hi})`));
  const bar = el("div", "bar");
  const top = Math.max(hi, 1);
  const range = el("div", "range");
  range.style.left = pct(lo, 0, top); range.style.width = `${((hi - lo) / top) * 100}%`;
  const mark = el("div", "mark");
  mark.style.left = `calc(${pct(value, 0, top)} - 1px)`;
  bar.append(range, mark);
  d.append(l, bar);
  return d;
}

function list(items, fmt) {
  const ul = el("ul", "list");
  if (!items.length) ul.append(el("li", "muted", "пока пусто"));
  items.forEach((i) => ul.append(fmt(i)));
  return ul;
}

export async function renderAbout() {
  const root = $("#about");
  if (!session.viewer) { root.textContent = "Сначала войди в чат."; return; }
  const s = await (await api(`/api/viewers/${session.viewer.id}/state`)).json();
  root.innerHTML = "";
  const h = (t) => root.append(el("h3", "", t));
  const get = (obj, path) => path.split(".").reduce((o, k) => o[k], obj);

  h("Настроение Тихона");
  root.append(axis("Бодрость", "сонный", "бодрый", s.mood.energy));
  root.append(axis("Настрой", "мрачный", "довольный", s.mood.valence));
  root.append(el("div", "muted", s.mood.text));

  h("Что недавно изменило настроение");
  root.append(list(s.mood_log.slice(0, 8), (r) => {
    const li = el("li");
    const d = r.new_value - r.old_value;
    li.textContent = `${r.axis === "energy" ? "бодрость" : "настрой"} ${d >= 0 ? "+" : ""}${d.toFixed(2)}: ${r.cause}`;
    return li;
  }));

  h("Как Тихон подстроился под тебя");
  Object.keys(s.bounds).forEach((p) => {
    const name = PARAM_NAMES[p] || (p.startsWith("topics.") ? `Тема: ${s.topic_names[p.slice(7)]}` : p);
    root.append(param(name, get(s.adaptation, p), s.bounds[p], get(s.defaults, p)));
  });

  h("Журнал подстройки");
  root.append(list(s.adaptation_log.slice(0, 12), (r) => {
    const li = el("li");
    li.textContent = `${r.signal}${r.explicit ? " (просьба)" : " (по поведению)"} → ${r.param}: ${(+r.old_value).toFixed(2)} → ${(+r.new_value).toFixed(2)}`;
    return li;
  }));

  h("Что Тихон помнит о тебе");
  if (!s.facts.length) root.append(el("div", "muted", "пока ничего"));
  s.facts.forEach((f) => {
    const d = el("div", "fact");
    d.append(el("span", "", f.text));
    const b = el("button", "", "✕");
    b.title = "Забыть";
    b.onclick = async () => { await api(`/api/viewers/${session.viewer.id}/facts/${f.id}`, { method: "DELETE" }); renderAbout(); };
    d.append(b);
    root.append(d);
  });
  if (s.open_topics.length) {
    root.append(el("div", "muted", "Хочет спросить: " + s.open_topics.map((t) => t.text).join("; ")));
  }

  h("Жизнь Тихона");
  root.append(list(s.plots, (p) => el("li", "", p)));
  root.append(list(s.chronicle.slice(-5), (c) => el("li", "", c)));
  root.append(el("div", "muted", `Новости: ${s.news_status === "ok" ? "загружаются" : s.news_status}`));

  const reset = el("button", "", "Сбросить мои настройки общения");
  reset.id = "reset-btn";
  reset.onclick = async () => {
    if (!confirm("Вернуть настройки общения к начальным? Память о тебе останется.")) return;
    await api(`/api/viewers/${session.viewer.id}/reset`, { method: "POST" });
    addMessage({ role: "service", content: "Настройки общения сброшены, память осталась." });
    renderAbout();
  };
  root.append(reset);

  const models = el("div");
  root.append(models);
  renderModels(models);
}
