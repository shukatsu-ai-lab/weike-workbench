# -*- coding: utf-8 -*-
"""
秒出视频 · 电影级程序化视觉（Skia 渲染）

为什么用 Skia 而不是 PIL：
  Skia 是 Chrome / Android / Flutter 的渲染引擎，抗锯齿与色彩过渡是 GPU 级，
  渐变没有 banding，阴影柔和，矢量路径平滑 —— 这是"眼前一亮"的底层。

设计目标：对标图生视频的观感
  1. 有"素材"：不是纯色底，而是有层次、有纹理、有光影的场景
  2. 有"运镜"：Ken Burns 推拉摇移 + 视差（前景/背景不同速率）
  3. 有"后期"：电影调色曲线、暗角、颗粒、锐化、景深
  4. 有"字"：标题带描边阴影，副标题分层，字幕不抢戏

模板（每套是完整视觉语言）：
  aurora   极光      流光带 + 星尘 + 地平线
  neon     霓虹夜   城市剪影 + 霓虹灯 + 雨夜反光
  dunes    沙丘      层叠沙丘 + 落日 + 热浪
  ocean    深蓝海面  波纹层 + 光斑 + 气泡
  prism    棱镜      玻璃色散 + 光谱条纹
  ember    余烬      火星粒子 + 暗场 + 炭火
"""
import math
import os
import random

import skia

# ── 画幅 ──
# 三种画幅：竖版（抖音/视频号）、横版（B站/公众号）、方版（朋友圈/小红书）
ASPECTS = {
    "portrait":  (1080, 1920),
    "landscape": (1920, 1080),
    "square":    (1080, 1080),
}
ASPECT_ALIAS = {
    "竖版": "portrait", "竖屏": "portrait", "vertical": "portrait", "9:16": "portrait",
    "横版": "landscape", "横屏": "landscape", "horizontal": "landscape", "16:9": "landscape",
    "方版": "square", "方形": "square", "square": "square", "1:1": "square",
}

W, H = 1080, 1920
_ORIENT = "portrait"


def aspect_for(key=None):
    """把画幅关键字映射成规范名。给不出就按当前画幅。"""
    if not key:
        return _ORIENT
    k = str(key).strip().lower()
    if k in ASPECTS:
        return k
    return ASPECT_ALIAS.get(k, _ORIENT)


def set_canvas(key=None):
    """切换画幅。返回 (画幅名, 宽, 高)。"""
    global W, H, _ORIENT
    _ORIENT = aspect_for(key)
    W, H = ASPECTS[_ORIENT]
    return _ORIENT, W, H


def layout():
    """当前画幅的排版参数。字号不随画幅缩放（保持可读性），
    只调折行宽度、标题纵向位置与留白。

    safe_bottom：画面主体元素的最低边界（占画面高度比例）。
    场景元素（卡片、色块）不能越过这条线，否则会压住底部烧录的字幕。
    """
    if _ORIENT == "landscape":
        return {"title_wrap": 12, "sub_wrap": 26, "title_y": 0.34,
                "title_lh": 104, "sub_lh": 58, "line_gap": 28,
                "margin": 64, "bottom_bar": 96, "decoy": 90,
                "safe_bottom": 0.72}
    if _ORIENT == "square":
        return {"title_wrap": 10, "sub_wrap": 20, "title_y": 0.28,
                "title_lh": 110, "sub_lh": 60, "line_gap": 30,
                "margin": 54, "bottom_bar": 120, "decoy": 90,
                "safe_bottom": 0.66}
    return {"title_wrap": 8, "sub_wrap": 17, "title_y": 0.30,
            "title_lh": 116, "sub_lh": 64, "line_gap": 30,
            "margin": 54, "bottom_bar": 132, "decoy": 90,
            "safe_bottom": 0.68}


# ── 字体 ──
_FONT_CACHE = {}
_FONT_PATHS = [
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/Dengb.ttf",
]


def font(size, bold=True):
    """返回带中文渲染能力的 skia.Font。

    注意：skia.Typeface(path) 在 Windows 上会静默回退成 Segoe UI（中文变豆腐块），
    必须走 FontMgr.makeFromFile 才能拿到真正的中文字体。
    """
    key = (size, bold)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    mgr = skia.FontMgr.RefDefault()
    tf = None
    # v3：自有字体（assets/fonts OFL/免费商用）优先，让不同视频类型有专属字形
    ov = _FONT_OVERRIDE.get("path")
    if ov and os.path.exists(ov):
        try:
            tf = mgr.makeFromFile(ov)
        except Exception:
            tf = None
    for p in (_FONT_PATHS if tf is None else []):
        if not os.path.exists(p):
            continue
        try:
            tf = mgr.makeFromFile(p)
        except Exception:
            tf = None
        if tf is not None:
            break
    if tf is None:
        for fam in ("微软雅黑", "黑体", "宋体", "等线"):
            try:
                tf = mgr.matchFamilyStyle(fam, skia.FontStyle())
            except Exception:
                tf = None
            if tf is not None:
                break
    if tf is None:
        # 客户机没有中文字体（精简版 Win10 / 英文系统）时的最后一级兜底：
        # 用随包字体。绝不能落到空 typeface —— 那会画出豆腐块且全程不报错。
        for name in ("DouyinMeihao.ttf", "LXGWZhenKaiGB-Regular.ttf"):
            p = os.path.join(_FONT_DIR, name)
            if not os.path.exists(p):
                continue
            try:
                tf = mgr.makeFromFile(p)
            except Exception:
                tf = None
            if tf is not None:
                break
    if tf is None:
        tf = skia.Typeface()
    f = skia.Font(tf, size)
    try:
        f.setSubpixel(True)
        f.setEdging(skia.FontEdging.kSubpixelAliasing)
        f.setHinting(skia.FontHinting.kNone)
        f.setLinearMetrics(True)
    except Exception:
        pass
    _FONT_CACHE[key] = f
    return f


def _text_width(txt, f):
    try:
        return f.measureText(txt)
    except Exception:
        return len(txt) * f.getSize() * 0.55


# ── 配色 ──
THEMES = {
    "aurora": {
        "sky0": (6, 8, 22), "sky1": (18, 12, 44), "sky2": (8, 30, 44),
        "a1": (120, 240, 255), "a2": (200, 120, 255), "a3": (255, 180, 120),
        "text": (255, 255, 255), "sub": (176, 210, 240),
    },
    "neon": {
        "sky0": (4, 6, 16), "sky1": (22, 6, 30), "sky2": (8, 10, 26),
        "a1": (0, 240, 255), "a2": (255, 40, 140), "a3": (255, 190, 60),
        "text": (255, 255, 255), "sub": (168, 200, 225),
    },
    "dunes": {
        "sky0": (28, 16, 30), "sky1": (120, 58, 40), "sky2": (240, 150, 80),
        "a1": (255, 190, 110), "a2": (255, 120, 70), "a3": (90, 50, 70),
        "text": (255, 248, 240), "sub": (240, 210, 190),
    },
    "ocean": {
        "sky0": (4, 10, 28), "sky1": (10, 40, 70), "sky2": (6, 24, 50),
        "a1": (110, 210, 255), "a2": (60, 255, 210), "a3": (200, 240, 255),
        "text": (255, 255, 255), "sub": (186, 214, 240),
    },
    "prism": {
        "sky0": (14, 10, 26), "sky1": (34, 20, 56), "sky2": (18, 14, 34),
        "a1": (255, 120, 180), "a2": (120, 200, 255), "a3": (255, 220, 120),
        "text": (255, 255, 255), "sub": (216, 206, 240),
    },
    "ember": {
        "sky0": (10, 6, 8), "sky1": (46, 16, 10), "sky2": (24, 8, 6),
        "a1": (255, 150, 60), "a2": (255, 70, 30), "a3": (255, 210, 120),
        "text": (255, 250, 244), "sub": (236, 208, 190),
    },
    # 动态 PPT：深靛底 + 白色卡片（白底版做封面会过白 >35% 被质检误杀，
    # 且白底上烧白字字幕不可读 —— 深底两处问题一起解决）
    "deck": {
        "sky0": (12, 14, 38), "sky1": (28, 30, 66), "sky2": (18, 20, 48),
        "a1": (129, 140, 248), "a2": (34, 211, 238), "a3": (251, 146, 60),
        "text": (255, 255, 255), "sub": (170, 178, 214),
    },
    # 纸片动画：暖白纸底 + 手绘感色块 + 胶带
    "paper": {
        "sky0": (247, 240, 226), "sky1": (238, 227, 208), "sky2": (252, 248, 240),
        "a1": (214, 108, 62), "a2": (70, 122, 140), "a3": (226, 186, 92),
        "text": (46, 40, 34), "sub": (108, 96, 82),
    },
}

THEME_ORDER = ["aurora", "neon", "dunes", "ocean", "prism", "ember",
                "deck", "paper"]


def _mix(a, b, t):
    return (int(a[0] + (b[0] - a[0]) * t),
            int(a[1] + (b[1] - a[1]) * t),
            int(a[2] + (b[2] - a[2]) * t))


def _rgba(c, a=255):
    """返回 skia 的 ARGB 整数（Paint.setColor 只吃整数）。"""
    return skia.ColorSetARGB(int(a), int(c[0]), int(c[1]), int(c[2]))


# ── 底层绘制工具 ──

def _sky(canvas, th):
    """多段线性渐变天空。用 Skia 的 shader，避免 banding。"""
    h = H
    stops = [(0.0, th["sky0"]), (0.55, th["sky1"]), (1.0, th["sky2"])]
    c0 = skia.ColorSetARGB(255, *th["sky0"])
    c1 = skia.ColorSetARGB(255, *th["sky1"])
    c2 = skia.ColorSetARGB(255, *th["sky2"])
    grad = skia.GradientShader.MakeLinear(
        [skia.Point(0, 0), skia.Point(0, h)], [c0, c1, c2],
        [0.0, 0.55, 1.0], skia.TileMode.kClamp)
    p = skia.Paint(AntiAlias=True)
    p.setShader(grad)
    canvas.drawRect(skia.Rect(0, 0, W, h), p)


def _glow(canvas, cx, cy, r, color, alpha=120, layers=3):
    """径向辉光（多层叠加模拟 bloom）。"""
    for i in range(layers):
        rr = r * (1 - i * 0.22)
        a = int(alpha * (0.35 + 0.65 * (i + 1) / layers))
        sh = skia.GradientShader.MakeRadial(
            (cx, cy), max(1.0, rr),
            [skia.ColorSetARGB(a, *color), skia.ColorSetARGB(0, *color)],
            [0.0, 1.0], skia.TileMode.kClamp)
        p = skia.Paint(AntiAlias=True)
        p.setShader(sh)
        canvas.drawCircle(cx, cy, rr, p)


def _vignette(canvas, strength=0.55):
    """暗角：让中心亮四周暗，视觉聚焦。"""
    sh = skia.GradientShader.MakeRadial(
        skia.Point(W / 2, H / 2), max(W, H) * 0.72,
        [skia.ColorSetARGB(0, 0, 0, 0), skia.ColorSetARGB(int(255 * strength), 0, 0, 0)],
        [0.55, 1.0], skia.TileMode.kClamp)
    p = skia.Paint(AntiAlias=True)
    p.setShader(sh)
    canvas.drawRect(skia.Rect(0, 0, W, H), p)


