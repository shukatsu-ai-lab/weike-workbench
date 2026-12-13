# -*- coding: utf-8 -*-
"""
秒出视频 · 配音适配器
多后端，按可用性自动降级：
  1. 本地 Kokoro TTS（onnxruntime 直调，340MB 模型，64 个真人音色）—— 本机 0 成本、无联网
  2. edge-tts（微软在线）—— 免注册、免 key，兜底
  3. 系统 SAPI（Windows 内置）—— 最后兜底
返回 (wav路径, 后端名)

为什么不用 Breeze TTS：
  Breeze 要 2.4GB 模型 + 常驻服务（串行推理会 409 锁死），安装包近 2.8GB。
  Kokoro fp32 ONNX 与官方 PyTorch 输出 corr=0.947、时长完全一致，体积只有 1/7，
  且是纯库调用无常驻进程，装完即用。
"""
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request

# 本地 Kokoro 引擎安装位置（安装器写入的 ~/.miaochu/env.json）
HOME = os.path.expanduser("~")
ROOT = os.path.join(HOME, ".miaochu")
ENV_FILE = os.path.join(ROOT, "env.json")
VOICE_HOME = os.path.join(ROOT, "voice")

# ── 24 个人设音色（voices.py）接入 ──
try:
    from voices import VOICE_PERSONAS as _PERSONAS
    from voices import kokoro_voice as _kokoro_voice
    from voices import normalize as _normalize
except Exception:  # voices.py 缺失时保持旧逻辑可用
    _PERSONAS = {}
    _kokoro_voice = lambda k: k
    _normalize = lambda k: k

# 人设音色 → edge-tts 兜底映射（Kokoro 不可用时降级；按性别就近选）
_PERSONA_EDGE = {
    "friendly-woman": "zh-CN-XiaoxiaoNeural",
    "warm-hostess": "zh-CN-XiaoshuangNeural",
    "lively-girl": "zh-CN-XiaoyiNeural",
    "sassy-girl": "zh-CN-XiaoyiNeural",
    "elegant-woman": "zh-CN-XiaoxiaoNeural",
    "news-anchor-female": "zh-CN-XiaoxiaoNeural",
    "sweet-girl": "zh-CN-XiaoyiNeural",
    "mature-woman": "zh-CN-XiaoxiaoNeural",
    "storyteller-female": "zh-CN-XiaoshuangNeural",
    "double-energy": "zh-CN-XiaoyiNeural",
    "gentle-girl": "zh-CN-XiaoxiaoNeural",
    "bright-lady": "zh-CN-XiaoyiNeural",
    "steady-expert": "zh-CN-YunxiNeural",
    "magnetic-man": "zh-CN-YunjianNeural",
    "friendly-brother": "zh-CN-YunxiNeural",
    "news-anchor-male": "zh-CN-YunyangNeural",
    "energetic-guy": "zh-CN-YunxiNeural",
    "warm-brother": "zh-CN-YunxiNeural",
    "cool-guy": "zh-CN-YunxiNeural",
    "comedy-guy": "zh-CN-YunxiNeural",
    "narrator-man": "zh-CN-YunxiNeural",
    "young-startup": "zh-CN-YunxiNeural",
    "calm-mentor": "zh-CN-YunxiNeural",
    "gruff-uncle": "zh-CN-YunxiNeural",
}

EDGE_VOICES = {
    "亲切女声": "zh-CN-XiaoxiaoNeural",
    "温暖女声": "zh-CN-XiaoshuangNeural",
    "活泼女声": "zh-CN-XiaoyiNeural",
    "沉稳男声": "zh-CN-YunxiNeural",
    "磁性男声": "zh-CN-YunjianNeural",
    "新闻播报": "zh-CN-YunyangNeural",
}

# 人设音色的语速（标定实测，单位字/秒；缺失时用均值）
try:
    from voices_calibrated import VOICE_RATES as _RATES
except Exception:
    _RATES = {}


def voice_rate(voice_key, default=3.8):
    """取该音色的实测语速（字/秒）。"""
    try:
        from voices import voice_rate as _vr
        return _vr(voice_key, default)
    except Exception:
        return _RATES.get(voice_key, default)


# ── Kokoro 本地引擎 ──
_KOKORO = None


