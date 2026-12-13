# -*- coding: utf-8 -*-
"""
秒出视频 · 本地配音引擎（Kokoro-82M 中文 ONNX）——工作台打包版
------------------------------------------------------------------
与 ~/.miaochu/voice/kokoro_tts.py 的唯一差别：资源路径双解析。
  1) 包内（安装器布局）：miaochu_engine/model/kokoro.onnx + miaochu_engine/voices/
  2) 开发机回退：~/.miaochu/voice/{model,voices}/（不拷 324MB 模型）

运行时依赖：onnxruntime, numpy, misaki[zh]（pypinyin/pypinyin_dict/jieba/cn2an）
许可：Kokoro-82M 为 Apache-2.0，可随商业安装包分发。
"""
import json
import os
import wave

import numpy as np
import onnxruntime as ort

HERE = os.path.dirname(os.path.abspath(__file__))
_FALLBACK = os.path.join(os.path.expanduser("~"), ".miaochu", "voice")


def _res(*parts):
    """资源双路径：包内优先，开发机回退 ~/.miaochu/voice。"""
    a = os.path.join(HERE, *parts)
    if os.path.exists(a):
        return a
    return os.path.join(_FALLBACK, *parts)


MODEL_PATH = _res("model", "kokoro.onnx")
CONFIG_PATH = _res("model", "config.json")
VOICE_DIR = _res("voices") if os.path.isdir(_res("voices")) else os.path.join(HERE, "voices")
SR = 24000

_VOCAB = None
_SESSION = None
_G2P = None
_VOICE_CACHE = {}


# ────────────────────────────── 基础加载 ──────────────────────────────

def _vocab():
    global _VOCAB
    if _VOCAB is None:
        with open(CONFIG_PATH, encoding="utf-8") as fh:
            _VOCAB = json.load(fh)["vocab"]
    return _VOCAB


def _session():
    """ONNX 推理会话。首次调用要加载 340MB 模型，约 3~5 秒。"""
    global _SESSION
    if _SESSION is None:
        so = ort.SessionOptions()
        so.log_severity_level = 3          # 关掉 constant_folding 刷屏
        so.intra_op_num_threads = max(1, (os.cpu_count() or 4) - 1)
        _SESSION = ort.InferenceSession(MODEL_PATH, so, providers=["CPUExecutionProvider"])
    return _SESSION


def _g2p():
    """中文 G2P：文本 → 注音符号音素串。"""
    global _G2P
    if _G2P is None:
        from misaki import zh
        _G2P = zh.ZHG2P(version="1.1")
    return _G2P


def _voice(name):
    """取音色的 510×256 向量（.npy 缓存）。"""
    if name in _VOICE_CACHE:
        return _VOICE_CACHE[name]
    p = os.path.join(VOICE_DIR, name + ".npy")
    if not os.path.exists(p):
        raise FileNotFoundError("音色不存在：%s" % name)
    arr = np.load(p).astype(np.float32)
    _VOICE_CACHE[name] = arr
    return arr


def list_voices():
    """列出全部可用音色 id。"""
    if not os.path.isdir(VOICE_DIR):
        return []
    return sorted(f[:-4] for f in os.listdir(VOICE_DIR) if f.endswith(".npy"))


# ────────────────────────────── 合成 ──────────────────────────────

