# -*- coding: utf-8 -*-
"""WP2 预览内核：本地渲染、不扣费、不调云端 TTS/数字人（红线 R7）。

供 styles_ext.py / preview_ext.py 复用。全部渲染走 miaochu_engine（visual+engine），
静音（无 TTS / 无 BGM），字幕正常烧录（这样字幕样式预览是真的）。
"""
import hashlib
import os
import shutil
import subprocess
import threading

# 预览渲染串行锁：engine.ASPECT / visual.W/H 是模块级全局，并发渲染会串画幅。
_RENDER_LOCK = threading.Lock()

_ENG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "miaochu_engine")


def _import_engine():
    """把 miaochu_engine 加入 path 并返回所需模块（worker 运行目录是 app/）。"""
    import sys
    if _ENG_DIR not in sys.path:
        sys.path.insert(0, _ENG_DIR)
    import engine
    import visual
    import subs
    import styles as stylesmod
    return engine, visual, subs, stylesmod


def cache_base():
    """预览缓存根：%APPDATA%\\WeikeDigitalHuman\\cache\\styles。"""
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "WeikeDigitalHuman", "cache", "styles")
    os.makedirs(d, exist_ok=True)
    return d


def norm_aspect(aspect):
    """画幅收敛到 engine 认识的 portrait/landscape/square。"""
    a = str(aspect or "portrait").strip().lower()
    return {"portrait": "portrait", "landscape": "landscape", "square": "square",
            "竖版": "portrait", "横版": "landscape", "方版": "square",
            "9:16": "portrait", "16:9": "landscape", "1:1": "square"}.get(a, "portrait")


def _sha1(*parts):
    return hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()


def _split_two(text):
    """把文案拆成 2 句（预览用）；拆不动就整句当 1 句。"""
    import re
    t = str(text or "").strip()
    parts = [p for p in re.split(r"[。！？；;!?]+", t) if p.strip()]
    if len(parts) >= 2:
        return [parts[0].strip(), "。".join(parts[1:]).strip()][:2]
    # 按逗号切一半
    mid = len(t) // 2
    if mid > 0:
        cut = t.find("，", mid)
        if cut < 0:
            cut = t.find(",", mid)
        if cut > 0:
            return [t[:cut].strip(), t[cut + 1:].strip()]
    return [t] if t else ["这是一段预览文案"]


def render_silent_preview(style_id, aspect, text, title="", cover_title="", out_mp4=None):
    """渲染 ~6 秒静音预览视频 + 封面 PNG。返回 (mp4, cover_png)。

    用同一套引擎（visual.render + engine 静帧运镜 + xfade + 烧字幕），2 句、约 6 秒、静音。
    """
    engine, visual, subs, stylesmod = _import_engine()
    asp = norm_aspect(aspect)
    st = stylesmod.get(style_id)
    theme = st["theme"]
    layout = st["layout"]
    sents = _split_two(text) if text else _split_two(title or cover_title or "")
    if cover_title:
        sents[0] = cover_title  # 封面大字优先当第一句画面
    work = os.path.join(cache_base(), "_work_%s" % _sha1(style_id, asp, text, title, cover_title)[:12])
    if os.path.isdir(work):
        shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work, exist_ok=True)
    try:
        with _RENDER_LOCK:
            engine.set_aspect(asp)
            visual.set_canvas(asp)
            scenes, marks = [], []
            t0 = 0.0
            total = len(sents)
            for i, s in enumerate(sents):
                sc = {"index": i, "title": s, "say": s, "speak": s,
                      "sub": "", "layout": layout, "style": theme}
                scenes.append(sc)
                d = 3.0
                marks.append({"index": i, "start": t0, "end": t0 + d, "duration": d})
                t0 += d
            clips, durs = [], []
            for i, m in enumerate(marks):
                png = engine.build_frames(scenes[i], m, work, style=theme,
                                          total=total, seed=7 + i * 13)
                clip = os.path.join(work, "clip_%03d.mp4" % i)
                extra = engine.TAIL_PAD if i == total - 1 else engine.XF
                engine.render_clip(png, m["duration"], clip, i + 1, extra)
                clips.append(clip)
                durs.append(m["duration"])
            vcat = os.path.join(work, "video.mp4")
            engine.xfade_concat(clips, durs, vcat)
            # 字幕（原文烧录；读音纠偏只改发音，不改字幕 —— 红线 R10）
            items = [{"text": m2, "start": marks[i]["start"], "end": marks[i]["end"],
                      "style": "Body"} for i, m2 in enumerate(sents)]
            ass = os.path.join(work, "subs.ass")
            subs.build(items, ass, aspect=asp)
            # 静音音轨（anullsrc），让 burn_final 有音频可贴
            total_dur = sum(durs) + engine.TAIL_PAD
            silent = os.path.join(work, "silent.wav")
            subprocess.run([engine.FF, "-y", "-f", "lavfi", "-i",
                            "anullsrc=r=44100:cl=mono", "-t", "%.2f" % total_dur,
                            "-c:a", "pcm_s16le", silent],
                           capture_output=True, cwd=work)
            final_mkv = engine.burn_final(vcat, silent, work)
            out_mp4 = out_mp4 or os.path.join(cache_base(), "prev_%s.mp4" % _sha1(
                style_id, asp, text, title, cover_title))
            # mkv(PCM) → mp4(AAC)：预览交付统一 mp4，便于 WebView 直接播
            subprocess.run([engine.FF, "-y", "-i", final_mkv, "-c:v", "copy",
                            "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart",
                            out_mp4], capture_output=True)
            cover = os.path.join(cache_base(), "cover_%s.png" % _sha1(
                style_id, asp, title or cover_title or text))
            engine.build_cover({i: sc for i, sc in enumerate(scenes)}, marks[0], work,
                               cover, title_override=(cover_title or title or ""))
            return out_mp4, cover
    finally:
        shutil.rmtree(work, ignore_errors=True)


