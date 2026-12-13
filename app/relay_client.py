# -*- coding: utf-8 -*-
r"""中转服务客户端 SDK：设备注册 / 余额 / 卡密兑换 / 生成任务 / AI文案 / 纯图文扣秒 / 克隆音色。

双态架构（AGPL 社区版默认 BYOK；托管态给商业服务或自建 relay）：
- BYOK（默认推荐）：设置里填自己的 DeepSeek/DashScope key，直连官方 API，
  key 只存本机（app/byok.py），不经过任何中转服务器
- hosted：本文件全量生效——设备 ID 复用本机指纹，device_token 存
  %APPDATA%\WeikeDigitalHuman\relay.json，余额单位=秒（1 余额=1 秒成品视频），
  计费双档：数字人/画中画 1秒=1秒；纯图文 0.2 倍（服务端 max(1,ceil(secs*0.2))），
  克隆音色：登记一次扣 5 秒，每设备上限 5 个（服务端把关）
- DSH_RELAY_BASE 环境变量可指向任意自建中转（协议见本文件各端点）
"""
import base64, json, os, time, urllib.request, urllib.error, urllib.parse, wave

# 中转服务地址：默认本机（自建部署），用 DSH_RELAY_BASE 覆盖。
# 商业托管服务在设置 → AI 服务模式里一键切换，无需改这里。
RELAY_BASE = os.environ.get("DSH_RELAY_BASE", "http://127.0.0.1:8787")
APPDATA = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "WeikeDigitalHuman")
TOKEN_FILE = os.path.join(APPDATA, "relay.json")

ERR_MSG = {
    "bad_device_token": "设备未注册，请重启软件重试",
    # ── 账号体系（12-05；账号=手机号）──
    "bad_phone": "请输入正确的 11 位手机号",
    "bad_password": "密码需 6~128 位",
    "phone_taken": "该手机号已注册，请直接登录",
    "legacy_bound": "该老设备的秒数已被其他账号认领，请联系客服",
    "bad_credentials": "手机号或密码错误",
    "bad_sms_code": "验证码错误或已失效，请重新获取",
    "sms_too_frequent": "验证码发送太频繁，请稍后再试",
    "sms_send_failed": "短信发送失败，请稍后重试或联系客服",
    "sms_not_configured": "短信服务正在开通中，请联系客服",
    "account_not_found": "该手机号尚未注册，请先注册",
    "insufficient_credits": "秒数不足，请先充值（卡密兑换或联系客服）",
    "card_not_found": "卡密不存在，请检查输入",
    "used": "该卡密已被使用过",
    "bad_audio_seconds": "音频时长异常，请重新配音",
    "vidu_error": "云端生成服务暂不可用，请稍后再试",
    "body_too_large": "素材过大：请压缩照片（≤10MB）或音频（≤25MB）",
    # ── 工作台二期 ──
    "bad_topic": "请先填写视频主题",
    "bad_sentences": "句数超出范围（3~20 句）",
    "bad_video_type": "视频类型不正确",
    "bad_duration": "时长档位不正确",
    "llm_error": "AI 文案服务暂时繁忙，请再试一次",
    "rate_limited": "操作太频繁，请稍后再试",
    "bad_seconds": "视频时长超出范围（1~600 秒）",
    "bad_audio": "录音无效：请上传 10~30 秒清晰人声（wav/mp3/m4a，≤25MB）",
    "bad_voice_name": "请给音色起个名字（1~20 字）",
    "text_required": "请填写要念的文案（1~300 字）",
    "text_too_long": "文案太长（上限 300 字），请分句后再试",
    # ── 服务端真实错误码（此前键名对不上，用户看到"服务异常(xxx)"）──
    "topic_required": "请先填写视频主题",
    "bad_plan": "套餐不存在，请刷新后重试",
    "bad_sentences": "句数超出范围（3~20 句）",
    "bad_video_type": "视频类型不正确",
    "bad_duration": "时长档位不正确",
    "enroll_failed": "音色登记失败，请换一段更清晰的人声重试",
    "synth_failed": "语音合成服务暂时不可用，请稍后再试",
    "pay_channel_error": "收银台暂时不可用，请稍后重试或联系客服",
    "audio_too_large": "素材过大：请压缩音频（≤25MB）",
    "relay_unreachable": "无法连接云端服务，请检查网络后重试",
    "order_not_found": "订单不存在，请重新下单",
    "voice_limit_reached": "克隆音色位已满（每台设备 5 个），请先删除不用的音色",
    "voice_not_found": "音色不存在或已被删除",
    "not_configured": "克隆音色服务正在开通中，请联系客服",
    "plan_bad": "套餐不存在，请刷新后重试",
    # ── 返工引擎质检三件套 ──
    "asr_not_configured": "配音回听服务尚未开通，请联系客服",
    "asr_failed": "语音识别失败，请稍后再试",
    "audio_fetch_failed": "音频下载失败，请改用上传方式",
    "vision_not_configured": "画面审核服务尚未开通，请联系客服",
    "vision_failed": "画面审核失败，请稍后再试",
    "bad_image": "封面图无效，请重新上传",
    "image_too_large": "封面图过大（上限 10MB）",
    "script_review_not_configured": "文案审核服务尚未开通，请联系客服",
    "script_required": "请先填写要审核的文案",
}


