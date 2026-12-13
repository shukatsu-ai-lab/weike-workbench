# -*- coding: utf-8 -*-
"""WP2 /api/styles：可视化风格目录（含懒生成缩略图 + 样片缓存路径）。本地渲染不扣费。"""
from ext import preview_core


def handle(handler, method, path, body):
    if method != "GET":
        return False
    # WP3 样片墙：GET /api/samples（worker 已剥 query，过滤在前端做；返回全 12 条）
    if path.split("?")[0] == "/api/samples":
        try:
            import sys
            eng_dir = preview_core._ENG_DIR
            if eng_dir not in sys.path:
                sys.path.insert(0, eng_dir)
            import samples as samplesmod
            handler._send(200, {"ok": True, "samples": samplesmod.catalog()})
        except Exception as e:
            handler._send(200, {"ok": False, "msg": "samples: " + str(e)})
        return True
    if path.split("?")[0] != "/api/styles":
        return False
    try:
        styles = preview_core._import_engine()[3]
        aspect = preview_core.norm_aspect("portrait")
        out = []
        for s in styles.catalog():
            item = dict(s)
            try:
                item["thumb"] = preview_core.render_style_thumb(s["id"], aspect)
            except Exception:
                item["thumb"] = ""
            # 样片视频不在目录里生成（太慢），前端用 /api/style/preview 按需出
            item["sample"] = ""
            out.append(item)
        handler._send(200, {"ok": True, "styles": out})
    except Exception as e:
        handler._send(200, {"ok": False, "msg": "styles: " + str(e)})
    return True
