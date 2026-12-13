# -*- coding: utf-8 -*-
r"""BYOK 自带密钥模式（开源社区版核心）：用户自己的 DeepSeek/DashScope key 直连云端。

商业模式（老板 2026-12-13 拍板「开源核心+闭源服务」）：
- 社区版（开源）：AI 文案 + 云端 TTS 直连官方 API，key 由用户自己申请，仅存本机 byok.json，
  不经过任何第三方服务器（含我们的 relay）——绝不触碰 R1（我们自己的密钥不进客户端）
- 托管版（商业）：relay_client 原流程不变（密钥池在 ECS），计费/克隆音色/文案库等 Pro 能力
- 升级路径：社区版填激活码/下单 → relay 接管，同一 exe 双态，无需重装

协议复刻 relay/server.js（2026-12-13 对齐）：
- 文案：DeepSeek OpenAI 兼容 /chat/completions，response_format=json_object
- TTS：DashScope /services/audio/tts/SpeechSynthesizer，wav 24kHz
"""
import base64, json, os, re, time, urllib.request, urllib.error, wave

APPDATA = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "WeikeDigitalHuman")
BYOK_FILE = os.path.join(APPDATA, "byok.json")

DEEPSEEK_URL = "https://api.deepseek.com/chat/completions"
DEEPSEEK_MODEL = "deepseek-chat"
DASHSCOPE_TTS_URL = ("https://dashscope.aliyuncs.com/api/v1/services"
                     "/audio/tts/SpeechSynthesizer")

# 预设音色名 → DashScope voice 参数（纯文案映射，非密钥）
TTS_PRESET_VOICES = {
    "亲切女声": "longanhuan_v3.1", "温暖女声": "longanlingxin_v3.1", "活泼女声": "longanfengyue_v3.1",
    "沉稳男声": "xunanchuan_v3.1", "磁性男声": "xunanchuan_v3.1", "新闻播报": "xunanchuan_v3.1",
}
VOICE_TEXT_MAX = 300
TEXT_MAX = 300

# 托管版 Pro 能力（BYOK 模式不提供，前端据此引导升级）
PRO_ONLY = ("克隆音色", "文案库", "收藏夹", "邀请有礼", "账单", "团队共享", "审片", "文案体检")


class BYOKError(Exception):
    """BYOK 直连失败（key 无效/网络不通/返回异常）。msg 直接可读。"""
    def __init__(self, msg, detail=""):
        super().__init__(msg)
        self.msg = msg
        self.detail = str(detail)[:300]


def load():
    """读 BYOK 配置（key 永不打印/进日志）。坏文件回默认。"""
    d = {"enabled": False, "deepseek_key": "", "dashscope_key": ""}
    try:
        with open(BYOK_FILE, encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            d["enabled"] = bool(raw.get("enabled"))
            d["deepseek_key"] = str(raw.get("deepseek_key") or "").strip()
            d["dashscope_key"] = str(raw.get("dashscope_key") or "").strip()
    except Exception:
        pass
    return d


def save(enabled, deepseek_key, dashscope_key):
    os.makedirs(APPDATA, exist_ok=True)
    tmp = BYOK_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"enabled": bool(enabled),
                   "deepseek_key": (deepseek_key or "").strip(),
                   "dashscope_key": (dashscope_key or "").strip()}, f)
    os.replace(tmp, BYOK_FILE)


def mode():
    return "byok" if is_byok() else "hosted"


def is_byok():
    """BYOK 生效 = 开关打开且 DeepSeek key 已填（文案是刚需；TTS 缺 key 回退本地 Kokoro）。"""
    d = load()
    return bool(d["enabled"] and d["deepseek_key"])


def dashscope_key():
    d = load()
    return d["dashscope_key"] if d["enabled"] else ""


def mask(key):
    """key 打码回显：sk-ab***xyz（只露前后各段）。"""
    k = str(key or "")
    if len(k) <= 10:
        return (k[:2] + "***") if k else ""
    return k[:5] + "***" + k[-3:]