class RelayError(Exception):
    def __init__(self, http_code, data):
        self.http_code = http_code
        self.data = data or {}
        err = self.data.get("error", "")
        if err == "insufficient_credits":
            msg = f"秒数不足：本条需 {self.data.get('need')} 秒，余额 {self.data.get('have')} 秒，请先充值"
        elif err.startswith("生成失败"):
            msg = err + f"（{self.data.get('msg', '')}）"
        else:
            # 服务端带精确中文 msg（如"验证码已过期"）优先用它；否则回落本地 ERR_MSG
            msg = (self.data.get("msg") or "").strip() or ERR_MSG.get(err, f"服务异常（{err or http_code}）")
        super().__init__(msg)


def wav_seconds(path):
    """WAV 时长（秒）；非 WAV 返回 0 由调用方报错。"""
    try:
        with wave.open(path, "rb") as w:
            return w.getnframes() / float(w.getframerate() or 1)
    except Exception:
        return 0.0


def _data_url(path, mime=None):
    """读文件为 dataURL。mime 省略时按扩展名推断（修复 .jpg/.webp/.mp3 被写死 png/wav）。"""
    if mime is None:
        mime = _guess_mime(path)
    with open(path, "rb") as f:
        return f"data:{mime};base64," + base64.b64encode(f.read()).decode()


def _guess_mime(path):
    ext = os.path.splitext(str(path))[1].lower()
    return {
        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".webp": "image/webp", ".bmp": "image/bmp",
        ".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4",
        ".aac": "audio/aac", ".flac": "audio/flac",
    }.get(ext, "application/octet-stream")


def _req(method, path, body=None, token=None, timeout=120):
    r = urllib.request.Request(RELAY_BASE + path, method=method,
                               data=json.dumps(body).encode() if body is not None else None,
                               headers={"Content-Type": "application/json"})
    if token:
        r.add_header("X-Device-Token", token)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {"error": f"http_{e.code}"}
    except urllib.error.URLError as e:
        raise RelayError(0, {"error": "relay_unreachable"}) from e


_state = {"tokens": {}}  # machine_code -> device_token（按机器码分槽，防多设备串号）
# 账号体系（老板 12-05 拍板：卖积分=账号钱包，彻底脱离硬件）。
# 登录后 token 走同一个 X-Device-Token 头；_ensure_token 优先账号令牌。
ACCOUNT_FILE = os.path.join(APPDATA, "account.json")


def _account():
    """已登录账号 {phone, token}，未登录返回 None。"""
    try:
        if os.path.exists(ACCOUNT_FILE):
            d = json.load(open(ACCOUNT_FILE, encoding="utf-8"))
            if d.get("token") and (d.get("phone") or d.get("username")):
                d.setdefault("phone", d.get("username", ""))
                return d
    except Exception:
        pass
    return None


def account_who():
    acc = _account()
    return {"logged_in": bool(acc), "phone": acc["phone"] if acc else ""}


def account_sms(phone, purpose="register"):
    """短信验证码（公司云片通道，12-05 拍板）。purpose=register 注册 / forgot 忘记密码重置。
    服务端 60s 重发节流 + IP 限流；forgot 对不存在的号也回 sent:true（防枚举）。"""
    st, d = _req("POST", "/api/account/sms",
                 {"phone": (phone or "").strip(), "purpose": purpose}, timeout=15)
    if st != 200:
        raise RelayError(st, d)
    return d


