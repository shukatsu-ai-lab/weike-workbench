# -*- coding: utf-8 -*-
"""
秒出视频 · 出片规格（Spec）
把用户一句话 + 四项固定确认（视频类型 / 时长 / 人声 / 音乐风格）
翻译成可执行的出片规格 JSON。
"""

# ── 视频类型：决定画面版式与文案结构 ──
VIDEO_TYPES = {
    "知识口播": {
        "desc": "讲清一件事，观点先行",
        "sentences": 4,           # 默认句数
        "layout": "title",        # 标题主导
        "palette": ["aurora", "dunes", "ocean"],
        "hook": "先给结论，再给理由",
    },
    "带货种草": {
        "desc": "卖点驱动，促成交",
        "sentences": 4,
        "layout": "product",
        "palette": ["ember", "aurora", "prism"],
        "hook": "痛点开场，给到就位",
    },
    "门店日常": {
        "desc": "真实经营场景，人情味",
        "sentences": 4,
        "layout": "scene",
        "palette": ["ember", "ocean", "aurora"],
        "hook": "一句话带出一个场景",
    },
    "促销播报": {
        "desc": "活动与优惠，节奏快",
        "sentences": 3,
        "layout": "price",
        "palette": ["ember", "aurora", "neon"],
        "hook": "数字前置，利益点前置",
    },
    "动态PPT": {
        "desc": "像讲方案一样逐条推进，信息密度高",
        "sentences": 5,
        "layout": "deck",
        "palette": ["deck", "aurora", "prism"],
        "hook": "一页一个要点，条理清楚",
    },
    "纸片故事": {
        "desc": "手作质感，适合轻量内容与个人IP",
        "sentences": 4,
        "layout": "paper",
        "palette": ["paper", "ember", "ocean"],
        "hook": "像贴一张便签那样开场",
    },
    "品牌宣言": {
        "desc": "讲价值与调性，沉稳有力",
        "sentences": 5,
        "layout": "brand",
        "palette": ["dunes", "aurora", "ember"],
        "hook": "一句立场，贯穿全片",
    },
}

# 视频类型的 layout 名 → visual.py 真正实现的版式（hero/comparison/flow/stat）。
# 之前 pipeline 把 "title/product/deck" 原样塞给 visual，visual 只认那四个名字，
# 结果 8 套版式全部退化成 hero —— 这就是"纯图文像单一幻灯片"的根因。
LAYOUT_ALIAS = {
    "hero": "hero", "comparison": "comparison", "flow": "flow", "stat": "stat",
    # WP1 新增 6 套版式（styles.py 风格目录用；visual.py 同名实现）
    "flash": "flash",        # 大字快闪
    "icon": "icon",          # 图标动画
    "chat": "chat",          # 聊天记录风
    "card": "card",          # 图文卡片
    "podcast": "podcast",    # 播客（唱片 + 声波）
    "slides": "slides",      # 图片轮播
    # EVA 吸收 4 套动效版式（Skia 定格复刻；AI 分镜/风格目录可点名）
    "odometer": "odometer",  # 数字滚轮：数字卡片滚筒残影
    "typing": "typing",      # 打字机：输入卡 + 光标
    "confetti": "confetti",  # 庆祝撒花 + 结论大字
    "stamp": "stamp",        # 盖章强调 + 冲击线
    # WP17 讲义课件（页图铺满 + 课程导航条；章节开场页）
    "lecture": "lecture",
    "lecture_intro": "lecture_intro",
    # 视频类型名 → 实现版式
    "title": "hero",        # 知识口播：标题主导
    "product": "comparison",  # 带货种草：左右对比卡（卖点 vs 痛点）
    "scene": "hero",        # 门店日常：场景照片 + 文字
    "price": "stat",        # 促销播报：数字大字报
    "deck": "flow",         # 动态PPT：步骤卡 STEP 01/04
    "paper": "hero",        # 纸片故事：便签质感
    "brand": "hero",        # 品牌宣言：立场大字
}