def _http_json(url, key, payload, timeout=60):
    req = urllib.request.Request(
        url, method="POST",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {}
    except urllib.error.URLError as e:
        raise BYOKError("无法连接 API，请检查网络", e) from e


def _wav_seconds(path):
    try:
        with wave.open(path, "rb") as w:
            return w.getnframes() / float(w.getframerate() or 1)
    except Exception:
        return 0.0


# ────────────────────────── AI 文案（复刻 server.js /api/script） ──────────────────────────

HOOKS = {
    "知识口播": "先给结论再给理由，第一句就要有信息量",
    "带货种草": "痛点反问开场，第二句立即给解决方案",
    "门店日常": "一句话带出一个真实场景，用细节打动人",
    "促销播报": "数字和利益点前置，第一句就报出折扣或价格",
    "品牌宣言": "一句立场贯穿全片，语气沉稳有力",
    "动态PPT": "结论先行，一页一个要点，条理清楚",
    "纸片故事": "像贴便签一样开场，轻松亲切",
}
ALLOWED_LAYOUT = ("hero", "comparison", "flow", "stat")
ANGLES = ("", "用痛点反问开场", "用场景故事开场")


def _per_platform(o):
    """复刻 server.js buildPerPlatform：五平台标题/正文截断拼话题。"""
    tags = [t for t in re.split(r"[\s,，]+", str(o.get("hashtags") or "")) if t.startswith("#")][:5]
    tag_str = " ".join(tags)
    cap = str(o.get("caption") or "").strip()
    title = str(o.get("title") or "").strip()
    body0 = cap or title

    def clip(s, n):
        return s if len(s) <= n else s[: max(1, n - 1)] + "…"

    return {
        "douyin": {"title": clip(title, 55), "body": clip(body0, 55) + (tag_str and " " + tag_str or "")},
        "wechat_channels": {"title": clip(title, 22),
                            "body": clip(body0, 60) + (" " + tags[0] if tags else "") + (" " + tags[1] if len(tags) > 1 else "")},
        "xiaohongshu": {"title": clip(title, 20), "body": clip(body0, 1000) + (tag_str and "\n" + tag_str or "")},
        "bilibili": {"title": clip(title, 80), "body": body0 + (tag_str and "\n" + tag_str or "")},
        "kuaishou": {"title": clip(title, 55), "body": clip(body0, 100)},
    }


def _llm_one(key, topic, sentences, video_type, duration_key, persona, angle, temp):
    hook = HOOKS.get(video_type, HOOKS["知识口播"])
    sys_prompt = ("你是短视频编导。根据主题写口播分镜脚本，输出严格 JSON："
                  '{"title":"短视频标题(不超过20字)","cover_title":"封面大字(不超过10字)",'
                  '"caption":"可直接复制的发布文案","hashtags":"#话题1 #话题2 #话题3",'
                  '"scenes":[{"text":"第N句台词","layout":"hero|comparison|flow|stat"}]}')
    sys_prompt += (f"。共 {sentences} 句，每句 12~20 字，口语化、有钩子。"
                   f"视频类型={video_type}（{hook}），时长档={duration_key}。"
                   "layout 按内容选：观点/结论用 hero，正反对比用 comparison，"
                   "步骤教程用 flow，数字价格用 stat。hashtags 给 3~5 个贴合主题的话题。"
                   "只输出 JSON，不要解释。")
    if persona:
        sys_prompt += f" 人设要求：{persona}——文案语气、用词与视角必须体现该人设。"
    user = "主题：" + topic + (f"\n角度：{angle}" if angle else "")
    st, d = _http_json(DEEPSEEK_URL, key, {
        "model": DEEPSEEK_MODEL,
        "messages": [{"role": "system", "content": sys_prompt},
                     {"role": "user", "content": user}],
        "response_format": {"type": "json_object"},
        "temperature": temp, "max_tokens": 2000,
    }, timeout=60)
    if st == 401 or st == 403:
        raise BYOKError("DeepSeek key 无效或已过期，请检查设置")
    if st == 402:
        raise BYOKError("DeepSeek 账户余额不足，请去 DeepSeek 官网充值")
    if st == 429:
        raise BYOKError("DeepSeek 请求太频繁，请稍后再试")
    if st != 200:
        raise BYOKError("DeepSeek 文案失败（HTTP %s）" % st, json.dumps(d, ensure_ascii=False))
    try:
        out = json.loads(d["choices"][0]["message"]["content"])
        if not isinstance(out.get("scenes"), list) or not out["scenes"]:
            raise ValueError("no scenes")
    except (KeyError, ValueError, TypeError, json.JSONDecodeError) as e:
        raise BYOKError("DeepSeek 返回格式异常，请再试一次", e) from e
    o = {"title": str(out.get("title") or topic)[:40],
         "cover_title": str(out.get("cover_title") or "")[:16],
         "caption": str(out.get("caption") or "")[:500],
         "hashtags": str(out.get("hashtags") or "")[:200],
         "scenes": [{"text": str(s.get("text") or "")[:120],
                     "layout": s.get("layout") if s.get("layout") in ALLOWED_LAYOUT else ""}
                    for s in out["scenes"][:20]]}
    o["per_platform"] = _per_platform(o)
    return o


def generate_script(topic, sentences=None, video_type=None, duration_key=None,
                    variants=None, persona=""):
    """BYOK 直连 DeepSeek 出文案。返回与 relay 同构 {title, cover_title, caption,
    hashtags, scenes, per_platform, variants}。"""
    d = load()
    key = d["deepseek_key"]
    topic = str(topic or "").strip()[:200]
    if not topic:
        raise BYOKError("请先填写视频主题")
    n = min(max(int(sentences or 7), 3), 20)
    vt = str(video_type or "知识口播")[:20]
    dk = str(duration_key or "30秒")[:8]
    nv = 1
    try:
        nv = int(variants or 1)
    except (TypeError, ValueError):
        nv = 1
    nv = min(max(nv, 1), 3)
    first = _llm_one(key, topic, n, vt, dk, persona, ANGLES[0], 0.9)
    vs = [first]
    for k in range(1, nv):  # best-effort 多版：单版失败只跳过
        try:
            vs.append(_llm_one(key, topic, n, vt, dk, persona, ANGLES[k], 1.0))
        except BYOKError:
            break
    out = dict(first)
    out["variants"] = vs
    return out


# ────────────────────────── 云端 TTS（复刻 server.js /api/tts） ──────────────────────────

def cloud_tts(text, voice="亲切女声", out_dir=None):
    """BYOK 直连 DashScope 合成，下载 wav 返回本地路径。失败抛 BYOKError，
    调用方（relay_client.cloud_tts 的现有回退链）自动回退本地 Kokoro。"""
    key = dashscope_key()
    if not key:
        raise BYOKError("未配置 DashScope key，将回退本地配音")
    text = str(text or "").strip()
    if not text:
        raise BYOKError("请填写要念的文案")
    if len(text) > VOICE_TEXT_MAX:
        raise BYOKError("文案太长（上限 %d 字），请分句后再试" % VOICE_TEXT_MAX)
    v = TTS_PRESET_VOICES.get(str(voice or "亲切女声"), str(voice or "亲切女声"))
    st, r = _http_json(DASHSCOPE_TTS_URL, key, {
        "model": "qwen-audio-3.1-tts-flash",
        "input": {"text": text, "voice": v},
        "parameters": {"format": "wav", "sample_rate": 24000},
    }, timeout=60)
    url = ((r or {}).get("output") or {}).get("audio") or {}
    url = url.get("url") if isinstance(url, dict) else ""
    if st == 401 or st == 403:
        raise BYOKError("DashScope key 无效或已过期，请检查设置")
    if st != 200 or not url:
        raise BYOKError("语音合成失败（HTTP %s）" % st, json.dumps(r, ensure_ascii=False))
    out = os.path.join(out_dir or os.path.join(APPDATA, "output"),
                       "tts_%d.wav" % int(time.time() * 1000))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    try:
        urllib.request.urlretrieve(url, out)
    except Exception as e:
        raise BYOKError("合成音频下载失败，请稍后再试", e) from e
    return out


if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "status":
        d = load()
        print("mode:", mode(), "| enabled:", d["enabled"],
              "| deepseek:", mask(d["deepseek_key"]) or "未填",
              "| dashscope:", mask(d["dashscope_key"]) or "未填")
    elif cmd == "selftest":  # 假 key 全链冒烟：只验请求发出与错误处理，不花真钱
        save(True, "sk-fake123456789", "sk-fake987654321")
        try:
            generate_script("测试主题")
            print("FAIL: 假 key 竟然成功了")
        except BYOKError as e:
            print("ok: 文案报错路径正常 →", e.msg)
        try:
            cloud_tts("测试")
            print("FAIL: 假 key 竟然成功了")
        except BYOKError as e:
            print("ok: TTS 报错路径正常 →", e.msg)
        save(False, "", "")
        print("ok: 已复位 enabled=false")
