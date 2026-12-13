# -*- coding: utf-8 -*-
"""WP22 作品夹 + 历史增强：Python worker 侧只读 Rust 历史表，sidecar 记作品夹。

Rust `history.rs` 的 workbench.db 是唯一真相源；这里不改表结构、只 UPDATE cover_path。
GET query 被 ext 分发剥掉，一律从 handler.path 原始串里 parse_qs（已知坑）。
批量 ZIP 上限 200 条，只打包本地已存在的成片/封面/文案，不联网、不扣费。
"""
import json
import os
import re
import shutil
import sqlite3
import time
import urllib.parse
import zipfile

APPDATA = os.environ.get("APPDATA") or os.path.expanduser("~")
BASE = os.path.join(APPDATA, "WeikeDigitalHuman")
DB = os.path.join(BASE, "workbench.db")
FOLDER_FILE = os.path.join(BASE, "history_folders.json")
ZIP_DIR = os.path.join(BASE, "output")
MAX_ZIP = 200

COLS = ("id, created_at, updated_at, mode, topic, title, cover_title, caption, "
        "hashtags, scenes_json, video_type, duration_key, voice_key, voice_id, "
        "music_style, aspect, avatar_path, images_json, status, video_path, "
        "cover_path, caption_path, charged_seconds, duration_sec, qc_ok, qc_report, error")


def _folders():
    try:
        with open(FOLDER_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_folders(d):
    os.makedirs(BASE, exist_ok=True)
    tmp = FOLDER_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, FOLDER_FILE)


def _query(handler):
    raw = getattr(handler, "path", "") or ""
    return urllib.parse.parse_qs(urllib.parse.urlsplit(raw).query)


def _rows():
    if not os.path.isfile(DB):
        return [], _folders()
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    try:
        rs = conn.execute("SELECT %s FROM projects ORDER BY updated_at DESC, id DESC" % COLS).fetchall()
    finally:
        conn.close()
    fmap = _folders()
    items = []
    for r in rs:
        d = dict(r)
        d["qc_ok"] = None if d.get("qc_ok") is None else bool(d["qc_ok"])
        d["folder"] = str(fmap.get(str(d["id"])) or "")
        d["status"] = str(d.get("status") or "")
        items.append(d)
    return items, fmap


def _ids(body):
    v = body.get("ids") if isinstance(body, dict) else None
    if not isinstance(v, list):
        return []
    out = []
    for x in v:
        try:
            i = int(x)
        except (ValueError, TypeError):
            continue
        if i not in out:
            out.append(i)
    return out


def _safe(s):
    return re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", str(s or ""))[:40] or "未命名"


def _text_for(d):
    parts = [str(d.get("title") or ""), str(d.get("caption") or ""), str(d.get("hashtags") or "")]
    return "\n\n".join(x for x in parts if x)


