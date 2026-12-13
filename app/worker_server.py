# -*- coding: utf-8 -*-
r"""微客AI 自媒体全能工作台 · Python 本地渲染服务（Tauri 2 外壳的渲染内核）。

架构（老板 2026-12-04 拍板 v3.0）：
  WeikeWorkbench.exe (Tauri/Rust) ──HTTP(127.0.0.1:<随机端口>, X-Worker-Token)──> 本服务
  本服务 ──HTTPS(X-Device-Token)──> ECS /opt/dsh-relay (密钥只在服务端)

设计约束：
  1. 零新增三方 Web 框架依赖：仅用标准库 http.server.ThreadingHTTPServer。
  2. 只绑 127.0.0.1，随机端口（WK_WORKER_PORT=0），全部接口强校验 X-Worker-Token。
  3. 握手双通道：写 WK_WORKER_READY_FILE（原子替换）+ stdout 打印 WORKER_READY <json>，
     供 Rust worker.rs 发现端口/token/pid；拿不到 token 的服务对 Rust 毫无用处，故必填。
  4. 出片异步调度（pipeline.run_workbench 在后台线程），前端轮询 /api/progress。
  5. 试听统一入口：预设音色先云端 flash，失败回退本地引擎；克隆音色走服务端；
     合成前统一套用发音纠偏（念对音，字幕/封面仍显示原文）。
  6. 客户端零密钥：所有云端调用经 relay_client，key 只在 ECS。

环境变量（由 Tauri worker.rs 注入）：
  WK_WORKER_TOKEN      必填，32 位随机 hex；缺失时本进程自生成并打印（仅开发态）
  WK_WORKER_PORT       监听端口，默认 0（随机）
  WK_WORKER_READY_FILE 握手文件路径，写入 {port,token,pid,version}
  PYTHONNOUSERSITE=1 / PYTHONIOENCODING=utf-8 / XSXB_BAND_HOME  见 worker.rs

启动：python worker_server.py       （开发态）
退出：GET /api/shutdown（带 token）→ 优雅关闭，避免僵尸 python.exe
"""
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

