# -*- coding: utf-8 -*-
"""
秒出视频 · 出片引擎 v1
纯大模型驱动（不调用任何视频生成大模型、不消耗视频积分、不需生图软件）
输入：一份 JSON 剧本  ->  输出：竖版 mp4 成片（含配音/自制BGM/硬字幕/封面）

依赖：ffmpeg + Python(edge-tts, numpy, Pillow)
首次使用由 setup 脚本自动安装/下载，用户无感。
"""
import asyncio
import json
import os
import shutil
import subprocess
import sys

def _find_ff(name):
    """定位 ffmpeg/ffprobe：包内 runtime/bin 优先（自包含套件，老板 12-04 实锤：
    客户机 PATH 无 ffprobe 时曾误取 QQBrowser 裸 exe 缺 avcodec DLL）→ PATH → 常见位置。"""
    here = os.path.dirname(os.path.abspath(__file__))
    for rel in ("../runtime/bin", "../../runtime/bin"):
        c = os.path.normpath(os.path.join(here, rel, name + ".exe"))
        if os.path.exists(c):
            return c
    p = shutil.which(name) or shutil.which(name + ".exe")
    if p:
        return p
    roots = [
        os.environ.get("FFMPEG_HOME") or "",
        "C:/ffmpeg/bin", "C:/Program Files/ffmpeg/bin",
        "C:/ProgramData/chocolatey/bin",
        os.path.expanduser("~/.zcode/tools"), os.path.expanduser("~/.ffmpeg/bin"),
    ]
    for r in roots:
        cand = os.path.join(r, name + ".exe")
        if os.path.exists(cand):
            return cand
    # 工作台安装包兜底：imageio_ffmpeg 自带的二进制（pip 装即有，无需 PATH）
    if name == "ffmpeg":
        try:
            import imageio_ffmpeg
            return imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            pass
    return None


FF = _find_ff("ffmpeg")
FP = _find_ff("ffprobe")
W, H = 1080, 1920
# 画幅：竖版 / 横版 / 方版（用户可选）
ASPECTS = {"portrait": (1080, 1920), "landscape": (1920, 1080), "square": (1080, 1080)}
ASPECT_ALIAS = {
    "竖版": "portrait", "竖屏": "portrait", "vertical": "portrait", "9:16": "portrait",
    "横版": "landscape", "横屏": "landscape", "horizontal": "landscape", "16:9": "landscape",
    "方版": "square", "方形": "square", "square": "square", "1:1": "square",
}
ASPECT = "portrait"


def set_aspect(key):
    """切换全局画幅。返回规范名。"""
    global W, H, ASPECT
    k = str(key or "portrait").strip().lower()
    ASPECT = ASPECT_ALIAS.get(k, k if k in ASPECTS else "portrait")
    W, H = ASPECTS[ASPECT]
    return ASPECT
FPS = 30


def run(cmd, **kw):
    p = subprocess.run(cmd, capture_output=True, **kw)
    if p.returncode != 0:
        raise RuntimeError(
            "命令失败: %s\n%s" % (" ".join(map(str, cmd)), p.stderr.decode("utf-8", "ignore")[-2000:])
        )
    return p.stdout


def probe_duration(path):
    if FP:
        out = run([FP, "-v", "error", "-show_entries", "format=duration",
                   "-of", "csv=p=0", path]).decode().strip()
        return float(out)
    # 工作台安装包兜底：imageio_ffmpeg 只带 ffmpeg 不带 ffprobe，从 -i 输出里抠 Duration
    import re
    p = subprocess.run([FF, "-hide_banner", "-i", path], capture_output=True)
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)",
                  p.stderr.decode("utf-8", "ignore"))
    if not m:
        raise RuntimeError("无法探测时长（缺 ffprobe 且解析失败）：%s" % path)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


# ── 1. 配音：逐句 TTS，拿到每句真实时长（字幕时间轴的唯一真相源）──
async def tts_all(scenes, work, voice="zh-CN-XiaoxiaoNeural", rate="+0%"):
    """走多后端配音适配器（breeze 本机服务 → edge-tts → 系统 SAPI）。
    保持 async 签名，内部已用独立线程避免嵌套事件循环。"""
    import tts as ttsmod

    voice_key = voice
    for k, v in (ttsmod.EDGE_VOICES.items()):
        if v == voice:
            voice_key = k
            break
    os.makedirs(work, exist_ok=True)
    marks = []
    cursor = 0.0
    used = None
    for i, sc in enumerate(scenes):
        # v3：speak=纠偏后的读音文本（只影响配音），say=原文（字幕/封面保持正确字形）
        say = (sc.get("say") or sc.get("text") or "").strip()
        speak = (sc.get("speak") or say).strip()
        if not speak:
            continue
        wav = os.path.join(work, "tts_%03d.wav" % i)
        ok, how = ttsmod.synth(speak, wav, voice_key)
        if not ok:
            raise RuntimeError("第 %d 句配音失败：所有后端都不可用" % i)
        used = used or how
        dur = probe_duration(wav)
        marks.append({
            "index": i,
            # text 必须是原文：build_ass 用它烧字幕。此前这里塞的是纠偏后文本，
            # 导致本地回退配音时字幕出现「虫庆」「歪fai」等错字。
            "text": say or speak,
            "speak": speak,
            "audio": wav,
            "start": round(cursor, 3),
            "end": round(cursor + dur, 3),
            "duration": round(dur, 3),
        })
        cursor += dur
    if marks:
        marks[-1]["backend"] = used
    return marks