def account_register(phone, password, legacy_machine="", sms_code=""):
    """注册即登录（账号=手机号，老板 12-05 改令）。legacy_machine 带上老机器码 →
    服务端原地认领旧钱包，老用户升级零迁移成本；新账号送体验金（服务端按 IP 限流防刷）。
    sms_code：短信通道可用时必填（服务端 /api/pricing capabilities.sms_required）。"""
    body = {"phone": (phone or "").strip(), "password": password or ""}
    if sms_code:
        body["sms_code"] = str(sms_code).strip()
    if legacy_machine:
        body["legacy_machine"] = legacy_machine
    st, d = _req("POST", "/api/account/register", body, timeout=15)
    if st != 200:
        raise RelayError(st, d)
    _save_account(d.get("phone") or d.get("username", ""), d["device_token"])
    return d


def account_login(phone, password):
    st, d = _req("POST", "/api/account/login",
                 {"phone": (phone or "").strip(), "password": password or ""}, timeout=15)
    if st != 200:
        raise RelayError(st, d)
    _save_account(d.get("phone") or d.get("username", ""), d["device_token"])
    return d


def account_password(old_password, new_password):
    acc = _account()
    if not acc:
        raise RelayError(0, {"error": "bad_device_token"})
    st, d = _req("POST", "/api/account/password",
                 {"old_password": old_password, "new_password": new_password},
                 token=acc["token"], timeout=15)
    if st != 200:
        raise RelayError(st, d)
    return d  # 改密后旧 token 失效，下次调用自动 401 → 前端引导重登


def account_reset_password(phone, sms_code, new_password):
    """忘记密码重置（短信验证码通道）。成功后所有旧会话被踢，需用新密码重新登录；
    本地若存有该账号的旧 token 一并清除。"""
    st, d = _req("POST", "/api/account/reset",
                 {"phone": (phone or "").strip(), "sms_code": str(sms_code or "").strip(),
                  "new_password": new_password or ""}, timeout=15)
    if st != 200:
        raise RelayError(st, d)
    try:
        acc = _account()
        if acc and acc.get("phone") == (phone or "").strip():
            if os.path.exists(ACCOUNT_FILE):
                os.remove(ACCOUNT_FILE)
    except Exception:
        pass
    return d


def account_logout():
    try:
        if os.path.exists(ACCOUNT_FILE):
            os.remove(ACCOUNT_FILE)
    except Exception:
        pass
    return {"ok": True}


def _save_account(phone, token):
    os.makedirs(APPDATA, exist_ok=True)
    tmp = ACCOUNT_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"phone": phone, "token": token}, f)
    os.replace(tmp, ACCOUNT_FILE)


def _token_for(machine_code):
    return _state["tokens"].get(machine_code)


def register(machine_code):
    """注册/复用设备（同机器码幂等）。返回余额（秒）。新设备自动得体验金。"""
    st, d = _req("POST", "/api/device/register", {"device_id": machine_code, "note": "win-client"})
    if st != 200:
        raise RelayError(st, d)
    os.makedirs(APPDATA, exist_ok=True)
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        json.dump({"machine": machine_code, "device_token": d["device_token"]}, f)
    _state["tokens"][machine_code] = d["device_token"]
    return d.get("credits", 0)


def _ensure_token(machine_code):
    # 1) 已登录账号：优先账号令牌（一码多机，余额跟人走）
    acc = _account()
    if acc:
        tok = acc["token"]
        st, _ = _req("GET", "/api/balance", token=tok, timeout=8)
        if st == 200:
            return tok
        # 改密/失效 → 清掉本地账号，回退设备通道并让前端知道要重登
        account_logout()
    # 2) 旧设备通道（兼容未登录老客户端，行为与 12-05 之前完全一致）
    tok = _token_for(machine_code)
    if tok:
        st, _ = _req("GET", "/api/balance", token=tok, timeout=8)
        if st == 200:
            return tok
    if os.path.exists(TOKEN_FILE):  # 进程重启后从文件恢复（仅机器码匹配才用）
        try:
            d = json.load(open(TOKEN_FILE, encoding="utf-8"))
            if d.get("machine") == machine_code and d.get("device_token"):
                st, _ = _req("GET", "/api/balance", token=d["device_token"], timeout=8)
                if st == 200:
                    _state["tokens"][machine_code] = d["device_token"]
                    return d["device_token"]
        except Exception:
            pass
    register(machine_code)
    return _state["tokens"][machine_code]


