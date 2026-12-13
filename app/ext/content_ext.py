# -*- coding: utf-8 -*-
"""WP24 内容侧本地能力：我的人设 / 内容计划（月统计、周计划、手动条目）。

LLM 相关的公众号导入、作品复盘、选题库走 relay /api/relay 白名单（密钥只在服务端）。
"""
import json
import os
import sys
import tempfile
import time

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)


def _store_path():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "WeikeDigitalHuman")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "content_plan.json")


def _load():
    try:
        with open(_store_path(), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"items": [], "week": {}, "week_day": ""}


def _save(data):
    path = _store_path()
    fd, tmp = tempfile.mkstemp(prefix="wk_plan_", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def _send(handler, obj):
    handler._send(200, obj)


def handle(handler, method, path, body):
    p = path.split("?")[0]
    if p == "/api/persona":
        try:
            import settings
            if method == "GET":
                raw = settings.load().get("persona") or "{}"
                try:
                    persona = json.loads(raw)
                except Exception:
                    persona = {}
                _send(handler, {"ok": True, "persona": persona})
            elif method == "POST":
                persona = {
                    "stance": str((body or {}).get("stance") or "")[:200],
                    "tone": str((body or {}).get("tone") or "")[:200],
                    "pet_phrase": str((body or {}).get("pet_phrase") or "")[:200],
                }
                settings.save({"persona": json.dumps(persona, ensure_ascii=False)})
                _send(handler, {"ok": True, "persona": persona})
            else:
                return False
        except Exception as e:
            _send(handler, {"ok": False, "msg": "persona: " + str(e)})
        return True

    if p == "/api/plan/month" and method == "GET":
        try:
            data = _load()
            stamp = time.strftime("%Y-%m")
            items = [x for x in data.get("items", [])
                     if str(x.get("date", "")).startswith(stamp) and x.get("status") == "done"]
            _send(handler, {"ok": True, "month": stamp, "published": len(items), "quota": 30})
        except Exception as e:
            _send(handler, {"ok": False, "msg": "plan/month: " + str(e)})
        return True

    if p == "/api/plan/week" and method == "POST":
        try:
            data = _load()
            today = time.strftime("%Y-%m-%d")
            if data.get("week_day") == today and data.get("week"):
                _send(handler, {"ok": True, "days": data["week"], "cached": True})
                return True
            import relay_client
            import license_bridge
            mc = license_bridge.machine_code()
            r = relay_client.plan_topics(mc, str((body or {}).get("industry") or ""),
                                         str((body or {}).get("track") or ""),
                                         str((body or {}).get("audience") or ""))
            topics = r.get("topics") or []
            days = []
            for i in range(7):
                t = topics[i % len(topics)] if topics else {"title": "待补选题", "type": "常青"}
                days.append({"day": i + 1, "title": t.get("title", ""),
                             "type": t.get("type", "常青"), "status": "todo"})
            data["week_day"] = today
            data["week"] = days
            _save(data)
            _send(handler, {"ok": True, "days": days, "cached": False})
        except Exception as e:
            _send(handler, {"ok": False, "msg": "plan/week: " + str(e)})
        return True

    if p == "/api/plan/item" and method == "POST":
        try:
            data = _load()
            item = {
                "date": str((body or {}).get("date") or time.strftime("%Y-%m-%d"))[:10],
                "title": str((body or {}).get("title") or "").strip()[:120],
                "type": str((body or {}).get("type") or "常青")[:20],
                "status": str((body or {}).get("status") or "todo")[:20],
            }
            if not item["title"]:
                _send(handler, {"ok": False, "msg": "选题标题不能为空"})
                return True
            data.setdefault("items", []).append(item)
            _save(data)
            _send(handler, {"ok": True, "item": item,
                            "total": len(data["items"])})
        except Exception as e:
            _send(handler, {"ok": False, "msg": "plan/item: " + str(e)})
        return True
    return False