# ── 2. 画面：纯色/渐变卡 + 文字排版（不生图、不耗积分）──
def build_frames(scene, mark, work, style="grad", total=1, seed=7):
    """为一句台词生成一张电影级画面帧（1080×1920）。

    画面来源两条路：
      1) 用户自备图（scene.bgImage / --images 传入）→ 裁切铺满 + 去饱和 + 压暗 + 暗角，
         保证白字可读，同时保留"这是用户自己的素材"的实感
      2) 没有 → 程序化生成（8 套主题：极光/霓虹/沙丘/海洋/棱镜/炭火/动态PPT/纸片动画）

    渲染走 Skia（Chrome 同源渲染引擎），矢量级抗锯齿，比 PIL 干净一个档次。
    """
    import visual

    visual.set_canvas(ASPECT)
    theme = visual.theme_for(style, scene.get("index", 0), total)
    bg_image = scene.get("bgImage")
    if bg_image and not os.path.exists(bg_image):
        bg_image = None

    img = visual.render(scene, style=theme,
                        seed=seed + scene.get("index", 0) * 31,
                        idx=scene.get("index", 0), total=total,
                        bg_image=bg_image)
    out = os.path.join(work, "frame_%03d.png" % scene["index"])
    visual.save_png(img, out)
    return out


def build_cover(scenes_by_index, first_mark, work, out, title_override="",
                template="", sign="", bg_image=""):
    """封面：取第一帧的视觉主题，另存为封面图。

    title_override = 用户/AI 填的「封面大字」，非空时替换场景标题——
    支持 3 行 × 每行 24 字（用 \n 或 | 分行），统一走 hero 大字版式。
    WP18：template 选 8 套封面模板之一；sign 为封面署名；bg_image 为用户上传底图。
    """
    import visual
    try:
        import covertpl
    except Exception:
        covertpl = None

    visual.set_canvas(ASPECT)
    sc = dict(scenes_by_index.get(first_mark["index"]) or {})
    if title_override:
        raw = str(title_override).strip()
        # WP18：显式换行 / | 分隔符都当作 3 行封面标题；每行由 visual 再按 24 字收窄。
        lines = [x.strip() for x in __import__("re").split(r"[|\n｜]", raw) if x.strip()]
        sc["title"] = "\n".join(lines[:3])[:72]
        sc["layout"] = "hero"
        sub = str(sc.get("sub") or "").strip()
        if not sub or any(x and x in sub for x in lines) or any(x and sub in x for x in lines):
            sc["sub"] = ""
    tpl_style = covertpl.style_for(template) if covertpl else ""
    if tpl_style:
        sc["style"] = tpl_style
    bg = str(bg_image or sc.get("bgImage") or "")
    if bg:
        sc["bgImage"] = bg
    theme = visual.theme_for(sc.get("style"), 0, 1)
    img = visual.render(sc, style=theme, seed=991, idx=0, total=1,
                        bg_image=sc.get("bgImage"),
                        cover=True, cover_sign=sign, cover_per_line=24)
    # 封面要过 QC 三指标（avg≥25 / 非零≥40% / 过白≤35%）。
    # 暗色电影主题配短大字时 avg 常只有 20 出头；用 gamma 抬暗部（比线性提亮
    # 更不容易把白字推过 235），逐档试到 28 留余量，仍不过就原样交由返工引擎。
    try:
        import io
        from PIL import Image, ImageStat
        data = img.encodeToData()
        pil = Image.open(io.BytesIO(bytes(data))).convert("RGB")
        if ImageStat.Stat(pil.convert("L")).mean[0] < 28.0:
            for gamma in (0.90, 0.82, 0.74, 0.66, 0.58):
                lut = [min(255, int(255.0 * ((i / 255.0) ** gamma))) for i in range(256)]
                cand = pil.point(lut * 3)
                if ImageStat.Stat(cand.convert("L")).mean[0] >= 28.0:
                    pil = cand
                    break
            pil.save(out)
            return out
    except Exception:
        pass
    visual.save_png(img, out)
    return out


# ── 3. 字幕：ASS，时间轴严格贴配音起点 ──
def _prepare_images(scenes, work, args):
    """场景写了 imagePrompt 时，用用户自己的生图 API 生成底图。
    失败或未配置就跳过——画面回落到本地文字版式，不影响出片。"""
    need = [sc for sc in scenes if sc.get("imagePrompt")]
    if not need:
        return
    try:
        import imageapi
    except Exception:
        return
    provider = getattr(args, "image_provider", None) or os.environ.get("MIAOCHU_IMAGE_PROVIDER")
    model = getattr(args, "image_model", None) or os.environ.get("MIAOCHU_IMAGE_MODEL")
    print("[0/4] 生成配图（用户自备 API）… %d 张" % len(need))
    for sc in need:
        out = os.path.join(work, "bg_%03d.png" % sc["index"])
        ok, info = imageapi.generate_image(
            sc["imagePrompt"], out, provider=provider, model=model)
        if ok:
            sc["bgImage"] = out
            print("      ✅ 第 %d 张配图已生成" % (sc["index"] + 1))
        else:
            print("      ⚠ 第 %d 张配图失败（%s），该句改用文字版式"
                  % (sc["index"] + 1, info.get("error")))


