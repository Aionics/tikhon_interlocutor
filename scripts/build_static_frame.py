"""Собирает статичный кадр стрима из слоёв (фон, сиденье, Тихон, спинка) -> frontend/images/static_frame.jpg.

Нужен как запасная картинка, если PixiJS не загрузился, и для README.
uv run python -m scripts.build_static_frame [поза]

Где стоят слои, берётся из frontend/images/scene_layout.json — того же файла, что читает сцена в браузере.
"""
from __future__ import annotations

import json
import sys

from PIL import Image

from backend.settings import ROOT

IMG = ROOT / "frontend" / "images"
LAYOUT = json.loads((IMG / "scene_layout.json").read_text(encoding="utf-8"))


def compose(pose: str = "normal") -> Image.Image:
    w, h = LAYOUT["frame"]["width"], LAYOUT["frame"]["height"]
    bg = next(IMG / f"bg_room_light.{e}" for e in ("png", "jpeg", "jpg") if (IMG / f"bg_room_light.{e}").exists())
    frame = Image.open(bg).convert("RGBA").resize((w, h))
    body = LAYOUT["body"]
    for name in ("chair_bottom", f"tikhon_{pose}", "chair_top"):
        p = IMG / f"{name}.png"
        if p.exists():
            layer = Image.open(p).convert("RGBA").resize((body["size"], body["size"]), Image.LANCZOS)
            frame.paste(layer, (body["x"], body["y"]), layer)
    return frame.convert("RGB")


if __name__ == "__main__":
    out = IMG / "static_frame.jpg"
    compose(sys.argv[1] if len(sys.argv) > 1 else "normal").save(out, quality=88)
    print(out)
