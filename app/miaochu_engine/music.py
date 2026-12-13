# -*- coding: utf-8 -*-
"""
秒出视频 · 选曲器
从 XSXB-Band 真实录音曲库（CC0 音源渲染）按风格选曲，循环铺满成片时长；
曲库不可用时回落到纯代码合成（绝不静默失败）。
"""
import json
import os
import re
import shutil
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
# 曲库优先级：worker.rs 注入的打包目录 → 安装包自带 music/exports →
# 老版 ~/.miaochu/library → 开发机默认目录。客户机上第一分支必须命中。
_CANDIDATES = [
    os.path.join(os.environ.get("XSXB_BAND_HOME", ""), "exports") if os.environ.get("XSXB_BAND_HOME") else "",
    os.path.normpath(os.path.join(_HERE, "..", "..", "music", "exports")),
    os.path.join(os.path.expanduser("~"), ".miaochu", "library"),
    "E:/Zcode数据/XSXB-Band/exports",
]
EXPORTS = next((p for p in _CANDIDATES if p and os.path.isdir(p)), _CANDIDATES[3])
STUDIO = os.path.dirname(EXPORTS)

# 用户侧只有 6 种情绪；乐队留在打包阶段，不给用户露音符/段落编辑。
# 每种情绪映射到现有曲库的若干风格关键词，旧风格名仍可直接用（兼容旧设置）。
MOODS = {
    "燃":   ["燃", "励志", "史诗", "促销", "科技"],
    "温情": ["温情", "治愈", "小店日常"],
    "欢快": ["欢快", "喜剧", "促销", "小店日常"],
    "悬疑": ["悬疑", "科技", "沉稳"],
    "专业": ["专业", "沉稳", "史诗"],
    "治愈": ["治愈", "温情", "小店日常"],
}
ENERGIES = {"轻柔": 0.72, "标准": 1.0, "更强": 1.22}
ENERGY_KEYS = {
    "轻柔": ["breeze", "温柔", "暖", "轻快", "清", "简单爱"],
    "更强": ["anthem", "epic", "drop", "爆", "快节奏", "动次打次"],
}

# 风格 → 曲库关键词优先级（先匹配先生成、真实录音优先）
STYLE_KEYS = {
    "励志":  ["破茧", "anthem", "史诗", "epic"],
    "燃":    ["anthem", "史诗", "epic", "drop", "爆"],
    "史诗":  ["史诗", "epic", "anthem", "旗舰"],
    "欢快":  ["欢快", "bright", "轻快", "甜美", "funk", "喜剧"],
    "促销":  ["促销", "快节奏", "fast", "欢快", "轻快"],
    "喜剧":  ["喜剧", "滑稽", "funk", "萌"],
    "温情":  ["温情", "暖", "简单爱", "breeze", "温柔"],
    "治愈":  ["治愈", "微风", "breeze", "清"],
    "专业":  ["专业", "叙事", "narrative", "稳"],
    "悬疑":  ["黑暗", "压抑", "蓄力", "nightshift"],
    "科技":  ["电子", "hybrid", "edm", "动次打次"],
    "沉稳":  ["叙事", "沉稳", "史诗"],
    "小店日常": ["店铺", "shop", "轻快"],
}

# 客户面曲名：内部 report.json 标题带产品线代号（「叮当小宝CS…」「微客AI对话BGM」），
# 直接显示给客户既看不懂也泄露内部信息。匹配/去重仍用内部标题（关键词命中依赖它），
# 只有对外返回给 UI 的 title 走这张表。未收录的新曲子按目录名兜底生成中性名。
DISPLAY_NAMES = {
    "bgm-shop-01": "市井烟火",
    "dingdang-brand-30s-edm": "律动电子",
    "dingdang-promo-15s-epic-v3": "史诗交响",
    "dingdang-promo-247-narrative": "暗夜转明",
    "dingdang-promo-hotmeal-20s": "烟火温情",
    "ep2-nightshift": "深夜蓄力",
    "little-orbit": "小行星漫游",
    "shuishi-pojian-fast-v1": "破茧·快节奏版",
    "shuishi-pojian": "破茧",
    "simple-love-breeze": "简单爱·微风",
    "weike-bgm-15s": "科技简约",
    "cinematic-echo": "只剩自己",
}

# 内部代号黑名单：目录/标题里出现这些一律不进客户面名字（含拼音罗马化）。
_INTERNAL_TOKENS = ("dingdang", "weike", "xhs", "shuang11", "shuang", "baodanye", "pdd",
                    "recruit", "bgm", "promo", "ep2", "ep", "flagship", "shouhoujie",
                    "hotmeal", "nightshift", "247")
_INTERNAL_CJK = re.compile(r"(叮当|小宝|微客|\bCS\b|宣传片|品牌片|凌晨|热饭|复刻|扒音|草稿|双11|小红书|拼多多|招聘|爆单|售后节)")