def handle(handler, method, path, body):
    p = path.split("?", 1)[0].rstrip("/")
    if not p.startswith("/api/history"):
        return False
    if p not in ("/api/history", "/api/history/folders", "/api/history/folder",
                 "/api/history/zip", "/api/history/copy", "/api/history/cover"):
        return False
    body = body if isinstance(body, dict) else {}
    try:
        if p == "/api/history" and method == "GET":
            items, _ = _rows()
            q = _query(handler)
            folder = (q.get("folder") or [""])[0]
            status = (q.get("status") or ["all"])[0]
            if folder and folder != "all":
                if folder in ("none", "未归档"):
                    items = [x for x in items if not x["folder"]]
                else:
                    items = [x for x in items if x["folder"] == folder]
            if status and status != "all":
                want = {"已完成": "done", "失败": "failed", "进行中": "draft",
                        "in_progress": "draft"}.get(status, status)
                if want == "draft":
                    items = [x for x in items if x["status"] in ("draft", "in_progress")]
                else:
                    items = [x for x in items if x["status"] == want]
            names = sorted({x["folder"] for x in _rows()[0] if x["folder"]})
            handler._send(200, {"ok": True, "items": items, "total": len(items),
                                "folders": names, "folder": folder, "status": status})
            return True

        if p == "/api/history/folders" and method == "GET":
            items, _ = _rows()
            counts = {}
            for x in items:
                if x["folder"]:
                    counts[x["folder"]] = counts.get(x["folder"], 0) + 1
            handler._send(200, {"ok": True, "folders": [
                {"name": k, "count": v} for k, v in sorted(counts.items())]})
            return True

        if p == "/api/history/folder" and method == "POST":
            ids = _ids(body)
            folder = str(body.get("folder") or "").strip()[:60]
            if not ids:
                handler._send(200, {"ok": False, "msg": "请先勾选历史记录"}); return True
            if len(ids) > MAX_ZIP:
                handler._send(200, {"ok": False, "msg": "一次最多操作 %d 条" % MAX_ZIP}); return True
            fmap = _folders()
            for i in ids:
                if folder:
                    fmap[str(i)] = folder
                else:
                    fmap.pop(str(i), None)
            _save_folders(fmap)
            handler._send(200, {"ok": True, "updated": len(ids), "folder": folder})
            return True

        if p == "/api/history/copy" and method == "GET":
            q = _query(handler)
            try:
                iid = int((q.get("id") or ["0"])[0])
            except ValueError:
                iid = 0
            hit = next((x for x in _rows()[0] if x["id"] == iid), None)
            if not hit:
                handler._send(200, {"ok": False, "msg": "历史记录不存在"}); return True
            handler._send(200, {"ok": True, "id": iid, "title": hit.get("title") or "",
                                "caption": hit.get("caption") or "",
                                "hashtags": hit.get("hashtags") or "",
                                "text": _text_for(hit)})
            return True

        if p == "/api/history/cover" and method == "POST":
            try:
                iid = int(body.get("id") or 0)
            except (ValueError, TypeError):
                iid = 0
            cp = str(body.get("cover_path") or "").strip()[:1024]
            if not iid or not cp or not os.path.isfile(cp):
                handler._send(200, {"ok": False, "msg": "封面文件不存在，请先选一张图片"}); return True
            if not os.path.isfile(DB):
                handler._send(200, {"ok": False, "msg": "历史库不存在"}); return True
            conn = sqlite3.connect(DB)
            try:
                cur = conn.execute("UPDATE projects SET cover_path=?, updated_at=? WHERE id=?",
                                   (cp, time.strftime("%Y-%m-%dT%H:%M:%S"), iid))
                conn.commit()
                n = cur.rowcount
            finally:
                conn.close()
            handler._send(200, {"ok": n > 0, "updated": n, "cover_path": cp})
            return True

        if p == "/api/history/zip" and method == "POST":
            ids = _ids(body)
            if not (1 <= len(ids) <= MAX_ZIP):
                handler._send(200, {"ok": False, "msg": "请选择 1～%d 条历史记录" % MAX_ZIP}); return True
            items, _ = _rows()
            by_id = {x["id"]: x for x in items}
            os.makedirs(ZIP_DIR, exist_ok=True)
            zp = os.path.join(ZIP_DIR, "历史成片_%s.zip" % time.strftime("%Y%m%d_%H%M%S"))
            files = []
            with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
                for iid in ids:
                    d = by_id.get(iid)
                    if not d:
                        continue
                    root = "%d_%s/" % (iid, _safe(d.get("title") or d.get("topic")))
                    for key, name in (("video_path", "成片.mp4"), ("cover_path", "封面.png"),
                                      ("caption_path", "字幕.ass")):
                        src = str(d.get(key) or "")
                        if src and os.path.isfile(src):
                            z.write(src, root + name)
                            files.append(root + name)
                    z.writestr(root + "原文案.txt", _text_for(d))
                    files.append(root + "原文案.txt")
            handler._send(200, {"ok": True, "zip_path": zp, "count": len(ids),
                                "files": files})
            return True
    except Exception as e:
        handler._send(200, {"ok": False, "msg": "history: " + str(e)})
        return True
    return False