APP_DIR = os.path.dirname(os.path.abspath(__file__))
ENGINE_DIR = os.path.join(APP_DIR, "miaochu_engine")
for _p in (APP_DIR, ENGINE_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

WORKER_VERSION = "3.1.6"
PREVIEW_SENTENCE = "大家好，欢迎来到我的频道，这就是我的声音。"
PRESET_KEYS = {"亲切女声", "温暖女声", "活泼女声", "沉稳男声", "磁性男声", "新闻播报"}

# 试听缓存（老板 12-04 拍板：生成一次就放着，不要每次点都花算力）。
# 一级：安装包内预置的试听 wav（零网络零算力）；二级：用户目录持久缓存。
# 注意：服务端 /api/tts 有 600 次/天/设备限流，试听乱打会把出片额度占掉。
VOICE_CACHE_MAX_FILES = 50
VOICE_CACHE_MAX_BYTES = 30 * 1048576
_PREVIEW_LOCK = threading.Lock()

TOKEN = os.environ.get("WK_WORKER_TOKEN") or secrets.token_hex(16)
PORT = int(os.environ.get("WK_WORKER_PORT", "0") or 0)
READY_FILE = os.environ.get("WK_WORKER_READY_FILE") or ""

# 进程内缓存：机器码（license_bridge 首次采 CIM 要起 PowerShell，秒级，缓存）
_MC = None
_HTTPD = None
_JOB_SEQ = 0

# 双槽状态：ACCOUNT 只由 /api/state 写（余额/授权/定价），JOB 只由任务线程写。
# 此前是单个 LAST 字典，任何一次 /api/state 都会把 error/result 清空 ——
# 任务失败后用户点充值/兑换，错误就被抹掉，前端永远等不到 error，界面卡死。
ACCOUNT = {"credits": -1, "activated": False, "pricing": {}, "order_paid": ""}
JOB = {"job_id": "", "stage": "待机", "pct": 0, "result": None, "error": ""}
STATE_LOCK = threading.Lock()
JOB_BUSY = threading.Lock()      # 同一时刻只允许一个渲染任务


def _set(**kw):
    with STATE_LOCK:
        for k, v in kw.items():
            (ACCOUNT if k in ACCOUNT else JOB)[k] = v


def _snapshot():
    with STATE_LOCK:
        d = dict(ACCOUNT)
        d.update(JOB)
        return d


def _mc():
    global _MC
    if _MC is None:
        import license_bridge
        _MC = license_bridge.machine_code()
    return _MC


def _write_ready(port):
    payload = json.dumps({"port": port, "token": TOKEN, "pid": os.getpid(),
                          "version": WORKER_VERSION})
    if READY_FILE:
        try:
            d = os.path.dirname(READY_FILE)
            if d:
                os.makedirs(d, exist_ok=True)
            tmp = READY_FILE + ".tmp"
            with open(tmp, "w", encoding="ascii") as f:
                f.write(payload)
            os.replace(tmp, READY_FILE)
        except Exception as e:
            print("WORKER_READY_FILE_ERROR %s" % e, flush=True)
    print("WORKER_READY " + payload, flush=True)


# ────────────────────────── 后台作业 ──────────────────────────

def _watch_order(mc, order_id):
    """支付后自动刷新余额（5s × 120 = 10 分钟窗口）。"""
    import relay_client
    for _ in range(120):
        time.sleep(5)
        try:
            if relay_client.order_status(mc, order_id).get("status") == "paid":
                _set(credits=relay_client.balance(mc), order_paid=order_id)
                return
        except Exception:
            pass  # 网络抖动下轮继续


def _run_wb(mc, p, job_id):
    """在后台线程跑渲染管线，进度写 JOB，前端轮询 /api/progress。"""
    freeze_id = str(p.get("freeze_id") or "")
    try:
        import pipeline
        import settings as settings_mod
        st = settings_mod.load()
        # WP20 数字人模式素材授权：avatar/pip/podcast 涉及把照片与声音交第三方处理，
        # 须先勾选授权（aigc_material_ok=1）；否则拒绝出片并提示。
        if p.get("mode", "graphic") in ("avatar", "pip", "podcast") \
                and str(st.get("aigc_material_ok", "")) != "1":
            _set(stage="失败", pct=-1, job_id=job_id,
                 error="数字人模式需先勾选素材授权（照片与声音将交由第三方服务处理）")
            return
        # 用户没在参数页改的项，一律用设置里的全局默认（选一次就一直用）
        voice_id = (p.get("voice_id") or "").strip()
        voice_key = (p.get("voice_key") or "").strip()
        if not voice_id and not voice_key:
            voice_key = st.get("default_voice") or "亲切女声"
            voice_id = st.get("default_voice_id") or ""
        avatar = (settings_mod.resolve_avatar(p.get("avatar_path") or "")
                  or settings_mod.resolve_avatar(st.get("default_avatar") or ""))
        r = pipeline.run_workbench(
            mc, mode=p.get("mode", "graphic"),
            scenes=p.get("scenes") or [],
            title=p.get("title") or "", caption=p.get("caption") or "",
            hashtags=p.get("hashtags") or "", cover_title=p.get("cover_title") or "",
            video_type=p.get("video_type") or st.get("default_type"),
            duration_key=p.get("duration_key") or st.get("default_duration"),
            voice_key=voice_key, music_style=p.get("music_style") or st.get("default_music"),
            music_energy=p.get("music_energy") or st.get("default_music_energy") or "标准",
            custom_bgm=p.get("custom_bgm") or "",
            music_track=(p.get("music_track") or "").strip(),
            aspect=p.get("aspect") or st.get("default_aspect") or "portrait",
            voice_id=voice_id or None, avatar_path=avatar or p.get("avatar_path"),
            product_images=p.get("product_images"),
            user_images=p.get("user_images") or (
                [st["default_bg_image"]] if st.get("default_bg_image") else []),
            videos=p.get("videos"),
            out_dir=p.get("out_dir") or st.get("out_dir"),
            job_key=str(p.get("job_key") or "")[:128],
            fancy_words=str(p.get("fancy_words") or "")[:120],
            fancy_style=str(p.get("fancy_style") or "金亮"),
            style_id=p.get("style_id") or None,
            subtitle_lang=str(p.get("subtitle_lang") or "zh"),
            aigc_wm=str(st.get("aigc_watermark", "1")) == "1",
            freeze_id=freeze_id,
            cover_intro=bool(p.get("cover_intro", str(st.get("cover_intro", "0")) == "1")),
            cover_sign=str(p.get("cover_sign") or st.get("cover_sign") or "")[:40],
            cover_template=str(p.get("cover_template") or st.get("cover_template") or "")[:40],
            cover_bg=str(p.get("cover_bg") or "")[:512],
            lecture=p.get("lecture") or None,
            lecture_voice_mode=str(p.get("lecture_voice_mode") or "script"),
            lecture_audio_paths=p.get("lecture_audio_paths") or None,
            lecture_starts=p.get("lecture_starts") or None,
            lecture_src=str(p.get("lecture_src") or ""),
            author_badge=(p.get("author_badge") if isinstance(p.get("author_badge"), dict)
                          else api_author_get()),
            on_progress=lambda s, pct: _set(stage=s, pct=pct, job_id=job_id))
        _set(stage="完成", pct=100, result=r, error="", job_id=job_id,
             credits=r.get("balance", _snapshot().get("credits", -1)))
    except Exception as e:
        # WP23 失败全额解冻；服务端 held→released 状态机保证只退一次（已结算则 no-op）
        if freeze_id:
            try:
                relay_client.credits_unfreeze(mc, freeze_id)
            except Exception:
                pass
        _set(stage="失败", pct=-1, error=str(e), job_id=job_id)
    finally:
        try:
            JOB_BUSY.release()
        except RuntimeError:
            pass


def _run_recut(out_dir, keep, job_id):
    """精剪后台线程：复用 JOB 槽与 /api/progress 轮询，与生成任务互斥（JOB_BUSY）。"""
    try:
        import pipeline
        r = pipeline.recut(out_dir, keep,
                           on_progress=lambda s, pct: _set(stage=s, pct=pct, job_id=job_id))
        _set(stage="完成", pct=100, result=r, error="", job_id=job_id)
    except Exception as e:
        _set(stage="失败", pct=-1, error=str(e), job_id=job_id)
    finally:
        try:
            JOB_BUSY.release()
        except RuntimeError:
            pass


# ────────────────────────── 接口实现 ──────────────────────────

def api_health():
    """探活：版本、FFmpeg/ffprobe/Kokoro 可用性、激活状态。保持轻量，不打网络。"""
    import license_bridge
    eng = None
    try:
        import engine as eng
    except Exception:
        pass
    kokoro = False
    try:
        import kokoro_tts
        # 只查文件在不在；available() 会真跑一次合成，握手/CI 探活绝不能调。
        kokoro = bool(kokoro_tts.available_light()["ok"])
    except Exception:
        pass
    return {
        "ok": True, "service": "weike-worker", "version": WORKER_VERSION,
        "pid": os.getpid(), "python": sys.version.split()[0],
        "activated": bool(license_bridge.is_activated()),
        "ffmpeg": bool(eng and eng.FF), "ffprobe": bool(eng and eng.FP),
        "kokoro": kokoro,
    }


def api_diag():
    """完整诊断（用户点「导出诊断」时调用）：真跑一次 Kokoro 自检，慢但不在启动路径。"""
    import license_bridge
    out = api_health()
    try:
        import kokoro_tts
        out["kokoro_full"] = kokoro_tts.available()
    except Exception as e:
        out["kokoro_full"] = {"ok": False, "msg": str(e)}
    out["activated"] = bool(license_bridge.is_activated())
    return out


def api_state():
    import license_bridge, relay_client, byok
    mc = license_bridge.machine_code()
    s = {"activated": license_bridge.is_activated(), "machine_code": mc,
         "tail": license_bridge.tail(), "credits": -1, "pricing": {},
         "account": {"logged_in": False, "phone": ""},
         "mode": byok.mode()}  # byok=自带密钥社区版（零计费），hosted=托管商业版
    if byok.is_byok():
        _set(credits=-1, activated=s["activated"], pricing=s["pricing"])
        return s  # BYOK 免计费免余额，不碰 relay，界面直接就绪
    try:
        s["account"] = relay_client.account_who()  # 本地文件读取，零网络
    except Exception:
        pass
    if s["activated"]:
        # 卡顿优化（3.1.5）：token 解析一次 + 余额/定价并发（见 relay_client.state_snapshot）。
        # 旧实现 balance()+pricing()+balance_detail() 串行且重复验证 token，实测 659ms 冻结主线程；
        # 现余额快照接口本身含 credits/available/frozen，只取一次余额，墙钟压到 ~2 个往返。
        try:
            d, p = relay_client.state_snapshot(mc)
            s["pricing"] = p
            if d:
                s["credits"] = d.get("credits", -1)
                s["available"] = d.get("available", s["credits"])
                s["frozen"] = d.get("frozen", 0)
            else:
                s["credits"] = -1
                s["available"] = -1
                s["frozen"] = 0
        except Exception:
            s["credits"] = -1  # 中转不可达不阻断界面，生成时会再报
    # 只写 ACCOUNT 槽：绝不能碰 JOB 的 error/result，否则会把在跑任务的状态抹掉
    _set(credits=s["credits"], activated=s["activated"], pricing=s["pricing"])
    return s


def _persona_text():
    """WP24：把「我的人设」拼成注入文案/选题 prompt 的文本（本地设置，零密钥）。"""
    try:
        import settings
        d = json.loads(settings.load().get("persona") or "{}")
        return "；".join(str(x).strip() for x in
                        (d.get("stance"), d.get("tone"), d.get("pet_phrase")) if x and str(x).strip())[:500]
    except Exception:
        return ""


def api_script(body):
    import relay_client
    try:
        sc = relay_client.generate_script(
            _mc(), (body.get("topic") or "").strip(),
            sentences=body.get("sentences"), video_type=body.get("video_type"),
            duration_key=body.get("duration_key"), variants=body.get("variants"),
            persona=body.get("persona") or _persona_text())
    except Exception as e:
        # BYOKError（自带 key 无效/欠费）与 RelayError 统一转可读文案，不让 500 打断界面
        msg = getattr(e, "msg", "") or str(e)
        return {"ok": False, "msg": msg}
    return {"ok": True, **sc}


def api_music_options():
    """用户侧只暴露 6 种情绪 + 3 档强度，不暴露音符/段落编排。"""
    import music
    return {"ok": True, "moods": list(music.MOODS),
            "energies": list(music.ENERGIES), "max_upload_mb": 32}


def api_byok_get():
    """BYOK 模式状态：key 只回打码值（sk-ab***xyz），真值永不出 worker。"""
    import byok
    d = byok.load()
    return {"ok": True, "mode": byok.mode(), "enabled": d["enabled"],
            "deepseek_key": byok.mask(d["deepseek_key"]),
            "dashscope_key": byok.mask(d["dashscope_key"]),
            "has_deepseek": bool(d["deepseek_key"]),
            "has_dashscope": bool(d["dashscope_key"])}


def api_byok_set(body):
    """保存 BYOK 配置。key 传打码值（含 ***）= 不改动，留原值；传新值=替换；空=清除。
    保存后 /api/state 的 mode 立即随之切换（同一 exe 双态：社区/托管）。"""
    import byok
    d = byok.load()
    ds = str(body.get("deepseek_key") or "").strip()
    dsk = str(body.get("dashscope_key") or "").strip()
    if "***" in ds:
        ds = d["deepseek_key"]          # 前端回传打码值：保留真 key
    if "***" in dsk:
        dsk = d["dashscope_key"]
    enabled = bool(body.get("enabled"))
    # 开 BYOK 至少要 DeepSeek key（文案刚需）；只填 DashScope 不构成 byok 态
    if enabled and not ds:
        return {"ok": False, "msg": "请先填入 DeepSeek API key（sk- 开头）"}
    byok.save(enabled, ds, dsk)
    return api_byok_get()


def api_music_list(body):
    """曲目列表：按情绪列出客户面曲目（dir 作稳定 id）。列表选曲用，零云端额度。"""
    import music
    mood = (body.get("mood") or "").strip() if isinstance(body, dict) else ""
    tracks = music.list_tracks(mood or None)
    return {"ok": True, "tracks": tracks}


def api_music_preview(body):
    """试听曲库里的候选曲：纯本地文件，零云端额度。

    两种模式：
    - body 带 track（目录 id）→ 精确试听该曲（列表点选）。
    - 否则按 mood/energy 盲选，exclude 用于「换一首」。
    """
    import music
    track = (body.get("track") or "").strip() if isinstance(body, dict) else ""
    if track:
        mix, title, mood = music.get_track(track)
        if not mix or not os.path.exists(mix):
            return {"ok": False, "msg": "曲目不可用", "wav": ""}
        return {"ok": True, "wav": mix, "title": title, "mood": mood}
    mood = (body.get("mood") or body.get("music_style") or "专业").strip()
    energy = (body.get("energy") or "标准").strip()
    exclude = body.get("exclude") or []
    if not isinstance(exclude, list):
        exclude = []
    mix, title = music.pick(mood, 1, energy=energy, exclude=exclude)
    if not mix or not os.path.exists(mix):
        return {"ok": False, "msg": "曲库为空，将使用内置合成配乐", "wav": ""}
    return {"ok": True, "wav": mix, "title": title}


def api_voices():
    import relay_client
    import settings as settings_mod
    out = {"presets": [{"key": k, "label": k} for k in settings_mod.PRESET_VOICES],
           "cloned": [], "voice_enroll_cost": 5, "voice_max": 5}
    # 卡顿优化（3.1.5）：定价与克隆列表并发，token 只验证一次
    try:
        p, v = relay_client.voices_snapshot(_mc())
        out["voice_enroll_cost"] = p.get("voice_enroll_cost", 5)
        out["voice_max"] = p.get("voice_max_per_device", 5)
        out["cloned"] = v
    except Exception:
        pass
    return out


def _voice_cache_dir():
    """用户级持久试听缓存目录（不用 %TEMP%，重启/清理不丢）。"""
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "WeikeDigitalHuman", "voice_cache")
    os.makedirs(d, exist_ok=True)
    return d


