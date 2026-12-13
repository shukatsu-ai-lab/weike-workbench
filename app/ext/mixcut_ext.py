# -*- coding: utf-8 -*-
"""WP16 实景工作区：本地档案 / 拍摄清单 / 素材库 / 覆盖统计 / 分镜预览。

全部数据只落本机 %APPDATA%\\WeikeDigitalHuman\\，不上云；分镜预览不扣费、
不调云端，只把已导入的本地素材按场景排成时间区间供 UI 展示。

路由（worker 会剥掉 query，query 从 handler.path 原样取）：
  GET/POST /api/mixcut/profile
  GET      /api/mixcut/plan?industry=
  GET      /api/mixcut/library
  POST     /api/mixcut/library/add        {paths:[...]}
  POST     /api/mixcut/library/tag        {path, scene_id}
  POST     /api/mixcut/library/untag      {path, scene_id}
  GET      /api/mixcut/coverage?industry=
  POST     /api/mixcut/storyboard         {scenes:[...]}
"""
import json
import os
import sys
import time
import urllib.parse

from ext import preview_core

PROFILE_KEYS = ("industry", "org_name", "city", "owner", "target_customer",
                "brand_color", "watermark_text", "logo_path")
NEED_PER_SCENE = 10
CLIP_SECS = 5.0


def _settings():
    import settings
    return settings


def _lib_path():
    return os.path.join(_settings().BASE, "mixcut_library.json")


def _load_lib():
    try:
        with open(_lib_path(), encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, list):
            return d
    except Exception:
        pass
    return []


def _save_lib(items):
    st = _settings()
    os.makedirs(st.BASE, exist_ok=True)
    p = _lib_path()
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def _norm(p):
    return os.path.normcase(os.path.abspath(str(p or "")))


def _qc():
    if preview_core._ENG_DIR not in sys.path:
        sys.path.insert(0, preview_core._ENG_DIR)
    import qc
    return qc


def _profile():
    st = _settings().load()
    prof = {k: st.get("mixcut_" + k, "") for k in PROFILE_KEYS}
    try:
        items = json.loads(st.get("mixcut_main_items") or "[]")
    except Exception:
        items = []
    prof["main_items"] = items[:12] if isinstance(items, list) else []
    return prof


def _plan(industry=""):
    from miaochu_engine import shootplan
    return shootplan.plan_for(industry or _profile().get("industry") or "通用门店")


def _query(handler, key, default=""):
    raw = getattr(handler, "path", "") or ""
    try:
        return urllib.parse.parse_qs(urllib.parse.urlparse(raw).query).get(key, [default])[0]
    except Exception:
        return default


def _find(lib, path):
    np = _norm(path)
    for it in lib:
        if _norm(it.get("path")) == np:
            return it
    return None


def _coverage(industry=""):
    plan = _plan(industry)
    lib = _load_lib()
    scenes = []
    covered = 0
    for s in plan:
        sid = s["scene_id"]
        have = sum(1 for it in lib if sid in (it.get("tags") or []))
        have = min(NEED_PER_SCENE, have)
        if have > 0:
            covered += 1
        scenes.append({"scene_id": sid, "name": s["name"], "have": have,
                       "need": NEED_PER_SCENE, "missing": list(s["points"][have:])})
    return {"ok": True, "covered": covered, "total": len(plan), "scenes": scenes}


