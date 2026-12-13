# -*- coding: utf-8 -*-
r"""WP17 讲义课件：把 PPTX / PDF 课件直接变成逐页讲稿课程视频。

导入（import_lecture）：
  · PDF  —— PyMuPDF 逐页渲染成页图（版式 100% 还原）
  · PPTX —— python-pptx 读形状/文本/图片 + PIL 自绘页图（本机无 LibreOffice，
            不能整页转图，所以按形状坐标重排；文本/图片/位置保留，复杂动画丢弃）
  约束：单文件 ≤100MB、≤100 页；超出返回明确中文错误。

三种声音来源（run_workbench mode="lecture"）：
  script   逐页讲稿配音 —— 每页给一段讲稿，管线 TTS 配音（默认）
  audio    逐页录音     —— 每页一段 wav/mp3，按页长拼接
  whole    整段录音     —— 一整条录音 + 每页开始时间（秒），按时间点切段

讲稿重点指示（两种，写进 scene["emph"]）：
  box   重点框  —— 在页图上画一个高亮圆角框（emph=[x,y,w,h]，页图归一化 0~1）
  zoom  局部放大 —— 把该区域裁切放大铺满画面（emph 同上）

出片：本地合成（与纯图文同一 0.2x 计费档）；字幕跟随讲稿原文；
      首页前插一张「章节开场页」（课程标题 + 第 1 页缩略），每页右下角带课程导航条。
"""
import json
import os
import subprocess
import time

MAX_MB = 100
MAX_PAGES = 100


class LectureError(ValueError):
    """课件导入/出片失败（消息已中文，可直接展示给用户）。"""


def _store_dir():
    """课件导入产物目录：%APPDATA%\\WeikeDigitalHuman\\lectures\\<slug>\\。"""
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "WeikeDigitalHuman", "lectures")


def _probe_pages(path, ext):
    """只读页数，不落盘（超页快速失败）。"""
    if ext == "pdf":
        import fitz
        with fitz.open(path) as doc:
            return doc.page_count
    if ext == "pptx":
        from pptx import Presentation
        return len(Presentation(path).slides)
    raise LectureError("暂只支持 PPTX / PDF 课件，收到的是 .%s" % ext)


def _render_pdf(path, out_dir):
    import fitz
    pages = []
    with fitz.open(path) as doc:
        for i, page in enumerate(doc):
            # 页面按高 1600 等比缩放（竖版课件清晰、横版也不糊）
            zoom = 1600.0 / max(1, page.rect.height)
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            out = os.path.join(out_dir, "page_%03d.png" % (i + 1))
            pix.save(out)
            pages.append({"index": i + 1, "image": out,
                          "text": page.get_text().strip()})
    return pages