def _preset_preview_path(target):
    """安装包内预置试听文件（打包时生成；实际只需 4 个不同音色）。"""
    safe = "".join(ch for ch in target if ch.isalnum() or ch in "_-")
    return os.path.join(APP_DIR, "assets", "voice_preview", safe + ".wav")


def _cache_key(target, text):
    """缓存键 = 音色 + 文本 + 纠偏规则。规则变了自动失效，避免念错音被缓存。"""
    try:
        import pronunciation
        rules = json.dumps(pronunciation.load(), ensure_ascii=False, sort_keys=True)
    except Exception:
        rules = ""
    h = hashlib.sha256(("%s|%s|%s" % (target, text, rules)).encode("utf-8")).hexdigest()[:24]
    return h


def _prune_voice_cache(d):
    """LRU 上限：超 50 个文件或 30MB 时删最旧的。"""
    try:
        files = [os.path.join(d, f) for f in os.listdir(d)
                 if f.lower().endswith(".wav") and os.path.isfile(os.path.join(d, f))]
        total = sum(os.path.getsize(f) for f in files)
        if len(files) <= VOICE_CACHE_MAX_FILES and total <= VOICE_CACHE_MAX_BYTES:
            return
        files.sort(key=lambda f: os.path.getmtime(f))
        for f in files:
            if len(files) <= VOICE_CACHE_MAX_FILES and total <= VOICE_CACHE_MAX_BYTES:
                break
            try:
                total -= os.path.getsize(f)
                os.remove(f)
                files = files[1:]
            except Exception:
                pass
    except Exception:
        pass