def attach_user_images(scenes, args):
    """把用户提供的图片接到场景上（就近分配，循环使用）。

    供图路径三选一（优先级从高到低）：
      1) --images "a.jpg,b.png"        命令行直接给
      2) 剧本里 images: ["a.jpg", ...]   剧本自带
      3) 剧本里 scenes[i].bgImage        单句指定
    给了图就按"就近配对"接上去：第 1 张图配第 1 句，第 2 张配第 2 句……
    图多于一句时循环使用；图少于一句时前面的图会被复用。
    """
    paths = []
    cli = getattr(args, "images", None)
    if cli:
        paths = [p.strip() for p in str(cli).replace("；", ",").split(",") if p.strip()]
    else:
        data = getattr(args, "_script_data", None) or {}
        paths = [str(p).strip() for p in (data.get("images") or []) if str(p).strip()]

    exist = []
    for p in paths:
        ap = os.path.abspath(os.path.expanduser(p))
        if os.path.exists(ap):
            exist.append(ap)
        else:
            print("      ⚠ 找不到图片：%s（跳过）" % p)
    if not exist:
        return 0

    # 单句已指定的 bgImage 优先，不覆盖
    filled = 0
    for i, sc in enumerate(scenes):
        if sc.get("bgImage") and os.path.exists(str(sc["bgImage"])):
            continue
        p = exist[i % len(exist)]
        sc["bgImage"] = p
        filled += 1
    print("[供图] 已接入 %d 张用户图片 → %d 个画面（%s）" % (
        len(exist), filled, "、".join(os.path.basename(p) for p in exist[:6])))
    return filled


def build_ass(marks, path, fancy_words="", fancy_style="金亮", lang="zh"):
    from subs import build as build_ass

    items = []
    for m in marks:
        items.append({"text": m["text"], "start": m["start"], "end": m["end"],
                      "style": "Body", "text_en": m.get("text_en", "")})
    return build_ass(items, path, ASPECT, fancy_words=fancy_words,
                     fancy_style=fancy_style, lang=lang)


# ── 3. 自制音乐：优先 XSXB-Band 真实录音曲库，回落纯代码合成 ──
def build_music(work, seconds, style="专业", energy="标准", custom_bgm="", track=""):
    from music import make_bgm

    path, how, title = make_bgm(work, seconds, style, energy=energy,
                                custom_path=custom_bgm, track=track)
    print("      配乐：%s（%s）" % (title, how))
    return path


# ── 5. 合成：画面 + 配音 + BGM + 字幕 → mp4 ──
TRANSITIONS = ("fade", "smoothup", "fade", "slideleft")   # 转场循环，fade 占一半保持高级感
XF = 0.32            # 交叉淡化时长（秒）；相邻句子的画面叠加这么多
TAIL_PAD = 1.0       # 片尾留白：最后一帧多停 1 秒，不掐尾
KENBURNS_SCALE = 2   # 先放大再 zoompan，把 1px 整数取整抖动压下去


def _cam_vf(move, frames, w, h, fps, hi=1.09, brightness=0.01):
    """Ken Burns 运镜滤镜。frames = 本片段总帧数（= 时长×fps）。

    关键：不再用 -loop 1 + zoompan d=N。那样每个输入帧都会吐 N 帧，
    `on`（输出帧计数）在 1 秒内就撞上上限，画面推到位后全程死住
    （旧版「推 2.2 秒就冻住」的根因）。现在单张静帧 + d=frames，
    `on` 正好扫 0..frames-1，运镜匀速铺满整句。
    """
    n = max(2, int(frames))
    cx, cy = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    if move == "pull":
        z = "max(%.4f-%.4f*on/%d,1.0)" % (hi, hi - 1.0, n)
        x, y = cx, cy
    elif move == "pan":
        z = "%.4f" % (hi - 0.01)
        x = "min((iw-iw/zoom)*on/%d,iw-iw/zoom)" % n
        y = cy
    elif move == "pan_up":
        z = "%.4f" % (hi - 0.01)
        x = cx
        y = "max((ih-ih/zoom)*(1-on/%d),0)" % n
    else:  # push
        z = "min(1.0+%.4f*on/%d,%.4f)" % (hi - 1.0, n, hi)
        x, y = cx, cy
    return ("scale=%d:%d:flags=lanczos,"
            "zoompan=z='%s':x='%s':y='%s':d=%d:s=%dx%d:fps=%d,"
            "eq=contrast=1.06:saturation=1.08:brightness=%.3f,"
            "unsharp=5:5:0.6:5:5:0.0,"
            "vignette=PI/4.6,"
            "noise=alls=3:allf=t+u,"
            "format=yuv420p" % (w * KENBURNS_SCALE, h * KENBURNS_SCALE,
                                z, x, y, n, w, h, fps, brightness))


def _aigc_meta_args():
    """WP20 AIGC 隐式标识（合规必做）：写进成片容器 metadata。

    comment=AI-generated + aigc=1，ffprobe 能读到。**无条件写入、不提供任何
    关闭/清除入口**（可见的开场水印可关，这个隐式标识永远在）。
    注：aigc 是自定义 key，MP4 muxer 默认丢弃非标准 tag —— 调用方的 -movflags
    须带 +use_metadata_tags 才落盘（见 _normalize_loudness 的 AIGC_MOVFLAGS）。
    """
    return ["-metadata", "comment=AI-generated", "-metadata", "aigc=1"]


