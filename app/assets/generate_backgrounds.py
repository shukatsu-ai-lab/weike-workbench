# -*- coding: utf-8 -*-
"""WP21 背景图中心：程序化自产 36 张 16:9 背景 + 缩略图 + 清单。

全部由本脚本生成（无下载、无第三方素材），与既有 4 张自产背景合计 40 张。
跑法：python mvp/app/assets/generate_backgrounds.py
"""
import json
import math
import os
import random

from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "backgrounds")
THUMBS = os.path.join(OUT, "thumbs")
os.makedirs(THUMBS, exist_ok=True)

W, H = 1920, 1080
TW, TH = 320, 180

CATEGORIES = [
    {"key": "minimal", "name": "极简", "colors": [((18, 22, 28), (58, 66, 76)), ((24, 28, 34), (92, 98, 108)), ((30, 34, 40), (120, 126, 134))]},
    {"key": "tech", "name": "科技", "colors": [((6, 14, 34), (22, 78, 122)), ((8, 10, 30), (76, 38, 132)), ((4, 22, 28), (20, 120, 112))]},
    {"key": "warm", "name": "暖色", "colors": [((48, 20, 12), (198, 104, 54)), ((52, 26, 8), (216, 152, 62)), ((44, 16, 26), (196, 78, 96))]},
    {"key": "nature", "name": "自然", "colors": [((8, 28, 22), (46, 122, 84)), ((12, 24, 34), (62, 118, 142)), ((26, 32, 12), (126, 142, 56))]},
    {"key": "business", "name": "商务", "colors": [((10, 18, 30), (48, 76, 112)), ((18, 20, 26), (86, 90, 104)), ((8, 24, 32), (34, 96, 116))]},
    {"key": "gradient", "name": "纯色渐变", "colors": [((18, 12, 38), (118, 68, 158)), ((8, 24, 46), (86, 158, 196)), ((34, 12, 22), (196, 92, 104))]},
]


def gradient(c0, c1, rnd):
    # 小图算渐变再放大：避免 1920×1080 逐像素 Python 循环，36 张能在数秒生成。
    small = Image.new("RGB", (256, 256))
    sd = ImageDraw.Draw(small)
    for y in range(256):
        t = y / 255.0
        sd.line([(0, y), (255, y)],
                fill=tuple(int(c0[i] + (c1[i] - c0[i]) * t) for i in range(3)))
    img = small.resize((W, H), Image.BICUBIC)
    return img.rotate(rnd.uniform(-24, 24), resample=Image.BICUBIC, expand=False)


def decorate(img, key, rnd, idx):
    d = ImageDraw.Draw(img, "RGBA")
    if key == "minimal":
        for i in range(3 + idx % 3):
            x = rnd.randint(0, W)
            d.line([(x, 0), (x + rnd.randint(-200, 200), H)], fill=(255, 255, 255, 18), width=2)
        d.ellipse((W * 0.62, H * 0.18, W * 0.62 + 320, H * 0.18 + 320), outline=(255, 255, 255, 34), width=3)
    elif key == "tech":
        for x in range(0, W, 80):
            d.line([(x, 0), (x, H)], fill=(140, 220, 255, 18), width=1)
        for y in range(0, H, 80):
            d.line([(0, y), (W, y)], fill=(140, 220, 255, 16), width=1)
        for i in range(5):
            cx, cy = rnd.randint(0, W), rnd.randint(0, H)
            r = rnd.randint(60, 260)
            d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(160, 240, 255, 46), width=2)
    elif key == "warm":
        for i in range(4):
            cx, cy = rnd.randint(0, W), rnd.randint(0, H)
            r = rnd.randint(140, 420)
            d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(255, 190, 120, 24))
    elif key == "nature":
        for i in range(6):
            y = int(H * (0.45 + 0.09 * i))
            d.polygon([(0, y), (W // 3, y - rnd.randint(40, 160)),
                       (2 * W // 3, y + rnd.randint(-60, 80)), (W, y - rnd.randint(20, 120)),
                       (W, H), (0, H)], fill=(8, 26, 20, 46))
    elif key == "business":
        for i in range(7):
            x = int(W * (0.08 + 0.12 * i))
            h = rnd.randint(120, 520)
            d.rounded_rectangle((x, H - h, x + 96, H), radius=12, fill=(255, 255, 255, 22))
        d.line([(0, H * 0.72), (W, H * 0.63)], fill=(180, 220, 255, 52), width=5)
    else:  # gradient
        for i in range(3):
            r = rnd.randint(260, 620)
            cx, cy = rnd.randint(0, W), rnd.randint(0, H)
            d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(255, 255, 255, 16))
    return img.filter(ImageFilter.GaussianBlur(1.2))


def main():
    manifest = []
    for cat in CATEGORIES:
        for i in range(1, 7):
            rnd = random.Random(20261206 + sum(ord(c) for c in cat["key"]) * 100 + i)
            c0, c1 = cat["colors"][(i - 1) % len(cat["colors"])]
            img = decorate(gradient(c0, c1, rnd), cat["key"], rnd, i)
            name = "%s-%02d" % (cat["key"], i)
            rel = os.path.join("backgrounds", name + ".jpg").replace("\\", "/")
            thumb_rel = os.path.join("backgrounds", "thumbs", name + ".jpg").replace("\\", "/")
            img.save(os.path.join(OUT, name + ".jpg"), quality=88, optimize=True)
            img.resize((TW, TH), Image.LANCZOS).save(os.path.join(THUMBS, name + ".jpg"), quality=82)
            manifest.append({"id": name, "name": "%s %02d" % (cat["name"], i),
                             "category": cat["name"], "category_key": cat["key"],
                             "path": rel, "thumb": thumb_rel,
                             "source": "微客AI 程序化自产（generate_backgrounds.py）"})
    # 既有 4 张自产背景也纳入中心，统一生成缩略图。
    for name in ("glass-slate", "ink-forest", "silk-rose", "stone-warm"):
        src = os.path.join(OUT, name + ".png")
        if not os.path.isfile(src):
            continue
        with Image.open(src) as im:
            im.convert("RGB").resize((TW, TH), Image.LANCZOS).save(
                os.path.join(THUMBS, name + ".jpg"), quality=82)
        manifest.append({"id": name, "name": name, "category": "既有自产",
                         "category_key": "legacy",
                         "path": "backgrounds/%s.png" % name,
                         "thumb": "backgrounds/thumbs/%s.jpg" % name,
                         "source": "微客AI 自产（既有资产）"})
    with open(os.path.join(OUT, "backgrounds.json"), "w", encoding="utf-8") as f:
        json.dump({"count": len(manifest), "items": manifest}, f, ensure_ascii=False, indent=2)
    print("generated", len(manifest), "backgrounds")


if __name__ == "__main__":
    main()
