# -*- coding: utf-8 -*-
"""WP2 预览端点：出片前看封面/字幕/风格样片。本地渲染、不扣费、不调云端（R7）。

POST /api/style/preview    {style_id, aspect, text?, title?, cover_title?} → {video, cover}
POST /api/cover/preview    {style_id?, aspect, title, cover_title, text}      → {cover}
POST /api/subtitle/preview {aspect, text, fancy_words?, fancy_style?}          → {image}
"""
from ext import preview_core


def _b(body, k, d=""):
    v = (body or {}).get(k, d)
    return v if isinstance(v, str) else ("" if v is None else str(v))


def handle(handler, method, path, body):
    if method != "POST" or not path.startswith("/api/"):
        return False
    try:
        if path == "/api/style/preview":
            mp4, cover = preview_core.render_silent_preview(
                _b(body, "style_id", "aurora-film"), _b(body, "aspect", "portrait"),
                _b(body, "text"), _b(body, "title"), _b(body, "cover_title"))
            handler._send(200, {"ok": True, "video": mp4, "cover": cover,
                                "cached": False, "seconds": 6})
            return True
        if path == "/api/cover/preview":
            cover = preview_core.render_cover_preview(
                _b(body, "style_id", "aurora-film"), _b(body, "aspect", "portrait"),
                _b(body, "title"), _b(body, "cover_title"), _b(body, "text"),
                _b(body, "template"), _b(body, "sign"), _b(body, "bg_image"))
            handler._send(200, {"ok": True, "cover": cover})
            return True
        if path == "/api/subtitle/preview":
            img = preview_core.render_subtitle_preview(
                _b(body, "aspect", "portrait"), _b(body, "text"),
                _b(body, "fancy_words"), _b(body, "fancy_style", "金亮"))
            handler._send(200, {"ok": True, "image": img})
            return True
    except Exception as e:
        handler._send(200, {"ok": False, "msg": "preview: " + str(e)})
        return True
    return False