# 成品 mp4 的 movflags：faststart（流式播放）+ use_metadata_tags（让 aigc 自定义 tag 落盘）。
AIGC_MOVFLAGS = "+faststart+use_metadata_tags"


def _aigc_open_filter(work, secs=2.5):
    """WP20 AIGC 开场水印滤镜：「AI辅助生成」字样显示在成片开头 secs 秒。

    返回形如 ",drawtext=..." 的片段（直接拼进 -vf 链），字体随包优先。
    调用方按设置决定要不要拼（默认拼）；隐式 metadata 不受此开关影响。
    """
    cands = [
        os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "..", "assets", "fonts", "DouyinMeihao.ttf"),
        "C:/Windows/Fonts/msyh.ttc",
    ]
    fontfile = ""
    for p in cands:
        if os.path.exists(p):
            fontfile = p.replace("\\", "/").replace(":", "\\:")
            break
    if not fontfile:
        return ""  # 无中文字体时宁可不显示可见水印，隐式标识仍在
    return (",drawtext=fontfile='%s':text=AI辅助生成:fontsize=34:fontcolor=white@0.82:"
            "box=1:boxcolor=black@0.32:boxborderw=12:x=(w-tw)/2:y=64:"
            "enable='between(t,0,%.2f)'" % (fontfile, secs))


def _sub_vf(work, badge=""):
    """字幕烧录滤镜（相对文件名，配合 cwd=work）。

    force_style 的字体名与 fontsdir 由 subs 决定：系统缺中文字体时自动切随包
    DouyinSans 并把 ttf 复制进 work/fonts，libass 才找得到，不会把中文变方框。
    """
    import subs as subsmod
    return ("subtitles=subs.ass%s:force_style='FontName=%s'%s"
            % (subsmod.fontsdir_for(work), subsmod.FONT_NAME, badge))


def xfade_concat(clips, durs, out, xf=XF):
    """把按时长切好的片段用交叉转场接成一条。

    clips[i] 的实际片长必须是 durs[i] + 余量（中间段 xf、末段 TAIL_PAD），
    这样第 i 刀在 offset=sum(durs[:i]) 处交叉时正好吃掉余量，音画不错位。
    """
    if not clips:
        raise ValueError("没有可拼接的片段")
    if len(clips) == 1:
        run([FF, "-y", "-i", clips[0], "-c", "copy", out])
        return out
    cmd = [FF, "-y"]
    for c in clips:
        cmd += ["-i", c]
    parts = ["[%d:v]setpts=PTS-STARTPTS,format=yuv420p[v%d]" % (i, i)
             for i in range(len(clips))]
    prev, t = "v0", 0.0
    for i in range(1, len(clips)):
        t += durs[i - 1]
        nxt = "x%d" % i
        parts.append("[%s][v%d]xfade=transition=%s:duration=%.3f:offset=%.3f[%s]"
                     % (prev, i, TRANSITIONS[i % len(TRANSITIONS)], xf, t, nxt))
        prev = nxt
    cmd += ["-filter_complex", ";".join(parts), "-map", "[%s]" % prev,
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-preset", "veryfast", "-crf", "17", "-r", str(FPS),
            "-colorspace", "bt709", "-color_primaries", "bt709",
            "-color_trc", "bt709", out]
    run(cmd)
    return out


def render_clip(png, d, out, move_phase, extra, brightness=0.01, crf="19"):
    """静帧 → 一句的运镜片段（片长 = d + extra）。compose 与精剪 recut 共用。

    extra 规则（见 xfade_concat）：中间句给 XF 转场余量，末句给 TAIL_PAD 留白。
    move_phase 用「在新时间轴里的位置」而非原句序，删句后运镜轮换依旧不打架。
    """
    frames = int(round((d + extra) * FPS))
    move = ("push", "pull", "pan", "pan_up")[move_phase % 4]
    run([FF, "-y", "-i", png,
         "-vf", _cam_vf(move, frames, W, H, FPS, brightness=brightness),
         "-frames:v", str(frames),
         "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-preset", "veryfast", "-crf", crf,
         "-colorspace", "bt709", "-color_primaries", "bt709",
         "-color_trc", "bt709",
         "-color_range", "tv", out])
    return out


def blurfill_fc(fps=True):
    """模糊铺底滤镜链（实景混剪专用，输出标签 [v]）：同画面放大裁满+强模糊当背景，
    原画面居中叠上。横版素材进竖版不产生黑边（黑边会判死封面 QC、看着也业余），
    背景一直在动还顺带防静帧误报。render_video_clip / 封面取帧共用。"""
    head = "[0:v]fps=%d,format=yuv420p,split[bg][fg];" % FPS if fps \
        else "[0:v]format=yuv420p,split[bg][fg];"
    return (head +
            "[bg]scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,"
            "gblur=sigma=22,eq=brightness=-0.06[bgb];"
            "[fg]scale=%d:%d:force_original_aspect_ratio=decrease[fgs];"
            "[bgb][fgs]overlay=(W-w)/2:(H-h)/2,setsar=1,format=yuv420p[v]"
            % (W, H, W, H, W, H))


