# -*- coding: utf-8 -*-
"""
秒出视频 · 人设音色库（24 人设 → Kokoro 真实音色）

设计：
  用户选的是「专业顾问」「元气带货妹」这种有人味的名字，不是抽象风格名。
  每个 persona 绑定一个真实可用的 Kokoro 音色 id（zf_ = 女声，zm_ = 男声），
  并带上该音色的实测语速（字/秒），用于成片时长预估。

语速数据来自 voice_profiles.json（64 个音逐一实测，取 3 句台词的平均）。
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))

# ── 24 个人设音色 ──
# kokoro: 绑定的真实音色 id
VOICE_PERSONAS = {
    # ── 女声 ──
    "friendly-woman": {
        "name": "亲切邻家姐", "kokoro": "zf_001",
        "desc": "像认识很久的姐姐跟你拉家常，不端着",
        "use": "门店日常、答疑、售后解释",
    },
    "warm-hostess": {
        "name": "温柔知性姐", "kokoro": "zf_021",
        "desc": "声音柔和有温度，像深夜电台在轻声讲",
        "use": "情感故事、睡前内容、慢口播",
    },
    "lively-girl": {
        "name": "元气带货妹", "kokoro": "zf_023",
        "desc": "明亮活泼，语速偏快，亲和力强",
        "use": "促销、带货、限时活动",
    },
    "sassy-girl": {
        "name": "爽利女掌柜", "kokoro": "zf_027",
        "desc": "干脆利落，带一点俏皮",
        "use": "吐槽、避坑指南、行业锐评",
    },
    "elegant-woman": {
        "name": "优雅知性女", "kokoro": "zf_048",
        "desc": "从容沉稳，咬字讲究",
        "use": "品牌形象、高客单服务、母品牌介绍",
    },
    "news-anchor-female": {
        "name": "新闻播报女", "kokoro": "zf_017",
        "desc": "咬字标准，情绪平稳中性",
        "use": "资讯播报、政策解读、公告",
    },
    "sweet-girl": {
        "name": "甜美少女声", "kokoro": "zf_075",
        "desc": "清亮甜美，语速偏快",
        "use": "萌系内容、福利活动、引导关注",
    },
    "mature-woman": {
        "name": "成熟御姐声", "kokoro": "zf_051",
        "desc": "低一点点的女声，有分量",
        "use": "职场建议、管理沟通、女性成长",
    },
    # ── 男声 ──
    "steady-expert": {
        "name": "专业顾问男", "kokoro": "zm_009",
        "desc": "沉稳厚重，条理清晰，像在讲解",
        "use": "知识科普、产品讲解、专业答疑",
    },
    "magnetic-man": {
        "name": "磁性低音男", "kokoro": "zm_013",
        "desc": "低沉有磁性，略带胸腔共鸣",
        "use": "品牌宣言、访谈、情绪向内容",
    },
    "friendly-brother": {
        "name": "邻家大哥", "kokoro": "zm_010",
        "desc": "随和亲切，不居高临下",
        "use": "经验分享、同路人对话、老客维护",
    },
    "news-anchor-male": {
        "name": "新闻播报男", "kokoro": "zm_011",
        "desc": "字正腔圆，语速均匀",
        "use": "资讯、财经、时事解读",
    },
    "energetic-guy": {
        "name": "热血带货男", "kokoro": "zm_012",
        "desc": "有劲头，情绪饱满",
        "use": "促销、开箱、直播切片",
    },
    "warm-brother": {
        "name": "暖心大哥", "kokoro": "zm_015",
        "desc": "温和带点笑意向",
        "use": "节日祝福、关怀内容、感谢信",
    },
    "cool-guy": {
        "name": "酷感男声", "kokoro": "zm_016",
        "desc": "略冷、克制、有距离感",
        "use": "潮流、数码、酷感画面",
    },
    "comedy-guy": {
        "name": "搞笑男声", "kokoro": "zm_020",
        "desc": "语速偏慢，带点松弛的喜感",
        "use": "段子、整活、反差内容",
    },
    "narrator-man": {
        "name": "旁白男声", "kokoro": "zm_014",
        "desc": "平实、不抢戏，适合做背景叙述",
        "use": "纪录片感、故事旁白、案例复盘",
    },
    "young-startup": {
        "name": "创业者小张", "kokoro": "zm_010",
        "desc": "年轻、有冲劲、接地气",
        "use": "创业日常、踩坑记录、团队故事",
    },
    "storyteller-female": {
        "name": "讲故事的女声", "kokoro": "zf_085",
        "desc": "有叙事感，句子有起伏",
        "use": "故事、剧情、情感经历",
    },
    "double-energy": {
        "name": "高能女声", "kokoro": "zf_088",
        "desc": "节奏快，情绪往上走",
        "use": "清单盘点、多个卖点、节奏向视频",
    },
    "calm-mentor": {
        "name": "沉稳导师", "kokoro": "zm_013",
        "desc": "语速从容，语气稳，说的让人信",
        "use": "课程引导、方法论、长文讲解",
    },
    "gentle-girl": {
        "name": "温柔轻声女", "kokoro": "zf_087",
        "desc": "音量偏低，语调柔",
        "use": "助眠、冥想、慢节奏治愈",
    },
    "gruff-uncle": {
        "name": "糙汉大叔", "kokoro": "zm_016",
        "desc": "略粗、带点烟火气",
        "use": "工地、车间、实用经验分享",
    },
    "bright-lady": {
        "name": "明亮干练女", "kokoro": "zf_002",
        "desc": "清亮有精神，语速偏快",
        "use": "早间快讯、提纲式干货",
    },
}

VOICE_ORDER = [
    "friendly-woman", "warm-hostess", "lively-girl", "sassy-girl",
    "elegant-woman", "news-anchor-female", "sweet-girl", "mature-woman",
    "steady-expert", "magnetic-man", "friendly-brother", "news-anchor-male",
    "energetic-guy", "warm-brother", "cool-guy", "comedy-guy",
    "narrator-man", "young-startup", "storyteller-female", "double-energy",
    "calm-mentor", "gentle-girl", "gruff-uncle", "bright-lady",
]


def _load_profiles():
    """读实测语速表（可选，缺了不影响用）。"""
    p = os.path.join(HERE, "voice_profiles.json")
    if not os.path.exists(p):
        return {}
    try:
        with open(p, encoding="utf-8") as fh:
            return {r["id"]: r for r in json.load(fh)}
    except Exception:
        return {}


_PROFILES = _load_profiles()


def kokoro_voice(voice_key):
    """人设 id → Kokoro 音色 id。"""
    v = VOICE_PERSONAS.get(voice_key)
    if v:
        return v["kokoro"]
    return voice_key if voice_key else "zf_001"


def voice_rate(voice_key, default=3.8):
    """该人设的实测语速（字/秒）。"""
    kid = kokoro_voice(voice_key)
    prof = _PROFILES.get(kid)
    if prof:
        return prof["rate"]
    return default


def voice_gender(voice_key):
    """'female' / 'male'。"""
    kid = kokoro_voice(voice_key)
    return "female" if kid.startswith("zf") else "male"


# ── 旧版抽象风格名 → 新人设 id（兼容老配置） ──
LEGACY_MAP = {
    "亲切女声": "friendly-woman",
    "温暖女声": "warm-hostess",
    "活泼女声": "lively-girl",
    "沉稳男声": "steady-expert",
    "磁性男声": "magnetic-man",
    "新闻播报": "news-anchor-male",
}


def normalize(voice_key):
    """把旧风格名归一到新人设 id。"""
    return LEGACY_MAP.get(voice_key, voice_key)


def describe(voice_key):
    """给人看的一行说明。"""
    v = VOICE_PERSONAS.get(normalize(voice_key))
    if not v:
        return "%s（%s）" % (voice_key, kokoro_voice(voice_key))
    return "%s · %s" % (v["name"], v["desc"])


if __name__ == "__main__":
    print("24 个人设音色：")
    for k in VOICE_ORDER:
        v = VOICE_PERSONAS[k]
        print("  %-18s %-8s %-8s %.2f 字/秒  %s" % (
            k, v["name"], v["kokoro"], voice_rate(k), v["use"]))
