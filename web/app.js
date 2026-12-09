// Клиент стрима: учётки, чат с потоком SSE, броски при молчании, вкладка «О стриме».
(() => {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const ROLL_MS = 15000;
  const SUB_HOLD_MS = 6000;
  const scene = () => window.Scene || { setPose() {}, setReading() {}, setLag() {}, setTalking() {}, pushChat() {} };

  const state = {
    viewer: null,
    busy: false,        // идёт генерация: броски при молчании на паузе
    gen: 0,             // поколение: при смене зрителя старые потоки игнорируются
    prevViewer: null,
    rollTimer: null,
    subTimer: null,
  };

  // --- утилиты --------------------------------------------------------
  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  };
  const fmtDate = (ts) => ts ? new Date(ts * 1000).toLocaleString("ru-RU", { day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" }) : "";

  async function api(path, opts = {}) {
    const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
    if (!r.ok && r.status !== 204) throw new Error(`${r.status}`);
    return r;
  }

  // Поток SSE из POST-запроса (EventSource умеет только GET).
  async function stream(path, body, onEvent) {
    const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
    if (r.status === 204) return false;
    if (!r.ok || !r.body) throw new Error(`${r.status}`);
    const reader = r.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n\n")) >= 0) {
        const block = buf.slice(0, i);
        buf = buf.slice(i + 2);
        const data = block.split("\n").find((l) => l.startsWith("data: "));
        if (data) onEvent(JSON.parse(data.slice(6)));
      }
    }
    return true;
  }

  // --- сообщения в чате -----------------------------------------------
  const box = $("#messages");
  const scrollDown = () => { box.scrollTop = box.scrollHeight; };

  function newsCard(n) {
    const a = el("a", "news-card");
    a.href = /^https?:\/\//i.test(n.link) ? n.link : "#";
    a.target = "_blank"; a.rel = "noopener noreferrer";
    a.append(el("div", "src", `${n.source}${n.published_at ? " · " + fmtDate(n.published_at) : ""}`));
    a.append(el("div", "ttl", n.title));
    if (n.sample) a.append(el("div", "src sample", "пример: ленты новостей недоступны"));
    return a;
  }

  function addMessage(m) {
    const row = el("div", `msg ${m.role}`);
    row.dataset.id = m.id || "";
    if (m.role === "viewer") {
      row.append(el("span", "nick", (state.viewer?.nickname || "зритель") + ":"));
      row.append(el("span", "text", m.content));
      const st = el("span", "st");
      row.append(st);
      setStatus(row, m.status || "ok");
    } else if (m.role === "tikhon") {
      row.append(el("span", "badge", "СТРИМЕР"));
      row.append(el("span", "nick", "ded_tikhon:"));
      row.append(el("span", "text", m.content));
      if (m.news) row.append(newsCard(m.news));
    } else {
      row.append(el("span", "text", m.content));
    }
    box.append(row);
    scrollDown();
    if (m.content) scene().pushChat(m.role === "viewer" ? state.viewer?.nickname : m.role === "tikhon" ? "ded_tikhon" : "", m.content);
    return row;
  }

  function setStatus(row, status) {
    const st = row.querySelector(".st");
    row.classList.toggle("undelivered", status === "undelivered");
    if (status === "pending") { st.textContent = "…"; st.className = "st"; }
    else if (status === "undelivered") { st.textContent = "не доставлено, напиши ещё раз"; st.className = "st"; }
    else { st.textContent = "✓"; st.className = "st ok"; }
  }

  function typingLine(text) {
    const t = $("#typing-line");
    t.hidden = !text;
    t.textContent = text || "";
  }

  // --- субтитры -------------------------------------------------------
  const subs = $("#subtitles");
  function subtitle(text, hold) {
    clearTimeout(state.subTimer);
    subs.textContent = text;
    subs.classList.toggle("show", !!text);
    if (hold) state.subTimer = setTimeout(() => subs.classList.remove("show"), hold);
  }

  // --- «ушёл за чаем»: упёрлись в лимит модели --------------------------
  // Пустая комната и надпись, обратный отсчёт; пока он не вернулся, молчим.
  const Away = window.Away = (() => {
    let until = 0, timer = null;
    const tick = () => {
      const left = Math.ceil((until - Date.now()) / 1000);
      if (left <= 0) {
        clearInterval(timer); timer = null;
        $("#away").hidden = true; scene().setAway(false);
        return;
      }
      $("#away-left").textContent = `вернётся через ${left} с`;
    };
    return {
      start(seconds) {
        until = Math.max(until, Date.now() + seconds * 1000);
        $("#away").hidden = false; scene().setAway(true);
        if (!timer) timer = setInterval(tick, 1000);
        tick();
      },
      get on() { return Date.now() < until; },
    };
  })();

  // --- печать по буквам -------------------------------------------------
  // Ответ приходит быстро, а Тихон «печатает» его по одной букве с живым ритмом:
  // своя скорость на каждую реплику (бодрый быстрее, сонный медленнее), разный темп по словам,
  // длинные слова медленнее, иногда заминка «подумать», паузы на знаках. Бормотание в такт.
  function makeTyper(gen, onText) {
    let target = "", shown = 0, timer = null, startAt = 0, started = false, waiters = [];
    const energy = (window.Scene && window.Scene.state && window.Scene.state.energy) || 0;
    const baseCps = (11 + Math.random() * 6) * (1 + 0.25 * energy);    // знаков в секунду на эту реплику
    let wordMul = 1;
    const rnd = (a, b) => a + Math.random() * (b - a);
    function nextWord() {
      const rest = target.slice(shown);
      const len = (rest.match(/^[^\s]+/) || [""])[0].length;
      wordMul = rnd(0.7, 1.35) * (len > 8 ? 1.25 : 1);                  // длинное слово печатает медленнее
      return Math.random() < 0.07 ? rnd(350, 900) : 0;                   // изредка задумался
    }
    function delayFor(ch) {
      if (".!?…".includes(ch)) return ".!?…\"»)".includes(target[shown] || " ") ? 60 : rnd(800, 1400);   // конец предложения = новое сообщение: пауза побольше
      if (",;:—".includes(ch)) return rnd(200, 340);
      if (ch === " ") return rnd(70, 140) + nextWord();     // пауза между словами слышна
      return (1000 / baseCps) * wordMul * rnd(0.6, 1.5);                 // каждая буква чуть неровно
    }
    const done = () => {
      if (window.Voice) window.Voice.end();
      waiters.forEach((w) => w()); waiters = [];
    };
    function tick() {
      timer = null;
      if (gen !== state.gen) { done(); return; }
      if (!started) {
        const wait = startAt - Date.now();
        if (wait > 0) { timer = setTimeout(tick, wait); return; }
        started = true; scene().setReading(false); scene().setTalking(true);
        if (window.Voice) window.Voice.begin();
        nextWord();
      }
      if (shown >= target.length) { scene().setTalking(false); done(); return; }
      const ch = target[shown++];
      onText(target.slice(0, shown));
      if (window.Voice) window.Voice.say(ch);
      timer = setTimeout(tick, delayFor(ch));
    }
    return {
      readFor(ms) { startAt = Date.now() + ms; },
      push(text) { target += text; if (!timer) tick(); },
      set(text) { if (text.startsWith(target.slice(0, shown))) target = text; if (!timer) tick(); },
      finish() { return new Promise((res) => { if (!timer && shown >= target.length) res(); else waiters.push(res); }); },
      skip() { clearTimeout(timer); timer = null; shown = target.length; onText(target); done(); },
    };
  }

  // предложения: «Эка. Барон опять на клавиатуре!» → ["Эка.", "Барон опять на клавиатуре!"]
  function splitSentences(t) {
    return (t.match(/[^.!?…]+(?:[.!?…]+["»)]*|$)/g) || []).map((s) => s.trim()).filter(Boolean);
  }

  // --- ход реплики Тихона ---------------------------------------------
  async function runTurn(path, body, viewerRow) {
    const gen = state.gen;
    state.busy = true;
    // каждое предложение Тихона — отдельное сообщение в чате, как пишут живые стримеры
    let rows = [], text = "", finalize = null;
    const render = (full, final) => {
      const parts = splitSentences(full);
      parts.forEach((p, i) => {
        if (!rows[i]) {
          if (rows.length) rows[rows.length - 1].querySelector(".text").classList.remove("cursor");
          const r = addMessage({ role: "tikhon", content: "" });
          r.querySelector(".text").classList.add("cursor");
          rows.push(r);
        }
        rows[i].querySelector(".text").textContent = p;
      });
      if (final) {
        rows.splice(parts.length).forEach((r) => r.remove());
        rows.forEach((r) => r.querySelector(".text").classList.remove("cursor"));
      }
      return parts;
    };
    const dropEmpty = () => {
      rows = rows.filter((r) => { const t = r.querySelector(".text"); t.classList.remove("cursor"); if (!t.textContent) { r.remove(); return false; } return true; });
    };
    const typer = makeTyper(gen, (t) => {
      const parts = render(t, false);
      subtitle(parts[parts.length - 1] || "");
      scrollDown();
    });
    // «прочитать» сообщение зрителя: тем дольше, чем оно длиннее
    const said = (body && body.text) || "";
    typer.readFor(said ? Math.min(3000, 800 + said.length * 25) : 400);
    try {
      const spoke = await stream(path, body, (ev) => {
        if (gen !== state.gen) return;           // зритель сменился, этот поток уже не наш
        if (ev.type === "status") {
          if (ev.state === "reading") {
            if (viewerRow) { viewerRow.dataset.id = ev.message_id; setStatus(viewerRow, "ok"); }
            typingLine("Тихон читает чат…"); subtitle("…"); scene().setReading(true);
          } else if (ev.state === "typing") {
            typingLine("Тихон печатает…");
          } else if (ev.state === "lag") {
            scene().setLag(true); $("#lag").hidden = false;
          }
        } else if (ev.type === "token") {
          text += ev.text;
          typer.push(ev.text);
        } else if (ev.type === "done") {
          const m = ev.message;
          typer.set(m.content);
          finalize = typer.finish().then(() => {
            if (gen !== state.gen) return;
            const parts = render(m.content, true);
            rows.forEach((r) => { r.dataset.id = m.id; });
            if (m.news && rows.length) rows[rows.length - 1].append(newsCard(m.news));
            subtitle(parts[parts.length - 1] || "", SUB_HOLD_MS);
            if (m.pose) scene().setPose(m.pose);
            parts.forEach((p) => scene().pushChat("ded_tikhon", p));
            scrollDown();
          });
        } else if (ev.type === "away") {
          typer.skip(); dropEmpty();
          if (viewerRow) setStatus(viewerRow, "undelivered");
          addMessage({ role: "service", content: ev.text });
          typingLine(""); subtitle("");
          Away.start(ev.seconds || 30);
        } else if (ev.type === "error") {
          typer.skip(); dropEmpty();
          if (viewerRow) setStatus(viewerRow, "undelivered");
          addMessage({ role: "service", content: ev.text || "Стрим лагает…" });
          subtitle("");
        }
      });
      if (finalize) await finalize;
      return spoke;
    } catch (e) {
      typer.skip();
      if (gen !== state.gen) return false;
      if (viewerRow) setStatus(viewerRow, "undelivered");
      dropEmpty();
      addMessage({ role: "service", content: "Нет связи со стримом. Напиши ещё раз чуть позже." });
      scene().setLag(true); $("#lag").hidden = false;
      return false;
    } finally {
      typingLine("");
      scene().setReading(false); scene().setTalking(false);
      setTimeout(() => { scene().setLag(false); $("#lag").hidden = true; }, 2500);
      if (gen === state.gen) state.busy = false;
    }
  }

  // --- броски при молчании --------------------------------------------
  function startRolls() {
    clearInterval(state.rollTimer);
    state.rollTimer = setInterval(async () => {
      if (!state.viewer || state.busy || document.hidden || Away.on) return;
      try { await runTurn(`/api/viewers/${state.viewer.id}/idle`, null, null); } catch (_) { /* тишина */ }
    }, ROLL_MS);
  }

  // --- учётки ---------------------------------------------------------
  async function loadViewers() {
    return (await api("/api/viewers")).json();
  }

  async function login(nickname) {
    const v = await (await api("/api/viewers", { method: "POST", body: JSON.stringify({ nickname }) })).json();
    await enter(v);
  }

  async function enter(v) {
    state.gen += 1;
    state.busy = false;
    state.viewer = v;
    localStorage.setItem("viewer_id", v.id);
    $("#login").hidden = true;
    $("#profile-avatar").textContent = v.nickname.slice(0, 1).toUpperCase();
    $("#pm-nick").textContent = v.nickname;
    $("#chat-input").disabled = false; $("#chat-send").disabled = false;
    box.innerHTML = "";
    const hist = await (await api(`/api/viewers/${v.id}/messages?limit=40`)).json();
    hist.forEach(addMessage);
    addMessage({ role: "service", content: `${v.nickname} заходит на стрим` });
    await runTurn(`/api/viewers/${v.id}/greet`, null, null);
    startRolls();
    if (!$("#tab-about").hidden) renderAbout();
  }

  async function showLogin() {
    state.prevViewer = state.viewer;
    state.viewer = null;
    clearInterval(state.rollTimer);
    $("#chat-input").disabled = true; $("#chat-send").disabled = true;
    const list = $("#login-list");
    list.innerHTML = "";
    (await loadViewers()).forEach((v) => {
      const b = el("button", "", v.nickname);
      b.type = "button";
      b.onclick = () => enter(v);
      list.append(b);
    });
    $("#login").hidden = false;
    $("#login-nick").value = "";
    $("#login-nick").focus();
  }

  // отмена входа: вернуться к прежнему зрителю без нового приветствия
  function cancelLogin() {
    if (!state.prevViewer) return;
    state.viewer = state.prevViewer;
    $("#login").hidden = true;
    $("#chat-input").disabled = false; $("#chat-send").disabled = false;
    startRolls();
  }
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { $("#profile-menu").hidden = true; if (!$("#login").hidden) cancelLogin(); }
  });
  $("#login").addEventListener("click", (e) => { if (e.target.id === "login") cancelLogin(); });

  $("#login-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const nick = $("#login-nick").value.trim();
    if (nick) login(nick);
  });

  // меню профиля
  // звук бормотания
  const soundBtn = $("#sound-btn");
  const paintSound = () => {
    const on = window.Voice ? window.Voice.enabled : false;
    soundBtn.textContent = on ? "🔊" : "🔇"; soundBtn.setAttribute("aria-pressed", String(on));
  };
  soundBtn.addEventListener("click", (e) => { e.stopPropagation(); if (window.Voice) window.Voice.toggle(); paintSound(); });
  paintSound();

  $("#profile-btn").addEventListener("click", async (e) => {
    e.stopPropagation();
    const menu = $("#profile-menu");
    if (!menu.hidden) { menu.hidden = true; return; }
    const list = $("#pm-list");
    list.innerHTML = "";
    (await loadViewers()).filter((v) => v.id !== state.viewer?.id).forEach((v) => {
      const b = el("button", "", v.nickname);
      b.setAttribute("role", "menuitem");
      b.onclick = () => { menu.hidden = true; enter(v); };
      list.append(b);
    });
    if (!list.children.length) list.append(el("div", "muted", "пока никого"));
    menu.hidden = false;
  });
  document.addEventListener("click", () => { $("#profile-menu").hidden = true; });
  $("#pm-switch").addEventListener("click", () => { $("#profile-menu").hidden = true; showLogin(); });

  // --- отправка -------------------------------------------------------
  $("#chat-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const input = $("#chat-input");
    const text = input.value.trim();
    if (!text || !state.viewer) return;
    input.value = "";
    const row = addMessage({ role: "viewer", content: text, status: "pending" });
    const gen = state.gen;
    while (state.busy) await new Promise((r) => setTimeout(r, 200));   // дождаться реплики при молчании
    if (gen !== state.gen) return;
    await runTurn(`/api/viewers/${state.viewer.id}/messages`, { text }, row);
  });

  // --- вкладки --------------------------------------------------------
  document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((x) => { x.classList.toggle("active", x === t); x.setAttribute("aria-selected", x === t); });
    $("#tab-chat").hidden = t.dataset.tab !== "chat";
    $("#tab-about").hidden = t.dataset.tab !== "about";
    if (t.dataset.tab === "about") renderAbout();
  }));

  // --- О стриме -------------------------------------------------------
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

  async function renderAbout() {
    const root = $("#about");
    if (!state.viewer) { root.textContent = "Сначала войди в чат."; return; }
    const s = await (await api(`/api/viewers/${state.viewer.id}/state`)).json();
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
      b.onclick = async () => { await api(`/api/viewers/${state.viewer.id}/facts/${f.id}`, { method: "DELETE" }); renderAbout(); };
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
      await api(`/api/viewers/${state.viewer.id}/reset`, { method: "POST" });
      addMessage({ role: "service", content: "Настройки общения сброшены, память осталась." });
      renderAbout();
    };
    root.append(reset);
  }

  // --- старт ----------------------------------------------------------
  (async () => {
    const id = localStorage.getItem("viewer_id");
    if (id) {
      try { await enter(await (await api(`/api/viewers/${id}`)).json()); return; } catch (_) { localStorage.removeItem("viewer_id"); }
    }
    showLogin();
  })();
})();
