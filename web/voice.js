// Бормотание Тихона: формантный синтез на Web Audio.
// Один непрерывный «голосовой» сигнал (пила, как связки) идёт через три полосовых фильтра —
// резонансы рта. Частоты фильтров плавно скользят от гласной к гласной печатаемого текста,
// согласные дают провал громкости или короткий шум, пробел — лёгкое приседание, знаки — паузу,
// к концу фразы тон опускается, на вопросе поднимается. Слов не разобрать, но слышно, что говорит.
(() => {
  "use strict";
  const KEY = "tikhon_sound";
  let enabled = localStorage.getItem(KEY) !== "off";

  // форманты F1, F2, F3 (Гц) для мужского голоса, чуть ниже обычного: старик
  const K = 0.86;
  const F = {
    "а": [730, 1090, 2440], "о": [570, 840, 2410], "у": [300, 870, 2240], "ы": [400, 1500, 2300],
    "э": [530, 1840, 2480], "и": [270, 2290, 3010], "е": [450, 1950, 2600],
  };
  const ALIAS = { "я": "а", "ё": "о", "ю": "у" };
  const HISS = "сшщчцфхзж";            // шипящие и свистящие: шум
  const BASE_F0 = 78;                   // низкий голос
  const VOLUME = 0.22;                  // общая громкость бормотания

  let c = null, src = null, vib = null, vibGain = null, filters = [], voice = null, noiseGain = null, master = null;
  let talking = false, f0 = BASE_F0;

  function build() {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return null;
    c = new AC();
    master = c.createGain(); master.gain.value = enabled ? VOLUME : 0;
    const out = c.createBiquadFilter(); out.type = "lowpass"; out.frequency.value = 3200;   // глуховато, «сквозь бороду»
    master.connect(out).connect(c.destination);

    voice = c.createGain(); voice.gain.value = 0;
    voice.connect(master);
    src = c.createOscillator(); src.type = "sawtooth"; src.frequency.value = BASE_F0;
    // дрожание голоса: медленное вибрато
    vib = c.createOscillator(); vib.frequency.value = 4.6;
    vibGain = c.createGain(); vibGain.gain.value = 1.6;
    vib.connect(vibGain).connect(src.frequency);
    const levels = [1.0, 0.55, 0.22], widths = [90, 110, 160];
    filters = F["э"].map((f, i) => {
      const bp = c.createBiquadFilter(); bp.type = "bandpass"; bp.frequency.value = f * K; bp.Q.value = (f * K) / widths[i];
      const g = c.createGain(); g.gain.value = levels[i] * 3.2;
      src.connect(bp).connect(g).connect(voice);
      return bp;
    });
    // шум для согласных
    const buf = c.createBuffer(1, c.sampleRate, c.sampleRate);
    const d = buf.getChannelData(0);
    for (let i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1;
    const noise = c.createBufferSource(); noise.buffer = buf; noise.loop = true;
    const hp = c.createBiquadFilter(); hp.type = "highpass"; hp.frequency.value = 2500;
    noiseGain = c.createGain(); noiseGain.gain.value = 0;
    noise.connect(hp).connect(noiseGain).connect(master);
    src.start(); vib.start(); noise.start();
    return c;
  }

  function unlock() { if (!c) build(); if (c && c.state === "suspended") c.resume(); }
  ["pointerdown", "keydown"].forEach((ev) => window.addEventListener(ev, unlock, { passive: true }));

  const ready = () => c && c.state === "running";
  const to = (param, value, tc) => { param.cancelScheduledValues(c.currentTime); param.setTargetAtTime(value, c.currentTime, tc); };

  function vowel(v) {
    const t = c.currentTime;
    F[v].forEach((f, i) => filters[i].frequency.setTargetAtTime(f * K, t, 0.05));   // плавный переезд, без щелчков
    f0 = Math.max(64, Math.min(96, f0 + (Math.random() - 0.5) * 10));            // интонация «гуляет»
    src.frequency.setTargetAtTime(f0, t, 0.06);
    to(voice.gain, 1, 0.02);
  }

  function consonant(ch) {
    const t = c.currentTime;
    voice.gain.cancelScheduledValues(t);
    voice.gain.setTargetAtTime(HISS.includes(ch) ? 0.15 : 0.4, t, 0.012);      // провал между слогами
    voice.gain.setTargetAtTime(0.9, t + 0.045, 0.02);
    if (HISS.includes(ch)) {
      noiseGain.gain.cancelScheduledValues(t);
      noiseGain.gain.setTargetAtTime(0.09, t, 0.008);
      noiseGain.gain.setTargetAtTime(0, t + 0.05, 0.015);
    }
  }

  function phraseEnd(ch) {
    const t = c.currentTime;
    if (ch === "?") src.frequency.setTargetAtTime(BASE_F0 * 1.25, t, 0.05);   // вопрос: тон вверх
    else src.frequency.setTargetAtTime(BASE_F0 * 0.82, t, 0.08);              // точка: тон вниз
    voice.gain.cancelScheduledValues(t);
    voice.gain.setTargetAtTime(0, t + 0.08, 0.04);
    f0 = BASE_F0;
  }

  window.Voice = {
    begin() { talking = true; },
    end() { talking = false; if (ready()) to(voice.gain, 0, 0.05); },
    // вызывается на каждый напечатанный символ
    say(raw) {
      if (!enabled || !talking || !ready()) return;
      const ch = raw.toLowerCase();
      const v = ALIAS[ch] || ch;
      if (F[v]) vowel(v);
      else if (/[а-яa-z]/.test(ch)) consonant(ch);
      else if (ch === " ") to(voice.gain, 0, 0.012);                                     // между словами замолкает
      else if (",;:—–".includes(ch)) to(voice.gain, 0, 0.03);                            // короткая пауза
      else if (".!?…".includes(ch)) phraseEnd(ch);
    },
    get enabled() { return enabled; },
    toggle() {
      enabled = !enabled; localStorage.setItem(KEY, enabled ? "on" : "off");
      if (enabled) unlock();
      if (master) master.gain.setTargetAtTime(enabled ? VOLUME : 0, c.currentTime, 0.05);
      return enabled;
    },
  };
})();
