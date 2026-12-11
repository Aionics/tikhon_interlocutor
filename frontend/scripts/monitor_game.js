// Блочная игра на мониторе Тихона: своя, на canvas. Рельеф, деревья, блоки, которые он «ставит»,
// небо по времени суток, ночью зомби. Сверху пиксельная копия чата, снизу строка «что делаю».
const GW = 160, GH = 100, TILE = 5;
export const gameCanvas = document.createElement("canvas");
gameCanvas.width = GW; gameCanvas.height = GH;
const g = gameCanvas.getContext("2d");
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

export function drawGame(t, chatLines, activity) {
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
  g.fillText(activity ? activity.slice(0, 34) : "Minecraft", 2, GH - 2);
}
