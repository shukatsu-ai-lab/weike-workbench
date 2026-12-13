# -*- coding: utf-8 -*-
"""WP4 批量生成：一次最多 20 条，串行队列（复用 JOB 槽 + JOB_BUSY 互斥），自动打包 ZIP。

POST /api/batch         {name, jobs:[{...buildParams...}]} → {ok, batch_id}
GET  /api/batch/status  ?batch_id=                       → {ok, state, items:[...]}
POST /api/batch/zip     {batch_id}                       → {ok, zip}
"""
import json
import os
import sys
import threading
import zipfile

BATCHES = {}          # batch_id -> {state, name, items:[...], out_dir}
_BSEQ = 0
_BLCK = threading.Lock()


def _ws():
    """拿到正在运行的服务端全局（worker_server.py 以 __main__ 运行）。
    绝不能 `import worker_server`——那会加载第二份模块实例，JOB_BUSY/_set/_mc 全是
    另一套，既失去互斥又写错状态槽。"""
    return sys.modules["__main__"]


def _b(body, k, d=""):
    v = (body or {}).get(k, d)
    return v


def _new_batch(name, jobs):
    global _BSEQ
    with _BLCK:
        _BSEQ += 1
        bid = "batch_%d_%d" % (_BSEQ, int(__import__("time").time()))
        items = []
        for i, _ in enumerate(jobs):
            items.append({"index": i, "state": "queued", "progress": 0, "stage": "排队",
                          "video_path": "", "cover_path": "", "charged": 0, "error": ""})
        BATCHES[bid] = {"state": "queued", "name": str(name or "批量任务"),
                        "items": items, "out_dir": "", "jobs": jobs}
        return bid


def _run_batch(bid):
    """串行队列线程：同一时刻只跑一条（逐条 acquire JOB_BUSY），进度写 BATCHES[bid]。"""
    ws = _ws()
    b = BATCHES.get(bid)
    if not b:
        return
    b["state"] = "running"
    for item in b["items"]:
        idx = item["index"]
        params = b["jobs"][idx]
        # 与单条生成互斥：拿到 JOB_BUSY 才开跑
        if not ws.JOB_BUSY.acquire(blocking=True):
            item.update(state="failed", error="无法获取渲染槽")
            continue
        try:
            item.update(state="running", stage="准备中", progress=1, error="")
            ws._set(stage="批量%d/%d" % (idx + 1, len(b["items"])), pct=1,
                    result=None, error="", job_id="%s_%d" % (bid, idx))
            import license_bridge
            if not license_bridge.is_activated():
                item.update(state="failed", error="请先激活")
                continue
            import pipeline
            import settings as settings_mod
            st = settings_mod.load()
            p = params
            voice_key = (p.get("voice_key") or st.get("default_voice") or "亲切女声")
            voice_id = (p.get("voice_id") or st.get("default_voice_id") or "")
            # 幂等键：batch-<batch_id>-<index>（重复提交同 batch 不重复扣费靠这个）
            job_key = "batch-%s-%d" % (bid, idx)
            r = pipeline.run_workbench(
                ws._mc(), mode=p.get("mode", "graphic"),
                scenes=p.get("scenes") or [],
                title=p.get("title") or "", caption=p.get("caption") or "",
                hashtags=p.get("hashtags") or "", cover_title=p.get("cover_title") or "",
                video_type=p.get("video_type") or st.get("default_type"),
                duration_key=p.get("duration_key") or st.get("default_duration"),
                voice_key=voice_key, music_style=p.get("music_style") or st.get("default_music"),
                music_energy=p.get("music_energy") or st.get("default_music_energy") or "标准",
                custom_bgm=p.get("custom_bgm") or "",
                aspect=p.get("aspect") or st.get("default_aspect") or "portrait",
                voice_id=voice_id or None, avatar_path=p.get("avatar_path"),
                product_images=p.get("product_images"), user_images=p.get("user_images"),
                videos=p.get("videos"),
                out_dir=p.get("out_dir") or st.get("out_dir"),
                job_key=job_key,
                fancy_words=str(p.get("fancy_words") or "")[:120],
                fancy_style=str(p.get("fancy_style") or "金亮"),
                on_progress=lambda s, pct, it=item: it.update(stage=s, progress=pct))
            item.update(state="done", stage="完成", progress=100,
                        video_path=r.get("video_path", ""), cover_path=r.get("cover_path", ""),
                        charged=r.get("charged", 0), error="")
        except Exception as e:
            item.update(state="failed", stage="失败", error=str(e)[:200])
        finally:
            try:
                ws.JOB_BUSY.release()
            except RuntimeError:
                pass
    b["state"] = "done" if all(i["state"] == "done" for i in b["items"]) else \
        ("failed" if all(i["state"] == "failed" for i in b["items"]) else "done")


