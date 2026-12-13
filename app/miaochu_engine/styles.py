# -*- coding: utf-8 -*-
"""可视化风格目录（对标秒出片 21 种风格）。

纯数据 + 查询，无渲染逻辑。每种风格 = 版式(layout) + 主题(theme) + 字幕样式(subtitle)
+ 适用场景(desc/tags) + 是否需要配图(needs_images)。

- layout：visual.py 真正实现的版式名（hero/comparison/flow/stat/flash/icon/chat/card/podcast/slides，
  其中 deck 由 spec.LAYOUT_ALIAS 收敛到 flow）。
- theme：visual.THEMES 里的 8 套电影主题之一（aurora/neon/dunes/ocean/prism/ember/deck/paper）。
- subtitle：字幕观感提示（clean=干净白字，paper=纸感深字），供 WP2 预览 / WP5 双语字幕消费。
- needs_images：True 表示该风格没有用户配图时观感会打折（照片/漫画类）。
"""

STYLE_CATEGORIES = ["图解与课件", "口播与音频", "照片与卡片", "漫画与插画", "电影氛围"]

# id, name, category, layout, theme, subtitle, desc, tags, needs_images
STYLES = [
    # ── 图解与课件 ──
    {"id": "lecture-ppt", "name": "讲义 PPT", "category": "图解与课件",
     "layout": "deck", "theme": "deck", "subtitle": "clean",
     "desc": "像讲课一样逐条推进，信息密度高", "tags": ["知识", "教培"],
     "needs_images": False},
    {"id": "motion-flow", "name": "动态图解", "category": "图解与课件",
     "layout": "flow", "theme": "deck", "subtitle": "clean",
     "desc": "步骤编号 + 进度条，逻辑一眼看清", "tags": ["教程", "干货"],
     "needs_images": False},
    {"id": "stat-big", "name": "数据大字", "category": "图解与课件",
     "layout": "stat", "theme": "ember", "subtitle": "clean",
     "desc": "数字/百分比放大成主视觉，促销播报首选", "tags": ["促销", "数据"],
     "needs_images": False},
    {"id": "compare-card", "name": "对比卡", "category": "图解与课件",
     "layout": "comparison", "theme": "prism", "subtitle": "clean",
     "desc": "左右双卡正反对比，痛点 vs 方案", "tags": ["测评", "种草"],
     "needs_images": False},
    {"id": "step-card", "name": "步骤卡", "category": "图解与课件",
     "layout": "flow", "theme": "ocean", "subtitle": "clean",
     "desc": "STEP 01/04 逐步引导，适合操作教程", "tags": ["教程", "操作"],
     "needs_images": False},
    # ── 口播与音频 ──
    {"id": "flash-words", "name": "大字快闪", "category": "口播与音频",
     "layout": "flash", "theme": "neon", "subtitle": "clean",
     "desc": "整句拆成词块快切，节奏强、抓眼球", "tags": ["金句", "励志"],
     "needs_images": False},
    {"id": "icon-anim", "name": "图标动画", "category": "口播与音频",
     "layout": "icon", "theme": "aurora", "subtitle": "clean",
     "desc": "几何图标 + 文字，抽象概念具象化", "tags": ["知识", "科普"],
     "needs_images": False},
    {"id": "podcast-solo", "name": "播客·单人", "category": "口播与音频",
     "layout": "podcast", "theme": "ember", "subtitle": "clean",
     "desc": "旋转唱片 + 声波，单人音频节目", "tags": ["播客", "音频"],
     "needs_images": False},
    {"id": "podcast-duo", "name": "播客·双人", "category": "口播与音频",
     "layout": "podcast", "theme": "prism", "subtitle": "clean",
     "desc": "双音色对谈，唱片 + 双声波", "tags": ["播客", "对谈"],
     "needs_images": False},
    {"id": "chat-log", "name": "聊天记录风", "category": "口播与音频",
     "layout": "chat", "theme": "paper", "subtitle": "paper",
     "desc": "仿聊天气泡逐句弹出，故事感强", "tags": ["故事", "情感"],
     "needs_images": False},
    # ── 照片与卡片 ──
    {"id": "photo-slides", "name": "图片轮播", "category": "照片与卡片",
     "layout": "slides", "theme": "ocean", "subtitle": "clean",
     "desc": "用户配图铺满 + 底部文字条，相册质感", "tags": ["相册", "展示"],
     "needs_images": True},
    {"id": "image-card", "name": "图文卡片", "category": "照片与卡片",
     "layout": "card", "theme": "paper", "subtitle": "paper",
     "desc": "圆角卡片 + 标题条，图文并排", "tags": ["种草", "清单"],
     "needs_images": False},
    # ── 漫画与插画 ──
    {"id": "comic-pro", "name": "漫画故事", "category": "漫画与插画",
     "layout": "card", "theme": "paper", "subtitle": "paper",
     "desc": "分格卡片叙事，适合轻剧情", "tags": ["故事", "剧情"],
     "needs_images": True},
    {"id": "kids-illust", "name": "暖萌插画", "category": "漫画与插画",
     "layout": "card", "theme": "aurora", "subtitle": "clean",
     "desc": "柔光插画底 + 圆润文字，亲子/萌系", "tags": ["亲子", "萌"],
     "needs_images": True},
    {"id": "chalk-doodle", "name": "粉笔涂鸦", "category": "漫画与插画",
     "layout": "card", "theme": "deck", "subtitle": "clean",
     "desc": "黑板粉笔质感，手绘知识点", "tags": ["知识", "手绘"],
     "needs_images": True},
    # ── 电影氛围 ──
    {"id": "aurora-film", "name": "极光电影感", "category": "电影氛围",
     "layout": "hero", "theme": "aurora", "subtitle": "clean",
     "desc": "极光渐变 + 电影留白，通用高级感", "tags": ["通用", "品牌"],
     "needs_images": False},
    {"id": "neon-film", "name": "霓虹夜景", "category": "电影氛围",
     "layout": "hero", "theme": "neon", "subtitle": "clean",
     "desc": "霓虹撞色，夜生活/潮牌", "tags": ["潮牌", "夜"],
     "needs_images": False},
    {"id": "dunes-film", "name": "大漠落日", "category": "电影氛围",
     "layout": "hero", "theme": "dunes", "subtitle": "clean",
     "desc": "暖沙落日，苍茫大气", "tags": ["旅行", "宣言"],
     "needs_images": False},
    {"id": "ocean-film", "name": "深海蓝调", "category": "电影氛围",
     "layout": "hero", "theme": "ocean", "subtitle": "clean",
     "desc": "深海冷调，沉静叙事", "tags": ["叙事", "纪录片"],
     "needs_images": False},
    {"id": "prism-film", "name": "棱镜幻彩", "category": "电影氛围",
     "layout": "hero", "theme": "prism", "subtitle": "clean",
     "desc": "棱镜多彩，梦幻炫彩", "tags": ["时尚", "幻彩"],
     "needs_images": False},
    {"id": "ember-film", "name": "余烬暖调", "category": "电影氛围",
     "layout": "hero", "theme": "ember", "subtitle": "clean",
     "desc": "余烬暖光，温情收尾", "tags": ["温情", "收尾"],
     "needs_images": False},
]