def balance(machine_code):
    return _req("GET", "/api/balance", token=_ensure_token(machine_code), timeout=8)[1]["credits"]


def balance_detail(machine_code):
    """WP23 余额快照：{credits, available, frozen}；冻结额单独展示。"""
    return _req("GET", "/api/balance", token=_ensure_token(machine_code), timeout=8)[1]


def state_snapshot(machine_code):
    """卡顿优化（3.1.5）：token 只解析一次，余额与定价并发拉取。
    旧 api_state 走 balance()+pricing()+balance_detail() 各自 _ensure_token，
    同一个 /api/balance 被打 4 次、串行 5~6 个网络往返（实测 659ms）。
    余额快照接口本身已含 credits/available/frozen，故只取一次余额，
    与 pricing 用线程池并发 → 串行墙钟从 ~5 个往返压到 ~2 个（验证 + max(余额,定价)）。
    返回 (detail: dict|None, pricing: dict)；单项失败不牵连另一项。
    relay 完全不可达时 _ensure_token 抛 RelayError，由调用方兜底 credits=-1。"""
    from concurrent.futures import ThreadPoolExecutor
    tok = _ensure_token(machine_code)

    def _bal():
        return _req("GET", "/api/balance", token=tok, timeout=8)[1]

    with ThreadPoolExecutor(max_workers=2) as ex:
        fb, fp = ex.submit(_bal), ex.submit(pricing)
        try:
            d = fb.result()
        except Exception:
            d = None
        try:
            p = fp.result()
        except Exception:
            p = {}
    return d, p


def voices_snapshot(machine_code):
    """卡顿优化（3.1.5）：api_voices 并发版——token 解析一次，定价与克隆列表并发。
    返回 (pricing: dict, voices: list)；单项失败给默认值。"""
    from concurrent.futures import ThreadPoolExecutor
    tok = _ensure_token(machine_code)

    def _vl():
        st, r = _req("GET", "/api/voice/list", token=tok, timeout=8)
        if st != 200:
            raise RelayError(st, r)
        return r

    with ThreadPoolExecutor(max_workers=2) as ex:
        fp, fv = ex.submit(pricing), ex.submit(_vl)
        try:
            p = fp.result()
        except Exception:
            p = {}
        try:
            v = fv.result().get("voices", [])
        except Exception:
            v = []
    return p, v


