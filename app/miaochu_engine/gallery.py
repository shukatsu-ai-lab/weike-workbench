# -*- coding: utf-8 -*-
"""
秒出视频 · 声音画廊
把 24 个人设音色整理成用户能直接看懂的清单：名字、特点、适用场景、试听样张、实测语速。
"""

import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
CAL = os.path.join(HERE, "voices_calibrated.json")

# 分组（按用户心智：先按场景大类，再按性别细分）
GROUPS = [
    ("女声 · 生活与情感", ["friendly-woman", "warm-hostess", "sassy-girl",
                            "elegant-woman", "mature-woman", "storyteller-female"]),
    ("女声 · 带货与快讯", ["lively-girl", "news-anchor-female", "sweet-girl",
                            "double-energy", "gentle-girl", "bright-lady"]),
    ("男声 · 专业与可信", ["steady-expert", "magnetic-man", "friendly-brother",
                            "warm-brother", "cool-guy", "calm-mentor"]),
    ("男声 · 表达力", ["news-anchor-male", "energetic-guy", "comedy-guy",
                        "narrator-man", "young-startup", "gruff-uncle"]),
]


def load():
    if not os.path.exists(CAL):
        return {}
    with open(CAL, encoding="utf-8") as fh:
        return json.load(fh)


def gallery():
    """返回可直接展示给用户的画廊数据。"""
    data = load()
    out = []
    for title, ids in GROUPS:
        items = []
        for vid in ids:
            v = data.get(vid)
            if not v:
                continue
            items.append({
                "id": vid,
                "name": v["name"],
                "desc": v["desc"],
                "use": v["use"],
                "rate": v["rate"],
                "sample": v["sample"],
            })
        if items:
            out.append({"group": title, "voices": items})
    return out


def rate_hint(rate):
    """给用户一句人话，说明这个音色念起来快还是慢。"""
    if rate >= 6.0:
        return "语速偏快，适合短句和促销"
    if rate >= 5.4:
        return "语速适中，最通用"
    if rate >= 4.8:
        return "语速偏慢，适合讲道理"
    return "语速慢，适合抒情和品牌片"


def print_gallery():
    g = gallery()
    total = sum(len(x["voices"]) for x in g)
    print("声音画廊 · 共 %d 个音色\n" % total)
    for grp in g:
        print("【%s】" % grp["group"])
        for v in grp["voices"]:
            print("  %-14s %-5s字/秒  %s" % (v["name"], v["rate"], v["desc"]))
            print("  %-14s 适用：%s" % ("", v["use"]))
            print("  %-14s %s" % ("", rate_hint(v["rate"])))
            print("  %-14s 试听：%s" % ("", v["sample"]))
            print()
    return g


if __name__ == "__main__":
    print_gallery()
