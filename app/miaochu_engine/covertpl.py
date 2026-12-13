# -*- coding: utf-8 -*-
"""WP18 封面模板库：8 套底图/排版/署名位组合，全部本地程序化，无外部素材。

每套模板 = 底图风格（复用 miaochu_engine 的 8 套主题）+ 标题排版参数 + 署名位。
标题统一支持 3 行 × 每行 24 字（visual._draw_text 的 cover 模式）。
"""
TEMPLATES = [
    {"id": "cover-01", "name": "极简墨白", "style": "paper", "sign": "bottom-right", "tone": "冷白"},
    {"id": "cover-02", "name": "深海科技", "style": "ocean", "sign": "bottom-right", "tone": "深蓝"},
    {"id": "cover-03", "name": "暖阳橙调", "style": "ember", "sign": "bottom-left", "tone": "暖橙"},
    {"id": "cover-04", "name": "沙丘暖金", "style": "dunes", "sign": "bottom-right", "tone": "青绿"},
    {"id": "cover-05", "name": "棱镜未来", "style": "prism", "sign": "bottom-left", "tone": "紫蓝"},
    {"id": "cover-06", "name": "手账纸感", "style": "deck", "sign": "bottom-right", "tone": "米白"},
    {"id": "cover-07", "name": "极光绸缎", "style": "aurora", "sign": "bottom-left", "tone": "柔粉"},
    {"id": "cover-08", "name": "霓虹聚光", "style": "neon", "sign": "bottom-right", "tone": "深灰"},
]


def catalog():
    return [dict(t) for t in TEMPLATES]


def get(template_id):
    tid = str(template_id or "").strip()
    for t in TEMPLATES:
        if t["id"] == tid or t["name"] == tid:
            return dict(t)
    return None


def style_for(template_id):
    t = get(template_id)
    return t["style"] if t else ""
