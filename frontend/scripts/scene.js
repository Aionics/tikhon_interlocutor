// Сцена стрима на PixiJS (DESIGN 4.5, PLAN T14).
// Слои: комната (светлая + затемнённая копия, смешение по настроению), свет лампы,
// монитор с блочной игрой и пиксельной копией чата, цифровые часы, Тихон (дыхание,
// колыхание шерсти, позы), пар над кружкой, зерно, «лаг» с помехами.
// Если PixiJS не загрузился, остаётся статичный кадр (CSS-фон).
(() => {
  "use strict";
  const root = document.getElementById("scene");
  const W = 1344, H = 756;                       // координаты исходного кадра
  const IMG = "/images/";
  const POSES = ["normal", "happy", "gloomy", "sleepy", "reading"];
  const SCREEN = [[762, 173], [1002, 185], [1002, 373], [762, 337]];   // углы экрана монитора: ЛВ, ПВ, ПН, ЛН
  const CLOCK = { x: 540, y: 62, w: 132, h: 46 };
  const LAMP = { x: 670, y: 222 };
  const MUG = { x: 1080, y: 470 };                // низ кружки на столе (кружку рисует код)
  // слои Тихона и кресла (квадратные PNG 1024×1024 из assets/images) ставятся в этот квадрат кадра;
  // подобрано по исходному кадру, см. tools/compose_frame.py
  const BODY = { x: 164, y: 96, size: 681 };

  const chatLines = [];
  const st = { pose: "normal", reading: false, talking: false, lag: false, away: false, energy: 0, valence: 0.1, game: "", t: 0 };
  const api = {
    setPose(p) { st.pose = POSES.includes(p) ? p : "normal"; },
    setReading(on) { st.reading = !!on; },
    setTalking(on) { st.talking = !!on; },
    setLag(on) { st.lag = !!on; root.classList.toggle("lagging", st.lag); },
    setAway(on) { st.away = !!on; },
    pushChat(nick, text) {
      if (!text) return;
      chatLines.push({ nick: nick || "", text });
      while (chatLines.length > 6) chatLines.shift();
    },
    state: st,
  };
  window.Scene = api;

  // статичный кадр на случай, если PixiJS не загрузится
  const STATIC = "/images/static_frame.jpg";
  root.style.background = `#000 url(${STATIC}) center/cover no-repeat`;
  if (!window.PIXI) return;
  const P = window.PIXI;

  // --- блочная игра на мониторе (своя, на canvas) --------------------
  const GW = 160, GH = 100, TILE = 5;
  const game = document.createElement("canvas");
  game.width = GW; game.height = GH;
  const g = game.getContext("2d");
  g.imageSmoothingEnabled = false;
  const COLS = 400;
  const heights = [];
  let h = 12;
  for (let i = 0; i < COLS; i++) {          // рельеф: случайное блуждание, по кругу
    h += Math.round((Math.random() - 0.5) * 2);
    h = Math.max(7, Math.min(15, h));
    heights.push(h);
  }
  const trees = new Set(Array.from({ length: 30 }, () => Math.floor(Math.random() * COLS)));
  const placed = new Map();                 // блоки, которые «ставит» Тихон

  function skyColor() {
    const hour = new Date().getHours() + new Date().getMinutes() / 60;
    if (hour < 6 || hour >= 21) return "#0b1030";
    if (hour < 8) return "#e59a6b";
    if (hour >= 18) return "#d9805a";
    return "#79b6ff";
  }

  function drawGame(t) {
    const scroll = (t * 0.6) % (COLS * TILE);
    const sky = skyColor();
    g.fillStyle = sky; g.fillRect(0, 0, GW, GH);
    const night = sky === "#0b1030";
    g.fillStyle = night ? "#e9e9ff" : "#fff3a0";
    g.fillRect(GW - 26, 10, 8, 8);           // луна или солнце
    const first = Math.floor(scroll / TILE);
    const off = scroll % TILE;
    for (let c = 0; c <= GW / TILE + 1; c++) {
      const col = (first + c) % COLS;
      const hh = heights[col];
      const x = c * TILE - off;
      for (let r = 0; r < GH / TILE; r++) {
        const y = GH - (r + 1) * TILE;
        if (r < hh - 3) g.fillStyle = (r + col) % 7 === 0 ? "#6b6b6b" : "#7d7d7d";
        else if (r < hh - 1) g.fillStyle = "#8a5a2b";
        else if (r === hh - 1) g.fillStyle = "#4fa83d";
        else continue;
        g.fillRect(x, y, TILE, TILE);
      }
      if (trees.has(col)) {
        const top = GH - hh * TILE;
        g.fillStyle = "#6b4423"; g.fillRect(x, top - 3 * TILE, TILE, 3 * TILE);
        g.fillStyle = "#2f7d32"; g.fillRect(x - TILE, top - 5 * TILE, 3 * TILE, 2 * TILE);
      }
      const p = placed.get(col);
      if (p) { g.fillStyle = "#b08850"; g.fillRect(x, GH - (hh + p) * TILE, TILE, p * TILE); }
    }
    // персонаж в середине экрана
    const pc = (first + Math.floor(GW / TILE / 2)) % COLS;
    const py = GH - heights[pc] * TILE;
    const bob = Math.floor(t / 8) % 2;
    g.fillStyle = "#c9c9c9"; g.fillRect(GW / 2 - 2, py - 10 - bob, 5, 5);   // седая голова
    g.fillStyle = "#a0703c"; g.fillRect(GW / 2 - 2, py - 5, 5, 5);           // свитер
    if (Math.random() < 0.004) placed.set((pc + 2) % COLS, 1 + Math.floor(Math.random() * 3));
    if (night && Math.random() < 0.5) {      // ночью зомби вдалеке
      g.fillStyle = "#3f8f4f"; g.fillRect(GW - 30, GH - heights[(first + 26) % COLS] * TILE - 10, 4, 10);
    }
    // пиксельная копия чата поверх игры, в плохом качестве
    const lines = chatLines.slice(-4);
    if (lines.length) {
      g.fillStyle = "rgba(0,0,0,.55)";
      g.fillRect(GW - 74, 4, 70, 6 + lines.length * 9);
      g.font = "7px monospace";
      lines.forEach((l, i) => {
        g.fillStyle = l.nick === "ded_tikhon" ? "#f0c060" : "#9cc8ff";
        g.fillText((l.nick ? l.nick.slice(0, 6) + ": " : "") + l.text.slice(0, 14), GW - 72, 12 + i * 9);
      });
    }
    // строка «что делаю» снизу
    g.fillStyle = "rgba(0,0,0,.5)"; g.fillRect(0, GH - 9, GW, 9);
    g.fillStyle = "#fff"; g.font = "7px monospace";
    g.fillText(st.game ? st.game.slice(0, 34) : "Minecraft", 2, GH - 2);
  }

  // --- запуск PixiJS --------------------------------------------------
  (async () => {
    const app = new P.Application();
    await app.init({ resizeTo: root, background: "#000", antialias: false, autoDensity: true, resolution: Math.min(window.devicePixelRatio || 1, 2) });
    root.style.background = "#000";
    root.appendChild(app.canvas);

    const tryLoad = async (url) => { try { return await P.Assets.load(url); } catch (_) { return null; } };
    // картинки из design/ASSETS.md подхватываются сами: png или jpeg, любого размера (растягиваются на кадр)
    const firstOf = async (...urls) => { for (const u of urls) { const t = await tryLoad(u); if (t) return t; } return null; };
    const bgTex = await firstOf(IMG + "bg_room_light.png", IMG + "bg_room_light.jpeg", IMG + "bg_room_light.jpg");
    const darkTex = await firstOf(IMG + "bg_room_dark.png", IMG + "bg_room_dark.jpeg", IMG + "bg_room_dark.jpg");
    // позы: tikhon_<поза>.png с прозрачностью, квадрат 1024 (ставится в BODY);
    // кресло делится на сиденье (под Тихоном) и спинку (перед ним, камера сзади)
    const poseTex = {};
    for (const p of POSES) poseTex[p] = await tryLoad(`${IMG}tikhon_${p}.png`);
    const seatTex = await tryLoad(IMG + "chair_bottom.png");
    const backTex = await tryLoad(IMG + "chair_top.png");
    if (!bgTex || !poseTex.normal) { root.style.background = `#000 url(${STATIC}) center/cover no-repeat`; app.canvas.remove(); return; }
    [bgTex, darkTex, seatTex, backTex, ...Object.values(poseTex)].forEach((t) => { if (t) t.source.scaleMode = "linear"; });

    const world = new P.Container();
    app.stage.addChild(world);

    // комната: светлая и тёмная копии, смешение по настроению
    const fit = (spr) => { spr.width = W; spr.height = H; return spr; };
    const bgLight = fit(new P.Sprite(bgTex));
    const bgDark = fit(new P.Sprite(darkTex || bgTex));
    if (!darkTex) {
      const cm = new P.ColorMatrixFilter();
      cm.brightness(0.45, false); cm.saturate(-0.35, true); cm.tint(0x6070a0, true);
      bgDark.filters = [cm];
    }
    world.addChild(bgLight, bgDark);

    // экран монитора
    const gameTex = P.Texture.from(game);
    gameTex.source.scaleMode = "nearest";
    let screen;
    if (P.PerspectiveMesh) {
      screen = new P.PerspectiveMesh({ texture: gameTex, verticesX: 8, verticesY: 8,
        x0: SCREEN[0][0], y0: SCREEN[0][1], x1: SCREEN[1][0], y1: SCREEN[1][1],
        x2: SCREEN[2][0], y2: SCREEN[2][1], x3: SCREEN[3][0], y3: SCREEN[3][1] });
    } else {
      screen = new P.Sprite(gameTex);
      screen.position.set(SCREEN[0][0], SCREEN[0][1]);
      screen.width = SCREEN[1][0] - SCREEN[0][0]; screen.height = SCREEN[3][1] - SCREEN[0][1];
    }
    screen.alpha = 0.92;
    world.addChild(screen);
    const screenGlow = new P.Graphics().rect(740, 160, 300, 240).fill({ color: 0x79b6ff, alpha: 0.05 });
    screenGlow.blendMode = "add";
    world.addChild(screenGlow);

    // цифровые часы на стене: реальное время по Москве
    const clockBox = new P.Graphics()
      .roundRect(CLOCK.x, CLOCK.y, CLOCK.w, CLOCK.h, 4).fill({ color: 0x111111 })
      .roundRect(CLOCK.x, CLOCK.y, CLOCK.w, CLOCK.h, 4).stroke({ color: 0x3a2a1a, width: 3 });
    const clockText = new P.Text({ text: "00:00", style: { fontFamily: "Courier New, monospace", fontSize: 34, fontWeight: "700", fill: 0xff5533, letterSpacing: 2 } });
    clockText.anchor.set(0.5); clockText.position.set(CLOCK.x + CLOCK.w / 2, CLOCK.y + CLOCK.h / 2 + 1);
    const clockGlow = new P.Graphics().roundRect(CLOCK.x - 6, CLOCK.y - 6, CLOCK.w + 12, CLOCK.h + 12, 8).fill({ color: 0xff5533, alpha: 0.08 });
    clockGlow.blendMode = "add";
    world.addChild(clockGlow, clockBox, clockText);
    const mskFmt = new Intl.DateTimeFormat("ru-RU", { timeZone: "Europe/Moscow", hour: "2-digit", minute: "2-digit" });
    const mskTime = () => mskFmt.format(new Date());
    let clockAt = 0;

    // Тихон
    const tikhon = new P.Container();
    const place = (spr) => { spr.position.set(BODY.x, BODY.y); spr.width = spr.height = BODY.size; return spr; };
    if (seatTex) world.addChild(place(new P.Sprite(seatTex)));
    const pivot = { x: 470, y: 640 };          // сиденье: дыхание от него
    tikhon.pivot.set(pivot.x, pivot.y); tikhon.position.set(pivot.x, pivot.y);
    const bodyA = place(new P.Sprite(poseTex.normal));
    const bodyB = place(new P.Sprite(poseTex.normal));
    bodyB.alpha = 0;
    tikhon.addChild(bodyA, bodyB);
    const poseFilter = new P.ColorMatrixFilter();
    // колыхание шерсти: волна смещения по карте шума
    const noise = document.createElement("canvas");
    noise.width = noise.height = 64;
    const nctx = noise.getContext("2d");
    for (let y = 0; y < 64; y++) for (let x = 0; x < 64; x++) {
      const v = 128 + 60 * Math.sin(x / 5) * Math.cos(y / 7);
      nctx.fillStyle = `rgb(${v},${128 + 50 * Math.sin(y / 6)},128)`; nctx.fillRect(x, y, 1, 1);
    }
    const noiseTex = P.Texture.from(noise);
    noiseTex.source.addressMode = "repeat";
    const noiseSprite = new P.Sprite(noiseTex);
    noiseSprite.scale.set(6);
    noiseSprite.renderable = false;
    world.addChild(noiseSprite);      // карта смещения для фильтра: в сцене, но не рисуется
    const wave = new P.DisplacementFilter({ sprite: noiseSprite, scale: 3 });
    tikhon.filters = [wave, poseFilter];
    world.addChild(tikhon);
    if (backTex) world.addChild(place(new P.Sprite(backTex)));
    let shownPose = "normal", fade = 1;

    // свет лампы
    const glowCanvas = document.createElement("canvas");
    glowCanvas.width = glowCanvas.height = 256;
    const gc = glowCanvas.getContext("2d");
    const grad = gc.createRadialGradient(128, 128, 0, 128, 128, 128);
    grad.addColorStop(0, "rgba(255,210,140,0.9)"); grad.addColorStop(0.35, "rgba(255,170,80,0.35)"); grad.addColorStop(1, "rgba(255,150,60,0)");
    gc.fillStyle = grad; gc.fillRect(0, 0, 256, 256);
    const glow = new P.Sprite(P.Texture.from(glowCanvas));
    glow.anchor.set(0.5); glow.position.set(LAMP.x, LAMP.y + 40); glow.scale.set(2.4, 1.8);
    glow.blendMode = "add";
    world.addChild(glow);

    // кружка на столе и пар над ней
    const mug = new P.Graphics()
      .rect(MUG.x - 12, MUG.y - 22, 24, 22).fill({ color: 0xd9d2c3 })
      .rect(MUG.x - 12, MUG.y - 22, 24, 4).fill({ color: 0x5a3a22 })
      .rect(MUG.x + 12, MUG.y - 17, 7, 12).stroke({ color: 0xd9d2c3, width: 3 })
      .rect(MUG.x - 12, MUG.y - 22, 24, 22).stroke({ color: 0x2a2018, width: 2 });
    const mugShadow = new P.Graphics().ellipse(MUG.x + 2, MUG.y, 17, 4).fill({ color: 0x000000, alpha: 0.3 });
    world.addChild(mugShadow, mug);
    const steam = new P.Container();
    world.addChild(steam);
    const puffs = [];
    function puff() {
      const s = new P.Graphics().circle(0, 0, 3 + Math.random() * 3).fill({ color: 0xffffff, alpha: 1 });
      s.position.set(MUG.x + (Math.random() - 0.5) * 10, MUG.y - 24);
      s.alpha = 0.0; s.vx = (Math.random() - 0.5) * 0.15; s.life = 0;
      steam.addChild(s); puffs.push(s);
    }

    // зерно и «лаг» на весь кадр
    const grain = new P.NoiseFilter({ noise: 0.06, seed: Math.random() });
    const lagShift = new P.ColorMatrixFilter();
    const calmFilters = [grain], lagFilters = [grain, lagShift];
    world.filters = calmFilters;
    let lagOn = false, baseX = 0;

    // вписать кадр «cover» в свободную от оверлея часть
    function layout() {
      const vw = app.screen.width, vh = app.screen.height;
      const narrow = vw <= 900;
      const ov = narrow ? 0 : Math.min(380, vw * 0.3);
      const freeW = vw - ov;
      const scale = Math.max(vw / W, vh / H);
      world.scale.set(scale);
      // центр свободной области смотрит на Тихона и стол (x ≈ 640 в кадре)
      let x = freeW / 2 - 640 * scale;
      x = Math.min(0, Math.max(vw - W * scale, x));
      let y = (vh - H * scale) / 2;
      if (narrow) y = Math.min(0, Math.max(vh - H * scale, vh * 0.27 - 400 * scale));
      world.position.set(x, y);
    }
    app.renderer.on("resize", layout);
    layout();

    // общее состояние сцены с сервера: поза, настроение, игра
    async function poll() {
      try {
        const s = await (await fetch("/api/scene")).json();
        st.energy = s.energy; st.valence = s.valence; st.game = s.game;
        if (s.away_seconds > 0 && window.Away) window.Away.start(s.away_seconds);
        if (!st.talking && !st.reading) st.pose = s.pose;
      } catch (_) { /* сцена живёт и без сервера */ }
    }
    poll(); setInterval(poll, 20000);

    let lastClock = "";
    app.ticker.add((tk) => { try { tick(tk); } catch (e) { console.warn("scene tick", e); } });
    function tick(tk) {
      const dt = tk.deltaTime;
      st.t += dt;
      const t = st.t;

      // свет по настроению: мрачно — темнее и холоднее
      const light = Math.max(0.15, Math.min(1, 0.6 + 0.35 * st.valence + 0.2 * st.energy));
      bgDark.alpha += ((1 - light) - bgDark.alpha) * 0.02;
      glow.alpha = (0.25 + 0.3 * light) * (0.96 + 0.04 * Math.sin(t * 0.7) + (Math.random() < 0.01 ? -0.15 : 0));

      // поза: плавная смена картинки; если картинки нет — оттенок
      const want = st.reading && poseTex.reading ? "reading" : st.pose;
      if (want !== shownPose && fade >= 1) {          // новая поза только после окончания смены
        bodyB.texture = poseTex[want] || poseTex.normal;
        shownPose = want; fade = 0;
      }
      if (fade < 1) {
        fade = Math.min(1, fade + 0.02 * dt);
        bodyB.alpha = fade; bodyA.alpha = 1 - fade * 0.999;
        if (fade >= 1) { bodyA.texture = bodyB.texture; bodyA.alpha = 1; bodyB.alpha = 0; }
      }
      poseFilter.reset();
      if (!poseTex[shownPose] || shownPose === "normal") {
        if (shownPose === "gloomy") { poseFilter.saturate(-0.3, true); poseFilter.brightness(0.85, true); }
        else if (shownPose === "happy") { poseFilter.brightness(1.08, true); poseFilter.saturate(0.15, true); }
        else if (shownPose === "sleepy") { poseFilter.brightness(0.8, true); }
      }

      // ушёл за чаем: пустое кресло, кружку унёс с собой
      tikhon.visible = !st.away;
      mug.visible = mugShadow.visible = steam.visible = !st.away;

      // дыхание, движения, чтение, речь
      const sleepy = shownPose === "sleepy";
      const breath = Math.sin(t * (sleepy ? 0.035 : 0.055));
      tikhon.scale.set(1 + breath * 0.002, 1 + breath * (sleepy ? 0.008 : 0.005));
      let rot = sleepy ? 0.012 + 0.006 * Math.sin(t * 0.01) : 0.002 * Math.sin(t * 0.013);
      if (st.reading) rot += 0.01;                       // наклонился к монитору читать чат
      tikhon.rotation += (rot - tikhon.rotation) * 0.05;
      tikhon.position.y = pivot.y + (st.talking ? Math.sin(t * 0.5) * 0.8 : 0);
      noiseSprite.x = (t * 0.4) % 384; noiseSprite.y = Math.sin(t * 0.01) * 20;
      wave.scale.x = wave.scale.y = sleepy ? 1.5 : 3;

      // игра на мониторе
      if (Math.floor(t) % 2 === 0) { drawGame(t); gameTex.source.update(); }
      screenGlow.alpha = 0.6 + 0.4 * Math.sin(t * 0.05);

      // часы
      if (performance.now() - clockAt > 1000) {
        clockAt = performance.now();
        const now = mskTime();
        if (now !== lastClock) { clockText.text = now; lastClock = now; }
      }
      clockText.alpha = Math.floor(t / 30) % 2 ? 1 : 0.96;

      // пар
      if (Math.random() < 0.08 * dt) puff();
      for (let i = puffs.length - 1; i >= 0; i--) {
        const s = puffs[i];
        s.life += dt; s.y -= 0.25 * dt; s.x += s.vx * dt + Math.sin((s.life + i) * 0.05) * 0.1;
        s.alpha = Math.min(0.18, s.life / 60) * Math.max(0, 1 - s.life / 160);
        s.scale.set(1 + s.life / 80);
        if (s.life > 160) { steam.removeChild(s); s.destroy(); puffs.splice(i, 1); }
      }

      // зерно и лаг
      grain.seed = Math.random();
      if (st.lag) {
        if (!lagOn) { lagOn = true; grain.noise = 0.35; world.filters = lagFilters; baseX = world.x; }
        lagShift.reset(); lagShift.hue(Math.random() * 40 - 20, false);
        world.x = baseX + (Math.random() - 0.5) * 8;
      } else if (lagOn) {
        lagOn = false; grain.noise = 0.06; world.filters = calmFilters; layout();
      }
    }
  })().catch((e) => {
    console.warn("Сцена PixiJS не запустилась, показываю статичный кадр:", e);
    root.querySelectorAll("canvas").forEach((c) => c.remove());
    root.style.background = `#000 url(${STATIC}) center/cover no-repeat`;
  });
})();