def _scrim(canvas):
    """字幕安全区压暗：底部渐变黑 + 顶部标题区压暗。

    字幕是 ffmpeg 烧录的白字。画面主体元素（卡片、色块）虽然被限制在
    安全区以上，但白字压在亮色卡片上仍然会糊 —— 这里再压一层，
    保证任何主题、任何画面元素下字幕都清晰可读。
    """
    L = layout()
    # 顶部：标题区（标题纵向位置 title_y 上下浮动）
    ty0 = int(H * max(0.0, L["title_y"] - 0.16))
    ty1 = int(H * min(1.0, L["title_y"] + 0.16))
    tp = skia.Paint(AntiAlias=True)
    tp.setShader(skia.GradientShader.MakeLinear(
        [skia.Point(0, 0), skia.Point(0, ty1)],
        [skia.ColorSetARGB(120, 0, 0, 0), skia.ColorSetARGB(0, 0, 0, 0)],
        [0.0, 1.0], skia.TileMode.kClamp))
    canvas.drawRect(skia.Rect(0, 0, W, ty1), tp)
    # 底部：字幕区（往上压到画面底）
    # alpha 不能太高 —— 浅底主题（paper）上 190 的黑带会变成一道黑杠，
    # 很难看。110 足够压住白字，深底主题反而更柔和。
    by0 = int(H * L["safe_bottom"])
    bp = skia.Paint(AntiAlias=True)
    bp.setShader(skia.GradientShader.MakeLinear(
        [skia.Point(0, by0), skia.Point(0, H)],
        [skia.ColorSetARGB(0, 0, 0, 0), skia.ColorSetARGB(110, 0, 0, 0)],
        [0.0, 1.0], skia.TileMode.kClamp))
    canvas.drawRect(skia.Rect(0, by0, W, H), bp)


def _grain(canvas, rnd, amount=9):
    """胶片颗粒：细微噪点，去掉数字感。"""
    p = skia.Paint(AntiAlias=False)
    n = 2600
    for _ in range(n):
        x, y = rnd.randint(0, W), rnd.randint(0, H)
        v = rnd.randint(0, 255)
        a = rnd.randint(0, amount)
        p.setColor(skia.ColorSetARGB(a, v, v, v))
        canvas.drawPoint(x, y, p)


# ── 各模板的场景层 ──

def _sc_aurora(canvas, th, rnd):
    """极光：多层流光带 + 星尘 + 远山剪影。"""
    # 星尘
    p = skia.Paint(AntiAlias=True)
    for _ in range(420):
        x, y = rnd.randint(0, W), rnd.randint(0, int(H * 0.72))
        r = rnd.choice([0.6, 0.8, 1.0, 1.4, 2.0])
        a = rnd.randint(40, 210)
        p.setColor(skia.ColorSetARGB(a, 255, 255, 255))
        canvas.drawCircle(x, y, r, p)
    # 流光带
    for band in range(5):
        col = th["a1"] if band % 2 == 0 else th["a2"]
        y0 = rnd.randint(int(H * 0.12), int(H * 0.62))
        amp = rnd.randint(90, 240)
        ph = rnd.random() * 6.28
        path = skia.Path()
        for i in range(0, 61):
            t = i / 60.0
            x = -100 + t * (W + 200)
            y = y0 + math.sin(t * 3.0 + ph) * amp + math.sin(t * 8.4 + ph * 1.7) * amp * 0.32
            if i == 0:
                path.moveTo(x, y)
            else:
                path.lineTo(x, y)
        stroke = skia.Paint(AntiAlias=True, Style=skia.Paint.kStroke_Style)
        stroke.setStrokeWidth(rnd.randint(40, 110))
        stroke.setStrokeCap(skia.Paint.kRound_Cap)
        stroke.setColor(_rgba(col, rnd.randint(26, 58)))
        stroke.setMaskFilter(skia.MaskFilter.MakeBlur(skia.BlurStyle.kNormal_BlurStyle, 26))
        canvas.drawPath(path, stroke)
    # 远山剪影
    horizon = int(H * 0.78)
    for layer, (col, alpha, amp) in enumerate((
            (th["sky2"], 200, 90), (th["a3"], 120, 130))):
        path = skia.Path()
        path.moveTo(0, H)
        base = horizon + layer * 60
        ph = rnd.random() * 6
        for x in range(0, W + 40, 40):
            y = base + math.sin(x / 170.0 + ph) * amp + math.sin(x / 63.0 + ph * 2) * amp * 0.3
            path.lineTo(x, y)
        path.lineTo(W, H)
        path.close()
        p = skia.Paint(AntiAlias=True)
        p.setColor(_rgba(col, alpha))
        canvas.drawPath(path, p)
    _glow(canvas, W * 0.62, H * 0.30, 420, th["a1"], 70)


def _sc_neon(canvas, th, rnd):
    """霓虹夜：城市剪影 + 霓虹窗 + 湿地反光。"""
    # 远景楼群
    ground = int(H * 0.72)
    for layer in range(3):
        col = _mix(th["sky0"], th["sky1"], 0.15 + layer * 0.22)
        alpha = 235 - layer * 45
        x = -60
        while x < W + 60:
            bw = rnd.randint(80, 190)
            bh = rnd.randint(150, 520) - layer * 40
            top = ground - bh
            p = skia.Paint(AntiAlias=True)
            p.setColor(_rgba(col, alpha))
            canvas.drawRect(skia.Rect(x, top, x + bw, ground + 300), p)
            # 窗
            if layer < 2:
                wp = skia.Paint(AntiAlias=False)
                for wy in range(int(top) + 22, ground - 10, 34):
                    for wx in range(int(x) + 16, int(x + bw) - 20, 30):
                        if rnd.random() > 0.42:
                            continue
                        c = th["a3"] if rnd.random() < 0.75 else th["a1"]
                        wp.setColor(_rgba(c, rnd.randint(70, 220)))
                        canvas.drawRect(skia.Rect(wx, wy, wx + 12, wy + 18), wp)
            x += bw + rnd.randint(10, 34)
    # 霓虹横条
    for _ in range(7):
        y = rnd.randint(int(H * 0.16), int(H * 0.60))
        x0 = rnd.randint(-100, W - 200)
        w = rnd.randint(160, 520)
        p = skia.Paint(AntiAlias=True)
        c = th["a2"] if rnd.random() < 0.5 else th["a1"]
        p.setColor(_rgba(c, 200))
        p.setMaskFilter(skia.MaskFilter.MakeBlur(skia.BlurStyle.kNormal_BlurStyle, 18))
        canvas.drawRect(skia.Rect(x0, y, x0 + w, y + rnd.randint(5, 12)), p)
    # 湿地反光
    refl = skia.Paint(AntiAlias=True)
    for i in range(220):
        y = ground + rnd.randint(0, int(H - ground))
        x = rnd.randint(0, W)
        ln = rnd.randint(20, 150)
        c = th["a1"] if rnd.random() < 0.6 else th["a2"]
        refl.setColor(_rgba(c, rnd.randint(14, 58)))
        canvas.drawRect(skia.Rect(x, y, x + ln, y + 2), refl)
    _glow(canvas, W * 0.5, ground, 520, th["a2"], 60)


def _sc_dunes(canvas, th, rnd):
    """沙丘：层叠沙脊 + 落日 + 沙纹。"""
    sun_y = int(H * 0.36)
    _glow(canvas, W * 0.5, sun_y, 380, th["a2"], 150, 4)
    sp = skia.Paint(AntiAlias=True)
    sp.setColor(_rgba(th["a1"], 235))
    canvas.drawCircle(W * 0.5, sun_y, 108, sp)
    # 沙脊
    layers = 6
    for i in range(layers):
        t = i / float(layers - 1)
        base = int(H * (0.46 + 0.11 * i))
        col = _mix(th["a1"], th["a3"], t * 0.85)
        col = _mix(col, (255, 220, 180), 0.10 * (1 - t))
        path = skia.Path()
        path.moveTo(0, H)
        ph = rnd.random() * 6
        for x in range(0, W + 60, 30):
            y = base + math.sin(x / 260.0 + ph) * (70 + i * 26) + math.sin(x / 95.0 + ph) * 22
            path.lineTo(x, y)
        path.lineTo(W, H)
        path.close()
        p = skia.Paint(AntiAlias=True)
        p.setColor(_rgba(col, 250))
        canvas.drawPath(path, p)
        # 脊线高光
        hl = skia.Path()
        ph2 = ph
        for x in range(0, W + 60, 30):
            y = base + math.sin(x / 260.0 + ph2) * (70 + i * 26) + math.sin(x / 95.0 + ph2) * 22
            if x == 0:
                hl.moveTo(x, y)
            else:
                hl.lineTo(x, y)
        hp = skia.Paint(AntiAlias=True, Style=skia.Paint.kStroke_Style)
        hp.setStrokeWidth(3)
        hp.setColor(skia.ColorSetARGB(int(120 * (1 - t * 0.5)), 255, 225, 185))
        canvas.drawPath(hl, hp)


def _sc_ocean(canvas, th, rnd):
    """深蓝海面：波纹层 + 光斑 + 气泡。"""
    # 光柱
    for i in range(6):
        x = rnd.randint(0, W)
        w = rnd.randint(30, 120)
        sh = skia.GradientShader.MakeLinear(
            [skia.Point(0, 0), skia.Point(0, int(H * 0.7))],
            [skia.ColorSetARGB(0, *th["a1"]), skia.ColorSetARGB(46, *th["a1"])],
            [0.0, 1.0], skia.TileMode.kClamp)
        p = skia.Paint(AntiAlias=True)
        p.setShader(sh)
        canvas.drawRect(skia.Rect(x, 0, x + w, int(H * 0.7)), p)
    # 波纹层
    for layer in range(7):
        t = layer / 6.0
        y0 = int(H * (0.42 + 0.09 * layer))
        amp = 16 + 26 * layer
        path = skia.Path()
        ph = rnd.random() * 6
        for x in range(0, W + 30, 24):
            y = y0 + math.sin(x / (90 + layer * 22) + ph) * amp + math.sin(x / 37.0 + ph * 2) * amp * 0.4
            if x == 0:
                path.moveTo(x, y)
            else:
                path.lineTo(x, y)
        p = skia.Paint(AntiAlias=True, Style=skia.Paint.kStroke_Style)
        p.setStrokeWidth(2 + layer * 0.6)
        p.setColor(_rgba(th["a1"], int(120 - t * 70)))
        p.setMaskFilter(skia.MaskFilter.MakeBlur(skia.BlurStyle.kNormal_BlurStyle, 1.6))
        canvas.drawPath(path, p)
    # 气泡
    bp = skia.Paint(AntiAlias=True, Style=skia.Paint.kStroke_Style)
    for _ in range(90):
        x, y = rnd.randint(0, W), rnd.randint(int(H * 0.2), H)
        r = rnd.randint(3, 16)
        bp.setColor(_rgba(th["a3"], rnd.randint(40, 150)))
        bp.setStrokeWidth(1.6)
        canvas.drawCircle(x, y, r, bp)
    _glow(canvas, W * 0.35, H * 0.22, 460, th["a2"], 62)


