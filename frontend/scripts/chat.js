// Чат: сообщения, субтитры, ход реплики Тихона (поток с сервера + печать по буквам),
// броски при молчании.
import { api, streamEvents } from "./api.js";
import { Away } from "./away.js";
import { $, el, fmtDate } from "./dom.js";
import { Scene } from "./scene.js";
import { session } from "./session.js";
import { makeTyper } from "./typing.js";

const SUB_HOLD_MS = 6000;
const STREAMER = "ded_tikhon";
const box = $("#messages");
export const scrollDown = () => { box.scrollTop = box.scrollHeight; };

export function clearChat() { box.innerHTML = ""; }

function newsCard(n) {
  const a = el("a", "news-card");
  a.href = /^https?:\/\//i.test(n.link) ? n.link : "#";
  a.target = "_blank"; a.rel = "noopener noreferrer";
  a.append(el("div", "src", `${n.source}${n.published_at ? " · " + fmtDate(n.published_at) : ""}`));
  a.append(el("div", "ttl", n.title));
  if (n.sample) a.append(el("div", "src sample", "пример: ленты новостей недоступны"));
  return a;
}

export function addMessage(m) {
  const row = el("div", `msg ${m.role}`);
  row.dataset.id = m.id || "";
  if (m.role === "viewer") {
    row.append(el("span", "nick", (session.viewer?.nickname || "зритель") + ":"));
    row.append(el("span", "text", m.content));
    row.append(el("span", "st"));
    setStatus(row, m.status || "ok");
  } else if (m.role === "tikhon") {
    row.append(el("span", "badge", "СТРИМЕР"));
    row.append(el("span", "nick", `${STREAMER}:`));
    row.append(el("span", "text", m.content));
    if (m.news) row.append(newsCard(m.news));
  } else {
    row.append(el("span", "text", m.content));
  }
  box.append(row);
  scrollDown();
  if (m.content) Scene.pushChat(m.role === "viewer" ? session.viewer?.nickname : m.role === "tikhon" ? STREAMER : "", m.content);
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

// --- субтитры ---------------------------------------------------------
const subs = $("#subtitles");
let subTimer = null;
function subtitle(text, hold) {
  clearTimeout(subTimer);
  subs.textContent = text;
  subs.classList.toggle("show", !!text);
  if (hold) subTimer = setTimeout(() => subs.classList.remove("show"), hold);
}

function showLag(on) { Scene.setLag(on); $("#lag").hidden = !on; }

// --- ход реплики Тихона ---------------------------------------------
// Каждое предложение Тихона — отдельное сообщение в чате, как пишут живые стримеры.
export async function runTurn(path, body, viewerRow) {
  const gen = session.gen;
  session.busy = true;
  let rows = [], finalize = null;
  const render = (parts) => {
    parts.forEach((p, i) => {
      if (!rows[i]) {
        if (rows.length) rows[rows.length - 1].querySelector(".text").classList.remove("cursor");
        const r = addMessage({ role: "tikhon", content: "" });
        r.querySelector(".text").classList.add("cursor");
        rows.push(r);
      }
      rows[i].querySelector(".text").textContent = p;
    });
  };
  const dropEmpty = () => {
    rows = rows.filter((r) => { const t = r.querySelector(".text"); t.classList.remove("cursor"); if (!t.textContent) { r.remove(); return false; } return true; });
  };
  const typer = makeTyper(gen, (parts) => {
    render(parts);
    subtitle(parts[parts.length - 1] || "");
    scrollDown();
  });
  // «прочитать» сообщение зрителя: тем дольше, чем оно длиннее
  const said = (body && body.text) || "";
  typer.readFor(said ? Math.min(3000, 800 + said.length * 25) : 400);
  try {
    const spoke = await streamEvents(path, body, (ev) => {
      if (gen !== session.gen) return;           // зритель сменился, этот поток уже не наш
      if (ev.type === "status") {
        if (ev.state === "reading") {
          if (viewerRow) { viewerRow.dataset.id = ev.message_id; setStatus(viewerRow, "ok"); }
          typingLine("Тихон читает чат…"); subtitle("…"); Scene.setReading(true);
        } else if (ev.state === "typing") {
          typingLine("Тихон печатает…");
        } else if (ev.state === "lag") {
          showLag(true);
        }
      } else if (ev.type === "token") {
        typer.pushSentence(ev.text);
      } else if (ev.type === "done") {
        const m = ev.message;
        finalize = typer.finish().then(() => {
          if (gen !== session.gen) return;
          const parts = typer.parts();
          render(parts);
          rows.forEach((r) => { r.dataset.id = m.id; r.querySelector(".text").classList.remove("cursor"); });
          if (m.news && rows.length) rows[rows.length - 1].append(newsCard(m.news));
          subtitle(parts[parts.length - 1] || "", SUB_HOLD_MS);
          if (m.pose) Scene.setPose(m.pose);
          parts.forEach((p) => Scene.pushChat(STREAMER, p));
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
    if (gen !== session.gen) return false;
    if (viewerRow) setStatus(viewerRow, "undelivered");
    dropEmpty();
    addMessage({ role: "service", content: "Нет связи со стримом. Напиши ещё раз чуть позже." });
    showLag(true);
    return false;
  } finally {
    typingLine("");
    Scene.setReading(false); Scene.setTalking(false);
    setTimeout(() => showLag(false), 2500);
    if (gen === session.gen) session.busy = false;
  }
}

// --- сообщение зрителя -------------------------------------------------
export async function sendMessage(text) {
  const row = addMessage({ role: "viewer", content: text, status: "pending" });
  const gen = session.gen;
  while (session.busy) await new Promise((r) => setTimeout(r, 200));   // дождаться реплики при молчании
  if (gen !== session.gen) return;
  await runTurn(`/api/viewers/${session.viewer.id}/messages`, { text }, row);
}

// --- броски при молчании --------------------------------------------
let rollTimer = null;
export function startRolls() {
  clearInterval(rollTimer);
  rollTimer = setInterval(async () => {
    if (!session.viewer || session.busy || document.hidden || Away.on) return;
    try { await runTurn(`/api/viewers/${session.viewer.id}/idle`, null, null); } catch (_) { /* тишина */ }
  }, session.rollSeconds * 1000);
}
export function stopRolls() { clearInterval(rollTimer); }

export async function loadHistory(viewerId) {
  const hist = await (await api(`/api/viewers/${viewerId}/messages?limit=40`)).json();
  hist.forEach(addMessage);
}
