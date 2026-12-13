# -*- coding: utf-8 -*-
"""用户设置：输出目录 / 默认音色 / 默认主播形象 / 默认出片参数。

存 %APPDATA%\\WeikeDigitalHuman\\settings.json。客户端没有云端账号体系，
"设置"就是这台机器的偏好；写盘走临时文件 + os.replace 原子替换，
断电/崩溃不会留下半个 JSON 把下次启动搞挂。

原则：
  - 全局偏好放这里（选一次就一直用）；
  - 单条视频的可变项（文案/商品图/配图/本条音色）留在工作台四步流程里。
"""
import json
import os

APPDATA = os.environ.get("APPDATA") or os.path.expanduser("~")
BASE = os.path.join(APPDATA, "WeikeDigitalHuman")
PATH = os.path.join(BASE, "settings.json")

APP_DIR = os.path.dirname(os.path.abspath(__file__))
AVATAR_DIR = os.path.join(APP_DIR, "assets", "avatars")

# 只上架干净、可商用的人像。assets/avatars/preset-03/04 是第三方带 "日日新 sensenova"
# 水印的样张，做成数字人会把别人的水印烧进用户视频，故不列入可选形象。
BUILTIN_AVATARS = [
    {"id": "builtin:avatar-女-01.png", "name": "职场女性", "file": "avatar-女-01.png"},
    {"id": "builtin:avatar-男-01.png", "name": "职场男性", "file": "avatar-男-01.png"},
]

PRESET_VOICES = ["亲切女声", "温暖女声", "活泼女声", "沉稳男声", "磁性男声", "新闻播报"]

DURATIONS = ["15秒", "30秒", "60秒", "90秒"]
VIDEO_TYPES = ["知识口播", "带货种草", "门店日常", "促销播报", "动态PPT", "纸片故事", "品牌宣言"]
# 旧风格名保留为别名，老用户 settings.json 不失效
MUSIC_STYLES = ["燃", "温情", "欢快", "悬疑", "专业", "治愈",
                "励志", "史诗", "促销", "喜剧", "科技", "沉稳", "小店日常"]
MUSIC_ENERGIES = ["轻柔", "标准", "更强"]
ASPECTS = ["portrait", "landscape", "square"]

DEFAULTS = {
    "out_dir": "",
    "default_voice": "亲切女声",
    "default_voice_id": "",
    "default_avatar": "builtin:avatar-女-01.png",
    "default_duration": "30秒",
    "default_type": "知识口播",
    "default_music": "专业",
    "default_music_energy": "标准",
    "default_aspect": "portrait",
    "default_bg_image": "",
    # WP24 我的人设：JSON 字符串 {stance,tone,pet_phrase}；标题与正文不存。
    "persona": "{}",
    "remember_voice": "1",
    # WP20 AIGC 合规：开场可见水印默认开；关闭需责任确认（aigc_confirmed=1 才允许关）。
    # 隐式 metadata（comment=AI-generated / aigc=1）不受此开关控制，永远写入、无清除入口。
    "aigc_watermark": "1",
    "aigc_confirmed": "",
    # WP20 数字人模式：须勾选素材授权（照片与声音将交由第三方服务处理）。
    "aigc_material_ok": "",
    # WP16 实景工作区档案：只存字符串；main_items 存 JSON 字符串（≤12 条）。
    "mixcut_industry": "",
    "mixcut_org_name": "",
    "mixcut_city": "",
    "mixcut_owner": "",
    "mixcut_target_customer": "",
    "mixcut_brand_color": "",
    "mixcut_watermark_text": "",
    "mixcut_logo_path": "",
    "mixcut_main_items": "[]",
    # WP18 封面体系：模板 id / 署名 / 片头开关（0|1），只存字符串。
    "cover_template": "",
    "cover_sign": "",
    "cover_intro": "0",
    # WP19 作者标识（防搬运）：JSON 字符串 {nickname, avatar, mode:both|nick|avatar|off}。
    "author_badge": '{"nickname":"","avatar":"","mode":"off"}',
}


def default_out_dir():
    d = os.path.join(BASE, "output")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d