def _sc_prism(canvas, th, rnd):
    """棱镜：玻璃色散 + 光谱条纹 + 折射块。"""
    # 光谱斜条
    for i in range(26):
        x = -300 + i * 78
        w = rnd.randint(14, 46)
        c = [th["a1"], th["a2"], th["a3"], (140, 255, 180)][i % 4]
        p = skia.Paint(AntiAlias=True)
        p.setColor(_rgba(c, rnd.randint(14, 46)))
        path = skia.Path()
        path.moveTo(x, 0)
        path.lineTo(x + w, 0)
        path.lineTo(x + w - 420, H)
        path.lineTo(x - 420, H)
        path.close()
        canvas.drawPath(path, p)
    # 折射玻璃块
    for _ in range(9):
        cx, cy = rnd.randint(0, W), rnd.randint(0, H)
        r = rnd.randint(70, 240)
        c = [th["a1"], th["a2"], th["a3"]][rnd.randint(0, 2)]
        p = skia.Paint(AntiAlias=True)
        p.setColor(_rgba(c, rnd.randint(16, 44)))
        p.setMaskFilter(skia.MaskFilter.MakeBlur(skia.BlurStyle.kNormal_BlurStyle, 30))
        path = skia.Path()
        n = 6
        for k in range(n):
            a = k * 6.283 / n + rnd.random()
            px, py = cx + math.cos(a) * r, cy + math.sin(a) * r
            if k == 0:
                path.moveTo(px, py)
            else:
                path.lineTo(px, py)
        path.close()
        canvas.drawPath(path, p)
    _glow(canvas, W * 0.68, H * 0.30, 400, th["a2"], 80)


def _sc_ember(canvas, th, rnd):
    """余烬：暗场 + 炭火 + 上升火星。"""
    # 底部炭火
    for i in range(5):
        t = i / 4.0
        y = int(H * (0.80 - 0.10 * i))
        path = skia.Path()
        ph = rnd.random() * 6
        for x in range(0, W + 40, 40):
            yy = y + math.sin(x / 130.0 + ph) * (34 + 16 * i)
            if x == 0:
                path.moveTo(x, yy)
            else:
                path.lineTo(x, yy)
        p = skia.Paint(AntiAlias=True, Style=skia.Paint.kStroke_Style)
        p.setStrokeWidth(4 + 8 * (1 - t))
        p.setColor(_rgba(th["a1"], int(60 + 100 * (1 - t))))
        p.setMaskFilter(skia.MaskFilter.MakeBlur(skia.BlurStyle.kNormal_BlurStyle, 16))
        canvas.drawPath(path, p)
    # 火星
    for _ in range(240):
        x = rnd.randint(0, W)
        y = rnd.randint(int(H * 0.18), H)
        r = rnd.choice([1.0, 1.5, 2.2, 3.2, 4.5])
        c = th["a3"] if rnd.random() < 0.4 else th["a1"]
        a = int(rnd.randint(50, 220) * (1 - (y / float(H)) * 0.55))
        p = skia.Paint(AntiAlias=True)
        p.setColor(_rgba(c, a))
        p.setMaskFilter(skia.MaskFilter.MakeBlur(skia.BlurStyle.kNormal_BlurStyle, r * 1.6))
        canvas.drawCircle(x, y, r, p)
    _glow(canvas, W * 0.5, H * 0.82, 400, th["a2"], 90)



