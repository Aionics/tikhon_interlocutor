"""Собирает статичный кадр стрима из слоёв (фон, сиденье, Тихон, спинка) -> web/img/frame.jpg.

Нужен как запасная картинка, если PixiJS не загрузился, и для README.
uv run python tools/compose_frame.py [поза]

Квадрат BODY совпадает с web/scene.js. Он подобран по исходному кадру с Тихоном:
перебором масштаба и сдвига слоя «Тихон в кресле» до минимальной разницы с кадром.
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
IMG = ROOT / "assets" / "images"
W, H = 1344, 756
BODY = (164, 96, 681)   # x, y, сторона квадрата; как в web/scene.js


def compose(pose: str = "normal") -> Image.Image:
    bg = next(IMG / f"bg_room_light.{e}" for e in ("png", "jpeg", "jpg") if (IMG / f"bg_room_light.{e}").exists())
    frame = Image.open(bg).convert("RGBA").resize((W, H))
    x, y, size = BODY
    for name in ("chair_bottom", f"tikhon_{pose}", "chair_top"):
        p = IMG / f"{name}.png"
        if p.exists():
            layer = Image.open(p).convert("RGBA").resize((size, size), Image.LANCZOS)
            frame.paste(layer, (x, y), layer)
    return frame.convert("RGB")


if __name__ == "__main__":
    out = ROOT / "web" / "img" / "frame.jpg"
    compose(sys.argv[1] if len(sys.argv) > 1 else "normal").save(out, quality=88)
    print(out)
