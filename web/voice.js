// Бормотание Тихона (mumble speech): на каждый слог короткий низкий звук, синтез через Web Audio.
// Слов не разобрать, но слышно, что он говорит. Высота зависит от гласной и чуть «плавает».
(() => {
  "use strict";
  const KEY = "tikhon_sound";
  let ctx = null, master = null;
  let enabled = localStorage.getItem(KEY) !== "off";

  // гласная → смещение высоты в полутонах (у = ниже, и = выше): даёт «интонацию»
  const VOWELS = { "а": 2, "о": 0, "у": -2, "ы": -1, "э": 1, "е": 3, "ё": 1, "и": 5, "ю": 1, "я": 3 };
  const BASE_HZ = 105;           // низкий старческий голос

  function ensure() {
    if (ctx) return ctx;
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return null;
    ctx = new AC();
    master = ctx.createGain();
    master.gain.value = 0.18;
    const lp = ctx.createBiquadFilter();       // глуховатый тембр
    lp.type = "lowpass"; lp.frequency.value = 1400; lp.Q.value = 0.7;
    master.connect(lp).connect(ctx.destination);
    return ctx;
  }

  // браузер разрешает звук только после действия пользователя
  function unlock() { const c = ensure(); if (c && c.state === "suspended") c.resume(); }
  ["pointerdown", "keydown"].forEach((ev) => window.addEventListener(ev, unlock, { passive: true }));

  let drift = 0, lastAt = 0;
  function blip(ch) {
    if (!enabled) return;
    const c = ensure();
    if (!c || c.state !== "running") return;
    const now = c.currentTime;
    if (now - lastAt < 0.06) return;          // не чаще слога: иначе выходит жужжание
    lastAt = now;
    drift = Math.max(-3, Math.min(3, drift + (Math.random() - 0.5) * 1.5));
    const semis = (VOWELS[ch] || 0) + drift;
    const f = BASE_HZ * Math.pow(2, semis / 12);
    const dur = 0.07 + Math.random() * 0.03;
    const o1 = c.createOscillator(), o2 = c.createOscillator(), g = c.createGain();
    o1.type = "triangle"; o1.frequency.value = f;
    o2.type = "square"; o2.frequency.value = f * 2.01;   // немного хрипотцы
    const g2 = c.createGain(); g2.gain.value = 0.18;
    o1.connect(g); o2.connect(g2).connect(g); g.connect(master);
    g.gain.setValueAtTime(0.0001, now);
    g.gain.exponentialRampToValueAtTime(1, now + 0.012);
    g.gain.exponentialRampToValueAtTime(0.0001, now + dur);
    o1.frequency.exponentialRampToValueAtTime(f * 0.92, now + dur);   // слог чуть «падает»
    [o1, o2].forEach((o) => { o.start(now); o.stop(now + dur + 0.02); });
  }

  window.Voice = {
    // звучат только гласные: один звук на слог
    say(ch) { if (VOWELS[ch.toLowerCase()] !== undefined) blip(ch.toLowerCase()); },
    get enabled() { return enabled; },
    toggle() { enabled = !enabled; localStorage.setItem(KEY, enabled ? "on" : "off"); if (enabled) unlock(); return enabled; },
  };
})();