def _sc_deck(canvas, th, rnd):
    """动态 PPT：深靛底 + 白色卡片 + 图表感元素。

    卡片必须待在字幕安全区以上 —— 压到字幕上白字就糊了。
    """
    L = layout()
    safe_y = int(H * L["safe_bottom"])
    # 顶部色带
    band = skia.Paint(AntiAlias=True)
    band.setColor(_rgba(th["a1"], 235))
    canvas.drawRect(skia.Rect(0, 0, W, 16), band)
    # 大圆形装饰（被标题区裁掉一部分）
    for (cx, cy, r, c, a) in ((W * 0.86, H * 0.13, 300, th["a2"], 40),
                              (W * 0.12, H * 0.90, 380, th["a3"], 30),
                              (W * 0.90, H * 0.80, 210, th["a1"], 24)):
        p = skia.Paint(AntiAlias=True)
        p.setColor(_rgba(c, a))
        canvas.drawCircle(cx, cy, r, p)
    # 卡片：y 落在 [0.42H, safe_y]，且保证卡片底边不越过安全线
    for _ in range(rnd.randint(2, 4)):
        cw = rnd.randint(260, 460)
        ch = rnd.randint(120, 260)
        x = rnd.randint(40, W - cw - 40)
        y_top = int(H * 0.42)
        y_max = max(y_top, safe_y - ch)
        y = rnd.randint(y_top, y_max)
        rr = skia.RRect.MakeRectXY(skia.Rect(x, y, x + cw, y + ch), 24, 24)
        # 投影（skia-python 无 setShadowLayer，用偏移模糊层模拟）
        sp = skia.Paint(AntiAlias=True)
        sp.setColor(skia.ColorSetARGB(52, 24, 28, 56))
        sp.setMaskFilter(skia.MaskFilter.MakeBlur(skia.BlurStyle.kNormal_BlurStyle, 12))
        canvas.drawRRect(skia.RRect.MakeRectXY(
            skia.Rect(x + 3, y + 10, x + cw + 3, y + ch + 10), 24, 24), sp)
        p = skia.Paint(AntiAlias=True)
        p.setColor(skia.ColorSetARGB(255, 255, 255, 255))
        canvas.drawRRect(rr, p)
        # 卡片里的条形图
        if rnd.random() < 0.6:
            n = rnd.randint(3, 6)
            bw = (cw - 60) // n
            for i in range(n):
                bh = rnd.randint(28, ch - 80)
                c = [th["a1"], th["a2"], th["a3"]][i % 3]
                bp = skia.Paint(AntiAlias=True)
                bp.setColor(_rgba(c, 220))
                canvas.drawRRect(skia.RRect.MakeRectXY(
                    skia.Rect(x + 30 + i * bw, y + ch - 30 - bh,
                              x + 30 + i * bw + bw - 14, y + ch - 30), 7, 7), bp)
        else:
            for i in range(rnd.randint(2, 4)):
                ly = y + 34 + i * max(24, ch // 8)
                lp = skia.Paint(AntiAlias=True)
                lp.setColor(_rgba(th["sub"], 110))
                canvas.drawRRect(skia.RRect.MakeRectXY(
                    skia.Rect(x + 30, ly, x + cw - 30 - rnd.randint(0, 120), ly + 14), 7, 7), lp)
    # 细网格点阵
    dp = skia.Paint(AntiAlias=False)
    dp.setColor(skia.ColorSetARGB(26, 30, 36, 60))
    for gy in range(0, H, 48):
        for gx in range(0, W, 48):
            canvas.drawPoint(gx, gy, dp)


def _sc_paper(canvas, th, rnd):
    """纸片动画：暖白纸底 + 撕纸色块 + 胶带 + 手绘线条。"""
    L = layout()
    safe_y = int(H * L["safe_bottom"])
    # 纸张纹理点
    dp = skia.Paint(AntiAlias=False)
    for _ in range(2600):
        x, y = rnd.randint(0, W), rnd.randint(0, H)
        v = rnd.randint(180, 240)
        dp.setColor(skia.ColorSetARGB(rnd.randint(8, 26), v - 40, v - 50, v - 70))
        canvas.drawPoint(x, y, dp)

    # 淡彩晕染：让纸底不是死白一片，有点手工涂鸦的空气感
    for _ in range(rnd.randint(2, 3)):
        cx = rnd.randint(0, W)
        cy = rnd.randint(int(H * 0.34), safe_y)
        r = rnd.randint(180, 420)
        c = [th["a1"], th["a2"], th["a3"]][rnd.randint(0, 2)]
        sh = skia.GradientShader.MakeRadial(
            skia.Point(cx, cy), float(r),
            [skia.ColorSetARGB(46, *c), skia.ColorSetARGB(0, *c)],
            [0.0, 1.0], skia.TileMode.kClamp)
        wash = skia.Paint(AntiAlias=True)
        wash.setShader(sh)
        canvas.drawCircle(cx, cy, r, wash)

    # 大色块（撕纸边）—— 不越过字幕安全区
    # 数量从 2~3 提到 3~5，尺寸分档（大底 + 中 + 小点缀），
    # 否则纸片风格大片留白，看着像没做完。
    sizes = [(520, 900), (320, 620), (200, 400), (150, 300)]
    nblocks = rnd.randint(3, 5)
    for bi in range(nblocks):
        cw = rnd.randint(*sizes[min(bi, len(sizes) - 1)])
        ch = rnd.randint(int(cw * 0.30), int(cw * 0.62))
        # 横向铺开：交替靠左 / 靠右 / 居中，避免全堆在一角
        # 注意：cw 可能大于 W*0.55，randint 的区间会变空 —— 必须钳位
        lane = rnd.randint(0, 2)
        if lane == 0:
            x = rnd.randint(-60, max(-60, int(W * 0.30)))
        elif lane == 1:
            lo = min(int(W * 0.55), W - cw - 40)
            x = rnd.randint(lo, max(lo, W - cw - 40))
        else:
            lo = min(int(W * 0.18), W - cw - 40)
            x = rnd.randint(lo, max(lo, W - cw - 40))
        y = rnd.randint(int(H * 0.42), max(int(H * 0.42), safe_y - ch))
        c = [th["a1"], th["a2"], th["a3"]][rnd.randint(0, 2)]
        path = skia.Path()
        pts = 22
        for i in range(pts):
            t = i / float(pts - 1)
            # 上边撕纸
            if i < pts * 0.45:
                px = x + cw * (i / (pts * 0.45))
                py = y + rnd.uniform(-7, 7)
            elif i < pts * 0.65:
                px = x + cw + rnd.uniform(-7, 7)
                py = y + ch * ((i - pts * 0.45) / (pts * 0.20))
            elif i < pts * 0.9:
                px = x + cw * (1 - (i - pts * 0.65) / (pts * 0.25))
                py = y + ch + rnd.uniform(-7, 7)
            else:
                px = x + rnd.uniform(-7, 7)
                py = y + ch * (1 - (i - pts * 0.9) / (pts * 0.10))
            if i == 0:
                path.moveTo(px, py)
            else:
                path.lineTo(px, py)
        path.close()
        # 投影
        sp = skia.Paint(AntiAlias=True)
        sp.setColor(skia.ColorSetARGB(56, 96, 78, 58))
        sp.setMaskFilter(skia.MaskFilter.MakeBlur(skia.BlurStyle.kNormal_BlurStyle, 11))
        canvas.save()
        canvas.translate(4, 9)
        canvas.drawPath(path, sp)
        canvas.restore()
        p = skia.Paint(AntiAlias=True)
        p.setColor(_rgba(c, 210))
        canvas.drawPath(path, p)

    # 胶带
    for _ in range(rnd.randint(1, 3)):
        tw = rnd.randint(150, 280)
        thh = rnd.randint(44, 70)
        x = rnd.randint(20, W - tw - 20)
        y = rnd.randint(int(H * 0.40), max(int(H * 0.40), safe_y - thh))
        ang = rnd.uniform(-0.42, 0.42)
        tp = skia.Paint(AntiAlias=True)
        tp.setColor(skia.ColorSetARGB(120, 250, 238, 200))
        canvas.save()
        canvas.translate(x + tw / 2, y + thh / 2)
        canvas.rotate(math.degrees(ang))
        canvas.drawRect(skia.Rect(-tw / 2, -thh / 2, tw / 2, thh / 2), tp)
        canvas.restore()

    # 手绘下划线
    up = skia.Paint(AntiAlias=True, Style=skia.Paint.kStroke_Style)
    up.setStrokeWidth(9)
    up.setStrokeCap(skia.Paint.kRound_Cap)
    up.setColor(_rgba(th["a1"], 210))
    y = rnd.randint(int(H * 0.50), int(H * 0.60))
    x0 = rnd.randint(120, 420)
    path = skia.Path()
    for i in range(0, 31):
        t = i / 30.0
        px = x0 + t * rnd.randint(240, 460)
        py = y + math.sin(t * 7.0) * 9
        if i == 0:
            path.moveTo(px, py)
        else:
            path.lineTo(px, py)
    canvas.drawPath(path, up)

    # 星星涂鸦
    sp = skia.Paint(AntiAlias=True, Style=skia.Paint.kStroke_Style)
    sp.setStrokeWidth(6)
    sp.setStrokeJoin(skia.Paint.kRound_Join)
    sp.setColor(_rgba(th["a2"], 200))
    cx, cy = rnd.randint(140, W - 140), rnd.randint(int(H * 0.60), int(H * 0.80))
    r = rnd.randint(26, 46)
    for i in range(5):
        a1 = -math.pi / 2 + i * 4 * math.pi / 5
        a2 = a1 + math.pi / 5
        canvas.drawLine(cx + math.cos(a1) * r, cy + math.sin(a1) * r,
                         cx + math.cos(a2) * r * 0.45, cy + math.sin(a2) * r * 0.45, sp)




_SCENE = {
    "aurora": _sc_aurora, "neon": _sc_neon, "dunes": _sc_dunes,
    "ocean": _sc_ocean, "prism": _sc_prism, "ember": _sc_ember,
    "deck": _sc_deck, "paper": _sc_paper,
}


# ── 文字层 ──

def _draw_text(canvas, th, title, sub, cover=False, per_line=24, sign=""):
    L = layout()
    # WP18 封面模式：标题 3 行 × 每行 24 字，字号收窄保证不溢出；普通帧沿用原字号。
    tf = font(52 if cover else 94, bold=True)
    sf = font(40 if cover else 48, bold=False)

    def wrap(t, n):
        return [t[i:i + n] for i in range(0, len(t), n)]

    title = title or ""
    sub = sub or ""

    # 标题折行：先按画幅宽度切，再按实际像素宽度收窄，
    # 保证任何画幅下都不溢出画面（字号不缩，宁可多折一行）
    def fit_lines(txt, f, max_px, per_line, max_lines):
        if not txt:
            return []
        lines = []
        cur = ""
        for ch in txt:
            cand = cur + ch
            if len(cand) > per_line or _text_width(cand, f) > max_px:
                if cur:
                    lines.append(cur)
                cur = ch
                if len(lines) >= max_lines:
                    break
            else:
                cur = cand
        if cur and len(lines) < max_lines:
            lines.append(cur)
        return lines[:max_lines]

    max_px = W * 0.86
    tlines = fit_lines(title, tf, max_px, (24 if cover else L["title_wrap"]), 3)
    slines = fit_lines(sub, sf, max_px, L["sub_wrap"], 2)

    lh, slh, gap = L["title_lh"], L["sub_lh"], L["line_gap"]
    block_h = len(tlines) * lh + (gap + len(slines) * slh if slines else 0)
    ty = int(H * L["title_y"]) - block_h // 2

    # 标题上方装饰条
    bp = skia.Paint(AntiAlias=True)
    bp.setColor(_rgba(th["a1"], 235))
    canvas.drawRRect(skia.RRect.MakeRectXY(skia.Rect(W / 2 - 46, ty - 76, W / 2 + 46, ty - 66), 5, 5), bp)

    for ln in tlines:
        w = _text_width(ln, tf)
        x = (W - w) / 2
        # 阴影
        sp = skia.Paint(AntiAlias=True, Color=skia.ColorSetARGB(150, 0, 0, 0))
        canvas.drawString(ln, x + 3, ty + 84, tf, sp)
        # 描边 + 填充
        p = skia.Paint(AntiAlias=True, Style=skia.Paint.kStroke_Style)
        p.setStrokeWidth(5)
        p.setStrokeJoin(skia.Paint.kRound_Join)
        p.setColor(skia.ColorSetARGB(190, 0, 0, 0))
        canvas.drawString(ln, x, ty + 84, tf, p)
        p2 = skia.Paint(AntiAlias=True, Color=_rgba(th["text"], 255))
        canvas.drawString(ln, x, ty + 84, tf, p2)
        ty += lh

    if slines:
        ty += gap
        for ln in slines:
            w = _text_width(ln, sf)
            x = (W - w) / 2
            sp = skia.Paint(AntiAlias=True, Color=skia.ColorSetARGB(120, 0, 0, 0))
            canvas.drawString(ln, x + 2, ty + 42, sf, sp)
            p = skia.Paint(AntiAlias=True, Style=skia.Paint.kStroke_Style)
            p.setStrokeWidth(3)
            p.setColor(skia.ColorSetARGB(150, 0, 0, 0))
            canvas.drawString(ln, x, ty + 42, sf, p)
            p2 = skia.Paint(AntiAlias=True, Color=_rgba(th["sub"], 240))
            canvas.drawString(ln, x, ty + 42, sf, p2)
            ty += slh

    # WP18 封面署名：底部安全区右下角，字号小于正文，不遮挡标题。
    if cover and sign:
        ff = font(34, bold=False)
        s = str(sign)[:40]
        sw = _text_width(s, ff)
        x = W - 64 - sw
        y = H - 88
        sp = skia.Paint(AntiAlias=True, Color=skia.ColorSetARGB(130, 0, 0, 0))
        canvas.drawString(s, x + 2, y + 2, ff, sp)
        canvas.drawString(s, x, y, ff, skia.Paint(AntiAlias=True, Color=_rgba(th["text"], 235)))


def _deco(canvas, th, rnd, idx, total):
    """角标 + 底部进度条。"""
    L = layout()
    m = L["margin"]
    d = L["decoy"]
    p = skia.Paint(AntiAlias=True, Style=skia.Paint.kStroke_Style)
    p.setStrokeWidth(5)
    p.setColor(_rgba(th["a1"], 170))
    for (cx, cy, dx, dy) in ((m, m, 1, 1), (W - m, m, -1, 1)):
        canvas.drawLine(cx, cy, cx + dx * d, cy, p)
        canvas.drawLine(cx, cy, cx, cy + dy * d, p)
    # 底部进度
    bw = W - 2 * m
    by = H - L["bottom_bar"]
    track = skia.Paint(AntiAlias=True)
    track.setColor(skia.ColorSetARGB(34, 255, 255, 255))
    canvas.drawRect(skia.Rect(m, by, m + bw, by + 4), track)
    prog = skia.Paint(AntiAlias=True)
    prog.setColor(_rgba(th["a1"], 220))
    frac = (idx + 1) / float(max(1, total))
    canvas.drawRect(skia.Rect(m, by, m + bw * frac, by + 4), prog)
    # 序号
    if total > 1:
        tf = font(42, bold=True)
        txt = "%02d" % (idx % 100)
        p2 = skia.Paint(AntiAlias=True, Style=skia.Paint.kStroke_Style)
        p2.setStrokeWidth(2)
        p2.setColor(_rgba(th["a1"], 160))
        canvas.drawString(txt, m + 38, m + 86, tf, p2)
        p3 = skia.Paint(AntiAlias=True, Color=_rgba(th["a1"], 240))
        canvas.drawString(txt, m + 38, m + 86, tf, p3)


# ── 主接口 ──

def _load_user_image(bg_image, rnd):
    """读用户自备图 → 等比裁切铺满 9:16 → 电影级调色。

    调色做三件事，保证叠字后依然可读：
      1. 去饱和 45%（避免背景抢眼）
      2. 压暗 50%（给白字留出对比）
      3. 轻微提对比 + 暖冷偏移（让用户图看起来像"成片"而不是"截图"）
    """
    try:
        data = skia.Data.MakeFromFileName(bg_image)
        img = skia.Image.MakeFromEncoded(data)
        if img is None:
            return None
        sw, sh = img.width(), img.height()
        if sw <= 0 or sh <= 0:
            return None
        tr = W / float(H)
        sr = sw / float(sh)
        src = skia.Rect()
        if sr > tr:
            nw = sh * tr
            src = skia.Rect((sw - nw) / 2, 0, (sw + nw) / 2, sh)
        else:
            nh = sw / tr
            src = skia.Rect(0, (sh - nh) / 2, sw, (sh + nh) / 2)
        dst = skia.Rect(0, 0, W, H)

        surface = skia.Surface(W, H)
        c = surface.getCanvas()
        c.clear(skia.ColorWHITE)
        # 注意签名是 (image, src, dst) —— 写反了竖版看不出来、横版会露馅
        c.drawImageRect(img, src, dst, skia.SamplingOptions(skia.FilterMode.kLinear))

        # 去饱和（保留 55% 原色）：skia-python 无 ColorMatrix 灰度接口，
        # 用半透明中性灰层做部分去色 —— 背景降饱和但不至于变成黑白
        sat = skia.Paint(AntiAlias=True)
        sat.setColor(skia.ColorSetARGB(72, 128, 128, 128))
        c.drawRect(dst, sat)

        # 压暗（径向：中心稍亮，四周更暗，视线落在中心）
        vg = skia.Paint(AntiAlias=True)
        vg.setShader(skia.GradientShader.MakeRadial(
            skia.Point(W / 2, H * 0.42), max(W, H) * 0.78,
            [skia.ColorSetARGB(20, 0, 0, 0), skia.ColorSetARGB(140, 0, 0, 0)],
            [0.25, 1.0], skia.TileMode.kClamp))
        c.drawRect(dst, vg)
        # 整体压暗 28%：保证白字压得住，又不至于灰掉
        dk = skia.Paint(AntiAlias=True)
        dk.setColor(skia.ColorSetARGB(71, 0, 0, 0))
        c.drawRect(dst, dk)

        # 顶部/底部再加一层压暗，给标题与字幕留底
        for (y0, y1, a) in ((0, int(H * 0.42), 96), (int(H * 0.60), H, 118)):
            lg = skia.Paint(AntiAlias=True)
            lg.setShader(skia.GradientShader.MakeLinear(
                [skia.Point(0, y0), skia.Point(0, y1)],
                [skia.ColorSetARGB(a, 0, 0, 0), skia.ColorSetARGB(0, 0, 0, 0)]
                if y0 == 0 else
                [skia.ColorSetARGB(0, 0, 0, 0), skia.ColorSetARGB(a, 0, 0, 0)],
                [0.0, 1.0], skia.TileMode.kClamp))
            c.drawRect(skia.Rect(0, y0, W, y1), lg)
        return surface.makeImageSnapshot()
    except Exception:
        return None


# ── v3 结构化版式（对标秒出片 ppt_v2 模板：对比卡 / 步骤卡 / 数据大字报）──
# 与 8 套电影背景主题解耦组合：背景照常画，文字层改用下面的结构化排版。
_FONT_OVERRIDE = {"path": None}


def set_font_file(path):
    """设置自定义标题字体（assets/fonts 下的 OFL/免费商用字体），None 恢复系统字体。"""
    if path and os.path.exists(path):
        _FONT_OVERRIDE["path"] = path
        _FONT_CACHE.clear()
    else:
        _FONT_OVERRIDE["path"] = None
        _FONT_CACHE.clear()


# 主题 → assets/fonts 下的字形文件名（存在才用，缺失自动回退）
_STYLE_FONT = {
    "aurora": "DouyinMeihao.ttf", "neon": "YouSheBiaoTiHei.ttf",
    "prism": "ZCOOLQingKeHuangYou-Regular.ttf", "dunes": "LXGWZhenKaiGB-Regular.ttf",
    "ember": "ZCOOLQingKeHuangYou-Regular.ttf", "ocean": "ZCOOLKuaiLe-Regular.ttf",
    "deck": "DingTalkJinbu.ttf", "paper": "LXGWZhenKaiGB-Regular.ttf",
}
_FONT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "fonts")