def redeem(machine_code, code):
    st, r = _req("POST", "/api/redeem", {"code": (code or "").strip()}, token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r  # {added, balance}


def create_order(machine_code, plan):
    """在线购买套餐。plan: p10/p50/p100。返回 {order_id, pay_url}（支付渠道由服务端配置）。"""
    st, r = _req("POST", "/api/order", {"plan": plan}, token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def order_status(machine_code, order_id):
    st, r = _req("GET", f"/api/order/{order_id}", token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r  # {order_id, plan, seconds, amount, status}


def plans():
    """套餐表 {p10:{seconds,amount},...}；未配置在线购买时返回 None。"""
    return pricing().get("plans")


def pricing():
    """全量价目 {unit, plans, graphic_rate, voice_enroll_cost, voice_max_per_device, features, capabilities}。"""
    st, r = _req("GET", "/api/pricing", timeout=8)
    if st != 200:
        return {}
    return r


def version():
    """更新清单（公开端点，无鉴权）。无更新时返回 {}，调用方据此静默跳过。"""
    try:
        st, r = _req("GET", "/api/version", timeout=8)
        return r if st == 200 else {}
    except Exception:
        return {}


# ────────────────────────── 工作台二期（老板 12-04 拍板） ──────────────────────────

def generate_script(machine_code, topic, sentences=None, video_type=None, duration_key=None, variants=None, persona=""):
    """AI 文案（服务端 DeepSeek）。返回 {title, cover_title, caption, scenes:[{text}]}。
    variants=1~3 时服务端一次返回多版（versions 列表），>1 不额外计费（老板 12-06 口径）。
    BYOK 社区版（开源核心+闭源服务，老板 12-13 拍板）：直连官方 API，不走 relay 不计费。"""
    import byok
    if byok.is_byok():
        return byok.generate_script(topic, sentences, video_type, duration_key,
                                    variants, persona)
    body = {"topic": (topic or "").strip()}
    if sentences: body["sentences"] = int(sentences)
    if video_type: body["video_type"] = video_type
    if duration_key: body["duration_key"] = duration_key
    if variants: body["variants"] = int(variants)
    if persona: body["persona"] = str(persona)[:500]
    st, r = _req("POST", "/api/script", body, token=_ensure_token(machine_code), timeout=75)
    if st != 200:
        raise RelayError(st, r)
    return r


# ────────────────────────── 返工引擎质检（内部调用，不额外扣秒） ──────────────────────────

def asr(machine_code, audio_path=None, audio_b64=None, audio_url=None, expect=None):
    """配音回听：短音频转文字（服务端 DashScope）。三选一：本地路径 / base64(dataURL) / 短音频 URL。
    返回服务端原样 {ok, text, model}；失败抛 RelayError（中文可读）。"""
    body = {}
    if audio_path:
        with open(audio_path, "rb") as f:
            raw = f.read()
        if len(raw) > 25 * 1048576:
            raise RelayError(413, {"error": "body_too_large"})
        body["audio"] = "data:%s;base64,%s" % (_guess_mime(audio_path), base64.b64encode(raw).decode())
    elif audio_b64:
        body["audio"] = audio_b64
    elif audio_url:
        body["audio"] = audio_url
    if expect:
        body["expect"] = expect
    st, r = _req("POST", "/api/asr", body, token=_ensure_token(machine_code), timeout=90)
    if st != 200:
        raise RelayError(st, r)
    return r


def vision(machine_code, image_path=None, image_b64=None, image_url=None, focus=None):
    """审片：封面帧送服务端 qwen-vl，返回 {ok, verdict, score, defects, suggestions, summary}。
    image_b64 可为 dataURL 或裸 base64；三者都没给则服务端回 400。"""
    body = {}
    if image_path:
        with open(image_path, "rb") as f:
            raw = f.read()
        if len(raw) > 10 * 1048576:
            raise RelayError(413, {"error": "body_too_large"})
        body["image"] = "data:%s;base64,%s" % (_guess_mime(image_path), base64.b64encode(raw).decode())
    elif image_b64:
        body["image"] = image_b64
    elif image_url:
        body["image"] = image_url
    if focus:
        body["focus"] = focus
    st, r = _req("POST", "/api/vision", body, token=_ensure_token(machine_code), timeout=90)
    if st != 200:
        raise RelayError(st, r)
    return r


def script_review(machine_code, script, focus=None):
    """文案合规/质量审核：服务端 DeepSeek，返回 {ok, verdict, score, issues, suggestions, summary}。"""
    body = {"script": (script or "").strip()}
    if focus:
        body["focus"] = focus
    st, r = _req("POST", "/api/script_review", body, token=_ensure_token(machine_code), timeout=75)
    if st != 200:
        raise RelayError(st, r)
    return r


def charge_video(machine_code, seconds, idem=None):
    """纯图文记账：服务端按 max(1, ceil(secs*0.2)) 扣。返回 {charged, balance}。
    idem：幂等键（断点续作重提交时同键不重复扣，服务端 24h 内回放首次响应）。"""
    body = {"seconds": round(float(seconds), 2)}
    if idem:
        body["idempotency_key"] = str(idem)[:128]
    st, r = _req("POST", "/api/charge_video", body,
                 token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def credits_freeze(machine_code, seconds, idem=None):
    """WP23 预扣冻结：提交生成时先冻预计秒数，返回 {freeze_id, cost, available, frozen}。"""
    body = {"seconds": round(float(seconds), 2)}
    if idem:
        body["idempotency_key"] = str(idem)[:128]
    st, r = _req("POST", "/api/credits/freeze", body,
                 token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def credits_settle(machine_code, freeze_id, seconds, task_id=""):
    """WP23 结算：按成片真实时长多退少不补，返回 {charged, refunded, balance, frozen}。"""
    st, r = _req("POST", "/api/credits/settle", {
        "freeze_id": str(freeze_id), "seconds": round(float(seconds), 2),
        "task_id": str(task_id)[:64],
    }, token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def credits_unfreeze(machine_code, freeze_id):
    """WP23 失败解冻：整笔预扣一次退回（held→released 幂等）。"""
    st, r = _req("POST", "/api/credits/unfreeze", {"freeze_id": str(freeze_id)},
                 token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def feedback(machine_code, payload):
    """批2C 内容问题反馈：提交给服务端排障（含诊断元数据，绝不含密钥）。"""
    st, r = _req("POST", "/api/feedback", {
        "project_id": str(payload.get("project_id", ""))[:64],
        "title": str(payload.get("title", ""))[:120],
        "text": str(payload.get("text", ""))[:2000],
        "meta": str(payload.get("meta", ""))[:6000],
    }, token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def position(machine_code, payload):
    """WP7 秒定位：生成定位卡（免费，不扣积分）。"""
    st, r = _req("POST", "/api/position", {
        "industry": str(payload.get("industry", ""))[:40],
        "audience": str(payload.get("audience", ""))[:60],
        "persona": str(payload.get("persona", ""))[:60],
        "goal": str(payload.get("goal", ""))[:60],
        "mode": str(payload.get("mode", "quick")),
    }, token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def position_last(machine_code):
    """WP7 取最近一张定位卡（免费）。"""
    st, r = _req("GET", "/api/position", token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def topics(machine_code, payload):
    """WP7 秒选题：按行业出选题（免费，不扣积分）。"""
    body = {
        "industry": str(payload.get("industry", ""))[:40],
        "count": int(payload.get("count", 5) or 5),
        "card": payload.get("card") or {},
    }
    if payload.get("persona"): body["persona"] = str(payload["persona"])[:500]
    st, r = _req("POST", "/api/topics", body, token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def copy_library(machine_code, industry="", kind="", q="", page=1, size=20):
    """WP8 文案库浏览（免费，分页/过滤）。"""
    st, r = _req("GET", "/api/copy-library?industry=%s&kind=%s&q=%s&page=%d&size=%d"
                 % (urllib.parse.quote(industry), urllib.parse.quote(kind),
                    urllib.parse.quote(q), int(page), int(size)),
                 token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def copy_library_use(machine_code, item_id):
    """WP8 记录文案库条目使用次数 +1。"""
    st, r = _req("POST", "/api/copy-library/use", {"id": int(item_id)},
                 token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def favorites_add(machine_code, kind, payload):
    """WP9 收藏一条（kind: script|topic|copy）。"""
    st, r = _req("POST", "/api/favorites", {"kind": str(kind), "payload": payload},
                 token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def favorites_list(machine_code, kind="", limit=50, offset=0):
    """WP9 列收藏（按设备隔离，可按 kind 过滤）。"""
    q = "kind=%s&limit=%d&offset=%d" % (urllib.parse.quote(kind), int(limit), int(offset))
    st, r = _req("GET", "/api/favorites?" + q, token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def favorites_del(machine_code, item_id):
    """WP9 删除一条收藏（只能删自己设备的）。"""
    st, r = _req("DELETE", "/api/favorites/%d" % int(item_id),
                 token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def extract(machine_code, url):
    """WP9 抖音链接提取文案（douyin.com 白名单；失败返回 ok:false 提示，不编造）。"""
    st, r = _req("POST", "/api/extract", {"url": str(url)},
                 token=_ensure_token(machine_code), timeout=90)
    if st != 200 and st != 400:
        raise RelayError(st, r)
    return r


def notifications(machine_code, unread=False, limit=50):
    """WP11 消息中心列表（含 unread_count）。"""
    q = "unread=%d&limit=%d" % (1 if unread else 0, int(limit))
    st, r = _req("GET", "/api/notifications?" + q, token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def notifications_read(machine_code, ids):
    """WP11 标记通知已读（传 id 列表）。"""
    st, r = _req("POST", "/api/notifications/read", {"ids": list(ids)},
                 token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def notifications_read_all(machine_code):
    """WP11 全部标记已读。"""
    st, r = _req("POST", "/api/notifications/read-all", {},
                 token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def announcement():
    """WP11 公告（公开免鉴权；文件缺失返回空 items，不报错）。"""
    st, r = _req("GET", "/api/announcement")
    if st != 200:
        raise RelayError(st, r)
    return r


def billing(machine_code, page=1, size=20):
    """WP10 积分账单（ledger 分页只读：id/ts/delta/reason/ref/balance_after）。"""
    q = "page=%d&size=%d" % (int(page) or 1, int(size) or 20)
    st, r = _req("GET", "/api/billing?" + q, token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def billing_csv(machine_code, page=1, size=20):
    """WP23 账单导出：返回 CSV 文本（含 BOM），不解析成 JSON。"""
    q = "page=%d&size=%d" % (int(page) or 1, min(max(int(size) or 20, 1), 200))
    r = urllib.request.Request(RELAY_BASE + "/api/billing/export?" + q,
                               headers={"X-Device-Token": _ensure_token(machine_code)})
    try:
        with urllib.request.urlopen(r, timeout=120) as resp:
            return resp.read().decode("utf-8-sig")
    except urllib.error.HTTPError as e:
        try:
            raise RelayError(e.code, json.loads(e.read().decode()))
        except (ValueError, UnicodeDecodeError):
            raise RelayError(e.code, {"error": "http_%d" % e.code})


# ---- WP13 单次付费 + 团队共享钱包 ----
def cash_pay_quote(machine_code, mode="graphic", duration_key="", seconds=None):
    """报价 {seconds(余额秒), price_cents, video_seconds}；0.15 元/余额秒、最低 3 元。"""
    body = {"mode": mode, "duration_key": duration_key}
    if seconds is not None:
        body["seconds"] = seconds
    st, r = _req("POST", "/api/cash-pay/quote", body, token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def cash_pay_order(machine_code, quote):
    """按报价下单，返回 {order_id, pay_url}。"""
    st, r = _req("POST", "/api/cash-pay/order", {"quote": quote}, token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def cash_pay_status(machine_code, order_id):
    """轮询订单；支付成功后取 cash_token 传给生成接口。"""
    st, r = _req("GET", "/api/cash-pay/order/" + str(order_id), token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def team_create(machine_code, name=""):
    st, r = _req("POST", "/api/team/create", {"name": name}, token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def team_invite(machine_code, phone):
    st, r = _req("POST", "/api/team/invite", {"phone": phone}, token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def team_info(machine_code):
    st, r = _req("GET", "/api/team", token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def team_remove(machine_code, member):
    st, r = _req("POST", "/api/team/remove", {"member": member}, token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def team_leave(machine_code):
    st, r = _req("POST", "/api/team/leave", {}, token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


# ---- WP24 内容侧 ----
def import_article(machine_code, url, rewrite=False):
    st, r = _req("POST", "/api/import/article", {"url": url, "rewrite": bool(rewrite)},
                 token=_ensure_token(machine_code), timeout=75)
    if st != 200:
        raise RelayError(st, r)
    return r


def review_projects(machine_code, project_ids):
    st, r = _req("POST", "/api/review", {"project_ids": project_ids},
                 token=_ensure_token(machine_code), timeout=75)
    if st != 200:
        raise RelayError(st, r)
    return r


def plan_topics(machine_code, industry="", track="", audience="", topic_type=""):
    q = urllib.parse.urlencode({"industry": industry, "track": track,
                                "audience": audience, "type": topic_type})
    st, r = _req("GET", "/api/plan/topics?" + q, token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def referral(machine_code):
    """WP12 邀请有礼（出码 + share_text + 已邀/成功/待入账/已得秒数）。"""
    st, r = _req("GET", "/api/referral", token=_ensure_token(machine_code))
    if st != 200:
        raise RelayError(st, r)
    return r


def cloud_tts(machine_code, text, voice="亲切女声", out_dir=None):
    """预设音色云端合成（DashScope qwen-audio-3.1-tts-flash，服务端持 key）。
    单句 WAV 24kHz；失败抛 RelayError，调用方负责回退本地引擎。返回本地 wav 路径。
    BYOK 社区版：用户自己的 DashScope key 直连；失败同样抛错走本地 Kokoro 回退。"""
    import byok
    if byok.is_byok() and byok.dashscope_key():
        return byok.cloud_tts(text, voice, out_dir)
    st, r = _req("POST", "/api/tts", {"text": (text or "").strip(), "voice": voice},
                 token=_ensure_token(machine_code), timeout=90)
    if st != 200:
        raise RelayError(st, r)
    out = os.path.join(out_dir or os.path.join(APPDATA, "output"),
                       "tts_%d.wav" % int(time.time() * 1000))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    urllib.request.urlretrieve(r["audio_url"], out)
    return out


def cloud_tts_available():
    """服务端是否已开通云端语音（pricing.features.cloud_tts）。"""
    return bool(pricing().get("features", {}).get("cloud_tts"))


def voice_enroll(machine_code, name, audio_path):
    """克隆音色登记：10~30 秒清晰人声 → 服务端 DashScope voice-enrollment。
    登记扣 5 秒。返回 {voice_id, name, balance, charged}。"""
    with open(audio_path, "rb") as f:
        raw = f.read()
    if len(raw) > 25 * 1048576:
        raise RelayError(413, {"error": "body_too_large"})
    st, r = _req("POST", "/api/voice/enroll",
                 {"name": (name or "").strip(), "audio": base64.b64encode(raw).decode()},
                 token=_ensure_token(machine_code), timeout=120)
    if st != 200:
        raise RelayError(st, r)
    return r


def voice_list(machine_code):
    """本设备的克隆音色列表。返回 {voices:[{voice_id,name,created_at}]}。"""
    st, r = _req("GET", "/api/voice/list", token=_ensure_token(machine_code), timeout=8)
    if st != 200:
        raise RelayError(st, r)
    return r


def voice_delete(machine_code, voice_id):
    """删除本设备的克隆音色（释放槽位，已扣秒不退）。"""
    st, _r = _req("DELETE", f"/api/voice/{voice_id}", token=_ensure_token(machine_code))
    return st == 200


def voice_synth(machine_code, voice_id, text, out_dir=None):
    """克隆音色试听/逐句合成。下载 wav 到本地并返回路径。"""
    st, r = _req("POST", "/api/voice/synth", {"voice_id": voice_id, "text": (text or "").strip()},
                 token=_ensure_token(machine_code), timeout=90)
    if st != 200:
        raise RelayError(st, r)
    out = os.path.join(out_dir or os.path.join(APPDATA, "output"),
                       "voice_%s_%d.wav" % (voice_id[-6:], int(time.time())))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    urllib.request.urlretrieve(r["audio_url"], out)
    return out


def generate(machine_code, avatar_path, audio_path, on_progress=None,
             resolution="720P", poll_interval=4.0, timeout_s=420, idem=None):
    """照片+配音 → 上传 → 轮询 → 下载成品 mp4。返回 dict：

        {video_path, task_id, charged, balance}

    charged = 提交前余额 - 成功后余额（Vidu 失败服务端自动全额退， charged 自然为 0）。
    on_progress(stage:str, pct:int)。Vidu 实测出片 40 秒~2 分钟，超时 7 分钟兜底。
    """
    tok = _ensure_token(machine_code)
    secs = wav_seconds(audio_path)
    if secs <= 0:
        raise RelayError(400, {"error": "bad_audio_seconds"})
    bal_before = _req("GET", "/api/balance", token=tok, timeout=8)[1]["credits"]
    if on_progress:
        on_progress("上传素材", 15)
    # MIME 按文件扩展名推断：.jpg/.webp/.mp3/.m4a 不再被写死 image/png / audio/wav
    body = {"image": _data_url(avatar_path),
            "audio": _data_url(audio_path),
            "audio_seconds": round(secs, 2),
            "resolution": resolution}
    if idem:
        body["idempotency_key"] = str(idem)[:128]
    st, g = _req("POST", "/api/generate", body, token=tok, timeout=300)
    if st != 200:
        raise RelayError(st, g)
    if on_progress:
        on_progress("云端生成中", 40)

    deadline = time.time() + timeout_s
    state, video_url = "processing", ""
    while time.time() < deadline:
        time.sleep(poll_interval)
        st, t = _req("GET", f"/api/task/{g['task_id']}", token=tok)
        state = t.get("state", "processing")
        if on_progress:
            on_progress("云端生成中", 60)
        if state == "success":
            video_url = t.get("video_url", "")
            break
        if state == "failed":
            raise RelayError(500, {"error": f"生成失败({t.get('err_code', '')})", "msg": t.get("err_msg", "")})
    if state != "success":
        # Vidu 出片一般 40s~2min；超时说明异常。任务在服务端仍在跑，秒数未损（成功后可取）。
        raise RelayError(504, {"error": "生成超时，请稍后重试（若云端最终成功，秒数已到账不重复扣）"})

    if on_progress:
        on_progress("下载成品", 85)
    out = os.path.join(APPDATA, "output")
    os.makedirs(out, exist_ok=True)
    mp4 = os.path.join(out, f"dsh_{int(time.time())}.mp4")
    urllib.request.urlretrieve(video_url, mp4)  # 生成物 24h 有效
    bal_after = _req("GET", "/api/balance", token=tok, timeout=8)[1]["credits"]
    return {"video_path": mp4, "task_id": g["task_id"], "video_url": video_url,
            "charged": max(0, bal_before - bal_after), "balance": bal_after}


if __name__ == "__main__":
    import sys
    mc = sys.argv[1] if len(sys.argv) > 1 else "selftest"
    print("balance:", register(mc))
