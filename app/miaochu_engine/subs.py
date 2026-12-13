# -*- coding: utf-8 -*-
"""ASS 字幕生成：精确对齐配音起止，支持竖版/横版/方版三套画幅。"""
import json
import os
import shutil
import sys

# 字幕样式按画幅调：字号/边距随分辨率走，横屏不能照抄竖版
STYLES = {
    "portrait":  {"res": (1080, 1920), "body": 58, "title": 84,
                  "bmargin": (110, 110, 420), "tmargin": (80, 80, 300),
                  "max_chars": 14},
    "landscape": {"res": (1920, 1080), "body": 48, "title": 72,
                  "bmargin": (120, 120, 180), "tmargin": (80, 80, 120),
                  "max_chars": 22},
    "square":    {"res": (1080, 1080), "body": 52, "title": 76,
                  "bmargin": (90, 90, 300), "tmargin": (70, 70, 220),
                  "max_chars": 16},
}

HEAD = """[Script Info]
ScriptType: v4.00+
PlayResX: {rx}
PlayResY: {ry}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Body,{font},{bfs},&H00FFFFFF,&H00FFFFFF,&H00000000,&HC0000000,-1,0,0,0,100,100,1,0,1,4,2,2,{bl},{br},{bv},1
Style: Title,{font},{tfs},&H00FFD24A,&H00FFD24A,&H00000000,&H80000000,-1,0,0,0,100,100,1,0,1,5,2,8,{tl},{tr},{tv},1

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""

# 字幕字体：系统有微软雅黑就用（观感最正），没有就随包 DouyinSans。
# libass 只认 FontName 精确匹配，缺字体时不报错、直接把中文丢成方框，
# 所以字体名由我们自己定，并在滤镜里补 fontsdir 指到随包字体。
_FONT_CANDIDATES = (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc",
                    r"C:\Windows\Fonts\simhei.ttf")
FONT_NAME = ("Microsoft YaHei"
             if any(os.path.exists(p) for p in _FONT_CANDIDATES) else "DouyinSans")
_PKG_FONT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "assets", "fonts", "DouyinMeihao.ttf")


def fontsdir_for(work):
    """subtitles 滤镜的附加选项（用随包字体时返回 ":fontsdir=fonts"，否则空串）。

    随包 ttf 复制到 <work>/fonts，滤镜写相对路径 —— 客户机用户名带单引号/中文/
    盘符时，绝对路径进 ffmpeg 滤镜要过两层转义，必炸。
    """
    if FONT_NAME == "Microsoft YaHei" or not os.path.exists(_PKG_FONT):
        return ""
    d = os.path.join(work, "fonts")
    os.makedirs(d, exist_ok=True)
    dst = os.path.join(d, "DouyinMeihao.ttf")
    if not os.path.exists(dst):
        shutil.copy2(_PKG_FONT, dst)
    return ":fontsdir=fonts"


def head(aspect="portrait"):
    """按画幅生成 ASS 头部。"""
    st = STYLES.get(aspect, STYLES["portrait"])
    rx, ry = st["res"]
    bl, br, bv = st["bmargin"]
    tl, tr, tv = st["tmargin"]
    return HEAD.format(rx=rx, ry=ry, bfs=st["body"], tfs=st["title"],
                       bl=bl, br=br, bv=bv, tl=tl, tr=tr, tv=tv,
                       font=FONT_NAME)


def esc(s):
    """ASS 转义：花括号会被当作样式代码，必须换成全角。
    注意：不得删掉反斜杠，否则 \\N 换行符会变成字面 N。"""
    s = str(s)
    s = s.replace("{", "（").replace("}", "）")
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return s.replace("\n", "\\N")


def wrap(text, max_chars=14):
    """按语义断句折行：优先在标点处断，避免孤字，最长 max_chars 字。"""
    text = str(text).strip()
    if len(text) <= max_chars:
        return [text]
    # 优先在逗号/句号等标点后断
    import re

    parts = re.split(r"(?<=[，。！？；、,!?;])", text)
    lines, cur = [], ""
    for p in parts:
        if not p:
            continue
        if len(cur) + len(p) <= max_chars:
            cur += p
        else:
            if cur:
                lines.append(cur)
            # 单段本身超长则硬切
            while len(p) > max_chars:
                lines.append(p[:max_chars])
                p = p[max_chars:]
            cur = p
    if cur:
        lines.append(cur)
    # 避免末行孤字：只有 1 个字时并回上一行
    if len(lines) > 1 and len(lines[-1]) <= 1:
        lines[-2] += lines[-1]
        lines.pop()
    return lines


def ts(sec):
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    return "%d:%02d:%05.2f" % (h, m, s)


# 批3 花字样式（ASS 颜色 &HAABBGGRR）：金亮/橘弹/红警，对标秒出片关键词强调
FANCY_STYLES = {
    "金亮": r"\1c&H004AD2FF&\b1",
    "橘弹": r"\1c&H0000A5FF&\b1\fscx125\fscy125",
    "红警": r"\1c&H005C5CFF&\b1",
}


def build(items, path, aspect="portrait", fancy_words="", fancy_style="金亮", lang="zh"):
    st_def = STYLES.get(aspect, STYLES["portrait"])
    # 批3 花字：命中关键词加 ASS 行内样式（只处理 Body，标题本来就大号彩色）。
    # 必须在 esc() 之后注入——esc 会把 {} 转全角防注入，先注入会被吃掉。
    words = [w.strip() for w in str(fancy_words or "").replace("，", ",").replace("、", ",").split(",")
             if w.strip()][:8]
    tag = (FANCY_STYLES.get(fancy_style) or FANCY_STYLES["金亮"]) if words else ""
    # WP5 双语：英文行字号约为中文 0.62、颜色略淡（半透明），时间轴不变。
    en_fs = max(20, int(st_def["body"] * 0.62))
    en_dim = r"{\fs%d\alpha&H50&}" % en_fs   # 行内切小 + 半透明（&H50& ≈ 31% 不透明）
    # 双语两行（中文+英文）总高比单语高约 0.62 倍行：中文字号收 8% 保证底部
    # 留白不被吃穿（EVA 避让思想——字幕区绝不挤压画面主体与安全区）。
    zh_fs = r"{\fs%d}" % max(24, int(st_def["body"] * 0.92))
    out = [head(aspect)]
    for it in items:
        st = it.get("style", "Body")
        zh = it["text"]
        en = (it.get("text_en") or "").strip()
        pre_esc = False   # zh-en 双语分支自己先 esc（要在 esc 后注入英文样式标签）
        if st == "Body":
            if lang == "en":
                # 只烧英文（缺英文回退中文，绝不空字幕）；中文仍用于配音与封面
                body = "\\N".join(wrap(en or zh, int(st_def["max_chars"] * 1.7)))
            elif lang == "zh-en":
                zh_body = esc("\\N".join(wrap(zh, it.get("max_chars", st_def["max_chars"]))))
                if en:
                    en_body = esc("\\N".join(wrap(en, int(st_def["max_chars"] * 1.7))))
                    # 中文在上、英文在下（同一条 Dialogue）。en_dim/zh_fs 必须在 esc
                    # 之后注入，否则它们的 {} 会被 esc 转全角、变成字面文字（踩过）。
                    body = zh_fs + zh_body + "\\N" + en_dim + en_body + r"{\r}"
                else:
                    body = zh_body   # 缺英文：该句只显示中文，不让出片失败
                pre_esc = True
            else:
                body = "\\N".join(wrap(zh, it.get("max_chars", st_def["max_chars"])))
        else:
            body = zh
        if not pre_esc:
            body = esc(body)
        # 花字只作用于中文（英文半透明段不叠花字，避免样式打架）
        if tag and lang != "en":
            for w in words:
                if w in body:
                    body = body.replace(w, "{%s}%s{\\r}" % (tag, w))
        out.append(
            "Dialogue: 0,%s,%s,%s,,0,0,0,,%s\n"
            % (ts(it["start"]), ts(it["end"]), st, body)
        )
    with open(path, "w", encoding="utf-8") as f:
        f.write("".join(out))
    return path


if __name__ == "__main__":
    items = json.load(open(sys.argv[1], encoding="utf-8"))
    build(items, sys.argv[2])
    print("ass ok:", sys.argv[2])
