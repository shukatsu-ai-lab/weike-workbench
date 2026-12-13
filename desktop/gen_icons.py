# -*- coding: utf-8 -*-
"""生成 Tauri 图标：32x32 / 128x128 PNG + BMP-based ICO（windres 兼容）。"""
import os
from PIL import Image, ImageDraw

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "src-tauri", "icons")
os.makedirs(OUT, exist_ok=True)


def make(size):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    m = max(2, size // 16)
    # 紫色渐变圆角底
    for y in range(size):
        t = y / size
        c = (int(138 + 60 * t), int(80 + 30 * t), int(220 + 20 * t), 255)
        d.line([(0, y), (size, y)], fill=c)
    d.rounded_rectangle([0, 0, size - 1, size - 1], radius=size // 4, outline=(0, 0, 0, 0))
    # 圆角外透明
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1], radius=size // 4, fill=255)
    img.putalpha(mask)
    # 白色播放三角
    cx, cy = size / 2, size / 2
    d.polygon([(cx - size * 0.16, cy - size * 0.22),
               (cx - size * 0.16, cy + size * 0.22),
               (cx + size * 0.26, cy)], fill=(255, 255, 255, 255))
    return img


imgs = [make(256), make(128), make(64), make(48), make(32), make(16)]
imgs[1].save(os.path.join(OUT, "128x128.png"))
imgs[-2].save(os.path.join(OUT, "32x32.png"))
# ICO：多尺寸 BMP-based（PIL 自动用 BMP 编码，windres 可识别）
imgs[0].save(os.path.join(OUT, "icon.ico"), format="ICO",
             sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
for f in ("32x32.png", "128x128.png", "icon.ico"):
    print("ICON_OK", f, os.path.getsize(os.path.join(OUT, f)))