def render_video_clip(src, ss, d, out, extra, crf="19"):
    """实景混剪：从用户视频 src 的 ss 秒处切 d+extra 秒，归一到目标画幅。

    与 render_clip 对齐：产物必须是「正好 d+extra 秒、WxH、FPS、yuv420p、setsar=1、
    无音轨」的片段，这样 xfade_concat 的 offset 计算与配音时间轴才不会错位。
    画幅不符走 blurfill_fc 模糊铺底（见其注释）。-ss 放 -i 前是快速定位；
    -frames:v 锁死帧数（调用方须保证源足够长）。
    """
    frames = int(round((d + extra) * FPS))
    run([FF, "-y", "-ss", "%.3f" % max(0.0, ss), "-i", src,
         "-t", "%.3f" % (d + extra),
         "-filter_complex", blurfill_fc(), "-map", "[v]",
         "-frames:v", str(frames), "-an",
         "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-preset", "veryfast", "-crf", crf,
         "-colorspace", "bt709", "-color_primaries", "bt709",
         "-color_trc", "bt709", "-color_range", "tv", out])
    return out


def mix_voice_bgm(vcat, marks, bgm, work, bgm_gain=0.22, sfx_stem=""):
    """5.3 混音：配音逐句 loudnorm → 拼接 → 侧链闪避 BGM → 叠动效音效，输出 PCM work/audio.wav。

    全链路只在这一步之后编一次 AAC（见 _normalize_loudness 的注释），
    中间产物保持 PCM，真峰值只反弹一次。compose 与精剪 recut 共用此函数。
    sfx_stem 非空时叠第三轨动效音效（EVA 吸收，纯点缀音，音量已在 cue 内定死）。
    """
    amix = os.path.join(work, "audio.wav")
    cmd = [FF, "-y", "-i", vcat]
    for m in marks:
        cmd += ["-i", m["audio"]]
    cmd += ["-i", bgm]
    n = len(marks)
    # 旧版注释写着「每路配音先各自标准化音量」，实际只做了重采样——云端 TTS 与
    # 本地 Kokoro 回退的响度差 6~10 dB，混在一起忽大忽小。现在真的逐句 loudnorm。
    pre = "".join(
        "[%d:a]aresample=44100,aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
        "loudnorm=I=-16:TP=-1.5:LRA=11[a%d];" % (i + 1, i) for i in range(n))
    concat_in = "".join("[a%d]" % i for i in range(n))
    pre += "%sconcat=n=%d:v=0:a=1[voice];" % (concat_in, n)
    end = max(0.5, marks[-1]["end"])
    pre += ("[%d:a]aresample=44100,aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
            "volume=%.2f,afade=t=out:st=%.2f:d=1.2[bgm];"
            % (n + 1, bgm_gain, max(0.0, end - 1.2)))
    # 侧链闪避：人声一开口 BGM 自动退到 -12 dB 左右，句间空隙立刻回弹，
    # 比旧版死压 0.22 的固定音量自然得多（旧版 BGM 全程一样响，人声听着发闷）。
    pre += "[voice]asplit=2[voc][vsc];"
    pre += ("[bgm][vsc]sidechaincompress=threshold=0.05:ratio=8:attack=15:release=380:makeup=1[bgmd];")
    if sfx_stem and os.path.exists(sfx_stem):
        # 音效轨：时间轴与成片一致（cue 内已带各自 gain），不进侧链、不闪避
        cmd += ["-i", sfx_stem]
        pre += ("[%d:a]aresample=44100,aformat=sample_fmts=fltp:sample_rates=44100:"
                "channel_layouts=stereo[sfxr];" % (n + 2))
        pre += ("[voc][bgmd][sfxr]amix=inputs=3:duration=first:dropout_transition=0:normalize=0[a]")
    else:
        pre += "[voc][bgmd]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]"
    cmd += ["-filter_complex", pre, "-map", "[a]", "-c:a", "pcm_s16le", amix]
    run(cmd)
    return amix


def burn_final(vcat, amix, work, final_mkv=None, aigc_wm=True):
    """5.4 烧字幕 + 规格归一（不含封面）。输出 PCM mkv，交给 _normalize_loudness 收尾。

    aigc_wm=True（默认）：成片开头烧「AI辅助生成」可见水印（WP20，可由设置关闭，
    关闭走二次确认；隐式 metadata 永远在，与此开关无关）。
    """
    final_mkv = final_mkv or os.path.join(work, "final.mkv")
    open_wm = _aigc_open_filter(work) if aigc_wm else ""
    cmd2 = [FF, "-y", "-i", vcat, "-i", amix,
            "-filter_complex",
            # 用相对路径 subs.ass（配合 cwd=work）：客户机用户名带单引号（O'Brien）
            # 时，绝对路径进滤镜要过两层转义，'\'' 仍会炸「Error initializing filters」。
            # 切工作目录后路径里没有空格/引号/盘符冒号，一劳永逸。
            "[0:v]%s%s,format=yuv420p[v]" % (_sub_vf(work), open_wm),
            "-map", "[v]", "-map", "1:a", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-profile:v", "high", "-level", "4.0", "-r", str(FPS),
            "-preset", "slow", "-crf", "18",
            "-colorspace", "bt709", "-color_primaries", "bt709",
            "-color_trc", "bt709", "-color_range", "tv",
            "-c:a", "pcm_s16le", final_mkv]
    run(cmd2, cwd=work)
    return final_mkv


