# -*- coding: utf-8 -*-
"""动效音效（SFX）合成：纯 numpy 合成 7 种无版权音效，按句踩点生成整条音效轨。

来源：EVA Video Style（MIT）scripts/sfx.py 的合成器移植 + 自动踩点推导。
红线：音效 ≠ 音乐——这里只合成 whoosh/pop/click/impact/riser/ding/applause，
不碰曲库（配乐走 music.py，与本模块互不替代）。

用法（compose 内部）：
    cues = build_cues(marks, scenes_by_index)      # [(kind, t, gain, args), ...]
    sfx.render_stem(cues, total_secs, out_wav)     # -> 音效整条 PCM WAV
"""
import json
import os
import wave

import numpy as np

SR = 48000


def _env(n, a, d):
    """attack a 秒线性起、decay d 秒指数落的包络（长 n 采样）。"""
    e = np.ones(n, np.float32)
    na = max(1, int(a * SR))
    e[:na] = np.linspace(0, 1, na)
    e[na:] = np.exp(-np.arange(n - na) / (d * SR))
    return e


def _lp_sweep(x, f0, f1):
    """一阶低通扫频（f0→f1），做 whoosh 的"呼啸"质感。"""
    n = len(x)
    fc = np.geomspace(f0, f1, n)
    a = 1 - np.exp(-2 * np.pi * fc / SR)
    y = np.zeros(n, np.float32)
    s = 0.0
    for k in range(n):
        s += a[k] * (x[k] - s)
        y[k] = s
    return y


def whoosh(d=.32, f0=3500, f1=400):
    n = int(d * SR)
    y = _lp_sweep(rng.normal(0, 1, n).astype(np.float32), f0, f1)
    return y * np.sin(np.pi * np.linspace(0, 1, n)) ** 2 / (np.abs(y).max() + 1e-9)


def pop(f=900, d=.09):
    n = int(d * SR)
    t = np.arange(n) / SR
    fr = f * (1 + 1.4 * np.exp(-t * 60))
    return np.sin(2 * np.pi * np.cumsum(fr) / SR) * _env(n, .002, .025)


def click(d=.025):
    n = int(d * SR)
    return rng.normal(0, 1, n) * _env(n, .0004, .003)


def impact(d=.7):
    n = int(d * SR)
    t = np.arange(n) / SR
    fr = 48 + 110 * np.exp(-t * 22)
    return (np.sin(2 * np.pi * np.cumsum(fr) / SR) * _env(n, .002, .22)
            + rng.normal(0, 1, n) * _env(n, .001, .025) * .4)


def riser(d=.8):
    n = int(d * SR)
    t = np.arange(n) / SR
    tone = np.sin(2 * np.pi * np.cumsum(np.geomspace(250, 1300, n)) / SR) * .3
    return (tone + whoosh(d, 300, 7000) * .7) * np.linspace(0, 1, n) ** 2


def ding(f=1320, d=.6):
    n = int(d * SR)
    t = np.arange(n) / SR
    return (np.sin(2 * np.pi * f * t) + .4 * np.sin(2 * np.pi * f * 2.01 * t)) * _env(n, .002, .18)


def applause(d=1.5):
    n = int(d * SR)
    y = np.zeros(n, np.float32)
    for k in range(int(d * 55)):
        i = int(rng.random() * max(1, n - 2400))
        m = 1600 + int(rng.random() * 800)
        y[i:i + m] += (rng.normal(0, 1, m) * _env(m, .0005, .006)).astype(np.float32) * (.4 + .6 * rng.random())
    return y * np.minimum(1, np.linspace(0, 6, n)) * np.minimum(1, np.linspace(5, 0, n))


GEN = {"whoosh": whoosh, "pop": pop, "click": click, "impact": impact,
       "riser": riser, "ding": ding, "applause": applause}

# 固定种子：同一视频两次生成音效完全一致（与 Skia 种子同理，杜绝随机漂移）
rng = np.random.default_rng(21)


