# -*- coding: utf-8 -*-
"""WP17 讲义课件本地能力：课件导入（PPTX/PDF→页图）、页列表、AI 补讲稿。

AI 补讲稿走 relay /api/script（密钥只在服务端），prompt 里钉死「只根据课件原文讲解，
不新增课件里没有的事实」；服务端不可用时回落本地「课件原文首句」拼讲稿，绝不编造。
"""
import json
import os
import sys

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)


def _send(handler, obj):
    handler._send(200, obj)


def _pages_payload(meta, with_text=True):
    pages = []
    for pg in meta.get("pages", []):
        item = {"index": pg.get("index"), "image": pg.get("image")}
        if with_text:
            item["text"] = pg.get("text", "")
        pages.append(item)
    return pages


def _local_script(meta, page_nos):
    """relay 不可用时的兜底讲稿：每页用课件原文首句（绝不新增事实）。"""
    out = {}
    for pg in meta.get("pages", []):
        i = pg.get("index")
        if page_nos and i not in page_nos:
            continue
        first = (pg.get("text") or "").strip().split("\n")[0].strip()
        out[str(i)] = first or "这一页我们来看课件上的内容。"
    return out


def handle(handler, method, path, body):
    p = path.split("?")[0]
    if not p.startswith("/api/lecture"):
        return False
    try:
        import lecture as lectmod
        from lecture import LectureError
    except Exception as e:
        _send(handler, {"ok": False, "msg": "讲义模块加载失败：" + str(e)})
        return True

    # POST /api/lecture/import  {path, slug?} → 导入课件
    if p == "/api/lecture/import" and method == "POST":
        try:
            src = str((body or {}).get("path") or "").strip()
            if not src:
                _send(handler, {"ok": False, "msg": "缺少课件文件路径"}); return True
            meta = lectmod.import_lecture(src, slug=str((body or {}).get("slug") or "") or None)
            _send(handler, {"ok": True, "slug": meta["slug"], "title": meta["title"],
                            "ext": meta["ext"], "page_count": len(meta["pages"]),
                            "pages": _pages_payload(meta)})
        except LectureError as e:
            _send(handler, {"ok": False, "msg": str(e)})
        except Exception as e:
            _send(handler, {"ok": False, "msg": "导入失败：" + str(e)})
        return True

    # GET /api/lecture/pages?slug=xxx → 已导入课件的页图 + 原文
    if p == "/api/lecture/pages" and method == "GET":
        try:
            import urllib.parse
            raw = getattr(handler, "path", "") or ""   # ext 分发剥了 query，原始 path 里才有
            q = urllib.parse.parse_qs(urllib.parse.urlparse(raw).query)
            slug = (q.get("slug") or [""])[0]
            meta = lectmod.load_lecture(slug)
            _send(handler, {"ok": True, "slug": slug, "title": meta.get("title", ""),
                            "page_count": len(meta["pages"]),
                            "pages": _pages_payload(meta)})
        except LectureError as e:
            _send(handler, {"ok": False, "msg": str(e)})
        except Exception as e:
            _send(handler, {"ok": False, "msg": "读取课件失败：" + str(e)})
        return True

    # POST /api/lecture/script  {slug, pages?:[1,2], note?:风格要求} → AI 补讲稿
    if p == "/api/lecture/script" and method == "POST":
        try:
            slug = str((body or {}).get("slug") or "")
            meta = lectmod.load_lecture(slug)
            page_nos = None
            if isinstance((body or {}).get("pages"), list):
                page_nos = {int(x) for x in body["pages"] if str(x).strip().lstrip("-").isdigit()}
            # 课件原文（只喂给 AI 的上下文，不进返回值）
            ctx = []
            for pg in meta["pages"]:
                if page_nos and pg.get("index") not in page_nos:
                    continue
                t = (pg.get("text") or "").strip()
                if t:
                    ctx.append("第%d页：%s" % (pg["index"], t[:400]))
            persona = ("你是课程讲师。只根据给出的课件原文逐页写口播讲稿，"
                       "忠实于课件内容，绝不新增课件里没有的事实、数字或结论。"
                       "每页 2~3 句，口语化，适合配音。"
                       + (str((body or {}).get("note") or "")[:120]))
            topic = "课件《%s》逐页讲稿\n" % meta.get("title", "") + "\n".join(ctx)
            script = None
            try:
                import relay_client
                import license_bridge
                mc = license_bridge.machine_code()
                r = relay_client.generate_script(mc, topic, persona=persona)
                scenes = r.get("scenes") or []
                if scenes:
                    script = {}
                    nos = sorted(page_nos) if page_nos else [pg["index"] for pg in meta["pages"]]
                    for k, sc in enumerate(scenes[:len(nos)]):
                        txt = str(sc.get("text") or "").strip()
                        if txt:
                            script[str(nos[k])] = txt
            except Exception:
                script = None
            source = "ai" if script else "local"
            if not script:
                script = _local_script(meta, page_nos)
            _send(handler, {"ok": True, "script": script, "source": source})
        except LectureError as e:
            _send(handler, {"ok": False, "msg": str(e)})
        except Exception as e:
            _send(handler, {"ok": False, "msg": "补讲稿失败：" + str(e)})
        return True
    return False