def compose(marks, scenes_by_index, work, out_mp4, music_style="专业", bgm_gain=0.22,
            cover_title="", rework=0, music_energy="标准", custom_bgm="",
            fancy_words="", fancy_style="金亮", cover_from_mark=False,
            subtitle_lang="zh", aigc_wm=True,
            cover_template="", cover_sign="", cover_bg="", track="", sfx_on=True):
    """marks 里带 seg_src/seg_ss 的句子走实景切片（批5 混剪），其余走静帧运镜。

    cover_from_mark=True：实景模式没有文字场景可画封面，直接用第一句画面帧当封面。
    subtitle_lang：zh（默认）| en | zh-en（WP5 双语字幕）。
    aigc_wm：成片开头「AI辅助生成」可见水印开关（WP20，默认开；隐式 metadata 永远在）。
    sfx_on：动效音效轨开关（EVA 吸收：whoosh/impact/ding/applause 踩句合成，默认开）。
    """
    import sfx as _sfxmod
    ass = build_ass(marks, os.path.join(work, "subs.ass"),
                    fancy_words=fancy_words, fancy_style=fancy_style,
                    lang=subtitle_lang)
    bgm = build_music(work, max(1.0, marks[-1]["end"] + 1.5), style=music_style,
                      energy=music_energy, custom_bgm=custom_bgm, track=track)
    # 动效音效 stem：踩点失败/合成失败都静默回退为无音效（点缀音，不让出片失败）
    sfx_stem = (_sfxmod.build_stem(marks, scenes_by_index, max(1.0, marks[-1]["end"] + 1.5), work)
                if sfx_on else "")

    # 5.1 每句画面：静帧 → 运镜片段（推 / 拉 / 摇 轮换）
    # rework>0 = QC 返工轮次：换种子重画 + 提亮一档，专治「黑帧/过暗」判据
    bright = 0.01 + 0.035 * rework
    clips, durs = [], []
    for i, m in enumerate(marks):
        d = max(0.5, m["duration"])
        # 每段比台词多出一点：中间句子多出 XF 给转场吃，最后一句多出 TAIL_PAD
        extra = TAIL_PAD if i == len(marks) - 1 else XF
        clip = os.path.join(work, "clip_%03d.mp4" % m["index"])
        if m.get("seg_src"):
            render_video_clip(m["seg_src"], m.get("seg_ss", 0.0), d, clip, extra)
        else:
            sc = scenes_by_index[m["index"]]
            png = build_frames(sc, m, work, style=sc.get("style", "grad"),
                               total=len(marks), seed=7 + rework * 13)
            render_clip(png, d, clip, i + rework, extra, brightness=bright)
        clips.append(clip)
        durs.append(d)

    # 5.2 拼接：xfade 交叉转场（替代硬切；旧版 concat -c copy 只能硬切）
    vcat = os.path.join(work, "video.mp4")
    xfade_concat(clips, durs, vcat)

    # 5.3 混音：配音逐句归一 → 拼接 → 真实侧链闪避 BGM → 动效音效（PCM，全链路只编一次 AAC）
    amix = mix_voice_bgm(vcat, marks, bgm, work, bgm_gain=bgm_gain, sfx_stem=sfx_stem)

    # 5.4 最终合成：烧字幕 + 规格归一（封面另存，不塞进正片）
    # 音频仍存 PCM（mkv 容器），等 5.5 归一完才编码成 AAC。
    # 不再 -shortest：画面自带 1 秒片尾留白，掐掉会显得戛然而止。
    cover = os.path.join(work, "cover.png")
    if cover_from_mark and marks[0].get("seg_src"):
        # 实景封面：从第一句切片处取一帧，同款模糊铺底（正片封面口径一致）
        run([FF, "-y", "-ss", "%.3f" % (marks[0].get("seg_ss", 0.0) + 0.3),
             "-i", marks[0]["seg_src"], "-frames:v", "1",
             "-filter_complex", blurfill_fc(fps=False), "-map", "[v]",
             cover])
    else:
        build_cover(scenes_by_index, marks[0], work, cover, title_override=cover_title,
                    template=cover_template, sign=cover_sign, bg_image=cover_bg)
    vfinal = burn_final(vcat, amix, work, aigc_wm=aigc_wm)

    # 5.5 响度归一：目标 I=-16 LUFS / TP=-1.5 dBFS，平台推荐
    #
    # 关键坑（踩过三次才对）：alimiter 只能压住「采样峰值」，压不住「真峰值」。
    # AAC 编码时解码器做时域重建，采样峰值 -2.3 dBFS 的信号编码后真峰值
    # 会反弹到 +0.1 dBFS（实测一次编码反弹 2.4 dB）。而且中间每多编一次
    # AAC 就多反弹一次 —— 旧版链是「混音编一次 + 合成编一次 + 归一再编一次」，
    # 三次编码叠起来，真峰值必然超标，且反弹幅度随素材波形而变，
    # 固定参数链对 A 素材刚好、对 B 素材就超标。
    #
    # 现在：中间全程 PCM（见 5.3 / 5.4），全链路只在这里编一次 AAC，
    # 再用「测量-纠正」闭环兜底：每轮按实测真峰值差值把目标 TP 再往下压。
    _normalize_loudness(vfinal, out_mp4)
    return out_mp4


