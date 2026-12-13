# -*- coding: utf-8 -*-
"""
秒出视频 · QC 闸
成片交付前的自动质检。不达标不许交付，返回明确判词 + 可执行的返工分类。

判据来自本机已验证的成片规范（橘猫系列 10 部、奇葩 9 条、怪谈 10 条实战沉淀）。
每条报告都带 kind（video/audio/subs/cover），返工引擎据此只重做失败的那一段。
"""
import json
import os
import re
import shutil
import subprocess
import tempfile

# 画幅：竖版 / 横版 / 方版。质检按目标画幅判分辨率，不是一刀切竖版。
ASPECTS = {"portrait": (1080, 1920), "landscape": (1920, 1080), "square": (1080, 1080)}
ASPECT_LABEL = {"portrait": "竖版", "landscape": "横版", "square": "方版"}
W, H = 1080, 1920
ASPECT = "portrait"


def set_aspect(key):
    """设置质检的目标画幅。"""
    global W, H, ASPECT
    k = str(key or "portrait").strip().lower()
    ASPECT = k if k in ASPECTS else "portrait"
    W, H = ASPECTS[ASPECT]
    return ASPECT


def _ff(name):
    # 包内 runtime/bin 优先（自包含套件，含 avcodec 等 DLL；老板 12-04 实锤：
    # 客户机 PATH 无 ffprobe 时会误取浏览器裸 exe 缺依赖 DLL）→ PATH → 兜底。
    here = os.path.dirname(os.path.abspath(__file__))
    for rel in ("../runtime/bin", "../../runtime/bin"):
        c = os.path.normpath(os.path.join(here, rel, name + ".exe"))
        if os.path.exists(c):
            return c
    p = shutil.which(name) or shutil.which(name + ".exe")
    if p:
        return p
    # imageio-ffmpeg 自带 ffmpeg（GPL 声明已随包），无 ffprobe 也能靠 ffmpeg -i 回退探测
    if name == "ffmpeg":
        try:
            import imageio_ffmpeg
            return imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            pass
    for r in [os.environ.get("FFMPEG_HOME") or "", "C:/ffmpeg/bin"]:
        c = os.path.join(r, name + ".exe")
        if os.path.exists(c):
            return c
    return None


FF = _ff("ffmpeg")
FP = _ff("ffprobe")


