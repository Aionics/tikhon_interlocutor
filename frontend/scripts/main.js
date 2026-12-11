// Точка входа интерфейса: вкладки, отправка сообщения, кнопка звука, состояние кадра с сервера, вход.
import { api } from "./api.js";
import { renderAbout } from "./about_stream.js";
import { Away } from "./away.js";
import { sendMessage } from "./chat.js";
import { $ } from "./dom.js";
import { enter, setUpLogin, showLogin } from "./login.js";
import { Scene } from "./scene.js";
import { session } from "./session.js";
import { Voice } from "./voice.js";

const SCENE_POLL_MS = 20000;

// общее состояние кадра: поза, настроение, игра, «за чаем», как часто бросать кубик при молчании
async function pollScene() {
  try {
    const s = await (await api("/api/scene")).json();
    session.rollSeconds = s.roll_seconds;
    Scene.update(s);
    if (s.away_seconds > 0) Away.start(s.away_seconds);
  } catch (_) { /* сцена живёт и без сервера */ }
}

// звук бормотания
const soundBtn = $("#sound-btn");
const paintSound = () => {
  soundBtn.textContent = Voice.enabled ? "🔊" : "🔇"; soundBtn.setAttribute("aria-pressed", String(Voice.enabled));
};
soundBtn.addEventListener("click", (e) => { e.stopPropagation(); Voice.toggle(); paintSound(); });
paintSound();

// отправка
$("#chat-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const input = $("#chat-input");
  const text = input.value.trim();
  if (!text || !session.viewer) return;
  input.value = "";
  sendMessage(text);
});

// вкладки
document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => {
  document.querySelectorAll(".tab").forEach((x) => { x.classList.toggle("active", x === t); x.setAttribute("aria-selected", x === t); });
  $("#tab-chat").hidden = t.dataset.tab !== "chat";
  $("#tab-about").hidden = t.dataset.tab !== "about";
  if (t.dataset.tab === "about") renderAbout();
}));

setUpLogin();

// старт: сначала состояние кадра (оттуда и шаг бросков), потом прежний зритель или вход
(async () => {
  await pollScene();
  setInterval(pollScene, SCENE_POLL_MS);
  const id = localStorage.getItem("viewer_id");
  if (id) {
    try { await enter(await (await api(`/api/viewers/${id}`)).json()); return; } catch (_) { localStorage.removeItem("viewer_id"); }
  }
  showLogin();
})();