def render_stem(cues, dur, out_path):
    """cue 列表 → 整条音效 WAV。cues: [(kind, seconds, gain, args), ...]。

    单 cue 崩了不拖垮整条：跳过该 cue 继续其余（音效是点缀，不能让出片失败）。
    """
    total = int(SR * max(1.0, dur))
    out = np.zeros(total, np.float32)
    for c in cues:
        kind, t, g = c[0], c[1], c[2]
        args = c[3] if len(c) > 3 else {}
        fn = GEN.get(kind)
        if not fn or g <= 0:
            continue
        i = int(np.clip(t, 0, dur - .05) * SR)
        try:
            y = fn(**args).astype(np.float32)
        except Exception:
            continue
        m = min(len(y), total - i)
        if m <= 0:
            continue
        out[i:i + m] += y[:m] * float(g)
    peak = np.abs(out).max()
    if peak > 0.92:          # 防整体削波（多 cue 叠加时可能超 1.0）
        out *= 0.92 / peak
    pcm = (np.clip(out, -1, 1) * 32767).astype(np.int16)
    with wave.open(out_path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    return out_path


# ── 自动踩点推导 ──────────────────────────────────────────────────────
# 原则：每句至多 2 个 cue，全程密度克制（音效是佐料不是主菜）。
#   句首 whoosh        —— 轻扫提示"新一句"（分段感，EVA 每切必有的_signature）
#   开始句 riser→impact —— 开场冲击
#   stat/odometer 句   —— 句首 impact + 每句一个 ding（数字落定）
#   flash/stamp 句     —— 句首 impact（重）
#   结束句             —— applause 收尾（若前 3s 留白够）
_IMPACT_LAYOUTS = ("stat", "odometer", "flash", "stamp", "big", "confetti")
_FAST_LAYOUTS = ("typing", "confetti")


def build_cues(marks, scenes_by_index, lite=False):
    """从句时间轴 + 版式推导踩点。marks 须带 start/end；版式缺省按普通句处理。

    lite=True（数字人/画中画等真实视频模式）：开场不蓄力 riser（低频冲击压在人像
    说话开头很突兀），只留轻 impact；全程密度同样克制。
    """
    cues = []
    if not marks:
        return cues
    total_end = marks[-1].get("end") or marks[-1].get("start", 0)
    for i, m in enumerate(marks):
        t0 = float(m.get("start") or 0.0)
        lay = ""
        sc = scenes_by_index.get(m["index"]) if isinstance(scenes_by_index, dict) else None
        if sc:
            lay = str(sc.get("layout") or "").strip().lower()
        # 句首轻扫（开场除外——开场用 riser，人声未入时先蓄力）
        if i == 0:
            if not lite:
                cues.append(["riser", max(0.0, t0 - 0.55), 0.5])
            cues.append(["impact", t0 + 0.02, 0.55 if lite else 0.8])
        else:
            cues.append(["whoosh", t0 - 0.12, 0.45])
            if lay in _IMPACT_LAYOUTS:
                cues.append(["impact", t0 + 0.02, 0.7])
        # 数字/数据句：数字落定叮一声（句首后 0.5s，避开 impact）
        if lay in ("stat", "odometer"):
            cues.append(["ding", t0 + 0.5, 0.35])
        elif lay in _FAST_LAYOUTS:
            cues.append(["pop", t0 + 0.25, 0.4])
    # 收尾掌声：压在末句结束点上（后续 1.5s 淡出正好铺在片尾留白里）
    cues.append(["applause", max(0.0, float(total_end) - 0.2), 0.28, {"d": 1.5}])
    return cues


def build_stem(marks, scenes_by_index, total_secs, work, name="sfx.wav", lite=False):
    """一步到位：踩点 + 合成 → <work>/<name>。失败返回 ""（不拖垮出片）。"""
    out = os.path.join(work, name)
    try:
        render_stem(build_cues(marks, scenes_by_index, lite=lite), total_secs, out)
        return out
    except Exception:
        return ""


if __name__ == "__main__":
    import sys
    ms = json.load(open(sys.argv[1], encoding="utf-8")) if len(sys.argv) > 3 else []
    render_stem(ms or [["whoosh", 0.2, .5], ["impact", 0.6, .8], ["ding", 1.2, .4],
                       ["applause", float(sys.argv[2]) - 1.8, .3]],
                float(sys.argv[2]), sys.argv[3])
    print("sfx ok:", sys.argv[3])
