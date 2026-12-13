# -*- coding: utf-8 -*-
r"""自媒体全能工作台 · 出片管线 v3（老板 2026-12-04 拍板三合一）

一句话 → 四参数（长度/类型/人声/音乐风格）→ 可直接传抖音/B站的成片。
（v2 的 workspace assemble_sample.py 外部子进程烧字幕方案随之作废，字幕/角标全部包内完成。）

三模式（计费双档同币种，服务端把关）：
  graphic  纯图文      ：本地引擎全包（Skia 画面+Kokoro/edge 配音+曲库BGM+字幕+封面）
                         计费 = max(1, ceil(实际秒数*0.2))，毛利 ~98%
  avatar   数字人口播  ：本地配音 → Vidu 数字人 → 贴BGM/字幕/AI角标/封面
                         计费 = 1秒=1秒（服务端按音频秒数预扣，失败全额退）
  pip      商品讲解画中画：商品图为底片 + 数字人小窗画中画 + BGM + 字幕 + 角标
                         计费 = 1秒=1秒

人声两源：
  预设音色（6 通用名）→ 本地 engine.tts_all（Kokoro→edge→SAPI 降级链）
  克隆音色（voice_id）→ 服务端 DashScope 合成逐句下载，marks 自建（无句间 gap）

交付物：成片 mp4 + 封面 png + 标题话题文案 txt（不做自动代发布——平台风控红线）
"""
import asyncio
import json
import os
import shutil
import sys
import time
import wave