def _auto_font(hint):
    """按主题/显式指定挑字体；找不到文件就清空 override 用系统字体（打包缺资源不崩）。"""
    name = _STYLE_FONT.get(str(hint))
    if not name:
        # hint 可能是直接字体名
        name = hint if str(hint).endswith(".ttf") else None
    p = os.path.join(_FONT_DIR, name) if name else None
    set_font_file(p)


def _pick_font(size, bold=True):
    """v3：若设置了自有字体文件则优先用它（标题大字），否则用系统字体。"""
    p = _FONT_OVERRIDE.get("path")
    if p and os.path.exists(p):
        key = ("custom", size, bold)
        if key in _FONT_CACHE:
            return _FONT_CACHE[key]
        try:
            mgr = skia.FontMgr.RefDefault()
            tf = mgr.makeFromFile(p)
            if tf is not None:
                f = skia.Font(tf, size)
                f.setSubpixel(True)
                f.setEdging(skia.FontEdging.kSubpixelAliasing)
                _FONT_CACHE[key] = f
                return f
        except Exception:
            pass
    return font(size, bold=bold)


def _card(canvas, rect, fill_rgba, border_rgba=None, radius=28):
    """磨砂卡片：fill_rgba/border_rgba 为 (r,g,b,a) 四元组。"""
    p = skia.Paint(AntiAlias=True, Color=_rgba(fill_rgba[:3], fill_rgba[3]))
    canvas.drawRRect(skia.RRect.MakeRectXY(skia.Rect(*rect), radius, radius), p)
    if border_rgba:
        bp = skia.Paint(AntiAlias=True, Style=skia.Paint.kStroke_Style,
                        Color=_rgba(border_rgba[:3], border_rgba[3]))
        bp.setStrokeWidth(2)
        canvas.drawRRect(skia.RRect.MakeRectXY(skia.Rect(*rect), radius, radius), bp)


def _fit(txt, f, max_px, per_line, max_lines):
    if not txt:
        return []
    lines, cur = [], ""
    for ch in txt:
        cand = cur + ch
        if len(cand) > per_line or _text_width(cand, f) > max_px:
            if cur:
                lines.append(cur)
            cur = ch
            if len(lines) >= max_lines:
                break
        else:
            cur = cand
    if cur and len(lines) < max_lines:
        lines.append(cur)
    return lines[:max_lines]


def _stroke_text(canvas, txt, x, y, f, color, size=5):
    sp = skia.Paint(AntiAlias=True, Color=skia.ColorSetARGB(150, 0, 0, 0))
    canvas.drawString(txt, x + 3, y + 3, f, sp)
    p = skia.Paint(AntiAlias=True, Style=skia.Paint.kStroke_Style)
    p.setStrokeWidth(size)
    p.setStrokeJoin(skia.Paint.kRound_Join)
    p.setColor(skia.ColorSetARGB(180, 0, 0, 0))
    canvas.drawString(txt, x, y, f, p)
    canvas.drawString(txt, x, y, f, skia.Paint(AntiAlias=True, Color=_rgba(color, 255)))


def _layout_comparison(canvas, th, scene):
    """对比卡：左右/上下双卡（痛点 vs 方案、A vs B）。文案用 '｜' 或 'vs' 分隔两半。"""
    title = scene.get("title") or scene.get("say") or ""
    parts = [p.strip() for p in __import__("re").split(r"[｜|]|vs|VS| versus ", title) if p.strip()]
    if len(parts) < 2:
        mid = len(title) // 2
        parts = [title[:mid], title[mid:]]
    L = layout()
    m = L["margin"]
    top = int(H * 0.30)
    h = int(H * 0.20)
    gap = 24
    cw = (W - 2 * m - gap) // 2
    f = _pick_font(52, bold=True)
    for i, part in enumerate(parts[:2]):
        x = m + i * (cw + gap)
        y = top + (h + 40 if i == 1 else 0)  # 轻微错位，避免呆板
        _card(canvas, (x, y, x + cw, y + h), (14, 20, 36, 205),
              th["a1" if i == 0 else "a2"] + (150,), radius=32)
        # 角标
        tag = "① 现状" if i == 0 else "② 更好"
        tf = _pick_font(34, bold=True)
        canvas.drawString(tag, x + 26, y + 58, tf,
                          skia.Paint(AntiAlias=True, Color=_rgba(th["a1"] if i == 0 else th["a2"], 255)))
        lines = _fit(part, f, cw - 52, 9, 3)
        ty = y + 130
        for ln in lines:
            _stroke_text(canvas, ln, x + 26, ty, f, th["text"], size=4)
            ty += 68


def _layout_flow(canvas, th, scene, idx, total):
    """步骤卡：竖排步骤编号徽章 + 进度条 + 关键词高亮（教程/动态PPT）。"""
    title = scene.get("title") or scene.get("say") or ""
    parts = [p.strip() for p in __import__("re").split(r"[，,。；;]", title) if p.strip()]
    if not parts:
        parts = [title]
    steps = parts[:4]
    L = layout()
    m = L["margin"]
    top = int(H * 0.26)
    row_h = int(H * 0.12)
    f = _pick_font(56, bold=True)
    nf = _pick_font(46, bold=True)
    for i, st in enumerate(steps):
        y = top + i * row_h
        _card(canvas, (m, y, W - m, y + row_h - 16), (12, 18, 34, 195),
              th["a1"] + (90,), radius=24)
        # 编号徽章
        badge = "%02d" % (i + 1)
        bw = 92
        bp = skia.Paint(AntiAlias=True, Color=_rgba(th["a1"], 235))
        canvas.drawRRect(skia.RRect.MakeRectXY(
            skia.Rect(m + 18, y + 16, m + 18 + bw, y + 16 + 66), 16, 16), bp)
        canvas.drawString(badge, m + 30, y + 74, nf,
                          skia.Paint(AntiAlias=True, Color=skia.ColorSetARGB(255, 12, 18, 34)))
        txt = st if len(st) <= 11 else st[:11]
        _stroke_text(canvas, txt, m + 18 + bw + 26, y + 70, f, th["text"], size=4)
    # 顶部进度条
    _card(canvas, (m, top - 40, W - m, top - 32), (255, 255, 255, 40), radius=4)
    _card(canvas, (m, top - 40, m + int((W - 2 * m) * (idx + 1) / max(1, total)), top - 32),
          th["a1"] + (230,), radius=4)


def _layout_stat(canvas, th, scene):
    """数据大字报：自动提取文案中的数字/百分比/价格做超大主视觉焦点。"""
    import re as _re
    title = scene.get("title") or scene.get("say") or ""
    nums = _re.findall(r"\d+(?:\.\d+)?%?|\d+元|\d+\+", title)
    if nums:
        hero = nums[0]
        rest = _re.sub(r"\d+(?:\.\d+)?%?|\d+元|\d+\+", "", title).strip()
    else:
        # 没数字时不能把整句同时当主视觉又当副标题（封面会重复同一句话）：
        # 首句做焦点，余下的才做解释；没有余下就不画副标题。
        parts = [p.strip() for p in _re.split(r"[，,。；;！!？?、]", title) if p.strip()]
        hero = (parts[0] if parts else title)[:8]
        rest = "，".join(parts[1:]) if len(parts) > 1 else ""
    L = layout()
    m = L["margin"]
    cy = int(H * 0.36)
    big = _pick_font(230, bold=True)
    size = 230
    # 数字只有 2~4 位，长句最多 8 字：固定 230px 会把长句顶出画面，按实测宽度收字号。
    while _text_width(hero, big) > W - 2 * m and size > 56:
        size -= 10
        big = _pick_font(size, bold=True)
    # 数字外发光
    _glow(canvas, W / 2, cy - 40, 260, th["a1"], alpha=110, layers=4)
    hw = _text_width(hero, big)
    _stroke_text(canvas, hero, (W - hw) / 2, cy + 60, big,
                 th["a1"] if nums else th["text"], size=7)
    # 解释副标题
    sf = _pick_font(58, bold=False)
    lines = _fit(rest, sf, W - 2 * m, 12, 2)
    ty = cy + 150
    for ln in lines:
        lw = _text_width(ln, sf)
        canvas.drawString(ln, (W - lw) / 2, ty, sf,
                          skia.Paint(AntiAlias=True, Color=_rgba(th["sub"], 245)))
        ty += 74


