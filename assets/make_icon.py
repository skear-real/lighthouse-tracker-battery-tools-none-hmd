#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成应用图标（assets/icon.ico + icon.png）。用法：python assets/make_icon.py"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

S = 1024          # 超采样画布
OUT = Path(__file__).resolve().parent
BG_TOP = (13, 21, 36)
BG_BOT = (27, 43, 69)
CYAN = (125, 211, 252)
GREEN = (74, 222, 128)
AMBER = (251, 191, 36)


def rounded(draw: ImageDraw.ImageDraw, box, r, **kw) -> None:
    draw.rounded_rectangle([round(v) for v in box], radius=round(r), **kw)


def main() -> None:
    # 竖向渐变背景
    bg = Image.new("RGB", (S, S))
    d = ImageDraw.Draw(bg)
    for y in range(S):
        t = y / (S - 1)
        d.line([(0, y), (S, y)], fill=tuple(
            round(BG_TOP[i] + (BG_BOT[i] - BG_TOP[i]) * t) for i in range(3)
        ))

    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=round(S * 0.22), fill=255)
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    img.paste(bg, (0, 0), mask)

    overlay = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)

    stroke = round(S * 0.052)
    # 电池外壳
    body = (S * 0.15, S * 0.30, S * 0.755, S * 0.70)
    rounded(d, body, S * 0.075, outline=CYAN + (255,), width=stroke)
    # 正极触点
    d.rounded_rectangle(
        [S * 0.775, S * 0.42, S * 0.845, S * 0.58],
        radius=S * 0.02, fill=CYAN + (255,),
    )
    # 三段电量条（绿 → 绿 → 琥珀，暗示电量刻度）
    inner_l, inner_r = S * 0.215, S * 0.695
    gap = S * 0.026
    seg_w = (inner_r - inner_l - gap * 2) / 3
    top, bot = S * 0.375, S * 0.625
    colors = [GREEN + (255,), GREEN + (235,), AMBER + (200,)]
    for i, col in enumerate(colors):
        x0 = inner_l + i * (seg_w + gap)
        d.rounded_rectangle([x0, top, x0 + seg_w, bot], radius=S * 0.016, fill=col)

    img = Image.alpha_composite(img, overlay)

    png = img.resize((512, 512), Image.LANCZOS)
    png.save(OUT / "icon.png")
    img.resize((256, 256), Image.LANCZOS).save(
        OUT / "icon.ico",
        sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)],
    )
    print("written:", OUT / "icon.png", OUT / "icon.ico")


if __name__ == "__main__":
    main()