def _scene_text(s):
    """scene 可能是 str 或 {text|say}（run_workbench 两者都吃），文案清单别崩。"""
    if isinstance(s, dict):
        return str(s.get("text") or s.get("say") or "")
    return str(s or "")


def _make_zip(bid):
    """成片 + 封面 + 文案.txt 打包到输出目录。返回 zip 绝对路径。"""
    b = BATCHES.get(bid)
    if not b:
        return None, "批次不存在"
    out_dir = b.get("out_dir") or (os.path.dirname(
        next((i["video_path"] for i in b["items"] if i["video_path"]), "")) or os.getcwd())
    if not out_dir or not os.path.isdir(out_dir):
        return None, "找不到输出目录"
    zip_path = os.path.join(out_dir, "batch_%s.zip" % bid)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        lines = ["批量任务：%s" % b["name"], ""]
        for it in b["items"]:
            lines.append("=" * 40)
            lines.append("【第 %d 条】%s" % (it["index"] + 1, b["jobs"][it["index"]].get("title") or ""))
            lines.append("文案：%s" % "\n".join(
                _scene_text(s) for s in (b["jobs"][it["index"]].get("scenes") or [])))
            lines.append("状态：%s  扣费：%d 秒" % (it["state"], it["charged"]))
            lines.append("")
            if it["video_path"] and os.path.exists(it["video_path"]):
                z.write(it["video_path"], "%02d_video.mp4" % (it["index"] + 1))
            if it["cover_path"] and os.path.exists(it["cover_path"]):
                z.write(it["cover_path"], "%02d_cover.png" % (it["index"] + 1))
        z.writestr("文案.txt", "\n".join(lines))
    return zip_path, ""


def handle(handler, method, path, body):
    if not path.startswith("/api/batch"):
        return False
    ws = _ws()
    try:
        if path == "/api/batch" and method == "POST":
            jobs = body.get("jobs") if isinstance(body, dict) else None
            if not isinstance(jobs, list) or not (1 <= len(jobs) <= 20):
                handler._send(200, {"ok": False, "msg": "批量任务需 1~20 条"})
                return True
            # 逐条基础校验（与 /api/generate 同口径：需文案）
            for i, j in enumerate(jobs):
                if not isinstance(j, dict) or not (j.get("scenes") or []):
                    handler._send(200, {"ok": False,
                                        "msg": "第 %d 条缺少口播文案" % (i + 1)})
                    return True
            bid = _new_batch(body.get("name"), jobs)
            # 记录输出目录（取第一条的 out_dir，供 ZIP 落点）
            import settings as settings_mod
            st = settings_mod.load()
            BATCHES[bid]["out_dir"] = jobs[0].get("out_dir") or st.get("out_dir") or ""
            threading.Thread(target=_run_batch, args=(bid,), daemon=True).start()
            handler._send(200, {"ok": True, "batch_id": bid})
            return True

        if method == "GET" and path.split("?")[0].startswith("/api/batch/status"):
            # worker 把 query 剥掉了，batch_id 走路径段：/api/batch/status/<bid>
            bid = path.split("?")[0].rstrip("/").split("/")[-1]
            b = BATCHES.get(bid)
            if not b:
                handler._send(200, {"ok": False, "msg": "批次不存在"})
                return True
            handler._send(200, {"ok": True, "state": b["state"],
                                "items": [{k: it[k] for k in
                                           ("index", "state", "progress", "stage",
                                            "video_path", "cover_path", "charged", "error")}
                                          for it in b["items"]]})
            return True

        if path == "/api/batch/zip" and method == "POST":
            bid = _b(body, "batch_id")
            zp, err = _make_zip(bid)
            if err:
                handler._send(200, {"ok": False, "msg": err})
            else:
                handler._send(200, {"ok": True, "zip": zp})
            return True
    except Exception as e:
        handler._send(200, {"ok": False, "msg": "batch: " + str(e)})
        return True
    return False