def _writable_dir(p):
    """目录可写吗（不存在就试建）。返回规范化的绝对路径或空串。"""
    p = (p or "").strip().strip('"')
    if not p:
        return ""
    p = os.path.abspath(os.path.expanduser(p))
    try:
        os.makedirs(p, exist_ok=True)
        probe = os.path.join(p, ".wk_write_test")
        with open(probe, "w", encoding="utf-8") as f:
            f.write("1")
        os.remove(probe)
        return p
    except Exception:
        return ""


def resolve_avatar(value):
    """builtin:xxx.png / 相对文件名 / 绝对路径 → 可直接给 Vidu 的绝对路径。"""
    v = (value or "").strip()
    if not v:
        return ""
    if v.startswith("builtin:"):
        p = os.path.join(AVATAR_DIR, os.path.basename(v.split("builtin:", 1)[1]))
        return p if os.path.exists(p) else ""
    if not os.path.isabs(v):
        p = os.path.join(AVATAR_DIR, os.path.basename(v))
        return p if os.path.exists(p) else ""
    return v if os.path.exists(v) else ""


def load():
    """读设置（缺项补默认、坏值回落），永远返回完整字典。"""
    s = dict(DEFAULTS)
    try:
        with open(PATH, encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            for k in DEFAULTS:
                v = raw.get(k)
                if isinstance(v, str):
                    s[k] = v.strip()
    except Exception:
        pass

    s["out_dir"] = _writable_dir(s.get("out_dir")) or default_out_dir()
    if s["default_voice"] not in PRESET_VOICES:
        s["default_voice"] = DEFAULTS["default_voice"]
    if s["default_duration"] not in DURATIONS:
        s["default_duration"] = DEFAULTS["default_duration"]
    if s["default_type"] not in VIDEO_TYPES:
        s["default_type"] = DEFAULTS["default_type"]
    if s["default_music"] not in MUSIC_STYLES:
        s["default_music"] = DEFAULTS["default_music"]
    if s["default_music_energy"] not in MUSIC_ENERGIES:
        s["default_music_energy"] = DEFAULTS["default_music_energy"]
    if s["default_aspect"] not in ASPECTS:
        s["default_aspect"] = DEFAULTS["default_aspect"]
    # 形象文件被删/被移走时回落内置，不让「选了但生成报错」发生
    if not resolve_avatar(s["default_avatar"]):
        s["default_avatar"] = DEFAULTS["default_avatar"]
    return s


def save(patch):
    """合并保存（只接受白名单键）。返回保存后的完整设置。"""
    cur = load()
    if isinstance(patch, dict):
        for k in DEFAULTS:
            if k not in patch:
                continue
            v = patch[k]
            if not isinstance(v, str):
                continue
            v = v.strip()
            if k == "out_dir":
                v = _writable_dir(v) or cur["out_dir"]   # 不可写的路径直接忽略
            cur[k] = v
    # 回写前再做一次校验，免得手改 settings.json 把坏值带进来
    for k, allowed in (("default_voice", PRESET_VOICES), ("default_duration", DURATIONS),
                       ("default_type", VIDEO_TYPES), ("default_music", MUSIC_STYLES),
                       ("default_music_energy", MUSIC_ENERGIES),
                       ("default_aspect", ASPECTS)):
        if cur.get(k) not in allowed:
            cur[k] = DEFAULTS[k]
    if not resolve_avatar(cur.get("default_avatar", "")):
        cur["default_avatar"] = DEFAULTS["default_avatar"]

    try:
        os.makedirs(BASE, exist_ok=True)
        tmp = PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cur, f, ensure_ascii=False, indent=1)
        os.replace(tmp, PATH)
    except Exception:
        pass
    return cur


def public():
    """给前端的完整快照（含内置形象列表与解析后的目录）。"""
    s = load()
    return {
        "settings": s,
        "avatars": [dict(a, path=os.path.join(AVATAR_DIR, a["file"]))
                    for a in BUILTIN_AVATARS
                    if os.path.exists(os.path.join(AVATAR_DIR, a["file"]))],
        "out_dir": s["out_dir"],
        "file": PATH,
    }