def api_preview(body):
    """统一试听入口：预置文件 → 持久缓存 → 云端合成（回写缓存）→ 本地兜底。

    老板 12-04 口径：生成一次就放在那里，不要每个用户点一次都花一次算力。
    """
    target = (body.get("target") or "").strip()
    import pronunciation
    text = pronunciation.apply((body.get("text") or PREVIEW_SENTENCE).strip() or PREVIEW_SENTENCE)
    if not target:
        return {"ok": False, "msg": "缺少音色", "wav": ""}

    # 1) 安装包预置文件：仅当用默认试听句时命中（用户改文案则不能复用）
    if text == pronunciation.apply(PREVIEW_SENTENCE) and target in PRESET_KEYS:
        p = _preset_preview_path(target)
        if os.path.exists(p) and os.path.getsize(p) > 1000:
            return {"ok": True, "msg": "", "wav": p, "cached": "preset"}

    # 2) 用户级持久缓存
    cache_dir = _voice_cache_dir()
    key = _cache_key(target, text)
    cached = os.path.join(cache_dir, key + ".wav")
    if os.path.exists(cached) and os.path.getsize(cached) > 1000:
        try:
            os.utime(cached, None)   # 刷新 LRU 时间戳
        except Exception:
            pass
        return {"ok": True, "msg": "", "wav": cached, "cached": "disk"}

    # 3) 真正合成（加锁防连点并发互删），成功即写缓存
    #    预置 wav / 已有缓存都不花云端额度，未激活也能试听；
    #    只有要新合成时才拦，避免未激活用户白嫖 /api/tts 额度。
    #    BYOK 社区版豁免：用的是用户自己的 DashScope key（或本地 Kokoro 回退）。
    import license_bridge
    import byok
    if not license_bridge.is_activated() and not byok.is_byok():
        return {"ok": False, "msg": "请先激活后再合成新音色的试听", "wav": ""}
    with _PREVIEW_LOCK:
        if os.path.exists(cached) and os.path.getsize(cached) > 1000:
            return {"ok": True, "msg": "", "wav": cached, "cached": "disk"}
        ok, msg, wav = False, "", ""
        try:
            import relay_client
            if target in PRESET_KEYS:
                try:
                    wav = relay_client.cloud_tts(_mc(), text, target, out_dir=cache_dir)
                    ok = True
                except Exception:
                    import tts as ttsmod
                    wav = os.path.join(cache_dir, "local_%s.wav" % key)
                    ok, _how = ttsmod.synth(text, wav, target)
                    if not ok:
                        msg = "本地配音失败，请稍后重试"
            else:
                wav = relay_client.voice_synth(_mc(), target, text, out_dir=cache_dir)
                ok = True
        except Exception as e:
            msg = str(e)

        if ok and wav and os.path.exists(wav):
            # 统一改名到缓存键，后续直接命中
            try:
                if os.path.abspath(wav) != os.path.abspath(cached):
                    os.replace(wav, cached)
                wav = cached
            except Exception:
                pass
            _prune_voice_cache(cache_dir)
        return {"ok": ok, "msg": msg, "wav": wav if ok else ""}


def api_pronunciation_get():
    import pronunciation
    return {"ok": True, "rules": pronunciation.load(),
            "file": pronunciation.RULES_FILE}


def api_cache_clean():
    """批1-D 一键清理缓存：只删可再生临时产物。
    绝不动：成片目录（wb_* 里的 mp4/cover/文案）、workbench.db（草稿/历史）、
    settings、读音纠偏字典；3 天内的录音与 1 天内的 _work 视为活任务中间态，跳过。
    生成任务进行中直接拒绝（JOB_BUSY）。"""
    if JOB_BUSY.locked():
        return {"ok": False, "msg": "正在生成视频，请等完成后再清理"}
    counts = {"files": 0, "dirs": 0}
    freed = [0]

    def _rm(fp, min_age=0, is_dir=False):
        try:
            if min_age and (time.time() - os.path.getmtime(fp)) < min_age:
                return
            if is_dir:
                shutil.rmtree(fp, ignore_errors=True)
                if not os.path.exists(fp):
                    counts["dirs"] += 1
                return
            sz = os.path.getsize(fp)
            os.remove(fp)
            counts["files"] += 1
            freed[0] += sz
        except OSError:
            pass

    # 1) 试听缓存（云端试听不扣秒，删后可重新试听）
    vc = _voice_cache_dir()
    try:
        for f in os.listdir(vc):
            if f.lower().endswith(".wav"):
                _rm(os.path.join(vc, f))
    except OSError:
        pass

    # 2) 克隆录音临时目录：仅删 3 天前的（登记未完成的录音要留着）
    rc = os.path.join(tempfile.gettempdir(), "WeikeClone")
    if os.path.isdir(rc):
        for f in os.listdir(rc):
            _rm(os.path.join(rc, f), min_age=3 * 86400)

    # 3) 输出目录里崩溃残留的 wb_*/_work（正常任务收尾已删；只碰 1 天前的）
    import settings as settings_mod
    od = (settings_mod.public().get("out_dir") or "").strip()
    if od and os.path.isdir(od):
        try:
            for d in os.listdir(od):
                if not d.startswith("wb_"):
                    continue
                w = os.path.join(od, d, "_work")
                if os.path.isdir(w):
                    _rm(w, min_age=86400, is_dir=True)
        except OSError:
            pass

    return {"ok": True, "files": counts["files"], "dirs": counts["dirs"],
            "freed_mb": round(freed[0] / 1048576.0, 2)}