def norm_layout(name):
    """把任意来源的版式名收敛到 visual 认识的版式之一（未知回退 hero）。"""
    return LAYOUT_ALIAS.get(str(name or "").strip().lower(), "hero")


def style_to_spec(style_id):
    """风格目录 id → 出片覆盖项 {layout, theme, subtitle}（WP1，委托 styles）。"""
    try:
        import styles as stylesmod
        return stylesmod.style_to_spec(style_id)
    except Exception:
        return {"layout": "hero", "theme": "aurora", "subtitle": "clean"}


# ── 画幅 ──
ASPECTS = {
    "竖版": {"key": "portrait", "size": (1080, 1920), "ratio": "9:16",
             "desc": "抖音 / 视频号 / 快手主流"},
    "横版": {"key": "landscape", "size": (1920, 1080), "ratio": "16:9",
             "desc": "B站 / 公众号 / 课堂大屏"},
    "方版": {"key": "square", "size": (1080, 1080), "ratio": "1:1",
             "desc": "朋友圈 / 小红书 / 微信群"},
}
ASPECT_DEFAULT = "竖版"

# ── 时长档位（秒）──
DURATIONS = {
    "15秒": 15,
    "30秒": 30,
    "60秒": 60,
    "90秒": 90,
}

# ── 时长 → 句数（实测 Breeze 语速约 3.3 字/秒，一句约 4.6 秒）──
# 时长必须决定句数，否则会出现「标称 60 秒、成片只有 40 秒」的不合格片。
# 数字来自实测：9 句 135 字 → 41.28 秒（2026-12-02，Breeze 温暖女声）
DURATION_SENTENCES = {
    "15秒": 4,
    "30秒": 7,
    "60秒": 13,
    "90秒": 19,
}

# 每句字数区间（按 3.3 字/秒 × 4.6 秒/句 反推）
DURATION_CHARS = {
    "15秒": (10, 16),
    "30秒": (12, 18),
    "60秒": (13, 20),
    "90秒": (14, 22),
}

# ── 人声（edge-tts 音色）──
VOICES = {
    "亲切女声": "zh-CN-XiaoxiaoNeural",
    "温暖女声": "zh-CN-XiaoshuangNeural",
    "活泼女声": "zh-CN-XiaoyiNeural",
    "沉稳男声": "zh-CN-YunxiNeural",
    "磁性男声": "zh-CN-YunjianNeural",
    "新闻播报": "zh-CN-YunyangNeural",
}

# ── 音乐风格 ──
MUSIC_STYLES = [
    "欢快", "励志", "燃", "史诗", "温情", "治愈",
    "专业", "科技", "喜剧", "促销", "沉稳", "小店日常",
]

# 视频类型 → 默认音乐风格
TYPE_MUSIC = {
    "知识口播": "专业",
    "带货种草": "欢快",
    "门店日常": "温情",
    "促销播报": "促销",
    "品牌宣言": "史诗",
    "动态PPT": "科技",
    "纸片故事": "温情",
}

# 视频类型 → 默认人声
TYPE_VOICE = {
    "知识口播": "沉稳男声",
    "带货种草": "活泼女声",
    "门店日常": "亲切女声",
    "促销播报": "新闻播报",
    "品牌宣言": "磁性男声",
    "动态PPT": "沉稳男声",
    "纸片故事": "亲切女声",
}

# 视频类型 → 默认时长
TYPE_DURATION = {
    "知识口播": "30秒",
    "带货种草": "30秒",
    "门店日常": "30秒",
    "促销播报": "15秒",
    "品牌宣言": "60秒",
    "动态PPT": "60秒",
    "纸片故事": "30秒",
}