APP_DIR = os.path.dirname(os.path.abspath(__file__))
ENGINE_DIR = os.path.join(APP_DIR, "miaochu_engine")
for _p in (APP_DIR, ENGINE_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# 曲库：优先安装包内置 {app}\music，开发机回落 XSXB-Band exports（music.py 读此环境变量）
if not os.environ.get("XSXB_BAND_HOME"):
    for _band in (os.path.join(APP_DIR, "music"), r"E:\Zcode数据\XSXB-Band"):
        if os.path.isdir(os.path.join(_band, "exports")):
            os.environ["XSXB_BAND_HOME"] = _band
            break

import engine            # noqa: E402  （平铺模块，目录已入 sys.path）
import spec as specmod   # noqa: E402
import relay_client      # noqa: E402
import pronunciation     # noqa: E402  （配音纠偏：念对音，字幕保持原文）
from relay_client import RelayError  # noqa: E402

APPDATA = relay_client.APPDATA

ASPECT_ALIASES = {
    "竖版": "portrait", "竖屏": "portrait", "portrait": "portrait",
    "横版": "landscape", "横屏": "landscape", "landscape": "landscape",
    "方版": "square", "方形": "square", "square": "square",
}


def _norm_aspect(key):
    k = str(key or "portrait").strip()
    return ASPECT_ALIASES.get(k, k if k in engine.ASPECTS else "portrait")


def _concat_wavs(wavs, out_path, sr=24000):
    """多段 wav 无缝拼一条（统一 24k mono s16，克隆配音逐句下载用）。"""
    assert wavs, "没有可拼接的音频"
    if len(wavs) == 1:
        engine.run([engine.FF, "-y", "-i", wavs[0],
                    "-ar", str(sr), "-ac", "1", "-c:a", "pcm_s16le", out_path])
        return out_path
    ins, fc = [], ""
    for i, w in enumerate(wavs):
        ins += ["-i", w]
        fc += ("[%d:a]aresample=%d,aformat=sample_fmts=s16:sample_rates=%d:"
               "channel_layouts=mono[a%d];" % (i, sr, sr, i))
    fc += "".join("[a%d]" % i for i in range(len(wavs)))
    fc += "concat=n=%d:v=0:a=1[out]" % len(wavs)
    engine.run([engine.FF, "-y", *ins, "-filter_complex", fc, "-map", "[out]", out_path])
    return out_path


def _cloned_marks(scenes, machine_code, voice_id, work, on_progress=None):
    """克隆音色逐句合成 → 自建 marks（时间轴唯一真相源）+ 整条 full.wav。"""
    marks, wavs, cursor = [], [], 0.0
    n = len(scenes)
    for i, sc in enumerate(scenes):
        if on_progress:
            on_progress("克隆配音中（%d/%d）" % (i + 1, n), 15 + int(25 * i / max(1, n)))
        wav = relay_client.voice_synth(machine_code, voice_id, sc.get("speak") or sc["say"], out_dir=work)
        dur = engine.probe_duration(wav)
        marks.append({"index": i, "text": sc["say"], "audio": wav,
                      "start": round(cursor, 3), "end": round(cursor + dur, 3),
                      "duration": round(dur, 3), "backend": "cloned"})
        wavs.append(wav)
        cursor += dur  # 无句间 gap：克隆音色交付口径与引擎一致
    full = os.path.join(work, "voice_full.wav")
    _concat_wavs(wavs, full)
    return marks, full


def _preset_marks(scenes, work, voice_key, on_progress=None, machine_code=None,
                  voice_key_b=None, hosts=1):
    """预设音色：优先 DashScope flash 云端（自然度高→口型更贴合），失败自动回退本地引擎。
    marks + 整条 full.wav（给 avatar/pip 用）；音轨时间轴逐句无缝拼接。

    WP6 播客双人：hosts==2 且给 voice_key_b 时，云端路径按句奇偶交替两个音色
    （偶句 voice_key、奇句 voice_key_b）；本地回退仍是单音色（罕见，降级可接受）。
    """
    vk = voice_key or "亲切女声"
    duo = (hosts == 2 and voice_key_b)
    cloud_ok = False
    if machine_code:
        try:
            cloud_ok = relay_client.cloud_tts_available()
        except Exception:
            cloud_ok = False
    if cloud_ok:
        try:
            marks, wavs, cursor = [], [], 0.0
            n = len(scenes)
            for i, sc in enumerate(scenes):
                if on_progress:
                    on_progress("云端配音中（%d/%d）" % (i + 1, n), 15 + int(25 * i / max(1, n)))
                cur_vk = (voice_key if i % 2 == 0 else voice_key_b) if duo else vk
                wav = relay_client.cloud_tts(machine_code, sc.get("speak") or sc["say"], cur_vk, out_dir=work)
                dur = engine.probe_duration(wav)
                marks.append({"index": i, "text": sc["say"], "audio": wav,
                              "start": round(cursor, 3), "end": round(cursor + dur, 3),
                              "duration": round(dur, 3), "backend": "cloud"})
                wavs.append(wav)
                cursor += dur
            if marks:
                full = os.path.join(work, "voice_full.wav")
                _concat_wavs(wavs, full)
                return marks, full
        except Exception as e:
            if on_progress:
                on_progress("云端配音失败，回退本地（%s）" % str(e)[:40], 15)
    if on_progress:
        on_progress("本地配音中", 15)
    marks = asyncio.run(engine.tts_all(scenes, work, voice=vk))
    if not marks:
        raise RuntimeError("配音失败：没有可发音的句子")
    full = os.path.join(work, "voice_full.wav")
    _concat_wavs([m["audio"] for m in marks], full)
    return marks, full


def _lecture_intro_mark(work, secs=1.2):
    """WP17 章节开场页：造一段静音 mark，让 compose 真的画出开场页（无声，讲稿字幕从第1页开始）。"""
    out = os.path.join(work, "lec_intro_silence.wav")
    try:
        import engine
        engine.run([engine.FF, "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
                    "-t", "%.3f" % secs, "-c:a", "pcm_s16le", out])
    except Exception:
        import wave
        with wave.open(out, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000)
            w.writeframes(b"\x00\x00" * int(24000 * secs))
    return {"index": 0, "text": "", "audio": out,
            "start": 0.0, "end": round(secs, 3), "duration": round(secs, 3),
            "backend": "lecture_intro"}


def _badge_filter():
    """「内容由AI生成」角标：右上角（平台 AIGC 标识要求）。

    随包字体优先：旧版只认 C:/Windows/Fonts/msyh.ttc，客户机没这个文件时
    整条角标会静默消失，等于少了一个合规标识。
    """
    for p in (os.path.join(APP_DIR, "assets", "fonts", "DouyinMeihao.ttf"),
              "C:/Windows/Fonts/msyh.ttc"):
        if not os.path.exists(p):
            continue
        esc = p.replace("\\", "/").replace(":", "\\:")
        return (",drawtext=fontfile='%s':text=内容由AI生成:"
                "fontsize=26:fontcolor=white@0.78:x=w-tw-40:y=40" % esc)
    return ""


def _prog_of():
    return getattr(run_workbench, "_current_prog", None)


def _uniq_out_dir(base):
    """输出目录带毫秒+随机后缀，并原子占位。

    旧版只到秒：同一秒内两次生成（并发/连点）会落到同一个 wb_ 目录里互相覆盖，
    一次成功一次失败时用户会看到"成片是上一条的"。os.makedirs 不带 exist_ok
    就是原子的占位，抢不到就换一个后缀。
    """
    import random
    for _ in range(30):
        tag = "%s_%03d%02x" % (time.strftime("%Y%m%d_%H%M%S"),
                               int(time.time() * 1000) % 1000,
                               random.getrandbits(8))
        d = os.path.join(base, "wb_%s" % tag)
        try:
            os.makedirs(d)
            return d
        except FileExistsError:
            continue
    raise RuntimeError("无法创建输出目录（%s）" % base)


def _cover_in(by_index, marks, work, out_path, cover_title="",
              template="", sign="", bg_image=""):
    """画封面：cover_title（封面大字）优先，长标题不折行糊住主视觉。"""
    return engine.build_cover(by_index, marks[0], work, out_path,
                              title_override=cover_title, template=template,
                              sign=sign, bg_image=bg_image)


def _prepend_cover_video(video, cover, work, seconds=0.15):
    """WP18：把封面图做成约 0.15 秒片头拼到成片前；失败不影响成片，原样返回。"""
    if not (cover and os.path.isfile(cover) and os.path.isfile(video)):
        return video
    try:
        if not engine.FP:
            return video
        size = engine.run([engine.FP, "-v", "error", "-select_streams", "v:0",
                           "-show_entries", "stream=width,height",
                           "-of", "csv=p=0:s=x", video]).decode().strip().split("x")
        w, h = int(size[0]), int(size[1])
        merged = os.path.join(work, "with_cover_intro.mp4")
        engine.run([engine.FF, "-y",
                    "-loop", "1", "-framerate", str(engine.FPS), "-t", "%.3f" % seconds,
                    "-i", cover, "-i", video,
                    "-filter_complex",
                    "[0:v]scale=%d:%d,setsar=1,format=yuv420p[v0];"
                    "[v0][1:v]concat=n=2:v=1:a=0[v]" % (w, h),
                    "-map", "[v]", "-map", "1:a?", "-map_metadata", "1",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast",
                    "-crf", "20", "-c:a", "aac", "-b:a", "128k",
                    "-movflags", "+faststart+use_metadata_tags", merged])
        return merged if os.path.isfile(merged) and os.path.getsize(merged) > 0 else video
    except Exception:
        return video


def _subtitle_pass(vcat, audio_wav, work, out_mp4):
    """重跑「烧字幕 + 响度归一」两段（QC 判字幕缺失时只重做这里，不重跑配音画面）。"""
    final_pcm = os.path.join(work, "final.mkv")
    engine.run([engine.FF, "-y", "-i", vcat, "-i", audio_wav,
                "-filter_complex",
                "[0:v]%s,format=yuv420p[v]" % engine._sub_vf(work),
                "-map", "[v]", "-map", "1:a", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-profile:v", "high", "-level", "4.0", "-r", str(engine.FPS),
                "-preset", "slow", "-crf", "18",
                "-colorspace", "bt709", "-color_primaries", "bt709",
                "-color_trc", "bt709", "-color_range", "tv",
                "-c:a", "pcm_s16le", final_pcm], cwd=work)
    engine._normalize_loudness(final_pcm, out_mp4)
    return out_mp4


def _post_relay(relay_mp4, marks, work, out_mp4, music_style, bgm_gain=0.12,
                aspect="portrait", music_energy="标准", custom_bgm="",
                fancy_words="", fancy_style="金亮", music_track="", sfx_on=True):
    """数字人成片后处理：BGM 侧链闪避 + 硬字幕 + AI角标 + 动效音效 → 响度归一（唯一一次AAC）。

    relay mp4 自带配音音轨（Vidu 对口型），字幕时间轴贴 marks（无句间 gap，天然对齐）。
    sfx_on=True：叠动效音效轨（lite 档踩点——真实人像视频开场不蓄力 riser）。
    """
    prog = _prog_of()
    if prog: prog("合成贴片", 80)
    engine.set_aspect(aspect)
    engine.build_ass(marks, os.path.join(work, "subs.ass"),
                     fancy_words=fancy_words, fancy_style=fancy_style)
    total = marks[-1]["end"] + 1.0
    bgm = engine.build_music(work, total, style=music_style or "专业",
                             energy=music_energy, custom_bgm=custom_bgm,
                             track=music_track)
    sfx_stem = ""
    if sfx_on:
        import sfx as _sfxmod
        sfx_stem = _sfxmod.build_stem(marks, {}, total, work, name="sfx_avatar.wav", lite=True)
    badge = _badge_filter()
    mixed = os.path.join(work, "mixed.mkv")
    # 人声当侧链，BGM 自动让位（旧版固定 0.12 死压，人声一起来就发闷）
    sfx_in = ""
    if sfx_stem:
        sfx_in = "[2:a]aresample=44100,aformat=sample_fmts=fltp:sample_rates=44100:" \
                 "channel_layouts=stereo[sfxr];"
        amix_tail = "[voc][bgmd][sfxr]amix=inputs=3:duration=first:dropout_transition=0:normalize=0[a]"
    else:
        amix_tail = "[voc][bgmd]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]"
    fc = ("[0:a]aresample=44100,aformat=sample_fmts=fltp:sample_rates=44100:"
          "channel_layouts=stereo[voice];"
          "[voice]asplit=2[voc][vsc];"
          "[1:a]aresample=44100,aformat=sample_fmts=fltp:sample_rates=44100:"
          "channel_layouts=stereo,volume=%.2f[bgm];"
          "[bgm][vsc]sidechaincompress=threshold=0.05:ratio=8:attack=15:"
          "release=380:makeup=1[bgmd];"
          "%s"
          "%s" % (bgm_gain, sfx_in, amix_tail))
    cmd = [engine.FF, "-y", "-i", relay_mp4, "-i", bgm]
    if sfx_stem:
        cmd += ["-i", sfx_stem]
    cmd += ["-filter_complex", fc, "-map", "0:v", "-map", "[a]",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast",
            "-crf", "19", "-c:a", "pcm_s16le", "-shortest", mixed]
    engine.run(cmd)
    final_pcm = os.path.join(work, "final.mkv")
    engine.run([engine.FF, "-y", "-i", mixed,
                "-vf", engine._sub_vf(work, badge),  # -vf 简图链不能带 [0:v]/[v] 标签
                "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-profile:v", "high", "-level", "4.0", "-r", str(engine.FPS),
                "-preset", "slow", "-crf", "18",
                "-colorspace", "bt709", "-color_primaries", "bt709",
                "-color_trc", "bt709", "-c:a", "pcm_s16le", final_pcm],
               cwd=work)
    if prog: prog("响度归一", 92)
    engine._normalize_loudness(final_pcm, out_mp4)
    return out_mp4


def _pip_compose(relay_mp4, marks, scenes, work, out_dir, music_style, aspect,
                 music_energy="标准", custom_bgm="", fancy_words="", fancy_style="金亮",
                 music_track="", sfx_on=True, avatar_motion=False):
    """商品讲解画中画：商品图底片（Ken Burns）全屏 + 数字人小窗 + 字幕 + BGM + 角标 + 音效。

    avatar_motion=True（EVA 吸收 evaKeys）：小窗入场滑入 + 每 2 句左右轮换对角位置；
    False 保持旧版固定右下（兼容精剪 recut 的原料复现）。
    """
    prog = _prog_of()
    if prog: prog("渲染商品底片", 65)
    by_index = {sc["index"]: sc for sc in scenes}

    # 底片：影子场景（无 say/title → visual 只出商品图电影感底片，不与大字幕重字）
    clips, durs = [], []
    n = len(marks)
    for i, m in enumerate(marks):
        shadow = {"index": m["index"], "style": by_index[m["index"]].get("style", "grad"),
                  "bgImage": by_index[m["index"]].get("bgImage")}
        png = engine.build_frames(shadow, m, work, style=shadow["style"], total=n)
        clip = os.path.join(work, "pip_%03d.mp4" % m["index"])
        d = max(0.5, m["duration"])
        extra = engine.TAIL_PAD if i == n - 1 else engine.XF
        frames = int(round((d + extra) * engine.FPS))
        move = ("push", "pull", "pan", "pan_up")[i % 4]
        engine.run([engine.FF, "-y", "-i", png,
                    "-vf", engine._cam_vf(move, frames, engine.W, engine.H, engine.FPS),
                    "-frames:v", str(frames),
                    "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-preset", "veryfast", "-crf", "20",
                    "-colorspace", "bt709", "-color_primaries", "bt709",
                    "-color_trc", "bt709", clip])
        clips.append(clip)
        durs.append(d)
    main_v = os.path.join(work, "pip_main.mp4")
    engine.xfade_concat(clips, durs, main_v)

    # 小窗尺寸/位置：竖版/方版 34% 宽、右下抬高 380px（让开字幕）；横版 24% 宽、抬高 140px
    if prog: prog("画中画合成", 75)
    pip_w = int(engine.W * (0.24 if aspect == "landscape" else 0.34))
    y_lift = 140 if aspect == "landscape" else 380
    bgm = engine.build_music(work, marks[-1]["end"] + 1.0, style=music_style or "专业",
                             energy=music_energy, custom_bgm=custom_bgm,
                             track=music_track)
    sfx_stem = ""
    if sfx_on:
        import sfx as _sfxmod
        sfx_stem = _sfxmod.build_stem(marks, {}, marks[-1]["end"] + 1.0, work,
                                      name="sfx_pip.wav", lite=True)
    badge = _badge_filter()
    engine.build_ass(marks, os.path.join(work, "subs.ass"),
                     fancy_words=fancy_words, fancy_style=fancy_style)

    # EVA 吸收（evaKeys）：小窗白描边 + 入场滑入 + 竖版句界左右轮换（底部让位 380px
    # 已保证窗口不与字幕重叠，左右轮换安全）。横版窗口与字幕纵向有重叠风险 → 只做入场。
    def _pip_x_expr(bounds, xs):
        """分段平滑 x 表达式：0..in_d 从画外滑入 xs[0]，句界 bounds[i] 处 0.7s 平滑换位。"""
        in_d, ease_d = 0.8, 0.7
        def seg(target_from, target_to, t_start):
            # st(0)=clamp((t-t_start)/ease_d) → smoothstep 权重
            return ("st(0,min(max((t-%.3f)/%.2f,0),1));"
                    "%.1f+(%.1f-%.1f)*(ld(0)*ld(0)*(3-2*ld(0)))"
                    % (t_start, ease_d, target_from, target_to, target_from))
        expr = None
        # 倒序包 if(lt(t,T_i), seg_i, inner)
        for i in range(len(bounds) - 1, 0, -1):
            inner = expr if expr is not None else ("%.1f" % xs[i])
            expr = "if(lt(t,%.3f),%s,%s)" % (bounds[i], seg(xs[i - 1], xs[i], bounds[i]), inner)
        base = expr if expr is not None else ("%.1f" % xs[0])
        # 入场：0..in_d 从画外右侧滑到 xs[0]
        return ("if(lt(t,%.2f),st(0,min(t/%.2f,1));%.1f+(%.1f-%.1f)*(ld(0)*ld(0)*(3-2*ld(0))),%s)"
                % (in_d, in_d, float(engine.W), xs[0], float(engine.W), base))

    # x 表达式是 overlay 左缘坐标：右下 = W-pip_w-36，左下 = 36。
    xs_r, xs_l = float(engine.W - pip_w - 36), 36.0
    if avatar_motion and aspect != "landscape" and 2 <= len(marks) <= 12:
        bounds = [float(m.get("start") or 0.0) for m in marks[1:]]
        # 每 2 句左右轮换：0=右下 1=左下
        seq = [(i // 2) % 2 for i in range(len(marks))]
        xs = [xs_r if s == 0 else xs_l for s in seq]
        x_expr = _pip_x_expr(bounds, xs)
    elif avatar_motion and aspect != "landscape":
        x_expr = _pip_x_expr([0.0], [xs_r])       # 只做入场滑入
    else:
        x_expr = "%.1f" % xs_r                     # 旧版固定右下（等价 W-w-36，w=pip_w 已知）
    y_expr = "%d-h" % (engine.H - y_lift)

    mixed = os.path.join(work, "pip_mixed.mkv")
    fc = ("[1:v]scale=%d:-2,drawbox=c=white@0.85:t=5[pip];"
          "[0:v][pip]overlay=x='%s':y='%s'[piped];"
          % (pip_w, x_expr, y_expr)
          + "[1:a]aresample=44100,aformat=sample_fmts=fltp:sample_rates=44100:"
            "channel_layouts=stereo[voice];"
          "[voice]asplit=2[voc][vsc];"
          "[2:a]aresample=44100,aformat=sample_fmts=fltp:sample_rates=44100:"
            "channel_layouts=stereo,volume=0.14[bgm];"
          "[bgm][vsc]sidechaincompress=threshold=0.05:ratio=8:attack=15:"
          "release=380:makeup=1[bgmd];")
    if sfx_stem:
        fc += ("[3:a]aresample=44100,aformat=sample_fmts=fltp:sample_rates=44100:"
               "channel_layouts=stereo[sfxr];"
               "[voc][bgmd][sfxr]amix=inputs=3:duration=first:dropout_transition=0:normalize=0[a]")
    else:
        fc += "[voc][bgmd]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]"
    cmd = [engine.FF, "-y", "-i", main_v, "-i", relay_mp4, "-i", bgm]
    if sfx_stem:
        cmd += ["-i", sfx_stem]
    cmd += ["-filter_complex", fc,
            "-map", "[piped]", "-map", "[a]",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast",
            "-crf", "19", "-c:a", "pcm_s16le", "-shortest", mixed]
    engine.run(cmd)

    final_pcm = os.path.join(work, "pip_final.mkv")
    engine.run([engine.FF, "-y", "-i", mixed,
                "-vf", engine._sub_vf(work, badge),  # -vf 简图链不能带 [0:v]/[v] 标签
                "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-profile:v", "high", "-level", "4.0", "-r", str(engine.FPS),
                "-preset", "slow", "-crf", "18",
                "-colorspace", "bt709", "-color_primaries", "bt709",
                "-color_trc", "bt709", "-c:a", "pcm_s16le", final_pcm],
               cwd=work)
    out_mp4 = os.path.join(out_dir, "video.mp4")
    if prog: prog("响度归一", 92)
    engine._normalize_loudness(final_pcm, out_mp4)
    return out_mp4


def _sfx_stem(work, marks, scenes_by_index, total_secs, lite=False):
    """精剪路径的音效 stem（与 engine.compose 内部同一套踩点）。失败返回 ""。"""
    try:
        import sfx as _sfxmod
        return _sfxmod.build_stem(marks, scenes_by_index,
                                  max(1.0, float(total_secs) + 1.5), work,
                                  name="sfx_recut.wav", lite=lite)
    except Exception:
        return ""


class _Prog:
    """进度转发（桥线程里直接透传给 pywebview 回调）。"""
    def __init__(self, cb):
        self.cb = cb

    def __call__(self, stage, pct):
        if self.cb:
            try:
                self.cb(stage, int(pct))
            except Exception:
                pass


# ────────────────────── 精剪（句级删减重渲染，批4） ──────────────────────
# 成片已烧字幕，不能直接切 mp4；出片成功后把「每句原料」归档进 <out_dir>/parts/，
# 精剪=勾选保留的句子 → 用与首版完全相同的滤镜链（engine.render_clip /
# mix_voice_bgm / burn_final、_post_relay、_pip_compose）重渲染一条新时间轴。
# 不重扣费（charge 只在 run_workbench），不覆盖原片（输出 video-cutN.mp4）。

def _archive_parts(out_dir, snap):
    """把逐句原料 + 参数快照归档到 <out_dir>/parts/，供 /api/recut 重渲染。

    任何一步失败都不许拖垮交付：调用方整体 try/except，这里只保证尽量全存。
    """
    parts = os.path.join(out_dir, "parts")
    os.makedirs(parts, exist_ok=True)
    mode = snap["mode"]
    rec = {"version": 1, "mode": mode, "aspect": snap.get("aspect") or "portrait",
           "music_style": snap.get("music_style") or "专业",
           "music_energy": snap.get("music_energy") or "标准",
           "bgm_gain": snap.get("bgm_gain"),
           "custom_bgm_file": "",
           "cover_title": snap.get("cover_title") or "",
           "fancy_words": snap.get("fancy_words") or "",
           "fancy_style": snap.get("fancy_style") or "金亮",
           "title": snap.get("title") or "", "caption": snap.get("caption") or "",
           "hashtags": snap.get("hashtags") or "",
           "created": time.strftime("%Y-%m-%d %H:%M:%S"),
           "marks": [], "scenes": None, "base": "",
           "videos": [v for v in (snap.get("videos") or []) if os.path.isfile(v)]}
    cb = snap.get("custom_bgm") or ""
    if cb and os.path.isfile(cb):
        name = "custom_bgm" + (os.path.splitext(cb)[1] or ".mp3")
        shutil.copy2(cb, os.path.join(parts, name))
        rec["custom_bgm_file"] = name
    work = snap["work"]
    for m in snap["marks"]:
        e = {"index": m["index"], "text": m.get("text", ""),
             "start": m["start"], "end": m["end"], "duration": m["duration"]}
        if mode in ("graphic", "mixcut"):
            a = os.path.join(parts, "voice_%03d.wav" % m["index"])
            if m.get("audio") and os.path.isfile(m["audio"]) and not os.path.isfile(a):
                shutil.copy2(m["audio"], a)
                e["audio"] = os.path.basename(a)
            png = os.path.join(work, "frame_%03d.png" % m["index"])
            if mode == "graphic" and os.path.isfile(png):
                dst = os.path.join(parts, os.path.basename(png))
                shutil.copy2(png, dst)
                e["frame"] = os.path.basename(dst)
        if mode == "mixcut" and m.get("seg_src"):
            # 源视频是用户自己的文件，不拷贝、只记引用（recut 时校验存在性）
            e["seg_src"] = m["seg_src"]
            e["seg_ss"] = m.get("seg_ss", 0.0)
        rec["marks"].append(e)
    if mode in ("avatar", "pip"):
        base = snap.get("base") or ""
        if base and os.path.isfile(base):
            shutil.copy2(base, os.path.join(parts, "base.mp4"))
            rec["base"] = "base.mp4"
        else:
            raise ValueError("缺少底片素材，无法归档精剪数据")
    if mode == "pip":
        scenes = []
        for sc in snap.get("items") or []:
            item = {"index": sc["index"], "style": sc.get("style", "grad")}
            bg = sc.get("bgImage") or ""
            if bg and os.path.isfile(bg):
                nm = "img_%02d%s" % (sc["index"], os.path.splitext(bg)[1] or ".jpg")
                if not os.path.isfile(os.path.join(parts, nm)):
                    shutil.copy2(bg, os.path.join(parts, nm))
                item["bgImageFile"] = nm
            if sc.get("layout"):
                item["layout"] = sc["layout"]
            scenes.append(item)
        rec["scenes"] = scenes
    with open(os.path.join(parts, "recut.json"), "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, indent=1)
    return parts


def _cut_intervals(src, spans, dst):
    """从一条 mp4 按原时间轴区间取多段无缝拼接（重编码，音画同切）。"""
    n = len(spans)
    fc = ["[0:v]split=%d%s" % (n, "".join("[s%d]" % i for i in range(n))),
          "[0:a]asplit=%d%s" % (n, "".join("[t%d]" % i for i in range(n)))]
    for i, (a, b) in enumerate(spans):
        fc.append("[s%d]trim=start=%.3f:end=%.3f,setpts=PTS-STARTPTS[v%d]" % (i, a, b, i))
        fc.append("[t%d]atrim=start=%.3f:end=%.3f,asetpts=PTS-STARTPTS[w%d]" % (i, a, b, i))
    if n > 1:
        fc.append("".join("[v%d][w%d]" % (i, i) for i in range(n))
                  + "concat=n=%d:v=1:a=1[outv][outa]" % n)
        maps = ["-map", "[outv]", "-map", "[outa]"]
    else:
        maps = ["-map", "[v0]", "-map", "[w0]"]
    engine.run([engine.FF, "-y", "-i", src, "-filter_complex", ";".join(fc), *maps,
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast",
                "-crf", "17", "-r", str(engine.FPS), "-c:a", "pcm_s16le", dst])
    return dst


def recut(out_dir, keep, on_progress=None):
    """精剪重渲染：keep = 保留的句子序号（0 基）。返回 {video_path, duration, qc}。"""
    prog = _Prog(on_progress)
    run_workbench._current_prog = prog
    out_dir = os.path.abspath(out_dir)
    parts = os.path.join(out_dir, "parts")
    meta_path = os.path.join(parts, "recut.json")
    if not os.path.isfile(meta_path):
        raise ValueError("这条成片没有精剪素材（旧版本生成或已清理缓存），请重新生成")
    with open(meta_path, encoding="utf-8") as f:
        rec = json.load(f)
    old = rec.get("marks") or []
    try:
        idxs = sorted({int(k) for k in (keep or [])})
    except (TypeError, ValueError):
        raise ValueError("精剪句序不合法")
    if not idxs or any(i < 0 or i >= len(old) for i in idxs):
        raise ValueError("请至少勾选一句，且勾选须在句数范围内")
    mode = rec.get("mode") or "graphic"
    aspect = engine.set_aspect(rec.get("aspect") or "portrait")
    ms = rec.get("music_style") or "专业"
    me = rec.get("music_energy") or "标准"
    fw = rec.get("fancy_words") or ""
    fst = rec.get("fancy_style") or "金亮"
    cb = os.path.join(parts, rec["custom_bgm_file"]) if rec.get("custom_bgm_file") else ""
    work2 = os.path.join(out_dir, "_recut")
    try:
        # 新时间轴：无缝顺排（与原 marks 口径一致：start=累计、duration=句长）
        new, t = [], 0.0
        for i in idxs:
            m = old[i]
            d = max(0.5, float(m.get("duration") or (m["end"] - m["start"])))
            new.append({"index": m["index"], "text": m.get("text", ""),
                        "start": round(t, 3), "end": round(t + d, 3),
                        "duration": round(d, 3),
                        "audio": os.path.join(parts, m["audio"]) if m.get("audio") else ""})
            t += d
        total = t
        ncut = 1
        while os.path.exists(os.path.join(out_dir, "video-cut%d.mp4" % ncut)):
            ncut += 1
        out_mp4 = os.path.join(out_dir, "video-cut%d.mp4" % ncut)
        if mode == "mixcut":
            # 实景精剪：对保留句重新游标切段（每段余量随新位置变化，不能复用旧偏移）
            vids = [v for v in (rec.get("videos") or []) if os.path.isfile(v)]
            if not vids:
                raise ValueError("原视频素材已移动或删除，无法精剪")
            for e in new:
                if not e["audio"] or not os.path.isfile(e["audio"]):
                    raise ValueError("缺少配音素材，无法精剪")
            _mixcut_plan(new, vids)
            shutil.rmtree(work2, ignore_errors=True)
            os.makedirs(work2, exist_ok=True)
            prog("切段渲染", 15)
            clips, durs = [], []
            for j, e in enumerate(new):
                clip = os.path.join(work2, "clip_%03d.mp4" % e["index"])
                extra = engine.TAIL_PAD if j == len(new) - 1 else engine.XF
                engine.render_video_clip(e["seg_src"], e["seg_ss"], e["duration"],
                                         clip, extra)
                clips.append(clip)
                durs.append(e["duration"])
            engine.build_ass(new, os.path.join(work2, "subs.ass"),
                             fancy_words=fw, fancy_style=fst)
            bgm = engine.build_music(work2, max(1.0, total + 1.5), style=ms,
                                     energy=me, custom_bgm=cb)
            vcat = os.path.join(work2, "video.mp4")
            prog("拼接转场", 50)
            engine.xfade_concat(clips, durs, vcat)
            prog("混音", 65)
            amix = engine.mix_voice_bgm(
                vcat, new, bgm, work2,
                bgm_gain=rec.get("bgm_gain")
                if rec.get("bgm_gain") is not None else 0.22,
                sfx_stem=_sfx_stem(work2, new, {}, total))
            prog("烧字幕", 78)
            vfinal = engine.burn_final(vcat, amix, work2)
            prog("响度归一", 86)
            engine._normalize_loudness(vfinal, out_mp4)
            subs_ref = vcat
        elif mode == "graphic":
            for e in new:
                if not e["audio"] or not os.path.isfile(e["audio"]):
                    raise ValueError("缺少配音素材，无法精剪")
            shutil.rmtree(work2, ignore_errors=True)
            os.makedirs(work2, exist_ok=True)
            prog("渲染画面", 15)
            clips, durs = [], []
            for j, e in enumerate(new):
                png = os.path.join(parts, old[idxs[j]].get("frame") or "")
                if not os.path.isfile(png):
                    raise ValueError("缺少画面素材（第%d句），无法精剪" % (idxs[j] + 1))
                clip = os.path.join(work2, "clip_%03d.mp4" % e["index"])
                extra = engine.TAIL_PAD if j == len(new) - 1 else engine.XF
                engine.render_clip(png, e["duration"], clip, j, extra)
                clips.append(clip)
                durs.append(e["duration"])
            engine.build_ass(new, os.path.join(work2, "subs.ass"),
                             fancy_words=fw, fancy_style=fst)
            bgm = engine.build_music(work2, max(1.0, total + 1.5), style=ms,
                                     energy=me, custom_bgm=cb)
            vcat = os.path.join(work2, "video.mp4")
            prog("拼接转场", 50)
            engine.xfade_concat(clips, durs, vcat)
            prog("混音", 65)
            # 精剪素材里存有原版式（old[idxs[j]]），踩点沿用，保证精剪片音效与首版一致
            _old_scenes = {e["index"]: old[idxs[j]] for j, e in enumerate(new)}
            amix = engine.mix_voice_bgm(
                vcat, new, bgm, work2,
                bgm_gain=rec.get("bgm_gain")
                if rec.get("bgm_gain") is not None else 0.22,
                sfx_stem=_sfx_stem(work2, new, _old_scenes, total))
            prog("烧字幕", 78)
            vfinal = engine.burn_final(vcat, amix, work2)
            prog("响度归一", 86)
            engine._normalize_loudness(vfinal, out_mp4)
            subs_ref = vcat
        else:
            base = os.path.join(parts, rec.get("base") or "base.mp4")
            if not os.path.isfile(base):
                raise ValueError("缺少底片素材，无法精剪")
            shutil.rmtree(work2, ignore_errors=True)
            os.makedirs(work2, exist_ok=True)
            prog("切句", 20)
            cut = _cut_intervals(base, [(old[i]["start"], old[i]["end"]) for i in idxs],
                                 os.path.join(work2, "base_cut.mp4"))
            if mode == "avatar":
                bg = rec.get("bgm_gain")
                _post_relay(cut, new, work2, out_mp4, ms,
                            bgm_gain=bg if bg is not None else 0.12, aspect=aspect,
                            music_energy=me, custom_bgm=cb,
                            fancy_words=fw, fancy_style=fst, sfx_on=True)
                subs_ref = os.path.join(work2, "mixed.mkv")
            else:
                scenes = []
                for sc in rec.get("scenes") or []:
                    item = dict(sc)
                    if sc.get("bgImageFile"):
                        p = os.path.join(parts, sc["bgImageFile"])
                        item["bgImage"] = p if os.path.isfile(p) else None
                    scenes.append(item)
                tmp = os.path.join(work2, "tmp_out")
                os.makedirs(tmp, exist_ok=True)
                r = _pip_compose(cut, new, scenes, work2, tmp, ms, aspect,
                                 music_energy=me, custom_bgm=cb,
                                 fancy_words=fw, fancy_style=fst,
                                 sfx_on=True, avatar_motion=True)
                shutil.move(r, out_mp4)
                subs_ref = os.path.join(work2, "pip_mixed.mkv")
        # QC：从已合格素材重拼，正常应直接过；响度偏了就地补一次归一（不返工重画）
        prog("交付质检", 92)
        import qc as qcmod
        qcmod.set_aspect(aspect)
        cover_path = os.path.join(out_dir, "cover.png")
        ok, rep = qcmod.full_gate(out_mp4, work2,
                                  cover_path if os.path.isfile(cover_path) else "",
                                  total, subs_ref=subs_ref)
        if not ok and "audio" in qcmod.fail_kinds(rep):
            vfix = os.path.join(work2, "final.mkv")
            if os.path.isfile(vfix):
                engine._normalize_loudness(vfix, out_mp4)
                ok, rep = qcmod.full_gate(out_mp4, work2,
                                          cover_path if os.path.isfile(cover_path) else "",
                                          total, subs_ref=subs_ref)
        prog("完成", 100)
        return {"video_path": out_mp4, "duration": round(engine.probe_duration(out_mp4), 2),
                "sentences": len(new), "charged": 0,
                "qc": {"ok": bool(ok), "report": qcmod.format_report(rep)}}
    finally:
        shutil.rmtree(work2, ignore_errors=True)
        run_workbench._current_prog = None


def _mixcut_plan(marks, vids, shift=0.0):
    """批5 实景混剪：每句配音映射到用户视频的一段（游标顺切，素材用尽循环回开头）。

    切片必须覆盖「句长 + 转场余量」：中间句 +XF，末句 +TAIL_PAD，再加 0.15s
    安全边（帧对齐误差）。当前素材剩余不足就换下一个；全部轮完仍不够才报错。
    shift>0 = 返工轮整体后移切片起点，专治源素材里的暗帧/黑帧。
    """
    durs = [engine.probe_duration(v) for v in vids]
    if not durs or max(durs) < 1.0:
        raise ValueError("视频素材太短（不足 1 秒），无法混剪")
    vi, cursor = 0, float(shift)
    n = len(marks)
    for i, m in enumerate(marks):
        extra = engine.TAIL_PAD if i == n - 1 else engine.XF
        need = max(0.5, m["duration"]) + extra + 0.15
        tries = 0
        while cursor + need > durs[vi]:
            vi = (vi + 1) % len(vids)
            cursor = float(shift)
            tries += 1
            if tries > 4 * len(vids) + 4:
                raise ValueError("视频素材不够长：每句至少需要 %.1f 秒连续画面，"
                                 "请把句子改短或补充素材" % need)
        m["seg_src"] = vids[vi]
        m["seg_ss"] = round(cursor, 3)
        m["seg_room"] = round(durs[vi] - cursor, 3)
        cursor += m["duration"] + extra  # 顺切不重叠：下一句跳过本段全部消耗
    return marks


def _mixcut_cover(mark, out_path, rnd=0):
    """实景封面：从第一句切片处取帧，与正片同款模糊铺底（黑边会判死封面 QC）。

    rnd>0 = 返工轮往后挪 0.5s 避开暗帧，但不超出该素材剩余时长。
    """
    off = 0.3 + min(0.5 * rnd, max(0.0, mark.get("seg_room", 1.0) - 0.65))
    engine.run([engine.FF, "-y", "-ss", "%.3f" % (mark.get("seg_ss", 0.0) + off),
                "-i", mark["seg_src"], "-frames:v", "1",
                "-filter_complex", engine.blurfill_fc(fps=False), "-map", "[v]",
                out_path])
    return out_path


def run_workbench(machine_code, *, mode, scenes, title="", caption="", hashtags="",
                  video_type=None, duration_key=None, voice_key=None, music_style=None,
                  music_energy="标准", custom_bgm="", music_track="",
                  aspect="portrait", voice_id=None, avatar_path=None, cover_title="",
                  product_images=None, user_images=None, videos=None,
                  out_dir=None, on_progress=None,
                  job_key="", fancy_words="", fancy_style="金亮",
                  style_id=None, subtitle_lang="zh",
                  podcast_hosts=1, voice_key_b=None,
                  avatar_exposure="full", aigc_wm=True, freeze_id="",
                  cover_intro=False, cover_sign="", cover_template="", cover_bg="",
                  lecture=None, lecture_voice_mode="script",
                  lecture_audio_paths=None, lecture_starts=None, lecture_src="",
                  author_badge=None):
    """工作台主入口。scenes: [{text[,layout]}] 或 [str]（AI文案或用户手写句子列表）。

    返回 {video_path, cover_path, caption_path, title, caption, hashtags,
          charged, balance, duration, qc}
    抛 RelayError（计费/服务端错误，消息已中文）或 RuntimeError/ValueError（本地失败）。
    """
    prog = _Prog(on_progress)
    run_workbench._current_prog = prog

    def _ci(by_index, marks, work, out_path, cover_title=""):
        """WP18：所有封面重画共用模板/署名/底图参数。"""
        return _cover_in(by_index, marks, work, out_path, cover_title,
                         template=cover_template, sign=cover_sign, bg_image=cover_bg)

    mode = {"graphic": "graphic", "avatar": "avatar", "pip": "pip", "mixcut": "mixcut",
            "podcast": "podcast", "lecture": "lecture",
            "纯图文": "graphic", "数字人": "avatar", "画中画": "pip",
            "实景混剪": "mixcut", "混剪": "mixcut", "播客": "podcast",
            "讲义课件": "lecture"}.get(str(mode), str(mode))
    if mode not in ("graphic", "avatar", "pip", "mixcut", "podcast", "lecture"):
        raise ValueError("未知模式：%s" % mode)
    aspect = _norm_aspect(aspect)
    engine.set_aspect(aspect)
    if custom_bgm:
        if not os.path.exists(custom_bgm):
            raise ValueError("上传的背景音乐文件不存在，请重新选择")
        if os.path.getsize(custom_bgm) > 32 * 1048576:
            raise ValueError("背景音乐不能超过 32MB")

    # 场景归一：[{text|say[,layout]}|str] → engine 场景（say 字段是 tts_all 的输入契约）
    items = []
    for sc in scenes or []:
        if isinstance(sc, dict):
            say = (sc.get("text") or sc.get("say") or "").strip() if isinstance(
                sc.get("text") or sc.get("say"), str) else str(sc.get("text") or sc.get("say") or "").strip()
            item = {"say": say}
            if sc.get("layout"):
                item["layout"] = str(sc["layout"]).strip()
            # WP5 双语：英文台词（可选）。zh-en 模式下缺 text_en 的句子走翻译回退。
            if sc.get("text_en"):
                item["text_en"] = str(sc["text_en"]).strip()
        else:
            say = str(sc or "").strip()
            item = {"say": say}
        if say:
            items.append(item)
    if not items:
        raise ValueError("文案为空：请先生成或填写口播文案")
    # video_type 真正影响画面：配色板按句轮转 + 版式倾向（修复此前忽略 video_type 的断层）
    vtype = specmod.VIDEO_TYPES.get(video_type) or {}
    palette = vtype.get("palette") or []
    # 版式名收敛到 visual 认识的 hero/comparison/flow/stat。
    # 旧版把 "title/product/scene/price/deck/paper/brand" 原样塞给 visual，
    # visual 全当不认识 → 8 套版式全部退化成 hero（"纯图文像单一幻灯片"的根因）。
    base_layout = specmod.norm_layout(vtype.get("layout"))
    # WP1：给了 style_id 时以风格目录的 layout/theme/subtitle 覆盖 video_type 推导结果
    # （video_type 仍决定文案结构与句数）。不传 style_id 时行为与从前完全一致。
    style_ov = None
    if style_id:
        try:
            style_ov = specmod.style_to_spec(style_id)
        except Exception:
            style_ov = None
    try:
        _prules = pronunciation.load()
    except Exception:
        _prules = {}
    for i, sc in enumerate(items):
        sc["index"] = i
        sc["speak"] = pronunciation.apply(sc["say"], _prules)  # 纠偏后读音（字幕仍用 say 原文）
        if style_ov:
            sc["style"] = style_ov["theme"]
            sc["layout"] = specmod.norm_layout(style_ov["layout"])
        else:
            if palette:
                sc["style"] = palette[i % len(palette)]
            sc["layout"] = (specmod.norm_layout(sc.get("layout"))
                            if sc.get("layout") else base_layout)
            # EVA 吸收：文字类版式的句子按 ~1/3 密度混入动效版式（数字句滚轮、
            # 其余打字机/撒花/盖章轮换），打破"纯图文=单一幻灯片"的匀质感。
            # AI 已点名 layout / 风格目录覆盖 / 结构版式（comparison/flow 等）时不介入。
            if sc["layout"] in ("hero", "stat") and i > 0 and i < len(items) - 1 \
                    and i % 3 == 2 and not sc.get("layout"):
                import re as _re
                _has_num = bool(_re.search(r"\d", str(sc.get("say") or sc.get("title") or "")))
                if _has_num:
                    sc["layout"] = "odometer"
                else:
                    sc["layout"] = ("typing", "confetti", "stamp")[i % 3]
    by_index = {sc["index"]: sc for sc in items}

    # WP19 作者标识：左上安全区昵称+头像（both|nick|avatar|off），每句画面都带
    if isinstance(author_badge, dict) and author_badge.get("mode") in ("both", "nick", "avatar", "off"):
        for sc in items:
            sc["author_badge"] = dict(author_badge)

    # WP6 播客：画面统一用 podcast 版式（唱片 + 声波）；未指定 style 时主题走 ember/prism
    if mode == "podcast":
        _pod_themes = ["ember", "prism", "aurora", "ocean"]
        for i, sc in enumerate(items):
            sc["layout"] = "podcast"
            if not style_ov:
                sc["style"] = _pod_themes[i % len(_pod_themes)]

    # WP17 讲义课件：scenes 已由 lecture.build_scenes 建好（章节开场页 + 逐页讲稿 +
    # 导航条 + 重点指示），这里只重建 index / 纠偏读音，并记住逐页页图当底片。
    lec_plan = None
    if mode == "lecture":
        import lecture as lectmod
        lec = lectmod.load_lecture(lecture) if isinstance(lecture, str) else lecture
        if not lec or not lec.get("pages"):
            raise ValueError("讲义课件未导入或页图已丢失，请重新导入")
        _scenes, lec_plan = lectmod.build_scenes(
            lec, work=os.path.join(APPDATA, "lectures_plan"))
        # 保留调用方传进来的讲稿（scenes[].say）覆盖 build_scenes 的默认文本：
        # scenes[0] 是章节开场页，不说话；讲稿按 1基页号对 items[0..n-1] 逐页对齐。
        for i in range(1, len(_scenes)):
            src = items[i - 1] if i - 1 < len(items) else None
            if src and str(src.get("say") or "").strip():
                _scenes[i]["say"] = str(src["say"]).strip()
            if src and str(src.get("text") or "").strip():
                _scenes[i]["text"] = str(src["text"]).strip()
        items = _scenes
        for i, sc in enumerate(items):
            sc["index"] = i
            sc["speak"] = pronunciation.apply(sc["say"], _prules) if sc.get("say") else ""
            sc["layout"] = specmod.norm_layout(sc.get("layout"))
        by_index = {sc["index"]: sc for sc in items}
        if isinstance(author_badge, dict):
            for sc in items:
                sc["author_badge"] = dict(author_badge)

    # 素材：graphic 用 user_images 当底片（循环就近）；pip 必须 product_images
    imgs = [os.path.abspath(p) for p in (product_images or user_images or [])
            if p and os.path.exists(p)]
    if mode == "pip" and not imgs:
        raise ValueError("商品讲解需要至少 1 张商品图")
    vids = [os.path.abspath(p) for p in (videos or []) if p and os.path.exists(p)]
    if mode == "mixcut" and not vids:
        raise ValueError("实景混剪需要至少 1 个视频素材")
    if imgs and mode != "lecture":  # lecture 每页底片已由 build_scenes 指定，不覆盖
        for sc in items:
            sc["bgImage"] = imgs[sc["index"] % len(imgs)]

    out_dir = os.path.abspath(out_dir or os.path.join(APPDATA, "output"))
    os.makedirs(out_dir, exist_ok=True)
    out_dir = _uniq_out_dir(out_dir)
    work = os.path.join(out_dir, "_work")
    os.makedirs(work, exist_ok=True)

    try:
        # ── 1. 配音（预设=本地引擎；克隆=服务端 DashScope；lecture=逐页录音/整段录音）──
        if mode == "lecture" and lec_plan and lec_plan.get("mode") in ("audio", "whole"):
            import lecture as lectmod
            if lec_plan.get("mode") == "whole" and lecture_src:
                lec_plan = dict(lec_plan, path=lecture_src)
            marks, full_wav = lectmod.build_voice(
                lec, lec_plan, work, on_progress=lambda s, p: prog(s, p))
        elif voice_id:
            marks, full_wav = _cloned_marks(items, machine_code, voice_id, work, prog)
        else:
            marks, full_wav = _preset_marks(items, work, voice_key, prog,
                                            machine_code=machine_code,
                                            voice_key_b=voice_key_b,
                                            hosts=(podcast_hosts if mode == "podcast" else 1))
        total_secs = marks[-1]["end"]
        if mode == "lecture":
            # 开场页 mark（index=0 无声）放最前；后续 mark 时间轴整体后移，字幕跟随讲稿不变
            intro = _lecture_intro_mark(work)
            shift = intro["end"]
            for m in marks:
                m["start"] = round(m["start"] + shift, 3)
                m["end"] = round(m["end"] + shift, 3)
            marks.insert(0, intro)
            total_secs = marks[-1]["end"]  # 计费含开场页时长        # WP5 双语：把每句英文台词贴到 mark 上（字幕 build_ass 用），时间轴不变
        for m in marks:
            sc = by_index.get(m.get("index"))
            if sc and sc.get("text_en"):
                m["text_en"] = sc["text_en"]
        prog("准备画面", 55 if mode == "graphic" else 35)

        # ── 2. 出片 + 质检（不通过就分级返工，改到通过为止）──
        charged = balance = None
        qc_report = None
        qc_ok = False
        expect = specmod.DURATIONS.get(duration_key, 0)
        cover = os.path.join(work, "cover.png")
        # paper（纸片）主题底色本来就浅，过白阈值放宽，否则自己画的好封面被判死
        cover_white = 60 if any(sc.get("style") == "paper" for sc in items) else 35
        import qc as qcmod
        qcmod.set_aspect(aspect)

        def gate(mp4, subs_ref=None):
            return qcmod.full_gate(mp4, work, cover, expect,
                                   subs_ref=subs_ref, cover_max_white=cover_white)

        if mode in ("graphic", "mixcut", "podcast", "lecture"):
            if mode == "mixcut":
                _mixcut_plan(marks, vids)
            out_mp4 = os.path.join(out_dir, "video.mp4")
            engine.compose(marks, by_index, work, out_mp4,
                           music_style=music_style or "专业",
                           music_energy=music_energy, custom_bgm=custom_bgm,
                           track=music_track,
                           cover_title=cover_title,
                           fancy_words=fancy_words, fancy_style=fancy_style,
                           cover_from_mark=(mode == "mixcut"),
                           subtitle_lang=subtitle_lang,
                           aigc_wm=aigc_wm,
                           cover_template=cover_template, cover_sign=cover_sign,
                           cover_bg=cover_bg)
            prog("交付质检", 90)
            subs_ref = os.path.join(work, "video.mp4")
            ok, rep = gate(out_mp4, subs_ref)
            for rnd in range(2):
                if ok:
                    break
                kinds = qcmod.fail_kinds(rep)
                prog("自动返工 · 第%d轮（%s）" % (rnd + 1, "、".join(kinds)), 94)
                try:
                    if "video" in kinds:
                        # 整段重合成：换运镜相位 + 提亮一档，专治黑帧/过暗；
                        # 实景模式改切片起点（shift），实拍素材没有「运镜」可调
                        if mode == "mixcut":
                            _mixcut_plan(marks, vids, shift=0.6 * (rnd + 1))
                        engine.compose(marks, by_index, work, out_mp4,
                                       music_style=music_style or "专业",
                                       music_energy=music_energy, custom_bgm=custom_bgm,
                                       track=music_track,
                                       cover_title=cover_title, rework=rnd + 1,
                                       fancy_words=fancy_words, fancy_style=fancy_style,
                                       cover_from_mark=(mode == "mixcut"),
                           subtitle_lang=subtitle_lang, aigc_wm=aigc_wm)
                    elif "subs" in kinds:
                        _subtitle_pass(subs_ref, os.path.join(work, "audio.wav"),
                                       work, out_mp4)
                    elif "audio" in kinds:
                        engine._normalize_loudness(os.path.join(work, "final.mkv"), out_mp4)
                    if "cover" in kinds:
                        if mode == "mixcut":
                            _mixcut_cover(marks[0], cover, rnd + 1)
                        else:
                            _ci(by_index, marks, work, cover, cover_title)
                except Exception as e:
                    rep = rep + [{"ok": False, "kind": "system", "item": "返工异常",
                                  "detail": str(e)[-160:]}]
                    break
                ok, rep = gate(out_mp4, subs_ref)
            qc_ok = bool(ok)
            qc_report = {"ok": qc_ok, "report": qcmod.format_report(rep)}
            prog("秒数记账", 96)
            # BYOK 社区版（自带密钥，老板 12-13 开源拍板）：零计费，不碰 relay。
            import byok as _byok_mod
            if _byok_mod.is_byok():
                charged, balance = 0, -1
            elif qc_ok:
                if freeze_id:
                    # WP23 按成片真实时长结算（多退少不补），预扣已在提交时冻结
                    try:
                        real = round(float(engine.probe_duration(out_mp4) or total_secs), 2)
                    except Exception:
                        real = round(total_secs, 2)
                    rr = relay_client.credits_settle(machine_code, freeze_id, real)
                    charged, balance = rr["charged"], rr["balance"]
                else:
                    r = relay_client.charge_video(machine_code, round(total_secs, 2),
                                                  idem=(job_key or None))
                    charged, balance = r["charged"], r["balance"]
            else:
                # 返工到底仍不过闸：成片照给（用户要的是能发的视频），但不扣秒
                charged = 0
                if freeze_id:
                    try:
                        balance = relay_client.credits_unfreeze(machine_code, freeze_id)["balance"]
                    except Exception:
                        balance = None
                else:
                    try:
                        balance = relay_client.balance(machine_code)
                    except Exception:
                        balance = None
        else:
            if not avatar_path or not os.path.exists(avatar_path):
                raise ValueError("请选择数字人形象照片")
            prog("上传素材", 40)
            gen = relay_client.generate(
                machine_code, avatar_path, full_wav,
                on_progress=lambda s, p: prog(s, 40 + int(p * 0.25)),
                resolution="720P", idem=(job_key or None))
            charged, balance = gen["charged"], gen["balance"]
            _ci(by_index, marks, work, cover, cover_title)
            if mode == "avatar":
                out_mp4 = os.path.join(out_dir, "video.mp4")
                subs_ref = os.path.join(work, "mixed.mkv")

                def redo(_rnd=0):
                    return _post_relay(gen["video_path"], marks, work, out_mp4,
                                       music_style, bgm_gain=0.12, aspect=aspect,
                                       music_energy=music_energy, custom_bgm=custom_bgm,
                                       fancy_words=fancy_words, fancy_style=fancy_style,
                                       music_track=music_track, sfx_on=True)
            else:
                out_mp4 = os.path.join(out_dir, "video.mp4")
                subs_ref = os.path.join(work, "pip_mixed.mkv")

                def redo(_rnd=0):
                    return _pip_compose(gen["video_path"], marks, items, work, out_dir,
                                        music_style, aspect,
                                        music_energy=music_energy, custom_bgm=custom_bgm,
                                        fancy_words=fancy_words, fancy_style=fancy_style,
                                        music_track=music_track, sfx_on=True,
                                        avatar_motion=True)
            out_mp4 = redo()
            # avatar/pip 补齐交付质检（此前 qc_report 恒为 None，前端无质检反馈）
            prog("交付质检", 90)
            ok, rep = gate(out_mp4, subs_ref)
            for rnd in range(2):
                if ok:
                    break
                kinds = qcmod.fail_kinds(rep)
                prog("自动返工 · 第%d轮（%s）" % (rnd + 1, "、".join(kinds)), 94)
                try:
                    # 贴片全在本地：整段重做（含混音/字幕/响度），不再调云端
                    out_mp4 = redo(rnd + 1)
                    if "cover" in kinds:
                        _ci(by_index, marks, work, cover, cover_title)
                except Exception as e:
                    rep = rep + [{"ok": False, "kind": "system", "item": "返工异常",
                                  "detail": str(e)[-160:]}]
                    break
                ok, rep = gate(out_mp4, subs_ref)
            qc_ok = bool(ok)
            qc_report = {"ok": qc_ok, "report": qcmod.format_report(rep)}

        # ── 3. 交付物落盘（封面/文案进交付目录，_work 随后清理）──
        cover_path = os.path.join(out_dir, "cover.png")
        try:
            if os.path.exists(cover) and os.path.getsize(cover) > 0:
                shutil.copy2(cover, cover_path)
            else:
                _ci(by_index, marks, work, cover_path, cover_title)
        except Exception:
            cover_path = ""
        # WP18 封面片头：开关开启时在 QC 之后拼 0.15s 封面帧；字幕参照仍用原片，避免时间轴错位。
        if cover_intro:
            out_mp4 = _prepend_cover_video(out_mp4, cover_path or cover, work)
        caption_path = os.path.join(out_dir, "文案.txt")
        with open(caption_path, "w", encoding="utf-8") as f:
            f.write((title or "未命名") + "\n\n" + (caption or "") + "\n")
            if hashtags:
                f.write("\n" + hashtags + "\n")

        # 精剪原料归档（失败不影响交付：成片已好，只是这条不能用✂精剪）
        parts_dir = ""
        try:
            parts_dir = _archive_parts(out_dir, {
                "mode": mode, "aspect": aspect, "marks": marks, "work": work,
                "items": items,
                "base": (gen or {}).get("video_path", "") if mode in ("avatar", "pip") else "",
                "music_style": music_style or "专业", "music_energy": music_energy,
                "bgm_gain": {"graphic": 0.22, "mixcut": 0.22, "avatar": 0.12}.get(mode),
                "custom_bgm": custom_bgm, "cover_title": cover_title,
                "fancy_words": fancy_words, "fancy_style": fancy_style,
                "title": title, "caption": caption, "hashtags": hashtags,
                "videos": vids})
        except Exception:
            parts_dir = ""

        dur = engine.probe_duration(out_mp4)
        prog("完成", 100)
        return {"video_path": out_mp4, "cover_path": cover_path,
                "caption_path": caption_path, "title": title,
                "caption": caption, "hashtags": hashtags,
                "charged": charged, "balance": balance,
                "duration": round(dur, 2), "qc": qc_report,
                "out_dir": out_dir, "parts_dir": parts_dir}
    finally:
        try:
            shutil.rmtree(work, ignore_errors=True)
        except Exception:
            pass
        run_workbench._current_prog = None


if __name__ == "__main__":
    # 冒烟：python pipeline.py graphic "主题"  → 走 mock 不可用（graphic 不上网），本地全链
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["graphic", "avatar", "pip"])
    ap.add_argument("--mc", default="SMOKE-DEV")
    ap.add_argument("--avatar", default=None)
    ap.add_argument("--images", default="")
    ap.add_argument("--voice", default=None, help="克隆 voice_id")
    ap.add_argument("--aspect", default="portrait")
    a = ap.parse_args()
    r = run_workbench(a.mc, mode=a.mode,
                      scenes=["深夜的巷子口，那碗馄饨还冒着热气。",
                              "皮薄馅大，一口下去汤汁四溢。",
                              "老板娘说，再晚也有热饭吃。",
                              "城市的温柔，就藏在这碗深夜食堂里。"],
                      title="深夜食堂的一碗馄饨", caption="深夜放毒 #深夜食堂",
                      hashtags="#深夜食堂 #馄饨 #城市温柔",
                      video_type="门店日常", duration_key="15秒",
                      voice_key="亲切女声", music_style="温情",
                      aspect=a.aspect, voice_id=a.voice,
                      avatar_path=a.avatar,
                      user_images=[p for p in a.images.split(",") if p],
                      on_progress=lambda s, p: print("[%3d%%] %s" % (p, s), flush=True))
    print(json.dumps(r, ensure_ascii=False, indent=1))