def api_settings_get():
    """全局设置 + 内置主播形象列表 + 当前输出目录。"""
    import settings as settings_mod
    return {"ok": True, **settings_mod.public()}


def api_settings_set(body):
    """合并保存设置（白名单键，坏值静默回落默认）。"""
    import settings as settings_mod
    patch = body.get("settings") if isinstance(body.get("settings"), dict) else body
    settings_mod.save(patch or {})
    return {"ok": True, **settings_mod.public()}


def api_pronunciation_set(body):
    import pronunciation
    rules = body.get("rules")
    if isinstance(rules, dict):
        pronunciation.save(rules)          # 整体替换（UI 展示全量后回写）
    else:
        cur = pronunciation.load()
        if isinstance(body.get("set"), dict):
            cur.update(body["set"])
        for k in (body.get("delete") or []):
            cur.pop(k, None)
        pronunciation.save(cur)
    return {"ok": True, "rules": pronunciation.load()}


def api_aigc_get():
    """WP20 AIGC 合规状态：开场水印开关、是否已责任确认、数字人素材授权。
    隐式 metadata（comment=AI-generated/aigc=1）永远写入、无开关、无清除入口。"""
    import settings as settings_mod
    st = settings_mod.load()
    return {"ok": True,
            "watermark": str(st.get("aigc_watermark", "1")) == "1",
            "confirmed": str(st.get("aigc_confirmed", "")) == "1",
            "material_ok": str(st.get("aigc_material_ok", "")) == "1"}


def api_aigc_set(body):
    """WP20 设置 AIGC 合规项。

    - watermark=False 关开场水印：必须同时 confirm=True（首次责任确认），否则 400 拒绝。
      确认后落库 aigc_confirmed=1，下次关闭不再弹（责任已确认）。
    - material_ok：数字人模式素材授权勾选（照片与声音将交由第三方服务处理）。
    - 开启 watermark 不需要确认。隐式标识不可关、不可清。
    """
    import settings as settings_mod
    st = settings_mod.load()
    if "watermark" in body:
        want = bool(body.get("watermark"))
        if not want and str(st.get("aigc_confirmed", "")) != "1" \
                and not bool(body.get("confirm")):
            return {"ok": False, "msg": "关闭 AIGC 水印需先确认责任声明",
                    "need_confirm": True}
        st["aigc_watermark"] = "1" if want else "0"
        if not want and (bool(body.get("confirm"))
                         or bool(body.get("ack"))):
            st["aigc_confirmed"] = "1"
    if "material_ok" in body:
        st["aigc_material_ok"] = "1" if bool(body.get("material_ok")) else ""
    settings_mod.save(st)
    return api_aigc_get()


def api_author_get():
    """WP19 作者标识：{nickname, avatar, mode:both|nick|avatar|off}。"""
    import settings as settings_mod
    raw = settings_mod.load().get("author_badge") or "{}"
    try:
        badge = json.loads(raw)
    except Exception:
        badge = {}
    if not isinstance(badge, dict):
        badge = {}
    mode = str(badge.get("mode") or "off")
    return {"ok": True, "nickname": str(badge.get("nickname") or "")[:40],
            "avatar": str(badge.get("avatar") or "")[:512],
            "mode": mode if mode in ("both", "nick", "avatar", "off") else "off"}


def api_author_set(body):
    """保存作者标识；头像走账号头像或用户上传的本地图片路径（不联网、不存平台 Cookie）。"""
    import settings as settings_mod
    cur = api_author_get()
    mode = str(body.get("mode", cur["mode"]))
    mode = mode if mode in ("both", "nick", "avatar", "off") else "off"
    avatar = str(body.get("avatar", cur["avatar"]) or "")[:512]
    if avatar and not os.path.isfile(avatar):
        return {"ok": False, "msg": "头像文件不存在，请重新选择"}
    badge = {"nickname": str(body.get("nickname", cur["nickname"]) or "")[:40],
             "avatar": avatar, "mode": mode}
    settings_mod.save({"author_badge": json.dumps(badge, ensure_ascii=False)})
    return api_author_get()


# ────────────────────────── HTTP 路由 ──────────────────────────