def _layout_flash(canvas, th, scene, idx, total):
    """大字快闪：整句拆成 2~4 个词块，逐块超大字居中 + 强对比色块衬底。
    节奏靠 idx/total 与 scene.beat 控制（哪一块高亮），金句/励志类抓眼球。"""
    title = scene.get("title") or scene.get("say") or ""
    import re as _re
    blocks = [b for b in _re.split(r"[，,。；;、\s]+", title) if b]
    if not blocks:
        blocks = [title]
    # 按句进度决定当前高亮块（同一句在多帧里轮到不同块，做出闪动感）
    beat = scene.get("beat")
    if isinstance(beat, int):
        cur = beat % len(blocks)
    else:
        cur = idx % len(blocks)
    L = layout()
    f = _pick_font(96, bold=True)
    cy = H // 2
    for i, b in enumerate(blocks[:4]):
        if i != cur:
            continue
        lines = _fit(b, f, W - 2 * L["margin"], 8, 2)
        # 强对比色块衬底：用 a1 高亮块，把白字托出来
        bw = max(_text_width(ln, f) for ln in lines) + 80
        bh = len(lines) * 120 + 60
        rect = (W // 2 - bw // 2, cy - bh // 2, W // 2 + bw // 2, cy + bh // 2)
        _card(canvas, rect, (10, 12, 26, 215), th["a1"] + (230,), radius=18)
        ty = cy - bh // 2 + 90
        for ln in lines:
            tw = _text_width(ln, f)
            _stroke_text(canvas, ln, W // 2 - tw // 2, ty, f, th["text"], size=6)
            ty += 120


def _icon_path(kind, cx, cy, r):
    """返回一个线性几何图标的绘制闭包（纯 skia 画，不引外部图标库）。
    kind ∈ {ring,check,arrow,bar,chat,bolt,gear,star}。"""
    p = skia.Paint(AntiAlias=True, Style=skia.Paint.kStroke_Style)
    p.setStrokeWidth(max(6, r // 9))
    p.setStrokeCap(skia.Paint.kRound_Cap)

    def _draw(canvas, color):
        p.setColor(_rgba(color, 255))
        if kind == "ring":
            canvas.drawCircle(cx, cy, r, p)
            canvas.drawCircle(cx, cy, r * 0.45, p)
        elif kind == "check":
            canvas.drawCircle(cx, cy, r, p)
            path = skia.Path()
            path.moveTo(cx - r * 0.45, cy)
            path.lineTo(cx - r * 0.1, cy + r * 0.35)
            path.lineTo(cx + r * 0.5, cy - r * 0.35)
            canvas.drawPath(path, p)
        elif kind == "arrow":
            path = skia.Path()
            path.moveTo(cx - r * 0.7, cy + r * 0.5)
            path.lineTo(cx + r * 0.5, cy - r * 0.3)
            canvas.drawPath(path, p)
            path2 = skia.Path()
            path2.moveTo(cx + r * 0.1, cy - r * 0.6)
            path2.lineTo(cx + r * 0.55, cy - r * 0.3)
            path2.lineTo(cx + r * 0.15, cy)
            canvas.drawPath(path2, p)
        elif kind == "bar":
            bw = r * 0.36
            for k, hgt in enumerate((0.5, 0.85, 1.0)):
                x = cx - r * 0.7 + k * (bw + r * 0.22)
                canvas.drawRect(skia.Rect(x, cy + r * 0.6 - r * 1.2 * hgt,
                                          x + bw, cy + r * 0.6), p)
        elif kind == "chat":
            canvas.drawRRect(skia.RRect.MakeRectXY(
                skia.Rect(cx - r * 0.8, cy - r * 0.6, cx + r * 0.8, cy + r * 0.3),
                r * 0.25, r * 0.25), p)
            path = skia.Path()
            path.moveTo(cx - r * 0.35, cy + r * 0.3)
            path.lineTo(cx - r * 0.2, cy + r * 0.7)
            path.lineTo(cx, cy + r * 0.3)
            canvas.drawPath(path, p)
        elif kind == "bolt":
            path = skia.Path()
            path.moveTo(cx + r * 0.15, cy - r * 0.85)
            path.lineTo(cx - r * 0.45, cy + r * 0.1)
            path.lineTo(cx - r * 0.05, cy + r * 0.1)
            path.lineTo(cx - r * 0.2, cy + r * 0.85)
            path.lineTo(cx + r * 0.45, cy - r * 0.1)
            path.lineTo(cx + r * 0.05, cy - r * 0.1)
            path.close()
            canvas.drawPath(path, p)
        elif kind == "gear":
            canvas.drawCircle(cx, cy, r * 0.55, p)
            import math as _m
            for a in range(0, 360, 60):
                rad = _m.radians(a)
                x0 = cx + _m.cos(rad) * r * 0.7
                y0 = cy + _m.sin(rad) * r * 0.7
                x1 = cx + _m.cos(rad) * r
                y1 = cy + _m.sin(rad) * r
                canvas.drawLine(x0, y0, x1, y1, p)
        else:  # star
            import math as _m
            path = skia.Path()
            for k in range(10):
                rad = _m.radians(-90 + k * 36)
                rr = r if k % 2 == 0 else r * 0.45
                x = cx + _m.cos(rad) * rr
                y = cy + _m.sin(rad) * rr
                if k == 0:
                    path.moveTo(x, y)
                else:
                    path.lineTo(x, y)
            path.close()
            canvas.drawPath(path, p)
    return _draw


_ICON_KEYWORDS = [
    (("增", "涨", "升", "growth", "数据", "柱"), "bar"),
    (("对", "完成", "ok", "成功", "达成"), "check"),
    (("下一步", "未来", "趋势", "箭", "增长"), "arrow"),
    (("聊", "说", "评论", "私信", "反馈"), "chat"),
    (("闪", "快", "电", "秒", "速"), "bolt"),
    (("设", "设置", "齿轮", "系统", "配置"), "gear"),
    (("星", "推荐", "精选", "好评", "赞"), "star"),
    (("环", "循环", "闭环", "周期"), "ring"),
]


def _pick_icon(text):
    """按关键词把文案映射到一种基础几何图标；无命中用 ring。"""
    t = str(text or "")
    for kws, kind in _ICON_KEYWORDS:
        if any(k in t for k in kws):
            return kind
    return "ring"


def _layout_icon(canvas, th, scene, idx, total):
    """图标动画：左/上一个线性几何图标 + 右侧文字，抽象概念具象化。"""
    title = scene.get("title") or scene.get("say") or ""
    kind = scene.get("icon") or _pick_icon(title)
    L = layout()
    cy = int(H * 0.42)
    r = int(W * 0.16)
    cx = W // 2
    # 图标底衬：淡色圆盘托出线性图标
    disc = skia.Paint(AntiAlias=True, Color=_rgba(th["a1"], 36))
    canvas.drawCircle(cx, cy, r * 1.45, disc)
    ring = skia.Paint(AntiAlias=True, Style=skia.Paint.kStroke_Style)
    ring.setStrokeWidth(3)
    ring.setColor(_rgba(th["a1"], 120))
    canvas.drawCircle(cx, cy, r * 1.45, ring)
    _icon_path(kind, cx, cy, r)(canvas, th["a1"])
    # 文字：图标下方居中
    f = _pick_font(60, bold=True)
    lines = _fit(title, f, W - 2 * L["margin"], 12, 3)
    ty = cy + r * 2.1
    for ln in lines:
        tw = _text_width(ln, f)
        _stroke_text(canvas, ln, W // 2 - tw // 2, ty, f, th["text"], size=5)
        ty += 84


def _layout_chat(canvas, th, scene, idx, total):
    """聊天记录风：仿聊天气泡（左灰右绿），一句一个气泡，顶部头像圆 + 昵称条。
    用 paper 主题（浅底深字）时气泡仍可读；字幕烧录靠底部安全区。"""
    title = scene.get("title") or scene.get("say") or ""
    name = scene.get("name") or scene.get("sub") or "对方"
    L = layout()
    # 顶部头像 + 昵称条
    top = int(H * 0.20)
    av = int(W * 0.07)
    ap = skia.Paint(AntiAlias=True, Color=_rgba(th["a1"], 235))
    canvas.drawCircle(L["margin"] + av, top + av, av, ap)
    nf = _pick_font(40, bold=True)
    canvas.drawString(str(name)[:8], L["margin"] + av * 2 + 24, top + av + 14, nf,
                      skia.Paint(AntiAlias=True, Color=_rgba(th["text"], 255)))
    # 气泡：按 idx 奇偶决定左（灰）右（绿），故事感
    f = _pick_font(50, bold=True)
    lines = _fit(title, f, W * 0.58, 13, 4)
    bw = max(_text_width(ln, f) for ln in lines) + 56
    bh = len(lines) * 72 + 44
    right = (idx % 2 == 1)
    by = top + av * 2 + 90
    if right:
        bx = W - L["margin"] - bw
        fill = (64, 158, 100, 235)   # 绿气泡
        txt_color = (255, 255, 255)
    else:
        bx = L["margin"]
        fill = (255, 255, 255, 235)  # 灰白气泡
        txt_color = (36, 32, 28)
    _card(canvas, (bx, by, bx + bw, by + bh), fill, None, radius=26)
    ty = by + 58
    for ln in lines:
        canvas.drawString(ln, bx + 28, ty, f,
                          skia.Paint(AntiAlias=True, Color=_rgba(txt_color, 255)))
        ty += 72


def _layout_card(canvas, th, scene, idx, total):
    """图文卡片：圆角卡片 + 标题条 + 正文，带轻微投影。通用图文并排。"""
    title = scene.get("title") or scene.get("say") or ""
    sub = scene.get("sub") or ""
    L = layout()
    m = L["margin"]
    top = int(H * 0.26)
    ch = int(H * 0.34)
    # 投影
    shadow = skia.Paint(AntiAlias=True, Color=_rgba((0, 0, 0), 70))
    canvas.drawRRect(skia.RRect.MakeRectXY(
        skia.Rect(m + 8, top + 10, W - m + 8, top + ch + 10), 36, 36), shadow)
    # 卡片本体
    _card(canvas, (m, top, W - m, top + ch), (16, 18, 34, 225),
          th["a1"] + (160,), radius=36)
    # 标题条（顶部色带）
    bar = skia.Paint(AntiAlias=True, Color=_rgba(th["a1"], 235))
    canvas.drawRRect(skia.RRect.MakeRectXY(
        skia.Rect(m, top, W - m, top + 14), 7, 7), bar)
    f = _pick_font(64, bold=True)
    lines = _fit(title, f, W - 2 * m - 64, 11, 3)
    ty = top + 96
    for ln in lines:
        _stroke_text(canvas, ln, m + 32, ty, f, th["text"], size=5)
        ty += 84
    if sub:
        sf = _pick_font(44, bold=False)
        slines = _fit(sub, sf, W - 2 * m - 64, 16, 2)
        ty += 12
        for ln in slines:
            canvas.drawString(ln, m + 32, ty, sf,
                              skia.Paint(AntiAlias=True, Color=_rgba(th["sub"], 255)))
            ty += 60


def _layout_podcast(canvas, th, scene, idx, total):
    """播客：居中圆形唱片（同心圆 + 旋转缺口）+ 声波条（按 idx 伪随机高度）+ 标题。"""
    title = scene.get("title") or scene.get("say") or ""
    L = layout()
    cy = int(H * 0.40)
    cx = W // 2
    R = int(W * 0.26)
    rnd = random.Random(idx * 31 + 7)
    # 唱片底盘
    disc = skia.Paint(AntiAlias=True, Color=_rgba((12, 12, 18), 240))
    canvas.drawCircle(cx, cy, R, disc)
    # 同心圆纹路
    ring = skia.Paint(AntiAlias=True, Style=skia.Paint.kStroke_Style)
    ring.setStrokeWidth(2)
    ring.setColor(_rgba(th["a1"], 70))
    for k in range(1, 7):
        canvas.drawCircle(cx, cy, R * (0.3 + k * 0.11), ring)
    # 旋转缺口（高亮弧，随 idx 转）
    gap = skia.Paint(AntiAlias=True, Style=skia.Paint.kStroke_Style)
    gap.setStrokeWidth(R * 0.10)
    gap.setColor(_rgba(th["a1"], 235))
    import math as _m
    start = (idx * 47) % 360
    rect = skia.Rect(cx - R * 0.62, cy - R * 0.62, cx + R * 0.62, cy + R * 0.62)
    canvas.drawArc(rect, start, 70, False, gap)
    # 中心标
    center = skia.Paint(AntiAlias=True, Color=_rgba(th["a2"], 255))
    canvas.drawCircle(cx, cy, R * 0.12, center)
    # 声波条（唱片下方一排，按 idx 伪随机高度）
    n = 28
    bw = W * 0.5 / n
    bx0 = cx - W * 0.25
    base = cy + R + 70
    wave = skia.Paint(AntiAlias=True, Color=_rgba(th["a1"], 220))
    for k in range(n):
        hgt = 20 + rnd.random() * (H * 0.06)
        x = bx0 + k * bw
        canvas.drawRRect(skia.RRect.MakeRectXY(
            skia.Rect(x, base - hgt, x + bw * 0.55, base), 6, 6), wave)
    # 标题
    f = _pick_font(56, bold=True)
    lines = _fit(title, f, W - 2 * L["margin"], 12, 2)
    ty = base + 80
    for ln in lines:
        tw = _text_width(ln, f)
        _stroke_text(canvas, ln, cx - tw // 2, ty, f, th["text"], size=5)
        ty += 76


def _layout_slides(canvas, th, scene, idx, total):
    """图片轮播：优先用 bg_image（用户配图）铺满 + 底部文字条；无图时回落 hero。"""
    title = scene.get("title") or scene.get("say") or ""
    sub = scene.get("sub") or ""
    has_img = bool(scene.get("bgImage") or scene.get("bg_image"))
    if not has_img:
        # 没配图时退回电影大字版式，保证出片不空
        _draw_text(canvas, th, title, sub)
        return
    # 底部文字条：半透明深色带 + 白字（配图铺满后文字压在底部安全区上方）
    L = layout()
    band_h = int(H * 0.20)
    top = H - band_h - int(H * 0.10)  # 抬到字幕安全区之上
    band = skia.Paint(AntiAlias=True, Color=_rgba((8, 10, 22), 205))
    canvas.drawRect(skia.Rect(0, top, W, top + band_h), band)
    f = _pick_font(58, bold=True)
    lines = _fit(title, f, W - 2 * L["margin"], 12, 2)
    ty = top + 76
    for ln in lines:
        _stroke_text(canvas, ln, L["margin"], ty, f, th["text"], size=5)
        ty += 74


# ── EVA 风格动效版式（EVA Video Style MIT 吸收，Skia 定格复刻） ──────────────
# 定格原则：静帧呈现动效"最有力的瞬间"，动感由 Ken Burns 运镜补足；
# 所有元素避开底部字幕安全区（竖版 H-430 以下不落内容）。

# EVA 调色板标志色（kit.js）：庆祝撒花用，与主题色混配
_EVA_POP = [(255, 122, 26), (138, 92, 255), (34, 227, 255), (255, 255, 255)]

_NUM_RE = r"\d+(?:\.\d+)?"


def _layout_odometer(canvas, th, scene, idx, total):
    """数字滚轮（EVA odometer）：数字卡片阵列 + 滚筒残影，定格在"滚到位"的瞬间。"""
    import re as _re
    title = scene.get("title") or scene.get("say") or ""
    nums = _re.findall(_NUM_RE + r"%?", title)
    if not nums:
        # 无数字不硬造：退回数据大字报版式（它自己会拆句子做焦点）
        _layout_stat(canvas, th, scene)
        return
    hero = nums[0]
    rest = _re.sub(_NUM_RE + r"%?", "", title, count=1).strip(" ，,。；;：:")
    L = layout()
    digits = list(hero)
    dw, gap = 150, 18
    total_w = len(digits) * dw + (len(digits) - 1) * gap
    x0 = (W - total_w) / 2
    cy = int(H * 0.38)
    ch_h = 240
    f_num = _pick_font(150, bold=True)
    for i, d in enumerate(digits):
        cx = x0 + i * (dw + gap)
        rect = (cx, cy - ch_h // 2, cx + dw, cy + ch_h // 2)
        _card(canvas, rect, (10, 12, 24, 228), th["a1"] + (140,), radius=22)
        # 滚筒残影：上邻数字半透明露出半个字位（滚动定格瞬间）
        if d.isdigit():
            prev = str((int(d) - 1) % 10)
            ghost = skia.Paint(AntiAlias=True, Color=_rgba(th["a1"], 70))
            canvas.drawString(prev, cx + dw / 2 - _text_width(prev, f_num) / 2,
                              cy - ch_h / 2 + 62, f_num, ghost)
            nxt = str((int(d) + 1) % 10)
            canvas.drawString(nxt, cx + dw / 2 - _text_width(nxt, f_num) / 2,
                              cy + ch_h / 2 - 12, f_num, ghost)
        # 本位数字
        _stroke_text(canvas, d, cx + dw / 2 - _text_width(d, f_num) / 2,
                     cy + 54, f_num, th["text"], size=5)
        # 滚筒刻度：卡片上/下沿横线渐隐
        for k in range(3):
            a = 150 - k * 45
            lp = skia.Paint(AntiAlias=True, Color=_rgba(th["a1"], a))
            yy = cy - ch_h / 2 + 12 + k * 14
            canvas.drawLine(cx + 16, yy, cx + dw - 16, yy, lp)
            yy2 = cy + ch_h / 2 - 12 - k * 14
            canvas.drawLine(cx + 16, yy2, cx + dw - 16, yy2, lp)
    # 副标解释（若有）
    if rest:
        sf = _pick_font(56, bold=False)
        lines = _fit(rest, sf, W - 2 * L["margin"], 12, 2)
        ty = cy + ch_h // 2 + 120
        for ln in lines:
            lw = _text_width(ln, sf)
            canvas.drawString(ln, (W - lw) / 2, ty, sf,
                              skia.Paint(AntiAlias=True, Color=_rgba(th["sub"], 245)))
            ty += 72


def _layout_typing(canvas, th, scene, idx, total):
    """打字机（EVA typed 模式）：深色输入卡片 + 逐行文字 + 闪烁光标块（idx 控制显隐定格）。"""
    title = scene.get("title") or scene.get("say") or ""
    sub = scene.get("sub") or ""
    if not title:
        _draw_text(canvas, th, title, sub)
        return
    L = layout()
    card_w = W - 2 * L["margin"]
    f = _pick_font(64, bold=False)
    lines = _fit(title, f, card_w - 120, 12, 4)
    if not lines:
        _draw_text(canvas, th, title, sub)
        return
    card_h = 150 + len(lines) * 92
    top = int(H * 0.34) - card_h // 2
    rect = (L["margin"], top, L["margin"] + card_w, top + card_h)
    _card(canvas, rect, (12, 14, 30, 225), th["a2"] + (150,), radius=26)
    # 窗口点（三个小圆点，输入框质感）
    for i, col in enumerate(_EVA_POP[:3]):
        canvas.drawCircle(skia.Point(L["margin"] + 54 + i * 40, top + 52), 11,
                          skia.Paint(AntiAlias=True, Color=_rgba(col, 220)))
    ty = top + 150
    last_w = 0
    for ln in lines:
        canvas.drawString(ln, L["margin"] + 60, ty, f,
                          skia.Paint(AntiAlias=True, Color=_rgba(th["text"], 250)))
        last_w = _text_width(ln, f)
        last_y = ty
        ty += 92
    # 光标：矩形块，idx 奇偶切换显隐（多句间闪烁定格；末句永远显示）
    if idx % 2 == 0 or scene.get("cursor_hold"):
        cur = skia.Paint(AntiAlias=True, Color=_rgba(th["a1"], 240))
        canvas.drawRect(skia.Rect(L["margin"] + 60 + last_w + 12, last_y - 52,
                                  L["margin"] + 60 + last_w + 12 + 14, last_y + 6), cur)
    # 副标
    if sub:
        sf = _pick_font(52, bold=False)
        sl = _fit(sub, sf, W - 2 * L["margin"], 14, 2)
        sy = top + card_h + 130
        for ln in sl:
            lw = _text_width(ln, sf)
            canvas.drawString(ln, (W - lw) / 2, sy, sf,
                              skia.Paint(AntiAlias=True, Color=_rgba(th["sub"], 240)))
            sy += 66


def _layout_confetti(canvas, th, scene, idx, total):
    """庆祝撒花（EVA confetti+burst）：上半屏彩纸散落定格 + 下半屏结论大字。"""
    title = scene.get("title") or scene.get("say") or ""
    sub = scene.get("sub") or ""
    if not title:
        _draw_text(canvas, th, title, sub)
        return
    L = layout()
    cols = [th["a1"], th["a2"], th["a3"]] + _EVA_POP
    n = 78
    for i in range(n):
        rx = (i * 617 + 79) % W                      # 确定性散布（不用全局 rnd，免主题种子冲突）
        ry = int(H * 0.05) + ((i * 331 + 13) % int(H * 0.44))
        pw = 14 + (i * 17) % 14
        ph = 20 + (i * 23) % 22
        ang = ((i * 47) % 60) - 30
        col = cols[i % len(cols)]
        a = 175 + (i * 11) % 70
        pp = skia.Paint(AntiAlias=True, Color=_rgba(col, a))
        rrect = skia.RRect.MakeRectXY(skia.Rect(rx, ry, rx + pw, ry + ph), 4, 4)
        canvas.save()
        canvas.rotate(ang, rx + pw / 2, ry + ph / 2)
        canvas.drawRRect(rrect, pp)
        canvas.restore()
    # 结论大字：中下部两行内
    f = _pick_font(88, bold=True)
    lines = _fit(title, f, W - 2 * L["margin"], 9, 2)
    ty = int(H * 0.62)
    for ln in lines:
        lw = _text_width(ln, f)
        _stroke_text(canvas, ln, (W - lw) / 2, ty, f, th["text"], size=7)
        ty += 118
    if sub:
        sf = _pick_font(50, bold=False)
        sl = _fit(sub, sf, W - 2 * L["margin"], 14, 2)
        for ln in sl:
            lw = _text_width(ln, sf)
            canvas.drawString(ln, (W - lw) / 2, ty + 24, sf,
                              skia.Paint(AntiAlias=True, Color=_rgba(th["sub"], 240)))
            ty += 62


def _layout_stamp(canvas, th, scene, idx, total):
    """盖章（EVA xStamp）：全句大字 + 旋转红章盖在句尾，四角放射短线（impact 定格）。"""
    import re as _re
    title = scene.get("title") or scene.get("say") or ""
    if not title:
        return
    L = layout()
    f = _pick_font(76, bold=True)
    lines = _fit(title, f, W - 2 * L["margin"], 12, 3)
    ty = int(H * 0.36)
    for ln in lines:
        lw = _text_width(ln, f)
        _stroke_text(canvas, ln, (W - lw) / 2, ty, f, th["text"], size=6)
        ty += 104
    # 章：取原句前 2~4 字（原文子串，不发明事实）；旋转 -12° 盖在正文右上
    stamp_txt = title[:4] if len(title) >= 4 else title
    sf = _pick_font(64, bold=True)
    sw = _text_width(stamp_txt, sf)
    box_w, box_h = sw + 110, 130
    sx, sy = W - L["margin"] - box_w - 30, int(H * 0.22)
    red = (238, 60, 52)
    canvas.save()
    canvas.rotate(-12, sx + box_w / 2, sy + box_h / 2)
    p = skia.Paint(AntiAlias=True, Style=skia.Paint.kStroke_Style)
    p.setStrokeWidth(8)
    p.setColor(skia.ColorSetARGB(235, *red))
    canvas.drawRRect(skia.RRect.MakeRectXY(skia.Rect(sx, sy, sx + box_w, sy + box_h), 16, 16), p)
    p2 = skia.Paint(AntiAlias=True, Style=skia.Paint.kStroke_Style)
    p2.setStrokeWidth(3)
    p2.setColor(skia.ColorSetARGB(200, *red))
    canvas.drawRRect(skia.RRect.MakeRectXY(skia.Rect(sx + 10, sy + 10, sx + box_w - 10,
                                                     sy + box_h - 10), 12, 12), p2)
    canvas.drawString(stamp_txt, sx + (box_w - sw) / 2, sy + box_h / 2 + 22, sf,
                      skia.Paint(AntiAlias=True, Color=_rgba(red, 235)))
    # 四角放射短线（impact 冲击感）
    spokes = skia.Paint(AntiAlias=True, Style=skia.Paint.kStroke_Style)
    spokes.setStrokeWidth(6)
    spokes.setColor(skia.ColorSetARGB(210, *red))
    cx0, cy0 = sx + box_w / 2, sy + box_h / 2
    for k in range(8):
        ang = k * 45 + 22
        import math as _m
        dx, dy = _m.cos(_m.radians(ang)), _m.sin(_m.radians(ang))
        r1, r2 = box_w / 2 + 26, box_w / 2 + 62
        canvas.drawLine(cx0 + dx * r1, cy0 + dy * r1, cx0 + dx * r2, cy0 + dy * r2, spokes)
    canvas.restore()


def _lecture_emph(canvas, scene):
    """WP17 讲稿重点指示（页图归一化坐标 0~1）：
    box  = 重点框（高亮圆角框描边，不遮挡内容）
    zoom = 局部放大（该区域裁切铺满画面，讲课时"放大看这里"）
    """
    box = scene.get("emph")
    if not (isinstance(box, (list, tuple)) and len(box) == 4):
        return
    try:
        x, y, w, h = [max(0.0, min(1.0, float(v))) for v in box]
    except (TypeError, ValueError):
        return
    if w < 0.02 or h < 0.02:
        return
    if str(scene.get("emph_mode") or "box") == "zoom":
        # 局部放大：把该区域裁切铺满整幅画面（讲课时"放大看这里"）
        src = scene.get("bgImage") or scene.get("bg_image") or ""
        if src and os.path.isfile(src):
            try:
                img = _load_user_image(src, random.Random(7))
                if img is not None:
                    iw, ih = img.width(), img.height()
                    src_r = skia.Rect(int(x * iw), int(y * ih),
                                      int((x + w) * iw), int((y + h) * ih))
                    canvas.drawImageRect(img, src_r, skia.Rect(0, 0, W, H),
                                         None, skia.SamplingMode.Mipmap)
            except Exception:
                pass
        # 放大后仍描一个框提示"这是重点区域"
    # 重点框（box 模式必画；zoom 模式也画一圈提示）
    L = layout()
    fx, fy = x * W, y * H
    fw, fh = w * W, h * H
    paint = skia.Paint(AntiAlias=True, Style=skia.Paint.kStroke_Style)
    paint.setColor(_rgba((255, 209, 84), 255))
    paint.setStrokeWidth(8)
    r = skia.Rect(fx, fy, fx + fw, fy + fh)
    canvas.drawRoundRect(r, 22, 22, paint)
    # 角标"重点"
    tag = skia.Paint(AntiAlias=True, Color=_rgba((255, 209, 84), 235))
    f = _pick_font(30, bold=True)
    canvas.drawRoundRect(skia.Rect(fx, fy - 44, fx + 118, fy), 10, 10, tag)
    canvas.drawString("重点", fx + 20, fy - 15, f,
                      skia.Paint(AntiAlias=True, Color=_rgba((24, 20, 6), 255)))


def _layout_lecture(canvas, th, scene, idx, total):
    """WP17 讲义页：页图铺满 + 讲稿重点（框/放大）+ 课程导航条（右下角）。"""
    L = layout()
    _lecture_emph(canvas, scene)
    # 课程导航条：右下角半透明胶囊「章节名 · 第 x/y 页」
    chapter = str(scene.get("chapter") or "").strip()[:14]
    page_no = int(scene.get("page_no") or 0)
    page_total = int(scene.get("page_total") or 0)
    if page_no <= 0:
        return
    f = _pick_font(30, bold=True)
    label = ("%s  ·  %02d / %02d" % (chapter, page_no, page_total)) if chapter \
        else "%02d / %02d" % (page_no, page_total)
    tw = _text_width(label, f)
    pad = 28
    bw = tw + 2 * pad
    bh = 58
    bx = W - L["margin"] - bw
    by = H - L["bottom_bar"] - 30
    bar = skia.Paint(AntiAlias=True, Color=_rgba((8, 10, 22), 190))
    canvas.drawRoundRect(skia.Rect(bx, by, bx + bw, by + bh), 29, 29, bar)
    canvas.drawString(label, bx + pad, by + bh - 17, f,
                      skia.Paint(AntiAlias=True, Color=_rgba((240, 240, 248), 240)))


def _layout_lecture_intro(canvas, th, scene, idx, total):
    """WP17 章节开场页：课程标题大字 + 副标 + 第 1 页缩略做底（压暗）。"""
    L = layout()
    title = scene.get("title") or "课程"
    sub = scene.get("sub") or ""
    f = _pick_font(84, bold=True)
    fs = _pick_font(40, bold=False)
    lines = _fit(title, f, W - 2 * L["margin"], 10, 3)
    ty = int(H * 0.30)
    for ln in lines:
        _stroke_text(canvas, ln, L["margin"], ty, f, th["text"], size=6)
        ty += 104
    if sub:
        sflines = _fit(sub, fs, W - 2 * L["margin"], 18, 2)
        sy = ty + 20
        for ln in sflines:
            canvas.drawString(ln, L["margin"], sy, fs,
                              skia.Paint(AntiAlias=True, Color=_rgba(*(th["text"], 220))))
            sy += 58


def _draw_author_badge(canvas, badge):
    """WP19 作者标识：左上安全区「昵称 + 头像」，可单显/关闭。

    安全区：竖版避开顶部 12%（平台标题栏），横版避开左上平台 UI 区；
    只在上方画，绝不进入底部字幕安全区（safe_bottom）。
    """
    if not isinstance(badge, dict):
        return
    mode = str(badge.get("mode") or "off")
    if mode not in ("both", "nick", "avatar") or mode == "off":
        return
    nick = str(badge.get("nickname") or "").strip()[:16]
    avatar = str(badge.get("avatar") or "").strip()
    L = layout()
    y = int(H * (0.14 if _ORIENT == "portrait" else 0.11))
    x = L["margin"]
    av_size = int(min(W, H) * 0.052)
    f = _pick_font(30, bold=True)
    nick_w = int(_text_width(nick, f)) + 32 if nick else 0
    gap = 12 if (nick and avatar and mode == "both") else 0

    # 头像：圆形裁切（本机没 Skia 路径裁剪接口时用圆角矩形近似，视觉等价）
    if avatar and mode in ("both", "avatar") and os.path.isfile(avatar):
        try:
            data = skia.Data.MakeFromFileName(avatar)
            img = skia.Image.MakeFromEncoded(data)
            if img is not None:
                src_r = skia.Rect(0, 0, img.width(), img.height())
                dst_r = skia.Rect(x, y, x + av_size, y + av_size)
                canvas.drawImageRect(img, src_r, dst_r,
                                     skia.SamplingOptions(skia.FilterMode.kLinear))
        except Exception:
            pass
    if not nick or mode == "avatar":
        return
    # 昵称胶囊（半透明黑底 + 白字，压在任意背景上都可读）
    bx = x + (av_size + gap if (avatar and mode == "both" and os.path.isfile(avatar)) else 0)
    by, bh = y, av_size
    bw = max(nick_w, 60)
    paint = skia.Paint(AntiAlias=True, Color=_rgba((8, 10, 22), 175))
    canvas.drawRoundRect(skia.Rect(bx, by, bx + bw, by + bh), bh / 2, bh / 2, paint)
    canvas.drawString(nick, bx + 16, by + int(bh * 0.72), f,
                      skia.Paint(AntiAlias=True, Color=_rgba((245, 245, 250), 245)))


def render(scene, style=None, seed=None, idx=0, total=1, bg_image=None,
           cover=False, cover_sign="", cover_per_line=24):
    """生成一帧电影级画面（1080×1920）。

    bg_image 给了就以用户图为主角（做调色与裁切），
    否则用程序化场景（8 套模板）。
    scene.layout ∈ {hero, comparison, flow, stat}：hero=默认文字版式，其余走结构化版式。
    """
    rnd = random.Random(seed if seed is not None else (idx * 7919 + 13))
    style = style if style in THEMES else THEME_ORDER[idx % len(THEME_ORDER)]
    th = THEMES[style]

    # v3：按画面主题自动挑自有字体（assets/fonts 下 OFL/免费商用字形），
    # 无对应字体文件时静默回退系统字体，打包缺失也不影响出片。
    _auto_font(scene.get("font") or style)

    surface = skia.Surface(W, H)
    canvas = surface.getCanvas()

    user_img = None
    if bg_image:
        user_img = _load_user_image(bg_image, rnd)

    if user_img is not None:
        canvas.drawImage(user_img, 0, 0)
    else:
        _sky(canvas, th)
        _SCENE[style](canvas, th, rnd)

    _vignette(canvas, 0.42 if user_img is not None else 0.5)
    # 字幕安全区压暗：白字压在亮色卡片上会糊，所有主题都要压一层
    _scrim(canvas)
    _grain(canvas, rnd, 8 if user_img is not None else 10)
    _deco(canvas, th, rnd, idx, total)
    # v3：按 scene.layout 选结构化版式；hero/空 = 原有电影文字版式
    _lay = str(scene.get("layout") or "hero").strip().lower()
    if _lay == "comparison":
        _layout_comparison(canvas, th, scene)
    elif _lay == "flow":
        _layout_flow(canvas, th, scene, idx, total)
    elif _lay == "stat":
        _layout_stat(canvas, th, scene)
    elif _lay == "flash":
        _layout_flash(canvas, th, scene, idx, total)
    elif _lay == "icon":
        _layout_icon(canvas, th, scene, idx, total)
    elif _lay == "chat":
        _layout_chat(canvas, th, scene, idx, total)
    elif _lay == "card":
        _layout_card(canvas, th, scene, idx, total)
    elif _lay == "podcast":
        _layout_podcast(canvas, th, scene, idx, total)
    elif _lay == "slides":
        _layout_slides(canvas, th, scene, idx, total)
    elif _lay == "odometer":
        _layout_odometer(canvas, th, scene, idx, total)
    elif _lay == "typing":
        _layout_typing(canvas, th, scene, idx, total)
    elif _lay == "confetti":
        _layout_confetti(canvas, th, scene, idx, total)
    elif _lay == "stamp":
        _layout_stamp(canvas, th, scene, idx, total)
    elif _lay == "lecture":
        _layout_lecture(canvas, th, scene, idx, total)
    elif _lay == "lecture_intro":
        _layout_lecture_intro(canvas, th, scene, idx, total)
    else:
        _draw_text(canvas, th, scene.get("title") or scene.get("say") or "",
                   scene.get("sub") or "", cover=cover, per_line=cover_per_line,
                   sign=cover_sign)

    # WP19 作者标识最后画（压在所有版式之上；底部字幕区绝不触碰）
    _draw_author_badge(canvas, scene.get("author_badge"))
    return surface.makeImageSnapshot()


def save_png(img, path):
    """把渲染结果写成 PNG 文件。"""
    data = img.encodeToData()
    with open(path, "wb") as fh:
        fh.write(bytes(data))
    return path


# 旧版 style 关键字 → 新的 8 套电影级主题
LEGACY_THEME = {
    "grad": "aurora", "aurora": "aurora",
    "neon": "neon", "city": "neon",
    "warm": "ember", "ember": "ember", "fire": "ember",
    "fresh": "ocean", "ocean": "ocean", "sea": "ocean",
    "dark": "dunes", "dunes": "dunes", "sand": "dunes",
    "prism": "prism", "glass": "prism",
    "deck": "deck", "ppt": "deck", "slides": "deck",
    "paper": "paper", "cut": "paper",
}


def theme_for(style, idx=0, total=1):
    """把场景里的 style 关键字映射到主题名；给不出就用轮换。"""
    if not style:
        return THEME_ORDER[idx % len(THEME_ORDER)]
    s = str(style).strip().lower()
    if s in THEMES:
        return s
    return LEGACY_THEME.get(s, THEME_ORDER[idx % len(THEME_ORDER)])


def pick_styles(n, base=None):
    """给 n 幕选模板。"""
    if base and base in THEMES:
        i = THEME_ORDER.index(base)
        return [THEME_ORDER[(i + k) % len(THEME_ORDER)] for k in range(n)]
    return [THEME_ORDER[k % len(THEME_ORDER)] for k in range(n)]


if __name__ == "__main__":
    import sys
    out = sys.argv[1] if len(sys.argv) > 1 else "."
    os.makedirs(out, exist_ok=True)
    sc = {"title": "私域不是拉群", "sub": "这最费劲"}
    for i, s in enumerate(THEME_ORDER):
        img = render(sc, style=s, idx=i, total=6)
        p = os.path.join(out, "sk_%s.png" % s)
        with open(p, "wb") as fh:
            fh.write(bytes(img.encodeToData()))
        print(p)
