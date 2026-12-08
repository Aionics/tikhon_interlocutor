// Временная сцена (T13): статичный кадр комнаты. Полная сцена на PixiJS — T14.
(() => {
  const root = document.getElementById("scene");
  root.style.background = "#000 url(/assets/images/1.jpeg) center/cover no-repeat";
  window.Scene = {
    setPose() {}, setReading() {}, setTalking() {}, pushChat() {},
    setLag(on) { root.style.filter = on ? "contrast(1.4) saturate(.4)" : ""; },
  };
})();
