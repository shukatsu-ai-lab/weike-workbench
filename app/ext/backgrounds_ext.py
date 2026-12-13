# -*- coding: utf-8 -*-
"""WP21 背景图中心：40 张自产 16:9 背景，分类筛选 + 选用后作为本次出片底图。

GET  /api/backgrounds?category=科技   → {ok, total, backgrounds:[{id,name,category,path,thumb,source}]}
POST /api/backgrounds/use {id}        → {ok, id, path}（写入 default_bg_image，供下次生成直用）
"""
import json
import os
import sys
import urllib.parse

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BG_DIR = os.path.join(APP_DIR, "assets", "backgrounds")
MANIFEST = os.path.join(BG_DIR, "backgrounds.json")
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)


def _items():
    with open(MANIFEST, encoding="utf-8") as f:
        data = json.load(f)
    out = []
    for it in data.get("items", []):
        base = os.path.join(APP_DIR, "assets")
        path = os.path.join(base, it["path"].replace("/", os.sep))
        thumb = os.path.join(base, it["thumb"].replace("/", os.sep))
        if not (os.path.isfile(path) and os.path.isfile(thumb)):
            continue
        item = dict(it)
        item["path"] = path
        item["thumb"] = thumb
        out.append(item)
    return out


def _query(handler, key, default=""):
    raw = getattr(handler, "path", "") or ""
    try:
        return urllib.parse.parse_qs(urllib.parse.urlparse(raw).query).get(key, [default])[0]
    except Exception:
        return default


def handle(handler, method, path, body):
    p = path.split("?")[0]
    if p == "/api/backgrounds" and method == "GET":
        try:
            items = _items()
            category = _query(handler, "category", "").strip()
            if category:
                items = [x for x in items
                         if category in (x.get("category", ""), x.get("category_key", ""))]
            handler._send(200, {"ok": True, "total": len(items), "backgrounds": items})
        except Exception as e:
            handler._send(200, {"ok": False, "msg": "backgrounds: " + str(e)})
        return True

    if p == "/api/backgrounds/use" and method == "POST":
        bid = str((body or {}).get("id") or "").strip()
        try:
            items = _items()
            hit = next((x for x in items if x["id"] == bid), None)
            if not hit:
                handler._send(200, {"ok": False, "msg": "背景不存在"})
                return True
            import settings
            settings.save({"default_bg_image": hit["path"]})
            handler._send(200, {"ok": True, "id": bid, "path": hit["path"],
                                "name": hit.get("name", "")})
        except Exception as e:
            handler._send(200, {"ok": False, "msg": "backgrounds/use: " + str(e)})
        return True
    return False