def _kokoro_engine():
    """加载本地 Kokoro 引擎模块。找不到就返回 None。"""
    global _KOKORO
    if _KOKORO is not None:
        return _KOKORO
    cands = []
    env_voice = ""
    if os.path.exists(ENV_FILE):
        try:
            with open(ENV_FILE, encoding="utf-8") as fh:
                env_voice = json.load(fh).get("voiceHome") or ""
        except Exception:
            pass
    if env_voice:
        cands.append(os.path.join(env_voice, "kokoro_tts.py"))
    cands.append(os.path.join(VOICE_HOME, "kokoro_tts.py"))
    cands.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "kokoro_tts.py"))
    for p in cands:
        if not os.path.exists(p):
            continue
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location("kokoro_tts_engine", p)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            _KOKORO = mod
            return mod
        except Exception:
            continue
    _KOKORO = False
    return None


def kokoro_alive():
    """本地 Kokoro 引擎是否可用（模型在不在）。"""
    eng = _kokoro_engine()
    if not eng:
        return False
    try:
        return bool(eng.available().get("ok"))
    except Exception:
        return False


def tts_kokoro(text, out_wav, voice_key):
    """调本地 Kokoro 引擎合成。"""
    eng = _kokoro_engine()
    if not eng:
        return False
    try:
        kid = _kokoro_voice(_normalize(voice_key))
        eng.synth(text, voice=kid, out_wav=out_wav)
        return os.path.exists(out_wav) and os.path.getsize(out_wav) > 1000
    except Exception as e:
        print("      ⚠ 本地配音失败：%s" % e)
        return False


def _ff():
    # 与 music/qc 共用 engine 的 ffmpeg 定位（包内 runtime/bin 优先），
    # 避免客户机 PATH 命中缺 DLL 的浏览器裸 exe。
    try:
        try:
            import engine
        except ImportError:
            from . import engine
        if engine.FF:
            return engine.FF
    except Exception:
        pass
    return shutil.which("ffmpeg") or shutil.which("ffmpeg.exe")


def tts_edge(text, out_wav, voice_key, rate="+0%"):
    """edge-tts：微软在线，免 key。
    若已在事件循环中（如从 async 上下文调用），用独立线程跑，避免嵌套循环。"""
    import asyncio

    import edge_tts

    voice = EDGE_VOICES.get(voice_key) or _PERSONA_EDGE.get(_normalize(voice_key)) \
        or "zh-CN-XiaoxiaoNeural"

    async def go():
        c = edge_tts.Communicate(text, voice, rate=rate)
        await c.save(out_wav)

    try:
        asyncio.get_running_loop()
        running = True
    except RuntimeError:
        running = False

    if running:
        import threading

        err = {}

        def worker():
            try:
                asyncio.run(go())
            except Exception as e:  # noqa: BLE001
                err["e"] = e

        t = threading.Thread(target=worker)
        t.start()
        t.join()
        if err:
            raise err["e"]
    else:
        asyncio.run(go())
    return os.path.exists(out_wav) and os.path.getsize(out_wav) > 500


def tts_sapi(text, out_wav):
    """Windows 内置 SAPI 兜底。"""
    import win32com.client  # pywin32，可能没有

    sapi = win32com.client.Dispatch("SAPI.SpVoice")
    stream = win32com.client.Dispatch("SAPI.SpFileStream")
    stream.Open(out_wav, 3, False)
    sapi.AudioOutputStream = stream
    sapi.Speak(text)
    stream.Close()
    return os.path.exists(out_wav)


def synth(text, out_wav, voice_key="friendly-woman", prefer=None):
    """统一入口：返回 (成功?, 后端名)。按可用性降级。"""
    order = [prefer] if prefer else []
    order += ["kokoro", "edge", "sapi"]

    for backend in order:
        try:
            if backend == "kokoro":
                if tts_kokoro(text, out_wav, voice_key):
                    return True, "kokoro"
            elif backend == "edge":
                if tts_edge(text, out_wav, voice_key):
                    return True, "edge-tts"
            elif backend == "sapi":
                if tts_sapi(text, out_wav):
                    return True, "sapi"
        except Exception:
            continue
    return False, "none"


def backends_status():
    """给用户看的后端可用性（用于首次环境自检报告）。"""
    st = {"kokoro": kokoro_alive(), "edge": False, "sapi": False}
    try:
        import edge_tts  # noqa: F401
        st["edge"] = True
    except Exception:
        pass
    try:
        import win32com.client  # noqa: F401
        st["sapi"] = True
    except Exception:
        pass
    return st


if __name__ == "__main__":
    txt = sys.argv[1] if len(sys.argv) > 1 else "这是一段配音测试。"
    vk = sys.argv[2] if len(sys.argv) > 2 else "friendly-woman"
    out = sys.argv[3] if len(sys.argv) > 3 else "tts_out.wav"
    print("后端可用：", backends_status())
    ok, how = synth(txt, out, vk)
    print("合成:", ok, how, os.path.getsize(out) if os.path.exists(out) else 0, "B")