def _clean_title(title):
    """内部 report 标题 → 客户名；含内部代号或过短则返回 None（走目录兜底）。"""
    t = (title or "").strip()
    if not t or len(t) < 3 or _INTERNAL_CJK.search(t):
        return None
    if not any("\u4e00" <= c <= "\u9fff" for c in t):   # 纯英文/编号标题不给客户看
        return None
    return t


def _neutral(d):
    """目录名 → 中性词：剥时间戳/版本号/秒数/内部代号，只留英文描述词。"""
    base = re.sub(r"[-_]\d{8,}[-_]?[0-9a-f]*", "", d)  # -1794202634694-49f83c / -20261117-xxx
    base = re.sub(r"[-_]v\d+[a-z]?([-_]|$)", "-", base)     # -v2 / -v3_
    base = re.sub(r"[-_]?\d{1,3}s?\b", "", base)            # -15s / -60s / 247
    base = re.sub(r"[-_][0-9a-f]{4,}\b", "", base)          # 残留短哈希
    words = [w for w in re.split(r"[-_]+", base) if w]
    keep = [w for w in words if not w.isdigit() and w.lower() not in _INTERNAL_TOKENS]
    return " ".join(keep).lower()


def display_name(d, title=""):
    """目录名 → 客户面曲名。前缀表优先；其次干净标题；最后中性兜底。"""
    base = _neutral(d)
    for k, v in DISPLAY_NAMES.items():
        if base.startswith(k.replace("-", " ").replace("_", " ")) or k in d:
            return v
    ct = _clean_title(title)
    if ct:
        return ct
    if base and re.search(r"[a-z]{3,}", base):
        return "工作台配乐 · " + base
    return "工作台配乐"


# 用户可选的中文人声（edge-tts 音色）
VOICES = {
    "亲切女声": "zh-CN-XiaoxiaoNeural",
    "沉稳男声": "zh-CN-YunxiNeural",
    "磁性男声": "zh-CN-YunjianNeural",
    "活泼女声": "zh-CN-XiaoyiNeural",
    "新闻播报": "zh-CN-YunyangNeural",
    "温暖女声": "zh-CN-XiaoshuangNeural",
}


def _ff():
    # 统一用 engine.FF：包内 runtime/bin 优先，客户机 PATH 上常有误命中的
    # 浏览器裸 ffmpeg（缺 avcodec DLL），music/tts 各自 shutil.which 会踩雷。
    try:
        try:
            import engine
        except ImportError:
            from . import engine
        if engine.FF:
            return engine.FF
    except Exception:
        pass
    return shutil.which("ffmpeg") or shutil.which("ffmpeg.exe")


def scan_library():
    """扫曲库，返回 [{dir, title, mix, duration}]。
    优先读 m4a（AAC，体积小）；没有 m4a 的目录读 wav。"""
    out = []
    if not os.path.isdir(EXPORTS):
        return out
    for d in sorted(os.listdir(EXPORTS)):
        mix = None
        for ext in (".m4a", ".wav"):
            cand = os.path.join(EXPORTS, d, "mix" + ext)
            if os.path.exists(cand):
                mix = cand
                break
        if not mix:
            continue
        title = d
        rp = os.path.join(EXPORTS, d, "report.json")
        if os.path.exists(rp):
            try:
                r = json.load(open(rp, encoding="utf-8"))
                if r.get("title"):
                    title = r["title"]
            except Exception:
                pass
        out.append({"dir": d, "title": title, "mix": mix})
    # 去重（同名目录不同时间戳）
    seen, uniq = set(), []
    for x in out:
        if x["title"] in seen:
            continue
        seen.add(x["title"])
        uniq.append(x)
    return uniq


def _mood_of(d):
    """读目录 report.json 的 mood，无则 None（内部品牌曲不进客户列表）。"""
    rp = os.path.join(EXPORTS, d, "report.json")
    if os.path.exists(rp):
        try:
            return json.load(open(rp, encoding="utf-8")).get("mood") or None
        except Exception:
            return None
    return None


def list_tracks(mood=None):
    """客户面曲目列表：[{dir, title, mood}]。dir 作稳定 id（列表选曲用）。

    只列 report.json 带 mood 的曲子——内部品牌/草稿曲没有 mood，自动排除。
    mood 传空列全部（按情绪分组由前端做）。
    """
    out = []
    for x in scan_library():
        m = _mood_of(x["dir"])
        if not m:
            continue
        if mood and m != mood:
            continue
        out.append({"dir": x["dir"], "title": display_name(x["dir"], x["title"]) or x["title"], "mood": m})
    return out


def get_track(d):
    """按目录 id 取单首，返回 (mix路径, 客户面曲名, mood)；找不到返回 (None, None, None)。"""
    mix = None
    for ext in (".m4a", ".wav"):
        cand = os.path.join(EXPORTS, d, "mix" + ext)
        if os.path.exists(cand):
            mix = cand
            break
    if not mix or "/" in d or "\\" in d or d.startswith("."):
        return None, None, None
    title, mood = display_name(d, d), _mood_of(d)
    rp = os.path.join(EXPORTS, d, "report.json")
    if os.path.exists(rp):
        try:
            r = json.load(open(rp, encoding="utf-8"))
            title = display_name(d, r.get("title") or d)
            mood = r.get("mood") or mood
        except Exception:
            pass
    return mix, title, mood