def default_spec(topic, video_type=None):
    """用户只给一句话时的默认规格（后续可逐项确认覆盖）。"""
    vt = video_type if video_type in VIDEO_TYPES else "知识口播"
    return {
        "topic": topic,
        "videoType": vt,
        "durationKey": TYPE_DURATION[vt],
        "duration": DURATIONS[TYPE_DURATION[vt]],
        "voiceKey": TYPE_VOICE[vt],
        "voice": VOICES[TYPE_VOICE[vt]],
        "musicStyle": TYPE_MUSIC[vt],
        "sentences": DURATION_SENTENCES[TYPE_DURATION[vt]],
        "chars": DURATION_CHARS[TYPE_DURATION[vt]],
        "palette": VIDEO_TYPES[vt]["palette"],
        "hook": VIDEO_TYPES[vt]["hook"],
        "aspect": ASPECT_DEFAULT,
        "aspectKey": ASPECTS[ASPECT_DEFAULT]["key"],
        "aspectSize": ASPECTS[ASPECT_DEFAULT]["size"],
    }


def apply_confirm(spec, video_type=None, duration_key=None, voice_key=None,
                  music_style=None, aspect=None):
    """把用户逐项确认的结果覆盖到规格上。"""
    s = dict(spec)
    if aspect:
        # 允许 "横版" / "landscape" / "16:9" 三种写法
        key = ASPECTS.get(aspect, {}).get("key")
        if key is None:
            key = {"portrait": "portrait", "landscape": "landscape",
                   "square": "square", "竖版": "portrait", "横版": "landscape",
                   "方版": "square", "竖屏": "portrait", "横屏": "landscape",
                   "9:16": "portrait", "16:9": "landscape", "1:1": "square"}.get(
                       str(aspect).strip().lower())
        if key:
            for name, a in ASPECTS.items():
                if a["key"] == key:
                    s["aspect"] = name
                    break
            s["aspectKey"] = key
            s["aspectSize"] = ASPECTS[s["aspect"]]["size"]
    if video_type in VIDEO_TYPES:
        s["videoType"] = video_type
        s["sentences"] = VIDEO_TYPES[video_type]["sentences"]
        s["palette"] = VIDEO_TYPES[video_type]["palette"]
        s["hook"] = VIDEO_TYPES[video_type]["hook"]
    if duration_key in DURATIONS:
        s["durationKey"] = duration_key
        s["duration"] = DURATIONS[duration_key]
        s["sentences"] = DURATION_SENTENCES[duration_key]
        s["chars"] = DURATION_CHARS[duration_key]
    if voice_key in VOICES:
        s["voiceKey"] = voice_key
        s["voice"] = VOICES[voice_key]
    if music_style in MUSIC_STYLES:
        s["musicStyle"] = music_style
    return s


def questions():
    """生成要问用户的四个固定问题（供 Agent 直接照问）。"""
    return [
        {"key": "videoType", "label": "视频类型", "options": list(VIDEO_TYPES.keys()),
         "hint": {k: v["desc"] for k, v in VIDEO_TYPES.items()}},
        {"key": "aspect", "label": "画幅", "options": list(ASPECTS.keys()),
         "hint": {k: v["desc"] for k, v in ASPECTS.items()}},
        {"key": "durationKey", "label": "视频时长", "options": list(DURATIONS.keys()),
         "hint": "越长越贵越慢，短视频平台建议 15–30 秒"},
        {"key": "voiceKey", "label": "人声风格", "options": list(VOICES.keys()),
         "hint": "真人音色，非机器人"},
        {"key": "musicStyle", "label": "音乐风格", "options": MUSIC_STYLES,
         "hint": "配乐为真实录音采样，非 AI 生成"},
    ]


if __name__ == "__main__":
    import json
    import sys

    topic = sys.argv[1] if len(sys.argv) > 1 else "私域运营三步法"
    print(json.dumps(default_spec(topic), ensure_ascii=False, indent=2))
    print(json.dumps(questions(), ensure_ascii=False, indent=2))


def estimate_duration(scenes, voice_key=None):
    """按所选音色的实测语速估算成片时长（秒）。
    语速因音色而异（实测 4.62~6.49 字/秒），必须按音色算，不能用固定值。"""
    n = sum(len(sc.get("say") or "") for sc in scenes)
    rate = 5.4
    if voice_key:
        try:
            import tts as ttsmod
            rate = ttsmod.voice_rate(voice_key, 5.4)
        except Exception:
            pass
    return round(n / rate, 1)