def probe(path):
    """取成片完整规格。优先 ffprobe -of json；无 ffprobe 时回退 ffmpeg -hide_banner -i 解析。"""
    if FP:
        try:
            out = subprocess.run(
                [FP, "-v", "error", "-show_streams", "-show_format", "-of", "json", path],
                capture_output=True)
            d = json.loads(out.stdout.decode("utf-8", "ignore"))
            v = next((s for s in d["streams"] if s["codec_type"] == "video"), None)
            a = next((s for s in d["streams"] if s["codec_type"] == "audio"), None)
            return d, v, a
        except Exception:
            pass  # 路径失效/执行失败都回落 ffmpeg 解析
    # 回退：ffmpeg -hide_banner -i 的输出里解析 Stream #0:0 Video: / Stream #0:1 Audio:
    try:
        out = subprocess.run([FF, "-hide_banner", "-i", path], capture_output=True)
        txt = out.stderr.decode("utf-8", "ignore")
    except Exception:
        return {"streams": [], "format": {}}, None, None
    d = {"streams": [], "format": {}}
    m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", txt)
    if m:
        d["format"]["duration"] = str(int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)))
    for line in txt.splitlines():
        line = line.strip()
        if "Video:" in line:
            seg = line.split("Video:", 1)[1]  # 流号 [0x1] 别被当成分辨率
            wm = re.search(r"(?<!\d)(\d{2,5})x(\d{2,5})(?!\d)", seg)
            v = {"codec_type": "video", "width": int(wm.group(1)) if wm else None,
                 "height": int(wm.group(2)) if wm else None,
                 "pix_fmt": (seg.split(",")[0].strip()
                             if "yuv420p" not in seg else "yuv420p")}
            d["streams"].append(v)
        elif "Audio:" in line:
            srm = re.search(r"(\d+)\s*Hz", line)
            ch = 2 if "stereo" in line else (1 if "mono" in line else None)
            d["streams"].append({"codec_type": "audio",
                                 "sample_rate": str(srm.group(1)) if srm else None,
                                 "channels": ch})
    v = next((s for s in d["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in d["streams"] if s["codec_type"] == "audio"), None)
    return d, v, a


def duration(path):
    d, v, a = probe(path)
    return float(d["format"]["duration"])


def _stderr(args):
    p = subprocess.run(args, capture_output=True)
    return p.stderr.decode("utf-8", "ignore")


def _add(rep, ok, kind, item, detail):
    rep.append({"ok": bool(ok), "kind": kind, "item": item, "detail": detail})


def check_video(path, expect_sec=None):
    """规格判据：分辨率/像素格式/色彩空间/音轨/时长/体积。"""
    rep = []
    d, v, a = probe(path)

    if not v:
        _add(rep, False, "video", "视频流", "无视频流")
        return False, rep
    w, h = v.get("width"), v.get("height")
    _add(rep, w == W and h == H, "video", "分辨率",
         "%sx%s（要求 %dx%d %s）" % (w, h, W, H, ASPECT_LABEL.get(ASPECT, "")))
    pix = v.get("pix_fmt")
    _add(rep, pix == "yuv420p", "video", "像素格式", "%s（要求 yuv420p，平台兼容）" % pix)
    cs = v.get("color_space")
    _add(rep, cs in ("bt709", None), "video", "色彩空间",
         "%s（平台线要求 bt709/limited）" % cs)
    _add(rep, a is not None, "audio", "音频流", "有" if a else "缺失")
    if a:
        sr = a.get("sample_rate")
        ch = a.get("channels")
        _add(rep, sr == "44100", "audio", "采样率", "%s（要求 44100）" % sr)
        _add(rep, ch == 2, "audio", "声道", "%s（要求立体声）" % ch)

    dur = float(d["format"]["duration"])
    if expect_sec:
        # 允许 ±15% 浮动（配音实际时长与标称时长有差）
        lo, hi = expect_sec * 0.85, expect_sec * 1.15
        _add(rep, lo <= dur <= hi, "video", "时长",
             "%.2fs（标称 %ds，允许 %.0f~%.0fs）" % (dur, expect_sec, lo, hi))
    else:
        _add(rep, dur > 3, "video", "时长", "%.2fs" % dur)

    size = os.path.getsize(path)
    _add(rep, size > 50 * 1024, "video", "体积", "%.2fMB" % (size / 1048576))
    return all(r["ok"] for r in rep), rep


def check_audio_loudness(path, target_i=-16, max_tp=-1.5):
    """响度闸：整体 I 与真峰值。I 既不能过响，也不能过轻。"""
    txt = _stderr([FF, "-hide_banner", "-i", path, "-af", "ebur128=peak=true",
                   "-f", "null", "-"])
    m = re.findall(r"I:\s*(-?[\d.]+)\s*LUFS", txt)
    tp = re.findall(r"Peak:\s*(-?[\d.]+)\s*dBFS", txt)
    if not m:
        # 测不出响度 = 无法证明达标，按不通过处理（修复此前 ok=False 却 return True 的假阳性）
        return False, [{"ok": False, "kind": "audio", "item": "响度", "detail": "未能测量"}]
    i_val = float(m[-1])
    tp_val = float(tp[-1]) if tp else None
    # 下限 -19：旧版只查上限，配音过轻（客户机回退到 SAPI 小音量）也能过闸
    ok = (target_i - 3) <= i_val <= (target_i + 3) and (
        tp_val is None or tp_val <= max_tp + 0.5)
    return ok, [{"ok": ok, "kind": "audio", "item": "响度",
                 "detail": "I=%.1f LUFS（目标 %.0f~%.0f），峰值=%s" % (
                     i_val, target_i - 3, target_i + 3,
                     ("%.1f dBFS" % tp_val) if tp_val is not None else "n/a")}]


def check_motion(path):
    """黑帧 / 静帧 / 静音：三条检测一次跑完（客户最直观的「卡住/黑屏/哑了」）。"""
    dur = duration(path)
    rep = []
    # 黑帧：连续 0.45s 以上纯黑即判失败（片尾留白是正常画面，不会全黑）
    txt = _stderr([FF, "-hide_banner", "-i", path, "-an",
                   "-vf", "blackdetect=d=0.45:pix_th=0.10", "-f", "null", "-"])
    blacks = [(float(a), float(b)) for a, b in
              re.findall(r"black_start:([\d.]+)\s+black_end:([\d.]+)", txt)]
    worst = max((b - a for a, b in blacks), default=0.0)
    _add(rep, not blacks, "video", "黑帧",
         "无" if not blacks else "%.1fs 黑段 %d 处" % (worst, len(blacks)))

    # 静帧：画面连续 2s 不动（运镜全程在动；片尾留白只有 1s，不会误报）
    txt = _stderr([FF, "-hide_banner", "-i", path, "-an",
                   "-vf", "freezedetect=n=-60dB:d=2.0", "-f", "null", "-"])
    fz = re.findall(r"freeze_duration:\s*([\d.]+)", txt)
    worst_fz = max((float(x) for x in fz), default=0.0)
    _add(rep, worst_fz < 2.0, "video", "静帧",
         "无" if worst_fz == 0 else "最长 %.1fs 画面不动" % worst_fz)

    # 静音：中间出现 >2.5s 无声即失败；片尾 1s 留白不算
    txt = _stderr([FF, "-hide_banner", "-i", path, "-vn",
                   "-af", "silencedetect=n=-45dB:d=2.5", "-f", "null", "-"])
    bad = []
    for a, d in re.findall(r"silence_start:\s*(-?[\d.]+)[\s\S]*?silence_duration:\s*([\d.]+)", txt):
        start, length = float(a), float(d)
        if start + length < dur - 1.6:      # 结尾留白豁免
            bad.append((start, length))
    _add(rep, not bad, "audio", "静音段",
         "无" if not bad else "%d 处超 2.5s 无声（首处 %.1fs 起）" % (len(bad), bad[0][0]))
    return all(r["ok"] for r in rep), rep


def check_cover(cover_png, min_avg=25, min_nz=40, max_white=35):
    """封面三指标闸（沿用本机实战判据：avg≥25、非零像素≥40%、过白≤35%）。

    paper（纸片）主题底色本来就浅，调用方可放宽 max_white。
    """
    from PIL import Image
    import numpy as np

    img = Image.open(cover_png).convert("L")
    a = np.asarray(img)
    avg = float(a.mean())
    nz = float((a > 10).mean() * 100)
    white = float((a > 235).mean() * 100)
    ok = avg >= min_avg and nz >= min_nz and white <= max_white
    return ok, [{"ok": ok, "kind": "cover", "item": "封面三指标",
                 "detail": "avg=%.1f(≥%d) 非零=%.1f%%(≥%d%%) 过白=%.1f%%(≤%d%%)" % (
                     avg, min_avg, nz, min_nz, white, max_white)}]


def _ass_items(work_dir):
    """读 subs.ass 的 (起, 止, 文本)；文件缺失返回 None。"""
    ass = os.path.join(work_dir, "subs.ass")
    if not os.path.exists(ass):
        return None
    out = []
    for line in open(ass, encoding="utf-8", errors="ignore"):
        if not line.startswith("Dialogue:"):
            continue
        parts = line.split(",", 9)
        if len(parts) < 10:
            continue
        try:
            out.append((_ass_t(parts[1]), _ass_t(parts[2]), parts[9].strip()))
        except Exception:
            continue
    return out


def _ass_t(s):
    h, m, sec = s.strip().split(":")
    return int(h) * 3600 + int(m) * 60 + float(sec)


def _grab(video, t, out_png):
    # 原生分辨率抽帧：缩到 270 宽会把细笔画平均掉（实测 0.40% 白像素缩完只剩 0.10%），
    # 字幕误判成"没烧"。3 张 PNG 的成本可以忽略。
    if video and os.path.exists(video):
        subprocess.run([FF, "-y", "-ss", "%.3f" % t, "-i", video,
                        "-frames:v", "1", out_png],
                       capture_output=True)
        if os.path.exists(out_png) and os.path.getsize(out_png) > 0:
            return out_png
    return None


def check_subs_burned(path, work_dir, ref_video=None, samples=3):
    """字幕是不是真的烧进画面了。

    旧版只核对 subs.ass 里有几行 Dialogue —— ass 写好了但 5.4 那步滤镜失败、
    或者 force_style 字体缺失被 libass 丢掉，旧版照样放行。
    现在拿「烧字幕前」的同刻画面（video.mp4 / mixed.mkv）和成片逐帧比：
    字幕区域像素差足够大，才算字真的画上去了。没有参照视频时退化为白字像素占比。
    """
    items = _ass_items(work_dir)
    if items is None:
        return False, [{"ok": False, "kind": "subs", "item": "字幕文件", "detail": "缺少 subs.ass"}]
    if not items:
        return False, [{"ok": False, "kind": "subs", "item": "字幕条数", "detail": "ass 内无字幕条目"}]
    rep = [{"ok": True, "kind": "subs", "item": "字幕条数", "detail": "%d 条" % len(items)}]

    # 取句长足够的几条，均匀抽样
    usable = [(a, b) for a, b, _ in items if b - a >= 0.6]
    if len(usable) < samples:
        usable = [(a, b) for a, b, _ in items]
    if not usable:
        return False, rep + [{"ok": False, "kind": "subs", "item": "字幕校验", "detail": "无可用时段"}]
    step = max(1, len(usable) // samples)
    picks = usable[::step][:samples]

    import numpy as np
    from PIL import Image

    tmp = tempfile.mkdtemp(prefix="wk_qc_")
    hits, detail = 0, []
    try:
        for i, (a, b) in enumerate(picks):
            t = (a + b) / 2.0
            cur = _grab(path, t, os.path.join(tmp, "c%d.png" % i))
            if not cur:
                continue
            arr = np.asarray(Image.open(cur).convert("L"), dtype=np.int16)
            # 判定用「逐行命中率峰值」而不是整块面积占比：
            # 字幕只占画面底部一两行，按整帧面积算会被空白稀释（实测真字幕 0.4%）。
            # 一行字在它所在的行上能占到该行宽度的 10~40%，编码噪声只占 0.x%。
            if ref_video:
                ref = _grab(ref_video, t, os.path.join(tmp, "r%d.png" % i))
                if ref:
                    rarr = np.asarray(Image.open(ref).convert("L"), dtype=np.int16)
                    if rarr.shape == arr.shape:
                        mask = np.abs(arr - rarr) > 24
                        peak = float(mask.sum(axis=1).max()) / arr.shape[1] * 100
                        detail.append("%.1fs差峰%.0f%%" % (t, peak))
                        if peak >= 4.0:
                            hits += 1
                        continue
            # 无参照：字幕白字（>225）逐行命中率峰值，且峰值行必须落在画面下半部
            mask = arr[:, :] > 225
            rows = mask.sum(axis=1)
            peak_row = int(rows.argmax())
            peak = float(rows[peak_row]) / arr.shape[1] * 100
            low = peak_row >= int(arr.shape[0] * 0.60)
            detail.append("%.1fs白峰%.0f%%%s" % (t, peak, "" if low else "(高位)"))
            if peak >= 3.0 and low:
                hits += 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    ok = hits >= max(1, min(2, len(picks)))
    return ok, rep + [{"ok": ok, "kind": "subs", "item": "字幕已烧录",
                       "detail": "命中 %d/%d 帧（%s）" % (hits, len(picks), "，".join(detail) or "抽帧失败")}]


def check_subs_in_place(path, work_dir, samples=3):
    """兼容旧签名：只判 ass 文件在位与条数（真烧录判定见 check_subs_burned）。"""
    items = _ass_items(work_dir)
    if items is None:
        return False, [{"ok": False, "kind": "subs", "item": "字幕文件", "detail": "缺少 subs.ass"}]
    if not items:
        return False, [{"ok": False, "kind": "subs", "item": "字幕条数", "detail": "ass 内无字幕条目"}]
    return True, [{"ok": True, "kind": "subs", "item": "字幕条数", "detail": "%d 条" % len(items)}]


def full_gate(mp4, work_dir, cover_png=None, expect_sec=None,
              subs_ref=None, cover_max_white=35):
    """总闸：任一不过即不交付。返回 (通过?, 汇总报告)。

    subs_ref = 烧字幕之前的同时间轴视频（graphic: video.mp4；avatar/pip: mixed.mkv），
    给了就能真正验证字幕已烧进画面。
    """
    reports = []
    ok1, r1 = check_video(mp4, expect_sec)
    reports += r1
    ok2, r2 = check_audio_loudness(mp4)
    reports += r2
    ok3, r3 = check_subs_burned(mp4, work_dir, ref_video=subs_ref)
    reports += r3
    ok5, r5 = check_motion(mp4)
    reports += r5
    if cover_png and os.path.exists(cover_png):
        ok4, r4 = check_cover(cover_png, max_white=cover_max_white)
        reports += r4
    else:
        ok4, r4 = True, []
        reports += r4
    passed = ok1 and ok2 and ok3 and ok4 and ok5
    return passed, reports


def fail_kinds(reports):
    """返工引擎用：失败项归类（video/audio/subs/cover）。"""
    return sorted({r.get("kind", "video") for r in reports if not r["ok"]})


def format_report(reports):
    lines = []
    for r in reports:
        lines.append("  %s %-10s %s" % ("✅" if r["ok"] else "❌", r["item"], r["detail"]))
    return "\n".join(lines)


if __name__ == "__main__":
    import sys

    mp4 = sys.argv[1]
    work = sys.argv[2] if len(sys.argv) > 2 else "."
    cover = sys.argv[3] if len(sys.argv) > 3 else None
    exp = float(sys.argv[4]) if len(sys.argv) > 4 else None
    ok, rep = full_gate(mp4, work, cover, exp)
    print("QC 结论：", "通过 ✅" if ok else "不通过 ❌")
    print(format_report(rep))