def pick(style, seconds, energy="标准", exclude=()):
    """按情绪 + 强度选曲，返回 (mix路径, 曲名)。

    exclude 是刚听过的曲名/目录，「换一首」用它避开重复。旧调用只传 style/seconds，
    行为与以前一致（能量默认标准、不排除）。
    """
    lib = scan_library()
    if not lib:
        return None, None
    styles = MOODS.get(style, [style])
    keys = []
    for st in styles:
        for k in STYLE_KEYS.get(st, STYLE_KEYS["专业"]):
            if k not in keys:
                keys.append(k)
    skip = set(x for x in (exclude or ()) if x)
    scored = []
    for x in lib:
        dn = display_name(x["dir"], x["title"])
        if x["title"] in skip or x["dir"] in skip or dn in skip:
            continue
        hay = x["title"] + " " + x["dir"]
        score = 0
        for i, k in enumerate(keys):
            if k in hay:
                score += (len(keys) - i) * 10
        for k in ENERGY_KEYS.get(energy, []):
            if k in hay:
                score += 15
        if score:
            scored.append((score, x, dn))
    if not scored:
        scored = [(1, x, display_name(x["dir"], x["title"])) for x in lib
                  if x["title"] not in skip and x["dir"] not in skip
                  and display_name(x["dir"], x["title"]) not in skip]
    if not scored:
        return None, None
    scored.sort(key=lambda t: -t[0])
    return scored[0][1]["mix"], scored[0][2]


def fit_to_length(src, out_wav, seconds, ff=None, gain=1.0):
    """把曲子裁剪/循环铺满到目标时长，并做首尾淡入淡出。gain 实现轻柔/更强。"""
    ff = ff or _ff()
    if not ff or not src or not os.path.exists(src):
        return None
    afx = ("volume=%.3f," % gain if abs(gain - 1.0) > 0.01 else "") \
        + "afade=t=in:st=0:d=1.2,afade=t=out:st=%.3f:d=1.5" % max(0.0, seconds - 1.5)
    cmd = [
        ff, "-y", "-stream_loop", "-1", "-i", src,
        "-t", "%.3f" % seconds,
        "-af", afx,
        "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", out_wav,
    ]
    p = subprocess.run(cmd, capture_output=True)
    if p.returncode != 0 or not os.path.exists(out_wav):
        return None
    return out_wav


def make_bgm(work, seconds, style="专业", out_name="bgm.wav",
             energy="标准", custom_path="", track=""):
    """对外入口：用户自有音乐 > 曲库指定 track > 乐队盲选 > 纯代码合成兜底。

    返回 (路径, 来源, 曲名)。用户传的音乐只做裁剪/淡入淡出，不改一个音符。
    track = 曲库目录 id（列表选曲时精确指定），空则走原盲选逻辑。
    """
    out = os.path.join(work, out_name)
    if custom_path and os.path.exists(custom_path) and os.path.getsize(custom_path) <= 32 * 1048576:
        got = fit_to_length(custom_path, out, seconds)
        if got:
            return got, "user-upload", os.path.basename(custom_path)
    # 列表选曲：track 非空时精确取该曲
    if track:
        mix, title, mood = get_track(track)
        if mix and os.path.exists(mix):
            gain = ENERGIES.get(energy, 1.0)
            got = fit_to_length(mix, out, seconds, gain=gain)
            if got:
                return got, "studio-track", title
    mix, title = pick(style, seconds, energy=energy)
    gain = ENERGIES.get(energy, 1.0)
    got = fit_to_length(mix, out, seconds, gain=gain) if mix else None
    if got:
        return got, "studio-library", title
    # 兜底：纯代码五声音阶合成
    from mus import build as mbuild, write as mwrite
    root, bpm = {
        "励志": ("C", 104), "燃": ("C", 112), "欢快": ("C", 120),
        "促销": ("C", 126), "喜剧": ("F", 116), "温情": ("F", 76),
        "治愈": ("F", 70), "专业": ("A", 92), "悬疑": ("G", 84),
        "科技": ("A", 110), "沉稳": ("G", 86), "小店日常": ("C", 112),
    }.get(style, ("A", 92))
    bars = max(2, int(seconds / (60.0 / bpm * 8)) + 1)
    y = mbuild(root, bpm=bpm, bars=bars)
    mwrite(out, y)
    return out, "synth-fallback", "内置合成（%s）" % style


if __name__ == "__main__":
    sec = float(sys.argv[1]) if len(sys.argv) > 1 else 20
    style = sys.argv[2] if len(sys.argv) > 2 else "专业"
    os.makedirs("/tmp", exist_ok=True)
    p, how, title = make_bgm("/tmp", sec, style)
    print("bgm:", p, "|", how, "|", title, "|", os.path.getsize(p), "B")
