// Печать по буквам. Ответ приходит быстро, а Тихон «печатает» его по одной букве с живым ритмом:
// своя скорость на каждую реплику (бодрый быстрее, сонный медленнее), разный темп по словам,
// длинные слова медленнее, иногда заминка «подумать», пауза после каждого предложения.
// Сервер присылает ответ целыми предложениями; каждое становится отдельным сообщением в чате.
// Бормотание идёт в такт.
import { Scene } from "./scene.js";
import { Voice } from "./voice.js";
import { session } from "./session.js";

const rnd = (a, b) => a + Math.random() * (b - a);

// onText(parts): напечатанная часть каждого предложения, по порядку
export function makeTyper(gen, onText) {
  let target = "", shown = 0, timer = null, startAt = 0, started = false, waiters = [];
  const ends = [];                        // где в target кончается каждое предложение
  const baseCps = (11 + Math.random() * 6) * (1 + 0.25 * Scene.state.energy);    // знаков в секунду на эту реплику
  let wordMul = 1;

  const parts = () => ends.map((end, i) => target.slice(i ? ends[i - 1] : 0, Math.min(end, shown)).trim()).filter(Boolean);

  function nextWord() {
    const rest = target.slice(shown);
    const len = (rest.match(/^[^\s]+/) || [""])[0].length;
    wordMul = rnd(0.7, 1.35) * (len > 8 ? 1.25 : 1);                  // длинное слово печатает медленнее
    return Math.random() < 0.07 ? rnd(350, 900) : 0;                   // изредка задумался
  }
  function delayFor(ch) {
    if (ends.includes(shown)) return rnd(800, 1400);                     // конец предложения = новое сообщение
    if (",;:—.!?…".includes(ch)) return rnd(200, 340);
    if (ch === " ") return rnd(70, 140) + nextWord();                    // пауза между словами слышна
    return (1000 / baseCps) * wordMul * rnd(0.6, 1.5);                  // каждая буква чуть неровно
  }
  const done = () => {
    Voice.end();
    waiters.forEach((w) => w()); waiters = [];
  };
  function tick() {
    timer = null;
    if (gen !== session.gen) { done(); return; }
    if (!started) {
      const wait = startAt - Date.now();
      if (wait > 0) { timer = setTimeout(tick, wait); return; }
      started = true; Scene.setReading(false); Scene.setTalking(true);
      Voice.begin();
      nextWord();
    }
    if (shown >= target.length) { Scene.setTalking(false); done(); return; }
    const ch = target[shown++];
    onText(parts());
    Voice.say(ch);
    timer = setTimeout(tick, delayFor(ch));
  }
  return {
    readFor(ms) { startAt = Date.now() + ms; },
    pushSentence(text) { target += text; ends.push(target.length); if (!timer) tick(); },
    parts,
    finish() { return new Promise((res) => { if (!timer && shown >= target.length) res(); else waiters.push(res); }); },
    skip() { clearTimeout(timer); timer = null; shown = target.length; onText(parts()); done(); },
  };
}