def render_style_thumb(style_id, aspect):
    """风格缩略图：单帧 1080×1920 PNG，代表该风格的版式 + 主题。返回 png 路径。"""
    engine, visual, subs, stylesmod = _import_engine()
    asp = norm_aspect(aspect)
    st = stylesmod.get(style_id)
    theme = st["theme"]
    out = os.path.join(cache_base(), "thumb_%s_%s.png" % (style_id, asp))
    if os.path.exists(out) and os.path.getsize(out) > 1000:
        return out
    work = os.path.join(cache_base(), "_thumb")
    os.makedirs(work, exist_ok=True)
    with _RENDER_LOCK:
        engine.set_aspect(asp)
        visual.set_canvas(asp)
        sc = {"index": 0, "title": st["name"], "say": st["name"], "sub": st["desc"],
              "layout": st["layout"], "style": theme}
        mark = {"index": 0, "start": 0.0, "end": 3.0, "duration": 3.0}
        png = engine.build_frames(sc, mark, work, style=theme, total=1, seed=5)
        shutil.copy2(png, out)
    return out


def render_cover_preview(style_id, aspect, title, cover_title, text,
                         template="", sign="", bg_image=""):
    """单张封面 PNG（1 秒内）。返回 cover_png 路径。WP18 支持模板/署名/底图。"""
    engine, visual, subs, stylesmod = _import_engine()
    asp = norm_aspect(aspect)
    st = stylesmod.get(style_id)
    theme = st["theme"]
    work = os.path.join(cache_base(), "_cover_%s" % _sha1(
        style_id, asp, title, cover_title, template)[:12])
    if os.path.isdir(work):
        shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work, exist_ok=True)
    try:
        with _RENDER_LOCK:
            engine.set_aspect(asp)
            visual.set_canvas(asp)
            sc = {"index": 0, "title": text or title or cover_title, "say": text or title,
                  "sub": "", "layout": st["layout"], "style": theme}
            cover = os.path.join(cache_base(), "cover_%s.png" % _sha1(
                style_id, asp, title, cover_title, text, template, sign))
            engine.build_cover({0: sc}, {"index": 0}, work, cover,
                               title_override=(cover_title or title or ""),
                               template=template, sign=sign, bg_image=bg_image)
            return cover
    finally:
        shutil.rmtree(work, ignore_errors=True)


def render_subtitle_preview(aspect, text, fancy_words="", fancy_style="金亮"):
    """单帧字幕样张 PNG：取一张底图 + 按给定字幕样式烧一句。返回 png 路径。"""
    engine, visual, subs, stylesmod = _import_engine()
    asp = norm_aspect(aspect)
    work = os.path.join(cache_base(), "_subprev")
    os.makedirs(work, exist_ok=True)
    with _RENDER_LOCK:
        engine.set_aspect(asp)
        visual.set_canvas(asp)
        # 底图：用默认电影感主题渲染一帧（不扣费、不调云端）
        sc = {"index": 0, "title": "", "sub": "", "layout": "hero", "style": "aurora"}
        mark = {"index": 0, "start": 0.0, "end": 3.0, "duration": 3.0}
        png = engine.build_frames(sc, mark, work, style="aurora", total=1, seed=11)
        # ASS 单条字幕，2.4s 可读
        items = [{"text": str(text or "这是一句字幕样式预览"), "start": 0.0,
                  "end": 2.4, "style": "Body"}]
        ass = os.path.join(work, "subs.ass")  # _sub_vf 固定读 subs.ass（cwd=work）
        subs.build(items, ass, aspect=asp, fancy_words=fancy_words, fancy_style=fancy_style)
        out = os.path.join(cache_base(), "subprev_%s.png" % _sha1(
            asp, text, fancy_words, fancy_style))
        # ffmpeg 取底图第 1 帧 + 烧该字幕样式
        vf = engine._sub_vf(work)
        subprocess.run([engine.FF, "-y", "-i", png, "-vf", vf, "-frames:v", "1",
                        out], capture_output=True, cwd=work)
        return out