def synth(text, voice="zf_001", speed=1.0, out_wav=None):
    """合成一段中文语音。

    Args:
        text:    要念的文本
        voice:   音色 id（见 list_voices）
        speed:   语速，1.0 为原速
        out_wav: 输出路径；给了就写 wav 并返回它，否则返回 float32 数组

    Returns:
        写出时返回 out_wav 路径，否则返回 np.float32 波形
    """
    text = (text or "").strip()
    if not text:
        raise ValueError("文本为空")

    ps, _ = _g2p()(text)
    if not ps:
        raise ValueError("文本转音素失败：%r" % text)

    vocab = _vocab()
    ids = [vocab.get(c) for c in ps]
    ids = [i for i in ids if i is not None]
    if not ids:
        raise ValueError("文本里没有可发音的字：%r" % text)
    # 模型有 510 token 上限
    if len(ids) + 2 > 510:
        raise ValueError("单段超过 510 音素（%d），请分句" % len(ids))

    # 音色向量取第 len(ps)-1 行（与官方 kokoro 一致）
    v = _voice(voice)
    row = v[min(len(ps) - 1, v.shape[0] - 1)]

    out = _session().run(
        None,
        {
            "input_ids": np.array([[0] + ids + [0]], dtype=np.int64),
            "style": row.astype(np.float32).reshape(1, 256),
            "speed": np.array([float(speed)], dtype=np.float32),
        },
    )
    wav = np.asarray(out[0]).ravel().astype(np.float32)

    if out_wav:
        write_wav(out_wav, wav, SR)
        return out_wav
    return wav


def write_wav(path, wav, sr=SR):
    """用标准库写 16bit PCM 单声道 wav（不依赖 soundfile）。"""
    pcm = np.clip(wav, -1.0, 1.0)
    pcm = (pcm * 32767.0).astype("<i2")
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return path


def synth_batch(lines, voice="zf_001", speed=1.0, out_dir=None, prefix="line"):
    """批量合成。返回 [(文本, wav路径, 时长秒), ...]。"""
    res = []
    os.makedirs(out_dir or ".", exist_ok=True)
    for i, line in enumerate(lines):
        out = os.path.join(out_dir or ".", "%s_%03d.wav" % (prefix, i))
        synth(line, voice=voice, speed=speed, out_wav=out)
        res.append((line, out, wav_duration(out)))
    return res


def wav_duration(path):
    with wave.open(path, "rb") as wf:
        return wf.getnframes() / float(wf.getframerate())


def measure_rate(text, voice="zf_001", speed=1.0):
    """实测该音色念这段文字的语速（字/秒），用于成片时长预估。"""
    w = synth(text, voice=voice, speed=speed)
    dur = len(w) / float(SR)
    return round(len(text) / dur, 2) if dur > 0 else 0.0


def available_light():
    """轻量探活：只看模型/配置/音色文件在不在，不做任何合成。

    worker.rs 每次拉起 worker 都要打 /api/health；available() 会真跑一次
    Kokoro 合成（冷启动几十秒），会把握手从毫秒拖到半分钟，必须分开。
    """
    st = {
        "model": os.path.exists(MODEL_PATH),
        "config": os.path.exists(CONFIG_PATH),
        "voices": len(list_voices()),
    }
    st["ok"] = bool(st["model"] and st["config"] and st["voices"])
    st["msg"] = "环境就绪" if st["ok"] else "模型或音色缺失"
    return st


def available():
    """完整自检：模型在不在、音色几个、能不能合成（真跑一次，慢）。"""
    st = {
        "model": os.path.exists(MODEL_PATH),
        "config": os.path.exists(CONFIG_PATH),
        "voices": len(list_voices()),
        "ok": False,
        "msg": "",
    }
    if not (st["model"] and st["config"]):
        st["msg"] = "模型文件缺失，请重新运行安装器"
        return st
    if st["voices"] == 0:
        st["msg"] = "没有可用音色"
        return st
    try:
        w = synth("你好，这是一次环境自检。", voice=list_voices()[0])
        st["ok"] = len(w) > 1000
        st["msg"] = "正常" if st["ok"] else "合成结果异常"
    except Exception as e:
        st["msg"] = "合成失败：%s" % e
    return st


if __name__ == "__main__":
    import sys

    txt = sys.argv[1] if len(sys.argv) > 1 else "这是一段配音测试。"
    vk = sys.argv[2] if len(sys.argv) > 2 else (list_voices() or ["zf_001"])[0]
    out = sys.argv[3] if len(sys.argv) > 3 else "tts_out.wav"
    print("环境自检：", available())
    synth(txt, voice=vk, out_wav=out)
    print("输出：%s  时长 %.2fs  语速 %.2f 字/秒"
          % (out, wav_duration(out), measure_rate(txt, vk)))