_BY_ID = {s["id"]: s for s in STYLES}
_DEFAULT_ID = "aurora-film"


def catalog():
    """全部风格的浅拷贝列表（防外部改内部数据）。"""
    return [dict(s) for s in STYLES]


def get(style_id):
    """按 id 取风格；未命中回退默认电影感（绝不让出片因风格名拼错而失败）。"""
    return dict(_BY_ID.get(str(style_id or "").strip(), _BY_ID[_DEFAULT_ID]))


def by_category():
    """{分类: [风格 dict]}，按 STYLE_CATEGORIES 顺序。"""
    out = {c: [] for c in STYLE_CATEGORIES}
    for s in STYLES:
        out.setdefault(s["category"], []).append(dict(s))
    return out


def style_to_spec(style_id):
    """风格 → 出片覆盖项 {layout, theme, subtitle}。

    layout 已是 visual 认识的名字（deck 这类别名由 spec.norm_layout 二次收敛）。
    """
    s = get(style_id)
    return {"layout": s["layout"], "theme": s["theme"], "subtitle": s["subtitle"]}


def style_ids():
    return [s["id"] for s in STYLES]


if __name__ == "__main__":
    print("风格总数：%d，分类：%s" % (len(STYLES), len(STYLE_CATEGORIES)))
    for c, lst in by_category().items():
        print("  [%s] %s" % (c, "、".join(x["name"] for x in lst)))
