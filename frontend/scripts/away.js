// «Ушёл за чаем»: упёрлись в лимит модели. Пустая комната и надпись с обратным отсчётом;
// пока он не вернулся, молчим.
import { $ } from "./dom.js";
import { Scene } from "./scene.js";

let until = 0, timer = null;

function tick() {
  const left = Math.ceil((until - Date.now()) / 1000);
  if (left <= 0) {
    clearInterval(timer); timer = null;
    $("#away").hidden = true; Scene.setAway(false);
    return;
  }
  $("#away-left").textContent = `вернётся через ${left} с`;
}

export const Away = {
  start(seconds) {
    until = Math.max(until, Date.now() + seconds * 1000);
    $("#away").hidden = false; Scene.setAway(true);
    if (!timer) timer = setInterval(tick, 1000);
    tick();
  },
  get on() { return Date.now() < until; },
};