class _Handler(BaseHTTPRequestHandler):
    server_version = "WeikeWorker/3.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        # 只记录非健康检查，避免刷屏；日志落盘由 Rust diag.rs 负责
        if "/api/health" not in (self.path or ""):
            sys.stderr.write("[worker] " + (fmt % args) + "\n")

    def _send(self, code, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return {}

    def _route(self, method):
        parsed = urllib.parse.urlparse(self.path)
        path = urllib.parse.unquote(parsed.path).rstrip("/") or "/"
        body = self._body() if method in ("POST", "PATCH", "PUT", "DELETE") else {}

        # 鉴权：全部接口（含 health）强校验，缺失/错误一律 401
        if self.headers.get("X-Worker-Token", "") != TOKEN:
            self._send(401, {"ok": False, "error": "unauthorized"})
            return

        # 未激活用户不能打云端额度：文案 / 试听 / 克隆登记全部拦在入口。
        # 本地功能（设置、读音纠偏、历史、health）照常可用。
        # BYOK 社区版豁免 /api/script：自带 key 直连官方，不消耗我们 relay 额度。
        if (path, method) in {
            ("/api/script", "POST"),
            ("/api/voice/enroll", "POST"),
        }:
            import license_bridge
            import byok
            if not license_bridge.is_activated() and not (
                    path == "/api/script" and byok.is_byok()):
                self._send(200, {"ok": False, "msg": "请先激活后再使用云端服务"}); return

        try:
            if path == "/api/health" and method == "GET":
                self._send(200, api_health()); return

            if path == "/api/diag" and method == "GET":
                self._send(200, api_diag()); return

            if path == "/api/state" and method == "GET":
                self._send(200, api_state()); return

            if path == "/api/settings" and method == "GET":
                self._send(200, api_settings_get()); return

            if path == "/api/settings" and method == "POST":
                self._send(200, api_settings_set(body)); return

            if path == "/api/byok" and method == "GET":
                self._send(200, api_byok_get()); return

            if path == "/api/byok" and method == "POST":
                self._send(200, api_byok_set(body)); return

            if path == "/api/cache/clean" and method == "POST":
                self._send(200, api_cache_clean()); return

            if path == "/api/activate" and method == "POST":
                import license_bridge
                ok, msg = license_bridge.activate(body.get("key", ""))
                self._send(200, {"ok": ok, "msg": msg}); return

            if path == "/api/machine_code" and method == "GET":
                self._send(200, {"machine_code": _mc()}); return

            # ── 账号（12-05 拍板：卖积分=账号钱包，脱离硬件）──
            if path == "/api/account" and method == "GET":
                import relay_client
                self._send(200, relay_client.account_who()); return

            if path == "/api/account/sms" and method == "POST":
                import relay_client
                try:
                    r = relay_client.account_sms(body.get("phone", ""),
                                                 purpose=body.get("purpose") or "register")
                    self._send(200, {"ok": True, "sent": bool(r.get("sent")),
                                     "dev_code": r.get("dev_code", "")}); return
                except relay_client.RelayError as e:
                    self._send(200, {"ok": False, "msg": str(e)}); return

            if path == "/api/account/reset" and method == "POST":
                import relay_client
                try:
                    r = relay_client.account_reset_password(
                        body.get("phone", ""), body.get("sms_code", ""),
                        body.get("new_password", ""))
                    self._send(200, {"ok": True, "msg": r.get("msg", "密码已重置，请用新密码登录")}); return
                except relay_client.RelayError as e:
                    self._send(200, {"ok": False, "msg": str(e)}); return

            if path == "/api/account/register" and method == "POST":
                import relay_client
                try:
                    r = relay_client.account_register(
                        body.get("phone") or body.get("username", ""), body.get("password", ""),
                        legacy_machine=body.get("legacy_machine") or _mc(),
                        sms_code=body.get("sms_code", ""))
                    _set(credits=r.get("credits", -1))
                    self._send(200, {"ok": True, "phone": r.get("phone") or r.get("username", ""),
                                     "credits": r.get("credits", 0)}); return
                except relay_client.RelayError as e:
                    self._send(200, {"ok": False, "msg": str(e)}); return

            if path == "/api/account/login" and method == "POST":
                import relay_client
                try:
                    r = relay_client.account_login(body.get("phone") or body.get("username", ""),
                                                   body.get("password", ""))
                    _set(credits=r.get("credits", -1))
                    self._send(200, {"ok": True, "phone": r.get("phone") or r.get("username", ""),
                                     "credits": r.get("credits", 0)}); return
                except relay_client.RelayError as e:
                    self._send(200, {"ok": False, "msg": str(e)}); return

            if path == "/api/account/logout" and method == "POST":
                import relay_client
                self._send(200, relay_client.account_logout()); return

            if path == "/api/account/password" and method == "POST":
                import relay_client
                try:
                    r = relay_client.account_password(body.get("old_password", ""),
                                                      body.get("new_password", ""))
                    self._send(200, {"ok": True, "msg": r.get("msg", "密码已修改")}); return
                except relay_client.RelayError as e:
                    self._send(200, {"ok": False, "msg": str(e)}); return

            if path == "/api/redeem" and method == "POST":
                import relay_client
                r = relay_client.redeem(_mc(), body.get("code", ""))
                _set(credits=r["balance"])
                self._send(200, {"ok": True, "added": r["added"], "balance": r["balance"]}); return

            if path == "/api/buy" and method == "POST":
                import relay_client
                r = relay_client.create_order(_mc(), body.get("plan", "p10"))
                try:
                    os.startfile(r["pay_url"])  # Windows 默认浏览器扫码支付
                except Exception:
                    pass
                threading.Thread(target=_watch_order, daemon=True,
                                 args=(_mc(), r["order_id"])).start()
                self._send(200, {"ok": True, "order_id": r["order_id"]}); return

            if path.startswith("/api/order/") and method == "GET":
                import relay_client
                oid = path.split("/api/order/", 1)[1]
                self._send(200, relay_client.order_status(_mc(), oid)); return

            if path == "/api/pricing" and method == "GET":
                import relay_client
                self._send(200, relay_client.pricing()); return

            if path == "/api/version" and method == "GET":
                import relay_client
                self._send(200, relay_client.version()); return

            if path == "/api/script" and method == "POST":
                self._send(200, api_script(body)); return

            # 返工引擎质检桥（内部调用，不拦激活；X-Worker-Token 已在入口统一校验）
            if path == "/api/asr" and method == "POST":
                import relay_client
                ap = body.get("audio_path", "")
                if ap and not os.path.exists(ap):
                    self._send(200, {"ok": False, "msg": "录音/文件不存在"}); return
                r = relay_client.asr(_mc(), audio_path=ap or None,
                                     audio_b64=body.get("audio") or None,
                                     audio_url=body.get("audio_url") or None,
                                     expect=body.get("expect", ""))
                self._send(200, r); return

            if path == "/api/vision" and method == "POST":
                import relay_client
                ip = body.get("image_path", "")
                if ip and not os.path.exists(ip):
                    self._send(200, {"ok": False, "msg": "封面图文件不存在"}); return
                r = relay_client.vision(_mc(), image_path=ip or None,
                                        image_b64=body.get("image") or None,
                                        image_url=body.get("image_url") or None,
                                        focus=body.get("focus", ""))
                self._send(200, r); return

            if path == "/api/script_review" and method == "POST":
                import relay_client
                r = relay_client.script_review(_mc(), body.get("script", ""),
                                               focus=body.get("focus", ""))
                self._send(200, r); return

            if path == "/api/voices" and method == "GET":
                self._send(200, api_voices()); return

            if path == "/api/music/options" and method == "GET":
                self._send(200, api_music_options()); return

            if path == "/api/music/list" and method in ("GET", "POST"):
                self._send(200, api_music_list(body if method == "POST" else {})); return

            if path == "/api/music/preview" and method == "POST":
                self._send(200, api_music_preview(body)); return

            if path == "/api/voice/enroll" and method == "POST":
                import relay_client
                ap = body.get("audio_path", "")
                if not ap or not os.path.exists(ap):
                    self._send(200, {"ok": False, "msg": "录音/文件不存在"}); return
                r = relay_client.voice_enroll(_mc(), body.get("name", ""), ap)
                self._send(200, {"ok": True, "voice_id": r["voice_id"], "name": r["name"],
                                 "balance": r["balance"], "charged": r["charged"]}); return

            if path.startswith("/api/voice/") and method == "DELETE":
                import relay_client
                vid = path.split("/api/voice/", 1)[1]
                self._send(200, {"ok": relay_client.voice_delete(_mc(), vid)}); return

            if path == "/api/preview" and method == "POST":
                self._send(200, api_preview(body)); return

            if path == "/api/pronunciation" and method == "GET":
                self._send(200, api_pronunciation_get()); return

            if path == "/api/pronunciation" and method == "POST":
                self._send(200, api_pronunciation_set(body)); return

            if path == "/api/aigc" and method == "GET":
                self._send(200, api_aigc_get()); return

            if path == "/api/aigc" and method == "POST":
                self._send(200, api_aigc_set(body)); return

            if path == "/api/author" and method == "GET":
                self._send(200, api_author_get()); return

            if path == "/api/author" and method == "POST":
                self._send(200, api_author_set(body)); return

            if path == "/api/generate" and method == "POST":
                import license_bridge
                if not license_bridge.is_activated():
                    self._send(200, {"ok": False, "msg": "请先激活"}); return
                p = body.get("params") if isinstance(body.get("params"), dict) else body
                if not (p.get("scenes") or []):
                    self._send(200, {"ok": False, "msg": "请先生成或填写口播文案"}); return
                # WP23 预扣冻结：仅本地渲染模式（0.2x）走冻结；avatar/pip 由服务端下单扣费，
                # 不在这里冻结，避免双重扣款。冻结失败直接返回，不起渲染任务。
                # BYOK 社区版（自带密钥）：零计费，跳过冻结直接渲染。
                p = dict(p)
                p["freeze_id"] = ""
                import byok as _byok
                if not _byok.is_byok() and p.get("mode", "graphic") in (
                        "graphic", "mixcut", "podcast", "lecture",
                        "纯图文", "实景混剪", "播客", "讲义课件"):
                    try:
                        import spec as specmod
                        import relay_client
                        est = float(specmod.DURATIONS.get(p.get("duration_key") or "", 0) or 0)
                        if est <= 0:
                            est = 15.0
                        fr = relay_client.credits_freeze(
                            _mc(), est, idem=(p.get("job_key") or None))
                        p["freeze_id"] = str(fr.get("freeze_id") or "")
                    except Exception as _fe:
                        self._send(200, {"ok": False, "msg": "预扣失败：" + str(_fe)}); return
                global _JOB_SEQ
                # 同一时刻只允许一个任务：并发会让两任务共写同一 out_dir/_work 并互相串味
                if not JOB_BUSY.acquire(blocking=False):
                    self._send(200, {"ok": False, "msg": "已有视频正在生成，请等它完成"}); return
                _JOB_SEQ += 1
                jid = "job_%d" % _JOB_SEQ
                _set(stage="准备中", pct=1, result=None, error="", job_id=jid)
                threading.Thread(target=_run_wb, daemon=True,
                                 args=(_mc(), p, jid)).start()
                self._send(200, {"ok": True, "job_id": jid}); return

            if path == "/api/progress" and method == "GET":
                self._send(200, _snapshot()); return

            # 精剪（批4）：info 只读素材清单；recut 起后台任务，进度走 /api/progress
            if path == "/api/recut/info" and method == "POST":
                od = os.path.abspath(str(body.get("out_dir") or ""))
                meta = os.path.join(od, "parts", "recut.json")
                if not os.path.isfile(meta):
                    self._send(200, {"ok": False, "msg": "这条成片不支持精剪"}); return
                try:
                    with open(meta, encoding="utf-8") as f:
                        rec = json.load(f)
                    sents = [{"i": k, "text": m.get("text", ""),
                              "start": m.get("start", 0), "end": m.get("end", 0)}
                             for k, m in enumerate(rec.get("marks") or [])]
                    self._send(200, {"ok": True, "mode": rec.get("mode"),
                                     "sentences": sents})
                except Exception as e:
                    self._send(200, {"ok": False,
                                     "msg": "精剪素材读取失败：%s" % str(e)[:80]})
                return

            if path == "/api/recut" and method == "POST":
                od = os.path.abspath(str(body.get("out_dir") or ""))
                keep = body.get("keep")
                if not isinstance(keep, list) or not keep or len(keep) > 200:
                    self._send(200, {"ok": False, "msg": "请至少勾选一句"}); return
                if not os.path.isfile(os.path.join(od, "parts", "recut.json")):
                    self._send(200, {"ok": False,
                                     "msg": "这条成片没有精剪素材（旧版本或已清理），请重新生成"}); return
                try:
                    keep_i = [int(k) for k in keep]
                except (TypeError, ValueError):
                    self._send(200, {"ok": False, "msg": "精剪句序不合法"}); return
                # global _JOB_SEQ 已在上方 /api/generate 分支声明（同一函数体）
                if not JOB_BUSY.acquire(blocking=False):
                    self._send(200, {"ok": False, "msg": "已有任务在跑，请等它完成再精剪"}); return
                _JOB_SEQ += 1
                jid = "job_%d" % _JOB_SEQ
                _set(stage="准备中", pct=1, result=None, error="", job_id=jid)
                threading.Thread(target=_run_recut, daemon=True,
                                 args=(od, keep_i[:64], jid)).start()
                self._send(200, {"ok": True, "job_id": jid}); return

            # 交付辅助（保留兼容；正式版由 Rust publish.rs 直接处理，无需回传）
            if path == "/api/open" and method == "POST":
                p = body.get("path", "")
                ok = False
                try:
                    if p and os.path.exists(p):
                        os.startfile(p); ok = True
                except Exception:
                    pass
                self._send(200, {"ok": ok}); return

            if path == "/api/reveal" and method == "POST":
                p = body.get("path", "")
                ok = False
                try:
                    if p and os.path.exists(p):
                        subprocess.Popen(["explorer", "/select,", os.path.normpath(p)])
                        ok = True
                except Exception:
                    pass
                self._send(200, {"ok": ok}); return

            if path == "/api/copy" and method == "POST":
                try:
                    cp = subprocess.run(["clip"], input=(body.get("text") or "").encode("utf-16-le"),
                                        capture_output=True, timeout=15)
                    self._send(200, {"ok": cp.returncode == 0}); return
                except Exception:
                    self._send(200, {"ok": False}); return

            # 通用中转代理白名单（前端/Rust 可选走此通道，避免各处重复拼 relay_client）
            if path == "/api/relay" and method == "POST":
                import relay_client
                action, a = body.get("action", ""), (body.get("args") or {})
                table = {
                    "pricing": lambda: relay_client.pricing(),
                    "version": lambda: relay_client.version(),
                    "balance": lambda: relay_client.balance(_mc()),
                    "redeem": lambda: relay_client.redeem(_mc(), a.get("code", "")),
                    "order_status": lambda: relay_client.order_status(_mc(), a.get("order_id", "")),
                    "voice_list": lambda: relay_client.voice_list(_mc()),
                    "feedback": lambda: relay_client.feedback(_mc(), a.get("payload") or {}),
                    "position": lambda: relay_client.position(_mc(), a),
                    "position_last": lambda: relay_client.position_last(_mc()),
                    "topics": lambda: relay_client.topics(_mc(), dict(a, persona=(a.get("persona") or _persona_text()))),
                    "copy_library": lambda: relay_client.copy_library(
                        _mc(), a.get("industry", ""), a.get("kind", ""), a.get("q", ""),
                        int(a.get("page", 1) or 1), int(a.get("size", 20) or 20)),
                    "copy_library_use": lambda: relay_client.copy_library_use(
                        _mc(), a.get("id", 0)),
                    "favorites_add": lambda: relay_client.favorites_add(
                        _mc(), a.get("kind", ""), a.get("payload") or {}),
                    "favorites_list": lambda: relay_client.favorites_list(
                        _mc(), a.get("kind", ""),
                        int(a.get("limit", 50) or 50), int(a.get("offset", 0) or 0)),
                    "favorites_del": lambda: relay_client.favorites_del(
                        _mc(), a.get("id", 0)),
                    "extract": lambda: relay_client.extract(
                        _mc(), a.get("url", "")),
                    "notifications": lambda: relay_client.notifications(
                        _mc(), bool(a.get("unread")), int(a.get("limit", 50) or 50)),
                    "notifications_read": lambda: relay_client.notifications_read(
                        _mc(), a.get("ids") or []),
                    "notifications_read_all": lambda: relay_client.notifications_read_all(_mc()),
                    "announcement": lambda: relay_client.announcement(),
                    "billing": lambda: relay_client.billing(
                        _mc(), int(a.get("page", 1) or 1), int(a.get("size", 20) or 20)),
                    "billing_csv": lambda: relay_client.billing_csv(
                        _mc(), int(a.get("page", 1) or 1), int(a.get("size", 20) or 20)),
                    "cash_quote": lambda: relay_client.cash_pay_quote(
                        _mc(), a.get("mode", "graphic"), a.get("duration_key", ""), a.get("seconds")),
                    "cash_order": lambda: relay_client.cash_pay_order(_mc(), a.get("quote") or {}),
                    "cash_status": lambda: relay_client.cash_pay_status(_mc(), a.get("order_id", "")),
                    "team_create": lambda: relay_client.team_create(_mc(), a.get("name", "")),
                    "team_invite": lambda: relay_client.team_invite(_mc(), a.get("phone", "")),
                    "team_info": lambda: relay_client.team_info(_mc()),
                    "team_remove": lambda: relay_client.team_remove(_mc(), a.get("member", "")),
                    "team_leave": lambda: relay_client.team_leave(_mc()),
                    "import_article": lambda: relay_client.import_article(
                        _mc(), a.get("url", ""), bool(a.get("rewrite"))),
                    "review": lambda: relay_client.review_projects(_mc(), a.get("project_ids") or []),
                    "plan_topics": lambda: relay_client.plan_topics(
                        _mc(), a.get("industry", ""), a.get("track", ""),
                        a.get("audience", ""), a.get("type", "")),
                    "referral": lambda: relay_client.referral(_mc()),
                }
                if action not in table:
                    self._send(200, {"ok": False, "msg": "未知 action"}); return
                self._send(200, {"ok": True, "data": table[action]()}); return

            if path == "/api/shutdown" and method in ("GET", "POST"):
                self._send(200, {"ok": True})
                threading.Thread(target=lambda: (_HTTPD.shutdown() if _HTTPD else None),
                                 daemon=True).start()
                return

            # ---- 扩展模块（app/ext/*.py，各自 own 自己的文件；新增能力不改主路由表）----
            try:
                import ext_loader
                if ext_loader.dispatch(self, method, path, body):
                    return
            except Exception as _e:
                self._send(200, {"ok": False, "msg": "ext: " + str(_e)}); return

            self._send(404, {"ok": False, "error": "not_found", "path": path})
        except Exception as e:
            # RelayError 已含中文可读消息；其它异常透传文本，前端统一展示
            self._send(200, {"ok": False, "msg": str(e)})

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def do_DELETE(self):
        self._route("DELETE")

    def do_PUT(self):
        self._route("PUT")


def main():
    global _HTTPD
    _HTTPD = ThreadingHTTPServer(("127.0.0.1", PORT), _Handler)
    _HTTPD.daemon_threads = True
    _write_ready(_HTTPD.server_address[1])
    print("WORKER_SERVE 127.0.0.1:%d pid=%d" % (_HTTPD.server_address[1], os.getpid()), flush=True)
    try:
        _HTTPD.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        _HTTPD.server_close()
        print("WORKER_STOPPED", flush=True)


if __name__ == "__main__":
    main()
