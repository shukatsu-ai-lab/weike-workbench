# -*- coding: utf-8 -*-
"""WP22 配置预设：只存「风格/背景/音色/字体/作者标识/画幅」，绝不存标题/正文。

存 %APPDATA%\\WeikeDigitalHuman\\presets.json：
  {"presets":[{id,name,config,created_at}], "last":{...}, "last_id":"..."}
"最后使用"在每次保存/切换时自动记录，前端启动即可一键恢复上次设置。
所有写盘走临时文件 + os.replace，断电不会留下半个 JSON。
"""
import json
import os
import secrets
import time
import urllib.parse

APPDATA = os.environ.get("APPDATA") or os.path.expanduser("~")
BASE = os.path.join(APPDATA, "WeikeDigitalHuman")
PATH = os.path.join(BASE, "presets.json")

# 白名单：标题/正文/话题/分镜/素材路径永不入预设。
FIELDS = ("style_id", "style", "background", "voice_key", "voice_id",
          "font", "author_badge", "aspect")
# 老设置键名兼容（写入时统一落规范名），避免 UI 两套字典。
ALIASES = {
    "default_music": "style",
    "default_bg_image": "background",
    "default_voice": "voice_key",
    "default_voice_id": "voice_id",
    "default_aspect": "aspect",
}
# 明确禁止的键，命中即丢弃（并记录在 dropped 里回给前端提示）。
FORBIDDEN = {"title", "caption", "topic", "scenes", "hashtags", "text",
             "script", "copy", "body", "content", "images", "image_paths"}


def _empty():
    return {"presets": [], "last": None, "last_id": ""}


def _load():
    try:
        with open(PATH, encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict):
            return _empty()
        ps = d.get("presets")
        d["presets"] = [p for p in ps if isinstance(p, dict)] if isinstance(ps, list) else []
        last = d.get("last")
        d["last"] = _clean(last)[0] if isinstance(last, dict) else None
        d["last_id"] = str(d.get("last_id") or "")
        return d
    except Exception:
        return _empty()


def _save(d):
    os.makedirs(BASE, exist_ok=True)
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, PATH)


def _clean(cfg):
    """只保留白名单字段，返回 (规范配置, 被丢弃的键名列表)。"""
    out, dropped = {}, []
    if not isinstance(cfg, dict):
        return out, dropped
    for k, v in cfg.items():
        key = ALIASES.get(k, k)
        if key in FORBIDDEN or k in FORBIDDEN:
            dropped.append(k)
            continue
        if key not in FIELDS:
            dropped.append(k)
            continue
        if isinstance(v, dict):
            v = json.dumps(v, ensure_ascii=False)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            v = str(v)
        if not isinstance(v, str):
            dropped.append(k)
            continue
        out[key] = v.strip()[:1024]
    return out, dropped


def _find(d, pid):
    for p in d["presets"]:
        if str(p.get("id")) == str(pid):
            return p
    return None


def handle(handler, method, path, body):
    p = path.split("?", 1)[0].rstrip("/")
    if p not in ("/api/presets", "/api/presets/apply", "/api/presets/last") and \
            not p.startswith("/api/presets/"):
        return False

    try:
        if p == "/api/presets" and method == "GET":
            d = _load()
            last_name = ""
            hit = _find(d, d.get("last_id") or "") if d.get("last_id") else None
            if hit:
                last_name = str(hit.get("name") or "")
            items = [{"id": str(x.get("id") or ""), "name": str(x.get("name") or ""),
                      "config": x.get("config") or {}, "created_at": str(x.get("created_at") or "")}
                     for x in d["presets"]]
            handler._send(200, {"ok": True, "presets": items,
                                "last": d.get("last"), "last_id": d.get("last_id") or "",
                                "last_name": last_name})
            return True

        if p == "/api/presets" and method == "POST":
            d = _load()
            cfg, dropped = _clean(body.get("config"))
            pid = str(body.get("id") or "").strip()
            name = str(body.get("name") or "").strip()[:40]
            hit = _find(d, pid) if pid else None
            if pid and not hit:
                handler._send(200, {"ok": False, "msg": "预设不存在或已被删除"}); return True
            if not name:
                name = str(hit.get("name") or "未命名配置") if hit else "未命名配置"
            if hit:
                if "config" in body:
                    hit["config"] = cfg
                if "name" in body:
                    hit["name"] = name
                hit["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
                pid = str(hit["id"])
                if "config" in body:
                    d["last"], d["last_id"] = hit.get("config") or {}, pid
            else:
                pid = "p_%s_%s" % (time.strftime("%Y%m%d%H%M%S"), secrets.token_hex(3))
                d["presets"].append({"id": pid, "name": name, "config": cfg,
                                     "created_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
                d["last"], d["last_id"] = cfg, pid
            _save(d)
            handler._send(200, {"ok": True, "id": pid, "name": name,
                                "config": cfg, "dropped": dropped,
                                "msg": ("已忽略不保存的内容：" + "、".join(dropped[:5])) if dropped else ""})
            return True

        if p == "/api/presets/apply" and method == "POST":
            d = _load()
            hit = _find(d, body.get("id") or "")
            if not hit:
                handler._send(200, {"ok": False, "msg": "预设不存在"}); return True
            d["last"], d["last_id"] = hit.get("config") or {}, str(hit["id"])
            _save(d)
            handler._send(200, {"ok": True, "id": str(hit["id"]), "config": d["last"]})
            return True

        if p == "/api/presets/last" and method == "POST":
            cfg, dropped = _clean(body.get("config"))
            d = _load()
            d["last"], d["last_id"] = cfg, str(body.get("id") or "")
            _save(d)
            handler._send(200, {"ok": True, "config": cfg, "dropped": dropped})
            return True

        if method == "DELETE":
            qs = urllib.parse.parse_qs(
                urllib.parse.urlsplit(getattr(handler, "path", "")).query)
            pid = p.rsplit("/", 1)[-1] if p.startswith("/api/presets/") else \
                (qs.get("id") or [""])[0]
            if p.startswith("/api/presets/") and not pid:
                return False
            d = _load()
            before = len(d["presets"])
            d["presets"] = [x for x in d["presets"] if str(x.get("id")) != str(pid)]
            if d["last_id"] == str(pid):
                d["last_id"] = ""
            _save(d)
            handler._send(200, {"ok": True, "deleted": before - len(d["presets"])})
            return True
    except Exception as e:
        handler._send(200, {"ok": False, "msg": "presets: " + str(e)})
        return True
    return False
