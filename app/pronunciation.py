# -*- coding: utf-8 -*-
"""配音纠偏字典（对标秒出片 tts_pronunciation.py）。

只作用于「念出来的音」，字幕/封面仍显示原文 —— 念对音，字幕不错字。
规则存 %APPDATA%\\WeikeDigitalHuman\\pronunciation.json，格式：{"重庆": "重庆(chong二声)", ...}
实际替换值通常是同音/近音的汉字串，让 TTS 读出正确读音，如 {"重庆": "虫庆"}、{"WiFi": "歪fai"}。
"""
import json
import os

APPDATA = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "WeikeDigitalHuman")
RULES_FILE = os.path.join(APPDATA, "pronunciation.json")

# 内置默认纠偏（常见多音字/品牌词），用户文件可覆盖或补充
DEFAULT_RULES = {
    "重庆": "虫庆", "银行": "银航", "长大": "长(~大)", "重阳": "虫阳",
    "WiFi": "歪fai", "GitHub": "给特哈布", "Nginx": "恩进克斯",
    "CSDN": "西艾斯迪恩", "Vidu": "维度", "Kokoro": "可可啰",
}


def load():
    """读用户规则（合并内置默认，用户优先）。任何异常都回退内置默认。"""
    rules = dict(DEFAULT_RULES)
    try:
        if os.path.exists(RULES_FILE):
            d = json.load(open(RULES_FILE, encoding="utf-8"))
            if isinstance(d, dict):
                for k, v in d.items():
                    if isinstance(k, str) and isinstance(v, str) and k:
                        rules[k] = v
    except Exception:
        pass
    return rules


def save(rules):
    """写用户规则（增量覆盖，存用户目录，不进安装包/日志）。"""
    os.makedirs(APPDATA, exist_ok=True)
    with open(RULES_FILE, "w", encoding="utf-8") as f:
        json.dump(rules if isinstance(rules, dict) else {}, f, ensure_ascii=False, indent=2)
    return True


def apply(text, rules=None, enabled=True):
    """按词条长度降序替换（长词优先，避免短词先命中破坏长词）。"""
    if not enabled or not text:
        return text
    rules = load() if rules is None else rules
    out = text
    for k in sorted(rules.keys(), key=len, reverse=True):
        v = rules.get(k)
        if k and isinstance(v, str):
            out = out.replace(k, v)
    return out
