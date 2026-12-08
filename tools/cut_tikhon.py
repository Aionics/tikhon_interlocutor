"""Вырезает Тихона (вместе с креслом) из кадра разницей с пустой комнатой.

uv run python tools/cut_tikhon.py [кадр_с_тихоном] [пустая_комната] [выход.png]
По умолчанию: assets/images/1.jpeg, assets/images/bg_room_light.jpeg -> web/img/tikhon_normal.png
Так же можно вырезать позы tikhon_happy.jpeg и др., если они нарисованы с того же ракурса.
"""
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
# Области (x0, y0, x1, y1) в координатах кадра 1344x756, которые не относятся к Тихону.
EXCLUDE = [(720, 480, 1344, 756)]


def largest_component(mask: np.ndarray) -> np.ndarray:
    from collections import deque
    h, w = mask.shape
    seen = np.zeros_like(mask, dtype=bool)
    best = []
    for y in range(0, h, 4):
        for x in range(0, w, 4):
            if mask[y, x] and not seen[y, x]:
                comp, q = [], deque([(y, x)])
                seen[y, x] = True
                while q:
                    cy, cx = q.popleft()
                    comp.append((cy, cx))
                    for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1)):
                        if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not seen[ny, nx]:
                            seen[ny, nx] = True
                            q.append((ny, nx))
                if len(comp) > len(best):
                    best = comp
    out = np.zeros_like(mask, dtype=bool)
    if best:
        ys, xs = zip(*best)
        out[list(ys), list(xs)] = True
    return out


def fill_holes(mask: np.ndarray) -> np.ndarray:
    """Заливает дыры: всё, что не достижимо от края по фону, считается объектом."""
    from collections import deque
    h, w = mask.shape
    outside = np.zeros_like(mask, dtype=bool)
    q = deque()
    for x in range(w):
        for y in (0, h - 1):
            if not mask[y, x]:
                outside[y, x] = True; q.append((y, x))
    for y in range(h):
        for x in (0, w - 1):
            if not mask[y, x] and not outside[y, x]:
                outside[y, x] = True; q.append((y, x))
    while q:
        cy, cx = q.popleft()
        for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1)):
            if 0 <= ny < h and 0 <= nx < w and not mask[ny, nx] and not outside[ny, nx]:
                outside[ny, nx] = True
                q.append((ny, nx))
    return ~outside


def cut(frame_path: Path, bg_path: Path, out_path: Path, threshold: int = 38) -> None:
    frame = Image.open(frame_path).convert("RGB")
    bg = Image.open(bg_path).convert("RGB").resize(frame.size)
    a = np.asarray(frame, dtype=np.int16)
    b = np.asarray(bg, dtype=np.int16)
    diff = np.abs(a - b).sum(axis=2)
    m = Image.fromarray(((diff > threshold) * 255).astype(np.uint8))
    m = m.filter(ImageFilter.MedianFilter(5)).filter(ImageFilter.MaxFilter(7)).filter(ImageFilter.MinFilter(5))
    mask = largest_component(np.asarray(m) > 127)
    mask = fill_holes(mask)
    for x0, y0, x1, y1 in EXCLUDE:          # край стола, сдвинутый между кадрами
        mask[y0:y1, x0:x1] = False
    alpha = Image.fromarray((mask * 255).astype(np.uint8)).filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(1.2))
    rgba = frame.copy()
    rgba.putalpha(alpha)
    bbox = alpha.getbbox()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    rgba.save(out_path)
    print(f"{out_path}: {frame.size}, bbox {bbox}, coverage {mask.mean():.1%}")


if __name__ == "__main__":
    args = sys.argv[1:]
    frame = Path(args[0]) if args else ROOT / "assets/images/1.jpeg"
    bg = Path(args[1]) if len(args) > 1 else ROOT / "assets/images/bg_room_light.jpeg"
    out = Path(args[2]) if len(args) > 2 else ROOT / "web/img/tikhon_normal.png"
    cut(frame, bg, out)
