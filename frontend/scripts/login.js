// Вход: ник, прежние учётки, меню профиля. Вход под зрителем начинает его визит (приветствие Тихона).
import { api } from "./api.js";
import { renderAbout } from "./about_stream.js";
import { addMessage, clearChat, loadHistory, runTurn, startRolls, stopRolls } from "./chat.js";
import { $, el } from "./dom.js";
import { session } from "./session.js";

const loadViewers = async () => (await api("/api/viewers")).json();
const setChatEnabled = (on) => { $("#chat-input").disabled = !on; $("#chat-send").disabled = !on; };

async function login(nickname) {
  const v = await (await api("/api/viewers", { method: "POST", body: JSON.stringify({ nickname }) })).json();
  await enter(v);
}

export async function enter(v) {
  session.gen += 1;
  session.busy = false;
  session.viewer = v;
  localStorage.setItem("viewer_id", v.id);
  $("#login").hidden = true;
  $("#profile-avatar").textContent = v.nickname.slice(0, 1).toUpperCase();
  $("#pm-nick").textContent = v.nickname;
  setChatEnabled(true);
  clearChat();
  await loadHistory(v.id);
  addMessage({ role: "service", content: `${v.nickname} заходит на стрим` });
  await runTurn(`/api/viewers/${v.id}/greet`, null, null);
  startRolls();
  if (!$("#tab-about").hidden) renderAbout();
}

export async function showLogin() {
  session.prevViewer = session.viewer;
  session.viewer = null;
  stopRolls();
  setChatEnabled(false);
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
  if (!session.prevViewer) return;
  session.viewer = session.prevViewer;
  $("#login").hidden = true;
  setChatEnabled(true);
  startRolls();
}

export function setUpLogin() {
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
  $("#profile-btn").addEventListener("click", async (e) => {
    e.stopPropagation();
    const menu = $("#profile-menu");
    if (!menu.hidden) { menu.hidden = true; return; }
    const list = $("#pm-list");
    list.innerHTML = "";
    (await loadViewers()).filter((v) => v.id !== session.viewer?.id).forEach((v) => {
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
}