def _measure_loudnorm(src):
    """量一次 loudnorm 参数。返回 dict 或 None。"""
    import re
    p = subprocess.run(
        [FF, "-hide_banner", "-i", src, "-af",
         "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"],
        capture_output=True)
    txt = p.stderr.decode("utf-8", "ignore")
    i, j = txt.find("{"), txt.rfind("}")
    if i < 0 or j <= i:
        return None
    d = {}
    for line in txt[i:j + 1].splitlines():
        line = line.strip().rstrip(",")
        if ":" in line:
            k, v = line.split(":", 1)
            d[k.strip().strip('"')] = v.strip().strip('"')
    if "input_i" not in d:
        return None
    return d


def _measure_tp(src):
    """用 ebur128 量真峰值（dBFS）。和质检闸用同一把尺。"""
    import re
    p = subprocess.run(
        [FF, "-hide_banner", "-i", src, "-af", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True)
    txt = p.stderr.decode("utf-8", "ignore")
    hits = re.findall(r"Peak:\s*(-?[\d.]+)\s*dBFS", txt)
    return float(hits[-1]) if hits else None


def _normalize_loudness(src, dst, target_i=-16.0, target_tp=-1.5, rounds=3):
    """响度归一 + 唯一一次 AAC 编码。

    输入 src 是 PCM（mkv/wav），输出 dst 是成品 mp4。
    这里做最后一次 AAC 编码，所以整条链路只编码一次，真峰值反弹只有一次。

    为什么还要「测量-纠正」闭环：
      即便只编一次 AAC，真峰值仍会反弹 1~2.4 dB，且幅度随素材波形而变。
      固定参数链对 A 素材刚好、对 B 素材就超标。
      所以每轮都按「实测真峰值 - 目标值」算出还差多少 dB，
      把下一轮 loudnorm 的目标 TP 再往下压那么多（多留 0.5dB 给 AAC 反弹）。

    每轮都从 src 重新归一（不是拿上一轮的输出再加工），
    这样成片只经过一次 AAC 编码，不会累积代际损失。
    每轮只重做音频，视频流直接 copy（-c:v copy），很快。
    """
    meas = _measure_loudnorm(src)
    if not meas:
        # 测量失败也不能把 PCM 的 .mkv 直接拷成 .mp4（容器/编码都对不上，平台不认）。
        # 退化为一次标准 AAC 编码转封装，保证至少是可播放成片。
        run([FF, "-y", "-i", src, "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
             "-movflags", AIGC_MOVFLAGS] + _aigc_meta_args() + [dst])
        return dst

    # 中间文件放 _work（src 所在目录），任务被 kill 也不会在交付目录留 *.r.mkv。
    # 跨盘时 os.replace 会失败，统一走 _finish_atomic（同盘原子替换，异盘复制）。
    tmp_dir = os.path.dirname(os.path.abspath(src)) or "."
    base = os.path.basename(dst)
    work = os.path.join(tmp_dir, "loudnorm_" + base + ".mkv")

    def _finish_atomic(tmp, final):
        try:
            os.replace(tmp, final)
        except OSError:
            shutil.copy2(tmp, final)
            try:
                os.remove(tmp)
            except OSError:
                pass

    tp_target = target_tp
    for rnd in range(rounds):
        af = ("loudnorm=measured_I=%s:measured_TP=%s:measured_LRA=%s:"
              "measured_thresh=%s:offset=%s:I=%s:TP=%s:LRA=11"
              % (meas["input_i"], meas["input_tp"], meas["input_lra"],
                 meas["input_thresh"], meas.get("target_offset", "0"),
                 target_i, tp_target))
        # 先只做归一（仍存 PCM），量 TP，再决定要不要重压
        run([FF, "-y", "-i", src, "-c:v", "copy", "-af", af,
             "-ar", "44100", "-c:a", "pcm_s16le", work])
        # 编码一次 AAC，量成品的真峰值（这才是平台看到的值）
        enc = os.path.join(tmp_dir, "loudnorm_" + base + ".mp4")
        run([FF, "-y", "-i", work, "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
             "-movflags", AIGC_MOVFLAGS] + _aigc_meta_args() + [enc])
        tp = _measure_tp(enc)
        if tp is None or tp <= target_tp:
            _finish_atomic(enc, dst)
            try:
                os.remove(work)
            except OSError:
                pass
            return dst
        # 还超标：按差值把下一轮目标 TP 往下压
        over = tp - target_tp
        tp_target = max(-12.0, tp_target - over - 0.5)
        if rnd == rounds - 1:
            _finish_atomic(enc, dst)
            break
        try:
            os.remove(enc)
        except OSError:
            pass
    try:
        os.remove(work)
    except OSError:
        pass
    return dst


async def main():
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("script", help="剧本 JSON（含 scenes，或含 spec 字段）")
    ap.add_argument("--out", default="out.mp4")
    ap.add_argument("--work", default="_work")
    ap.add_argument("--voice", default=None, help="覆盖人声音色")
    ap.add_argument("--music", default=None, help="覆盖音乐风格")
    ap.add_argument("--type", dest="vtype", default=None, help="覆盖视频类型")
    ap.add_argument("--duration", default=None, help="覆盖时长档（15秒/30秒/60秒/90秒）")
    ap.add_argument("--image-provider", dest="image_provider", default=None,
                    help="生图服务商：siliconflow / dashscope / openai / custom")
    ap.add_argument("--image-model", dest="image_model", default=None,
                    help="生图模型名（覆盖服务商默认）")
    ap.add_argument("--images", default=None,
                    help="用户自备图片，逗号分隔：a.jpg,b.png。会裁切调色后铺进画面")
    ap.add_argument("--style", default=None,
                    help="画面风格：aurora/neon/dunes/ocean/prism/ember/deck/paper")
    ap.add_argument("--aspect", default=None,
                    help="画幅：竖版(portrait/9:16) / 横版(landscape/16:9) / 方版(square/1:1)")
    ap.add_argument("--orientation", dest="orientation", default=None,
                    help="画幅别名（同 --aspect）：竖屏/横屏/方形")
    args = ap.parse_args()

    data = json.load(open(args.script, encoding="utf-8"))
    args._script_data = data

    # 画幅：命令行 > 剧本 spec.aspect > 默认竖版
    asp = args.aspect or args.orientation or (data.get("spec") or {}).get("aspect")
    set_aspect(asp)
    print("[画幅] %s（%dx%d）" % (ASPECT, W, H))

    # 应用规格（类型/时长/人声/音乐）
    import spec as specmod

    sp = data.get("spec") or {}
    base = specmod.default_spec(sp.get("topic") or data.get("title") or "未命名")
    sp = specmod.apply_confirm(
        base,
        video_type=args.vtype or sp.get("videoType"),
        duration_key=args.duration or sp.get("durationKey"),
        voice_key=sp.get("voiceKey"),
        music_style=args.music or sp.get("musicStyle"),
        aspect=args.aspect or args.orientation or sp.get("aspect"),
    )
    voice = args.voice or sp["voice"]
    print("[规格] 类型=%s 时长=%s(%ds) 人声=%s 音乐=%s" % (
        sp["videoType"], sp["durationKey"], sp["duration"], sp["voiceKey"], sp["musicStyle"]))

    scenes = data.get("scenes", [])
    work = args.work

    # 句数必须与时长档位匹配，否则成片时长对不上标称，QC 会拦下
    need = specmod.DURATION_SENTENCES.get(sp["durationKey"], 0)
    if need and len(scenes) != need:
        lo, hi = specmod.DURATION_CHARS.get(sp["durationKey"], (0, 999))
        print("[提醒] %s 档位建议 %d 句，当前 %d 句；每句建议 %d~%d 字。"
              % (sp["durationKey"], need, len(scenes), lo, hi))

    # 时长预估自查：配音前就算一次，避免渲完 40 秒却标称 60 秒
    est = specmod.estimate_duration(scenes, sp.get("voiceKey"))
    tgt = sp["duration"]
    if tgt and not (tgt * 0.85 <= est <= tgt * 1.15):
        print("[自查] ⚠ 文案预估成片 %.1fs，标称 %ds（允许 %.0f~%.0fs）。"
              "请加句或改长再渲，不要靠拉伸画面凑时长。"
              % (est, tgt, tgt * 0.85, tgt * 1.15))
    else:
        print("[自查] 文案预估成片 %.1fs，对齐标称 %ds ✅" % (est, tgt))

    os.makedirs(work, exist_ok=True)
    for i, sc in enumerate(scenes):
        sc["index"] = i
        # 画面配色按类型调色板轮转
        pal = sp["palette"]
        sc.setdefault("style", pal[i % len(pal)])
        if args.style:
            sc["style"] = args.style
    by_index = {sc["index"]: sc for sc in scenes}

    # 用户自备生图 API（可选）：场景写了 imagePrompt 就先生图当底图
    # 不写 imagePrompt、或没配 key，就走本地文字版式，功能不受影响
    _prepare_images(scenes, work, args)

    # 用户自备图（优先于生图）：就地裁切调色后当画面底
    attach_user_images(scenes, args)

    print("[1/4] 配音中…（%s）" % sp["voiceKey"])
    marks = await tts_all(scenes, work, voice=voice)
    print("      共 %d 句，总时长 %.2fs" % (len(marks), marks[-1]["end"]))
    print("[2/4] 画面渲染中…")
    print("[3/4] 配乐合成中…")
    print("[4/4] 合成成片…")
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    compose(marks, by_index, work, os.path.abspath(args.out),
            music_style=sp["musicStyle"])
    size = os.path.getsize(args.out)
    dur = probe_duration(args.out)
    print("完成: %s  %.2fs  %.1fMB" % (args.out, dur, size / 1048576))

    # 交付前 QC 闸：不达标不交付
    try:
        import qc as qcmod
        qcmod.set_aspect(ASPECT)
        cover = os.path.join(work, "cover.png")
        ok, rep = qcmod.full_gate(args.out, work, cover, sp["duration"])
        print("[QC] %s" % ("通过 ✅" if ok else "不通过 ❌"))
        print(qcmod.format_report(rep))
        if not ok:
            print("[QC] 存在未达标判据，请勿直接交付。", file=sys.stderr)
    except Exception as e:
        print("[QC] 质检未执行：%s" % e)


if __name__ == "__main__":
    if not FF:
        print("缺少 ffmpeg，请先运行 setup 脚本", file=sys.stderr)
        sys.exit(2)
    asyncio.run(main())