def handle(handler, method, path, body):
    if not path.startswith("/api/mixcut"):
        return False
    body = body if isinstance(body, dict) else {}
    try:
        # ── 档案 ─────────────────────────────────────────────
        if path == "/api/mixcut/profile" and method == "GET":
            handler._send(200, {"ok": True, "profile": _profile()})
            return True
        if path == "/api/mixcut/profile" and method == "POST":
            patch = {}
            for k in PROFILE_KEYS:
                if k in body and isinstance(body[k], (str, int, float)):
                    patch["mixcut_" + k] = str(body[k]).strip()
            if "main_items" in body:
                items = body.get("main_items")
                if not isinstance(items, list) or len(items) > 12:
                    handler._send(200, {"ok": False, "msg": "主营项目最多 12 条"})
                    return True
                patch["mixcut_main_items"] = json.dumps(
                    [str(x).strip() for x in items if str(x).strip()],
                    ensure_ascii=False)
            _settings().save(patch)
            handler._send(200, {"ok": True, "profile": _profile()})
            return True

        # ── 拍摄清单 ─────────────────────────────────────────
        if path == "/api/mixcut/plan" and method == "GET":
            industry = _query(handler, "industry") or _profile().get("industry")
            from miaochu_engine import shootplan
            scenes = shootplan.plan_for(industry)
            handler._send(200, {"ok": True, "industry": industry or "通用门店",
                                "industries": shootplan.industries(),
                                "scenes": scenes, "total": len(scenes)})
            return True

        # ── 本地素材库 ───────────────────────────────────────
        if path == "/api/mixcut/library" and method == "GET":
            handler._send(200, {"ok": True, "items": _load_lib()})
            return True
        if path == "/api/mixcut/library/add" and method == "POST":
            paths = body.get("paths")
            if not isinstance(paths, list) or not paths:
                handler._send(200, {"ok": False, "msg": "请提供要导入的素材路径"})
                return True
            lib = _load_lib()
            added, failed = 0, []
            for p in paths:
                p = str(p or "").strip().strip('"')
                if not os.path.isfile(p):
                    failed.append({"path": p, "msg": "文件不存在"})
                    continue
                if _find(lib, p):
                    continue
                try:
                    d, v, a = _qc().probe(p)
                    fmt = (d or {}).get("format") or {}
                    duration = float(fmt.get("duration") or 0)
                    w = int((v or {}).get("width") or 0)
                    h = int((v or {}).get("height") or 0)
                except Exception as e:
                    failed.append({"path": p, "msg": "探测失败：" + str(e)})
                    continue
                lib.append({"path": os.path.abspath(p), "duration": round(duration, 3),
                            "width": w, "height": h, "tags": [],
                            "added_at": int(time.time())})
                added += 1
            _save_lib(lib)
            handler._send(200, {"ok": True, "added": added, "items": lib, "failed": failed})
            return True
        if path in ("/api/mixcut/library/tag", "/api/mixcut/library/untag") and method == "POST":
            p = str(body.get("path") or "")
            sid = str(body.get("scene_id") or "")
            valid = {s["scene_id"] for s in _plan()}
            if sid not in valid:
                handler._send(200, {"ok": False, "msg": "场景编号不存在：" + sid})
                return True
            lib = _load_lib()
            it = _find(lib, p)
            if not it:
                handler._send(200, {"ok": False, "msg": "素材未导入"})
                return True
            tags = it.setdefault("tags", [])
            if path.endswith("/tag"):
                if sid not in tags:
                    tags.append(sid)
            elif sid in tags:
                tags.remove(sid)
            _save_lib(lib)
            handler._send(200, {"ok": True, "item": it})
            return True

        # ── 覆盖统计 ─────────────────────────────────────────
        if path == "/api/mixcut/coverage" and method == "GET":
            handler._send(200, _coverage(_query(handler, "industry")))
            return True

        # ── 分镜预览（不扣费）─────────────────────────────────
        if path == "/api/mixcut/storyboard" and method == "POST":
            scenes = body.get("scenes")
            if not isinstance(scenes, list) or not (1 <= len(scenes) <= 20):
                handler._send(200, {"ok": False, "msg": "分镜需 1~20 句"})
                return True
            lib = _load_lib()
            shots = []
            for i, sc in enumerate(scenes):
                sc = sc if isinstance(sc, dict) else {"text": str(sc)}
                sid = str(sc.get("scene_id") or "")
                text = str(sc.get("text") or "")
                picked = [it for it in lib if (sid in (it.get("tags") or []) if sid else True)]
                clips = []
                used = 0.0
                for it in picked[:6]:
                    dur = float(it.get("duration") or 0)
                    seg = min(CLIP_SECS, dur) if dur > 0 else CLIP_SECS
                    if seg <= 0:
                        continue
                    clips.append({"path": it["path"], "start": 0.0,
                                  "end": round(seg, 3), "duration": round(seg, 3)})
                    used += seg
                shots.append({"index": i, "text": text, "scene_id": sid,
                              "clips": clips, "duration": round(used, 3)})
            handler._send(200, {"ok": True, "shots": shots,
                                "duration": round(sum(s["duration"] for s in shots), 3),
                                "charged": 0})
            return True
    except Exception as e:
        handler._send(200, {"ok": False, "msg": "mixcut: " + str(e)})
        return True
    return False