def _render_pptx(path, out_dir):
    """PPTX → 页图。无 LibreOffice，用 python-pptx 读形状 + PIL 自绘：
    纯色/渐变背景 + 图片（原位缩放）+ 文本框（自动换行、居左/居中）。
    形状坐标按 EMU→像素等比映射，版式还原到「能看清、能讲课」的程度。
    """
    from pptx import Presentation
    from pptx.util import Emu
    from PIL import Image, ImageDraw, ImageFont

    prs = Presentation(path)
    SW = prs.slide_width
    SH = prs.slide_height
    if not SW or not SH:
        SW, SH = Emu(9144000), Emu(6858000)  # 10×7.5 英寸默认
    # 画布：短边 1080，等比（16:9 → 1080×1920 之外的横版课件给 1080×~810）
    if SW >= SH:
        CW, CH = 1280, max(720, int(1280 * SH / SW))
    else:
        CH, CW = 1600, max(900, int(1600 * SW / SH))
    px = lambda emu: int(CW * emu / SW)   # noqa: E731
    py = lambda emu: int(CH * emu / SH)   # noqa: E731

    def _font(size_pt, bold=False):
        # PPT 字号是磅值；画布短边对齐 1080/1280 基准，字号按画布/幻灯宽度比缩放
        scale = CW / (SW / 914400 * 72.0)   # 画布像素 / 幻灯点数
        px_size = max(14, min(160, int(size_pt * scale)))
        for p in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf"):
            if os.path.exists(p):
                try:
                    return ImageFont.truetype(p, px_size, index=0)
                except Exception:
                    break
        return ImageFont.load_default()

    def _wrap(draw, text, font, max_w):
        lines = []
        for para in str(text).split("\n"):
            cur = ""
            for ch in para:
                if draw.textlength(cur + ch, font=font) > max_w and cur:
                    lines.append(cur)
                    cur = ch
                else:
                    cur += ch
            lines.append(cur)
        return lines

    def _shape_text(shape, draw):
        if not shape.has_text_frame:
            return []
        out = []
        for para in shape.text_frame.paragraphs:
            txt = "".join(r.text for r in para.runs) or para.text
            if not txt.strip():
                continue
            sz = 18
            bold = False
            for r in para.runs:
                if r.font.size:
                    sz = r.font.size.pt
                if r.font.bold:
                    bold = True
                break
            color = (28, 30, 40)
            try:
                if para.runs and para.runs[0].font.color and para.runs[0].font.color.rgb:
                    c = para.runs[0].font.color.rgb
                    color = (c[0], c[1], c[2])
            except Exception:
                pass
            out.append((txt, sz, bold, color, para.alignment))
        return out

    pages = []
    tmp_img = os.path.join(out_dir, "_imgs")
    os.makedirs(tmp_img, exist_ok=True)
    for i, slide in enumerate(prs.slides):
        img = Image.new("RGB", (CW, CH), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        # 背景：读 slide 背景 XML 里的纯色填充（读不到就白底，不致命）
        try:
            bg = slide.background.fill
            if bg.type is not None and str(bg.type) == "MSO_FILL.SOLID (1)":
                c = bg.fore_color.rgb
                img.paste((c[0], c[1], c[2]), (0, 0, CW, CH))
        except Exception:
            pass
        for shape in slide.shapes:
            try:
                x, y = px(shape.left or 0), py(shape.top or 0)
                w, h = px(shape.width or 0), py(shape.height or 0)
            except Exception:
                continue
            if shape.shape_type == 13 or shape.__class__.__name__ == "Picture":  # PICTURE
                try:
                    blob = shape.image.blob
                    ext = os.path.splitext(shape.image.filename or "a.png")[1] or ".png"
                    ip = os.path.join(tmp_img, "s%02d_%s" % (i, abs(hash((x, y, w, h, len(blob)))) % 10**8) + ext)
                    with open(ip, "wb") as f:
                        f.write(blob)
                    pim = Image.open(ip).convert("RGB")
                    if w > 4 and h > 4:
                        pim = pim.resize((w, h))
                        img.paste(pim, (x, y))
                except Exception:
                    pass
                continue
            if not shape.has_text_frame:
                continue
            ty = y
            for txt, sz, bold, color, align in _shape_text(shape, draw):
                f = _font(sz, bold)
                for ln in _wrap(draw, txt, f, max(40, w)):
                    draw.text((x, ty), ln, font=f, fill=color)
                    ty += int(f.size * 1.3)
        out = os.path.join(out_dir, "page_%03d.png" % (i + 1))
        img.save(out)
        # 全文文本（给 AI 补讲稿当上下文，避免编造课件里没有的事实）
        full = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                t = shape.text_frame.text.strip()
                if t:
                    full.append(t)
        pages.append({"index": i + 1, "image": out, "text": "\n".join(full)})
    return pages


def import_lecture(path, slug=None):
    """导入课件 → {pages:[{index,image,text}], title, source, imported_at}。

    title 取文件名（去扩展名）；产物落 %APPDATA%\\WeikeDigitalHuman\\lectures\\<slug>\\。
    """
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise LectureError("课件文件不存在：%s" % path)
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    if ext not in ("pdf", "pptx"):
        raise LectureError("暂只支持 PPTX / PDF 课件，收到的是 .%s" % ext)
    size_mb = os.path.getsize(path) / 1048576.0
    if size_mb > MAX_MB:
        raise LectureError("课件太大（%.1fMB），不能超过 %dMB" % (size_mb, MAX_MB))
    n = _probe_pages(path, ext)
    if n > MAX_PAGES:
        raise LectureError("课件有 %d 页，最多支持 %d 页；请拆分后分别导入" % (n, MAX_PAGES))
    if n == 0:
        raise LectureError("课件里没有可用的页面")
    title = os.path.splitext(os.path.basename(path))[0][:60]
    slug = slug or ("%s_%s" % (time.strftime("%Y%m%d%H%M%S"), abs(hash(path)) % 99999))
    out_dir = os.path.join(_store_dir(), slug)
    os.makedirs(out_dir, exist_ok=True)
    pages = _render_pdf(path, out_dir) if ext == "pdf" else _render_pptx(path, out_dir)
    meta = {"title": title, "source": path, "ext": ext, "imported_at": time.time(),
            "pages": pages, "slug": slug}
    with open(os.path.join(out_dir, "lecture.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
    return meta


def load_lecture(slug):
    """按 slug 读回已导入课件（页图仍在磁盘上）。"""
    p = os.path.join(_store_dir(), slug, "lecture.json")
    if not os.path.isfile(p):
        raise LectureError("课件未导入或已清理：%s" % slug)
    with open(p, encoding="utf-8") as f:
        meta = json.load(f)
    pages = [pg for pg in meta.get("pages", []) if os.path.isfile(pg.get("image", ""))]
    if not pages:
        raise LectureError("课件页图已丢失，请重新导入")
    meta["pages"] = pages
    return meta


# ── 讲稿 → 出片场景 ────────────────────────────────────────────────

def _nav_scene(meta, work):
    """章节开场页：课程标题大字 + 第 1 页缩略，插在正片最前。"""
    pages = meta["pages"]
    return {"index": 0, "say": "", "text": "",
            "layout": "lecture_intro",
            "title": meta.get("title") or "课程",
            "sub": "共 %d 页 · 全程讲解" % len(pages),
            "bgImage": pages[0]["image"] if pages else "",
            "chapter": meta.get("title") or "", "page_no": 0, "page_total": len(pages)}


def _emph_of(pg):
    """页里带的讲稿重点：emph=[x,y,w,h]（页图归一化 0~1）+ emph_mode=box|zoom。"""
    if not isinstance(pg, dict):
        return None
    e = pg.get("emph")
    mode = str(pg.get("emph_mode") or "box")
    if isinstance(e, (list, tuple)) and len(e) == 4:
        try:
            box = [max(0.0, min(1.0, float(v))) for v in e]
            if box[2] > 0.02 and box[3] > 0.02:
                return {"mode": mode if mode in ("box", "zoom") else "box", "box": box}
        except (TypeError, ValueError):
            pass
    return None


def build_scenes(meta, scripts=None, audio_mode="script", audio_paths=None,
                 starts=None, work=None):
    """讲稿/录音 → pipeline.run_workbench 的 scenes。

    scripts  : {页号(1基): "这页讲…"} 或 [每页一段]（缺页沿用课件原文首句）
    audio_paths: {页号: wav路径}（audio_mode="audio"）
    starts   : [每页开始秒]（audio_mode="whole"，长度 = 页数，首项应为 0）
    返回 (scenes, audio_plan)；audio_plan 供 pipeline 出音轨，script 模式为 None。
    """
    pages = meta["pages"]
    n = len(pages)
    work = work or os.path.join(_store_dir(), meta.get("slug") or "tmp", "_plan")
    os.makedirs(work, exist_ok=True)
    total = n + 1  # + 章节开场页

    # 讲稿归一：dict / list 都收成 {页号: 文本}
    sc_map = {}
    if isinstance(scripts, dict):
        for k, v in scripts.items():
            try:
                sc_map[int(k)] = str(v or "").strip()
            except (TypeError, ValueError):
                continue
    elif isinstance(scripts, (list, tuple)):
        for i, v in enumerate(scripts[:n]):
            if str(v or "").strip():
                sc_map[i + 1] = str(v).strip()

    def _text(i):
        return sc_map.get(i) or (pages[i - 1].get("text") or "").strip().split("\n")[0][:120]

    scenes = [_nav_scene(meta, work)]
    for i, pg in enumerate(pages, start=1):
        emph = _emph_of(pg)
        sc = {"index": i, "say": _text(i), "text": _text(i),
              "layout": "lecture", "bgImage": pg["image"],
              "chapter": meta.get("title") or "",
              "page_no": i, "page_total": n,
              "chapter_start": i == 1 or str(pg.get("chapter", "") or "") !=
              str(pages[i - 2].get("chapter", "") or "")}
        if emph:
            sc["emph"] = emph["box"]
            sc["emph_mode"] = emph["mode"]
        scenes.append(sc)

    plan = None
    if audio_mode == "audio":
        paths = audio_paths or {}
        got = []
        for i in range(1, n + 1):
            p = paths.get(i) or (paths.get(str(i)) if isinstance(paths, dict) else None)
            if not p or not os.path.isfile(p):
                raise LectureError("第 %d 页缺少录音文件" % i)
            got.append(os.path.abspath(p))
        plan = {"mode": "audio", "paths": got}
    elif audio_mode == "whole":
        st = [float(x) for x in (starts or [])]
        if len(st) != n or any(st[i] > st[i + 1] for i in range(n - 1)) or st[0] > 0.05:
            raise LectureError("整段录音需要按页给出开始时间（首项 0，逐页递增）")
        plan = {"mode": "whole", "starts": st}
    return scenes, plan


def _ff():
    try:
        import engine
        if engine.FF:
            return engine.FF
    except Exception:
        pass
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def build_voice(meta, plan, work, on_progress=None):
    """audio/whole 两种声音来源 → (marks, full_wav)。script 模式交给管线正常 TTS。"""
    import wave
    os.makedirs(work, exist_ok=True)
    pages = meta["pages"]
    n = len(pages)

    def _dur(p):
        try:
            import engine
            return float(engine.probe_duration(p))
        except Exception:
            pass
        with wave.open(p, "rb") as w:
            return w.getnframes() / float(w.getframerate() or 24000)

    if plan["mode"] == "audio":
        marks, cursor, wavs = [], 0.0, []
        for i, p in enumerate(plan["paths"], start=1):
            d = _dur(p)
            txt = (pages[i - 1].get("text") or "").strip().split("\n")[0][:120]
            marks.append({"index": i, "text": txt, "audio": p,
                          "start": round(cursor, 3), "end": round(cursor + d, 3),
                          "duration": round(d, 3), "backend": "lecture_audio"})
            wavs.append(p)
            cursor += d
        full = os.path.join(work, "voice_full.wav")
        _concat(wavs, full)
        return marks, full

    # whole：一条整录音按 starts 切段（-ss/-t 流式拷音频，重编码统一 24k mono）
    src = plan.get("path") or plan.get("audio") or ""
    if not src or not os.path.isfile(src):
        raise LectureError("整段录音文件不存在")
    st = plan["starts"] + [None]
    marks, cursor, wavs = [], 0.0, []
    total = _dur(src)
    for i in range(n):
        a = st[i]
        b = st[i + 1] if st[i + 1] is not None else total
        d = max(0.4, b - a)
        out = os.path.join(work, "lec_%03d.wav" % i)
        subprocess.run([_ff(), "-y", "-ss", "%.3f" % a, "-t", "%.3f" % d, "-i", src,
                        "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le", out],
                       capture_output=True)
        if not os.path.isfile(out):
            raise LectureError("第 %d 页录音切段失败" % (i + 1))
        d = _dur(out)
        txt = (pages[i].get("text") or "").strip().split("\n")[0][:120]
        marks.append({"index": i + 1, "text": txt, "audio": out,
                      "start": round(cursor, 3), "end": round(cursor + d, 3),
                      "duration": round(d, 3), "backend": "lecture_whole"})
        wavs.append(out)
        cursor += d
    full = os.path.join(work, "voice_full.wav")
    _concat(wavs, full)
    return marks, full


def _concat(wavs, out, sr=24000):
    if len(wavs) == 1:
        subprocess.run([_ff(), "-y", "-i", wavs[0], "-ar", str(sr), "-ac", "1",
                        "-c:a", "pcm_s16le", out], capture_output=True)
        return out
    ins, fc = [], ""
    for i, w in enumerate(wavs):
        ins += ["-i", w]
        fc += ("[%d:a]aresample=%d,aformat=sample_fmts=s16:sample_rates=%d:"
               "channel_layouts=mono[a%d];" % (i, sr, sr, i))
    fc += "".join("[a%d]" % i for i in range(len(wavs)))
    fc += "concat=n=%d:v=0:a=1[out]" % len(wavs)
    subprocess.run([_ff(), "-y", *ins, "-filter_complex", fc, "-map", "[out]", out],
                   capture_output=True)
    return out
