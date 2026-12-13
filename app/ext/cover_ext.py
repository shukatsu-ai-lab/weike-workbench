# -*- coding: utf-8 -*-
"""WP18 封面体系：模板库 / 历史换封面 / 0.15s 封面片头预览。全部本地渲染、不扣费。"""
import os
import shutil

from ext import preview_core


def _engine():
    return preview_core._import_engine()[0]


def _templates():
    engine = _engine()
    import covertpl
    return covertpl, engine


def _cover_path_for(video):
    d = os.path.dirname(video)
    base = os.path.splitext(os.path.basename(video))[0]
    return os.path.join(d, base + "-cover.png")


def handle(handler, method, path, body):
    p = path.split("?")[0]
    if p == "/api/cover/templates" and method == "GET":
        try:
            covertpl, _ = _templates()
            items = covertpl.catalog()
            for it in items:
                it["max_lines"] = 3
                it["chars_per_line"] = 24
            handler._send(200, {"ok": True, "templates": items})
        except Exception as e:
            handler._send(200, {"ok": False, "msg": "cover/templates: " + str(e)})
        return True

    if p == "/api/cover/replace" and method == "POST":
        video = str(body.get("video_path") or "").strip()
        if not video or not os.path.isfile(video):
            handler._send(200, {"ok": False, "msg": "成片不存在"})
            return True
        try:
            covertpl, engine = _templates()
            visual = preview_core._import_engine()[1]
            asp = preview_core.norm_aspect(body.get("aspect") or "portrait")
            tpl = str(body.get("template") or "")
            sign = str(body.get("sign") or "")[:40]
            cover_bg = str(body.get("bg_image") or "")[:512]
            title = str(body.get("cover_title") or body.get("title") or "未命名")
            work = os.path.join(preview_core.cache_base(),
                                "_replace_%s" % preview_core._sha1(video, title, tpl, sign)[:12])
            os.makedirs(work, exist_ok=True)
            try:
                with preview_core._RENDER_LOCK:
                    engine.set_aspect(asp)
                    visual.set_canvas(asp)
                    sc = {"index": 0, "title": title, "say": title, "sub": "",
                          "layout": "hero",
                          "style": (covertpl.style_for(tpl) or "paper")}
                    if cover_bg and os.path.isfile(cover_bg):
                        sc["bgImage"] = cover_bg
                    out = _cover_path_for(video)
                    engine.build_cover({0: sc}, {"index": 0}, work, out,
                                       title_override=title, template=tpl,
                                       sign=sign, bg_image=cover_bg)
            finally:
                shutil.rmtree(work, ignore_errors=True)
            handler._send(200, {"ok": True, "cover_path": out, "video_path": video})
        except Exception as e:
            handler._send(200, {"ok": False, "msg": "cover/replace: " + str(e)})
        return True

    if p == "/api/cover/intro/preview" and method == "POST":
        try:
            engine = _engine()
            asp = preview_core.norm_aspect(body.get("aspect") or "portrait")
            title = str(body.get("title") or "")
            cover_title = str(body.get("cover_title") or title)
            tpl = str(body.get("template") or "")
            sign = str(body.get("sign") or "")[:40]
            cover = preview_core.render_cover_preview(
                str(body.get("style_id") or ""), asp, title, cover_title,
                str(body.get("text") or ""))
            # 模板覆盖：按模板风格重画一次（失败则沿用样片封面）。
            if tpl:
                covertpl, _ = _templates()
                visual = preview_core._import_engine()[1]
                work = os.path.join(preview_core.cache_base(),
                                    "_intro_%s" % preview_core._sha1(tpl, cover_title)[:12])
                os.makedirs(work, exist_ok=True)
                try:
                    with preview_core._RENDER_LOCK:
                        engine.set_aspect(asp)
                        visual.set_canvas(asp)
                        sc = {"index": 0, "title": cover_title, "say": cover_title,
                              "sub": "", "layout": "hero",
                              "style": covertpl.style_for(tpl) or "paper"}
                        engine.build_cover({0: sc}, {"index": 0}, work, cover,
                                           title_override=cover_title, template=tpl, sign=sign)
                finally:
                    shutil.rmtree(work, ignore_errors=True)
            engine.set_aspect(asp)
            w, h = engine.W, engine.H
            out = os.path.join(preview_core.cache_base(),
                               "cover_intro_%s.mp4" % preview_core._sha1(
                                   asp, cover_title, tpl, sign)[:12])
            engine.run([engine.FF, "-y", "-loop", "1", "-framerate", str(engine.FPS),
                        "-t", "0.15", "-i", cover,
                        "-vf", "scale=%d:%d,setsar=1,format=yuv420p" % (w, h),
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast",
                        "-movflags", "+faststart", out])
            handler._send(200, {"ok": True, "video_path": out, "cover_path": cover,
                                "seconds": 0.15})
        except Exception as e:
            handler._send(200, {"ok": False, "msg": "cover/intro/preview: " + str(e)})
        return True
    return False
