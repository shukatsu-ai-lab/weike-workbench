/* 微客AI 自媒体全能工作台 · v3.0 Tauri 前端桥接与交互
 * 红线：零密钥（全部经 worker/relay）、不存平台 Cookie、不自动代发、不语音播报。
 */
"use strict";

const $ = (id) => document.getElementById(id);

// ── Tauri 桥 ────────────────────────────────────────────────
// Tauri 2 注入 window.__TAURI__.core.invoke / convertFileSrc；就绪前轮询等待。
function tauriReady() {
  return new Promise((resolve) => {
    const t = setInterval(() => {
      if (window.__TAURI__ && window.__TAURI__.core && window.__TAURI__.core.invoke) {
        clearInterval(t);
        resolve(window.__TAURI__.core);
      }
    }, 30);
  });
}

let CORE = null;
async function invoke(cmd, args) {
  if (!CORE) CORE = await tauriReady();
  return CORE.invoke(cmd, args || {});
}
/** 统一走 Rust worker_call → Python worker；注入 token 由 Rust 负责。 */
async function wc(method, path, body) {
  try {
    return await invoke("worker_call", { method: method, path: path, body: body === undefined ? null : body });
  } catch (e) {
    return { ok: false, msg: String(e) };
  }
}
/** 本地文件 → WebView 可加载 URL（替代 file:///，assetProtocol scope=**）。 */
function furl(p) {
  if (!p) return "";
  if (CORE && CORE.convertFileSrc) return CORE.convertFileSrc(p);
  return p;
}

// ── 静态选项 ────────────────────────────────────────────────
const DURATIONS = ["15秒", "30秒", "60秒", "90秒"];
// 各时长档的目标句数（与 miaochu_engine/spec.py DURATION_SENTENCES 对齐）。
// 之前不传 sentences，服务端默认 7 句 → 选 15 秒也生成 7 句（≈25~35 秒），时长必然不达标。
const DUR_SENTENCES = { "15秒": 4, "30秒": 7, "60秒": 13, "90秒": 19 };
const TYPES = ["知识口播", "带货种草", "门店日常", "促销播报", "品牌宣言", "动态PPT", "纸片故事"];
// 乐队在生产端离线渲染；用户侧只选情绪和强度，不做音符编排。
const MUSICS = ["燃", "温情", "欢快", "悬疑", "专业", "治愈"];
const MUSIC_ENERGIES = ["轻柔", "标准", "更强"];
const ASPECTS = { portrait: "竖版 9:16", landscape: "横版 16:9", square: "方版 1:1" };
const MODE_LABEL = { graphic: "纯图文", avatar: "数字人", pip: "画中画", mixcut: "实景混剪", podcast: "播客", lecture: "讲义课件" };
// 出片扣秒口径（R3）：数字人/画中画 1:1；纯图文/实景混剪/播客/讲义课件 0.2x
const MODE_ONE_TO_ONE = { graphic: false, avatar: true, pip: true, mixcut: false, podcast: false, lecture: false };

const App = {
  _inited: false,
  _tt: null,
  state: { credits: -1, activated: false, tail: "", machine_code: "", pricing: {} },
  smsRequired: false,  // 服务端短信通道可用才要求验证码（pricing.capabilities.sms_required）
  acctMode: "auth",    // 账号面板形态：auth=登录/注册，reset=忘记密码重置
  mode: "graphic",
  modePicked: false,
  dur: "30秒", type: "带货种草", music: "欢快", musicEnergy: "标准", aspect: "portrait",
  customBgm: "", _musicExclude: [], musicTrack: "",
  voiceKey: "亲切女声", voiceId: null,
  voices: { presets: [], cloned: [], voice_enroll_cost: 5, voice_max: 5 },
  avatar: "", products: [], images: [],
  recOn: false, recPath: "", recT0: 0, recTimer: null, cloneWav: "",
  outDir: "", polling: null, orderTimer: null, orderWatch: new Set(),
  // settings：全局偏好（输出目录/默认音色/默认形象/默认参数），由 /api/settings 读写
  settings: {}, builtinAvatars: [], settingsFile: "", _avatarDraft: "",
  platforms: [], version: "3.0.0", curProject: null,
  // 批1-B 分平台发布：per_platform 原文 + 面板编辑态 + 最近一次成片结果
  lastResult: null, perPlatform: null, ppEdit: {},
  // 批2 断点续作：本轮幂等键 + 恢复时取回的旧键
  _curJobKey: "", _resumeJobKey: null,
  // 批4 精剪：当前成片目录 + 句子清单 + 勾选态 + 轮询
  recutDir: "", recutSents: [], recutKeep: [], recutPoll: null,
  // 批5 实景混剪：视频素材列表
  videos: [],
  // WP19 作者标识：左上安全区昵称+头像（worker /api/author 持久化）
  authorBadge: { mode: "off", nickname: "", avatar: "" }, _authorAvatarDraft: "",
  aigcState: null,
  // WP17 讲义课件：已导入 slug、课件元数据、逐页讲稿
  lecture: "", lectureMeta: null, lectureScript: {},
  // busy：生成中全局互斥锁（防双击并发、防生成中切步骤/回填破坏任务）
  // jobProject: 本次任务归属的历史记录 id（与 curProject 解耦，防回填写错项目）
  busy: false, jobProject: null,
  pronRules: {},

  // ── WP14 新增状态 ─────────────────────────────────────────
  subLang: "zh",            // 字幕语言 zh|en|zh-en（WP5 双语字幕）
  exposure: "full",         // 数字人出镜 full|key（WP6 后置计费，先落参数）
  styleId: "aurora-film",   // 当前视觉风格
  styles: [], stylesLoaded: false, _styleCat: "",
  backgrounds: [], bgId: "",  // WP21 背景图中心（40 张自产 16:9）
  versions: null,           // 三版文案缓存 [{title,caption,hashtags,scenes}]
  prevKind: "video", _prevTimer: null, _prevBusy: false,
  billPage: 1, billTotal: 0,
  notifCache: [],
  referral: null,
  guideStep: 0,

  // ── 初始化（单一入口 + 防重入）───────────────────────────
  async init() {
    if (this._inited) return;
    this._inited = true;
    CORE = await tauriReady();
    this._bindNav();
    this._opts("optDur", DURATIONS, this.dur, (v) => { this.dur = v; this.est(); });
    this._opts("optType", TYPES, this.type, (v) => { this.type = v; });
    this._opts("optMusic", MUSICS, this.music, (v) => { this.music = v; this.musicTrack = ""; this.loadMusicList(); });
    this._opts("optMusicEnergy", MUSIC_ENERGIES, this.musicEnergy, (v) => { this.musicEnergy = v; });
    this._renderBgmTxt();
    this._opts("optAspect", Object.values(ASPECTS), ASPECTS[this.aspect], (v) => {
      this.aspect = Object.keys(ASPECTS).find((k) => ASPECTS[k] === v) || "portrait";
    });
    try { this.version = await invoke("app_version"); } catch (e) { /* 保留默认 */ }
    $("verChip").textContent = "v" + this.version;
    // 并行装载：状态 / 音色 / 平台 / 纠偏 / AIGC 合规态
    await Promise.allSettled([
      this.refreshState(),
      this.refreshVoices(),
      this.refreshPlatforms(),
      this.loadPron(),
      this.loadAigc(),
    ]);
    // 设置最后装：要用到已加载的音色列表，并把默认值套进四步流程
    await this.loadSettings();
    if (!$("scenesBox").children.length) { this.addScene(""); this.addScene(""); this.addScene(""); }
    this._checkResume();
    // WP14：风格目录 + 消息未读角标 + 新手引导（都 best-effort，不阻塞启动）
    this.loadStyles();
    this.loadBackgrounds();
    this.refreshNotifBadge();
    this.maybeShowGuide();
  },

  /** WP14：左导航项（.navItem[data-p]）→ goto；带 onclick 的资源项已在 HTML 绑定。 */
  _bindNav() {
    document.querySelectorAll(".navItem[data-p]").forEach((el) => {
      el.onclick = () => this.goto(el.dataset.p);
    });
  },

  toast(msg, err) {
    const t = $("toast");
    t.textContent = msg || "";
    t.className = "toast" + (err ? " err" : "");
    t.style.display = "block";
    clearTimeout(this._tt);
    this._tt = setTimeout(() => { t.style.display = "none"; }, 3000);
  },

  // ── 状态 / 激活 / 账号 / 充值 ──────────────────────────────
  async refreshState() {
    const s = await wc("GET", "/api/state");
    if (s && s.activated !== undefined) {
      this.state = Object.assign(this.state, s);
      const frozen = Number(s.frozen || 0);
      const balTxt = frozen > 0 ? (s.credits + " / 冻结 " + frozen) : String(s.credits);
      $("credits").textContent = s.credits >= 0 ? balTxt : "…";
      $("bal2").textContent = $("credits").textContent;
      $("tail").textContent = s.tail || "";
      const acct = s.account || {};
      const chipTxt = $("acctChipTxt");
      if (chipTxt) chipTxt.textContent = acct.logged_in ? this.maskPhone(acct.phone) : "未登录";
      const logged = !!acct.logged_in;
      $("stateTxt").textContent = s.activated
        ? (logged ? "已激活 · " + this.maskPhone(acct.phone) : "已激活 · 未登录账号")
        : "未激活";
      // 遮罩两段式：先激活，后登录/注册（12-05 拍板：秒数跟账号走）
      $("gate").classList.toggle("on", !s.activated || !logged);
      const actBox = $("gateAct"), acctBox = $("gateAcct");
      if (actBox) actBox.style.display = s.activated ? "none" : "block";
      if (acctBox) acctBox.style.display = (!s.activated || logged) ? "none" : "block";
      if (!s.activated && s.machine_code) $("gateMc").textContent = s.machine_code;
    } else {
      $("stateTxt").textContent = "内核未就绪，请稍候";
      $("gate").classList.remove("on");
    }
    const p = (s && s.pricing) || this.state.pricing || {};
    // 短信验证码行：服务端通道可用才显示（sms_required 灰度，缺字段=关闭 fail-closed）
    this.smsRequired = !!(p.capabilities && p.capabilities.sms_required);
    const smsRow = $("acctSmsRow");
    if (smsRow) smsRow.style.display = this.smsRequired ? "flex" : "none";
    if (p.voice_enroll_cost) {
      ["enrollCost", "enrollCost2", "enrollCost3", "footEnroll"].forEach((id) => {
        if ($(id)) $(id).textContent = p.voice_enroll_cost;
      });
    }
    if (p.voice_max_per_device && $("voiceMax")) $("voiceMax").textContent = p.voice_max_per_device;
    this.renderPlans(p.plans);
  },

  async copyMc() {
    const mc = $("gateMc").textContent;
    try { await invoke("publish_copy", { text: mc }); this.toast("机器码已复制"); }
    catch (e) { this.toast("复制失败：" + e, true); }
  },

  async activate() {
    const key = $("gateKey").value.trim();
    $("gateErr").style.display = "none";
    $("btnAct").disabled = true;
    try {
      const r = await invoke("activate_license", { key: key });
      if (!r || !r.ok) {
        $("gateErr").textContent = (r && r.msg) || "激活失败";
        $("gateErr").style.display = "block";
      } else {
        this.toast("激活成功！");
        $("gateKey").value = "";
        await this.refreshState();
      }
    } catch (e) {
      $("gateErr").textContent = String(e);
      $("gateErr").style.display = "block";
    } finally { $("btnAct").disabled = false; }
  },

  // ── 账号（12-05 拍板：卖积分=账号钱包，秒数跟人走；账号=手机号）──────
  maskPhone(p) {
    const s = String(p || "");
    return /^\d{11}$/.test(s) ? s.slice(0, 3) + "****" + s.slice(7) : s;
  },
  _acctFields() {
    const u = $("acctUser").value.trim(), p = $("acctPass").value;
    if (!u || !p) { this._acctErr("请输入手机号和密码"); return null; }
    if (!/^1[3-9]\d{9}$/.test(u)) { this._acctErr("请输入正确的 11 位手机号"); return null; }
    return { u, p };
  },
  _acctErr(msg) {
    const el = $("acctErr");
    if (el) { el.textContent = msg; el.style.display = "block"; }
  },
  // 获取验证码：60s 倒计时按钮（服务端同号 60s 重发节流 + IP 限流双保险）
  // purpose 跟随面板模式：auth→register，reset→forgot（服务端按 purpose 校验码不混用）
  async acctSendSms() {
    const u = $("acctUser").value.trim();
    if (!/^1[3-9]\d{9}$/.test(u)) return this._acctErr("先填正确的 11 位手机号");
    $("acctErr").style.display = "none";
    const btn = $("btnSms");
    btn.disabled = true;
    try {
      const purpose = this.acctMode === "reset" ? "forgot" : "register";
      const r = await wc("POST", "/api/account/sms", { phone: u, purpose });
      if (!r || !r.ok) { btn.disabled = false; return this._acctErr((r && r.msg) || "验证码发送失败"); }
      this.toast("验证码已发送，5 分钟内有效");
      if (r.dev_code) $("acctSms").value = r.dev_code; // 开发模式自动回填（生产永不出现）
      let n = 60;
      btn.textContent = n + "s 后重发";
      const t = setInterval(() => {
        n -= 1;
        if (n <= 0) { clearInterval(t); btn.disabled = false; btn.textContent = "获取验证码"; }
        else btn.textContent = n + "s 后重发";
      }, 1000);
    } catch (e) { btn.disabled = false; this._acctErr(String(e)); }
  },
  // ── 忘记密码（12-05 老板令补齐）：切到重置模式（手机号+验证码+新密码）──
  acctForgot() {
    this.acctMode = "reset";
    $("acctAuthBtns").style.display = "none";
    $("acctResetBtns").style.display = "flex";
    $("acctNewPass").style.display = "block";
    $("acctPass").style.display = "none";       // 重置不需要旧密码
    $("acctSmsRow").style.display = "flex";     // 重置必走验证码（服务端 forgot 码）
    $("acctErr").style.display = "none";
    $("h3AcctTitle").textContent = "重置密码";
  },
  acctBackAuth() {
    this.acctMode = "auth";
    $("acctAuthBtns").style.display = "flex";
    $("acctResetBtns").style.display = "none";
    $("acctNewPass").style.display = "none";
    $("acctPass").style.display = "block";
    if (!this.smsRequired) $("acctSmsRow").style.display = "none";
    $("acctErr").style.display = "none";
    $("h3AcctTitle").textContent = "登录 / 注册账号";
  },
  async acctReset() {
    const u = $("acctUser").value.trim();
    const np = $("acctNewPass").value;
    if (!/^1[3-9]\d{9}$/.test(u)) return this._acctErr("请输入正确的 11 位手机号");
    const c = $("acctSms").value.trim();
    if (!/^\d{6}$/.test(c)) return this._acctErr("请填写 6 位短信验证码");
    if (!np || np.length < 6) return this._acctErr("新密码至少 6 位");
    $("acctErr").style.display = "none";
    const btn = $("btnReset");
    btn.disabled = true;
    try {
      const r = await wc("POST", "/api/account/reset", { phone: u, sms_code: c, new_password: np });
      if (!r || !r.ok) return this._acctErr((r && r.msg) || "重置失败");
      $("acctPass").value = np; $("acctNewPass").value = ""; $("acctSms").value = "";
      this.acctBackAuth();
      this.toast("密码已重置，请登录");
    } catch (e) { this._acctErr(String(e)); }
    finally { btn.disabled = false; }
  },
  async acctRegister() {
    const f = this._acctFields(); if (!f) return;
    if (this.smsRequired) {
      const c = $("acctSms").value.trim();
      if (!/^\d{6}$/.test(c)) return this._acctErr("请填写 6 位短信验证码");
      f.c = c;
    }
    // 邀请码选填：填了且激活验签通过，服务端把注册赠送 30 替换为 60（不叠加）
    const ref = ($("acctRef") && $("acctRef").value.trim()) || "";
    $("btnReg").disabled = true;
    try {
      const r = await wc("POST", "/api/account/register",
                         { phone: f.u, password: f.p, sms_code: f.c || "", referral_code: ref });
      if (!r || !r.ok) return this._acctErr((r && r.msg) || "注册失败");
      const extra = r.referral_ignored ? "" : (ref ? "（含邀请奖励）" : "");
      this.toast("注册成功，余额 " + (r.credits >= 0 ? r.credits : "…") + " 秒" + extra);
      if (ref && !r.referral_ignored) this.toast("邀请码已生效，注册奖励已到账");
      await this.refreshState();
    } finally { $("btnReg").disabled = false; }
  },
  async acctLogin() {
    const f = this._acctFields(); if (!f) return;
    try {
      const r = await wc("POST", "/api/account/login", { phone: f.u, password: f.p });
      if (!r || !r.ok) return this._acctErr((r && r.msg) || "登录失败");
      this.toast("欢迎回来，" + this.maskPhone(r.phone));
      await this.refreshState();
    } catch (e) { this._acctErr(String(e)); }
  },
  showAccount() {
    const a = (this.state && this.state.account) || {};
    if (!a.logged_in) { $("gate").classList.add("on"); return; }
    $("acctName").textContent = this.maskPhone(a.phone);
    $("acctOld").value = ""; $("acctNew").value = "";
    $("mAccount").classList.add("on");
  },
  async acctChangePass() {
    const o = $("acctOld").value, n = $("acctNew").value;
    if (!n || n.length < 6) return this.toast("新密码至少 6 位", true);
    const r = await wc("POST", "/api/account/password", { old_password: o, new_password: n });
    if (!r || !r.ok) return this.toast((r && r.msg) || "修改失败", true);
    this.toast(r.msg || "密码已修改");
    this.hide("mAccount");
    await this.refreshState();  // 旧 token 已失效 → 自动回到登录页
  },
  async acctLogout() {
    await wc("POST", "/api/account/logout", {});
    this.hide("mAccount");
    this.toast("已退出登录");
    await this.refreshState();
  },

  renderPlans(plans) {
    const box = $("planBox");
    box.innerHTML = "";
    if (!plans || !Object.keys(plans).length) {
      box.innerHTML = '<p class="hint">在线购买暂未开通，请用卡密兑换或联系客服。</p>';
      return;
    }
    for (const [k, v] of Object.entries(plans)) {
      const d = document.createElement("div");
      d.className = "plan";
      d.innerHTML = `<b>￥${v.amount}</b><p>${v.seconds} 秒</p>`;
      d.onclick = () => this.buy(k);
      box.appendChild(d);
    }
  },

  async buy(plan) {
    const r = await wc("POST", "/api/buy", { plan: plan });
    if (!r || !r.ok) return this.toast((r && r.msg) || "下单失败", true);
    this.toast("已打开收银台，支付后余额自动到账");
    if (r.order_id) this.watchOrder(r.order_id);
  },

  /** 支付后 5s 轮询订单状态，paid 即刷新余额并提示（补偿 chip 启动快照）。 */
  watchOrder(orderId) {
    if (this.orderWatch.has(orderId)) return;
    this.orderWatch.add(orderId);
    let ticks = 0;
    const timer = setInterval(async () => {
      ticks++;
      const r = await wc("GET", "/api/order/" + encodeURIComponent(orderId));
      if (r && r.status === "paid") {
        clearInterval(timer);
        this.orderWatch.delete(orderId);
        await this.refreshState();
        this.toast("支付成功，余额已到账");
      } else if (ticks >= 120) { // 10 分钟窗口
        clearInterval(timer);
        this.orderWatch.delete(orderId);
      }
    }, 5000);
  },

  async redeem() {
    const code = $("cardCode").value.trim();
    if (!code) return this.toast("请输入卡密", true);
    const r = await wc("POST", "/api/redeem", { code: code });
    if (!r || !r.ok) return this.toast((r && r.msg) || "兑换失败", true);
    $("cardCode").value = "";
    this.toast(`兑换成功 +${r.added} 秒`);
    await this.refreshState();
  },

  // ── 步骤 / 文案 ────────────────────────────────────────────
  _opts(boxId, arr, cur, cb) {
    const box = $(boxId);
    box.innerHTML = "";
    arr.forEach((v) => {
      const s = document.createElement("span");
      s.className = "opt" + (v === cur ? " on" : "");
      s.textContent = v;
      s.onclick = () => {
        box.querySelectorAll(".opt").forEach((o) => o.classList.remove("on"));
        s.classList.add("on");
        cb(v);
      };
      box.appendChild(s);
    });
  },

  pickMode(m) {
    this.mode = m;
    this.modePicked = true;
    document.querySelectorAll(".mode").forEach((el) => el.classList.toggle("on", el.dataset.m === m));
    $("btnStep2").disabled = false;
    // 数字人形象 avatar/pip 用；商品图 pip 用；配图 graphic 用；视频 mixcut 用；播客无素材
    $("dropAvatar").style.display = (m === "avatar" || m === "pip") ? "block" : "none";
    $("dropProducts").style.display = (m === "pip") ? "block" : "none";
    $("dropImages").style.display = (m === "graphic") ? "block" : "none";
    $("dropVideos").style.display = (m === "mixcut") ? "block" : "none";
    $("dropLecture").style.display = (m === "lecture") ? "block" : "none";
    if (m === "lecture") this.renderLecturePages();
    // 数字人「全程出镜 / 重点出镜」只在数字人模式出现（播客是双人音色，不涉出镜）
    const expSeg = $("exposureSeg");
    if (expSeg) expSeg.style.display = (m === "avatar") ? "inline" : "none";
    if (m === "avatar" || m === "pip") {
      // 进数字人/画中画就把形象库铺开：不选也能用设置里的默认形象直接出片
      this.renderAvatarGallery();
      const txt = $("avatarTxt");
      if (txt && this.avatar) {
        const a = (this.builtinAvatars || []).find((x) => x.id === this.avatar);
        txt.textContent = a ? ("✅ 已选内置形象：" + a.name) : ("✅ " + this.avatar.split(/[\\/]/).pop());
      }
    }
    this._validateSoft();
    this.est();
    this.schedulePreview();
  },

  /** 模式切换后的软校验：数字人/画中画需要形象，画中画需要商品图，混剪需要视频。 */
  _validateSoft() {
    const need = [];
    if (this.mode === "avatar" && !this.avatar) need.push("未选数字人形象（可用设置里的默认形象）");
    if (this.mode === "pip" && !this.avatar) need.push("未选数字人形象（可用设置里的默认形象）");
    if (this.mode === "pip" && !this.products.length) need.push("画中画模式需要商品图");
    if (this.mode === "mixcut" && !this.videos.length) need.push("实景混剪需要实拍视频素材");
    return need;
  },

  setSubLang(v) {
    this.subLang = v;
    document.querySelectorAll("#segLang button").forEach((b) => b.classList.toggle("on", b.dataset.v === v));
    this.schedulePreview();
  },
  setExposure(v) {
    this.exposure = v;
    document.querySelectorAll("#segExposure button").forEach((b) => b.classList.toggle("on", b.dataset.v === v));
  },

  goto(p) {
    // 生成中禁止切面板：切走会看不到进度，且用户可能顺手改参数/回填破坏任务
    if (this.busy && p !== "p4") {
      this.toast("正在生成，请等待当前视频完成", true);
      return;
    }
    // p0（定位选题）是可选前置步，不需要先选模式；p2 及之后才要求已选模式
    if (p !== "p1" && p !== "p0" && !this.modePicked) {
      this.toast("请先在「模式风格」选择出片模式", true);
      this.goto("p1");
      return;
    }
    document.querySelectorAll(".panel").forEach((el) => el.classList.remove("on"));
    $(p).classList.add("on");
    const order = ["p0", "p1", "p2", "p3", "p4"];
    document.querySelectorAll(".navItem[data-p]").forEach((el) => {
      el.classList.toggle("on", el.dataset.p === p);
      el.classList.toggle("done", order.indexOf(el.dataset.p) < order.indexOf(p));
    });
    if (p === "p1") this.loadStyles();
    if (p === "p4") this.estCost();
    this.schedulePreview();
    this._updProjName();
  },

  _updProjName() {
    const el = $("projName");
    if (!el) return;
    const t = ($("title") && $("title").value.trim()) || ($("topic") && $("topic").value.trim()) || "";
    el.textContent = t ? t.slice(0, 18) : "未命名项目";
  },

  // scene 支持 {text, layout}；layout 来自 AI（hero/comparison/flow/stat），null 时后端兜底
  addScene(text, layout) {
    const box = $("scenesBox");
    const row = document.createElement("div");
    row.className = "sceneRow";
    row.dataset.layout = (layout || "").trim();   // 版式挂在 DOM 上，随场景一起走
    const no = document.createElement("span");
    no.className = "no";
    const ta = document.createElement("textarea");
    ta.placeholder = "口播句";
    ta.value = text || "";                        // textContent 语义：含 < & 不会破坏 DOM
    const del = document.createElement("button");
    del.className = "del";
    del.title = "删除";
    del.textContent = "✕";
    row.appendChild(no); row.appendChild(ta); row.appendChild(del);
    ta.addEventListener("input", () => this.est());
    del.onclick = () => { row.remove(); this._renum(); this.est(); };
    box.appendChild(row);
    this._renum();
    this.est();
  },

  _renum() {
    document.querySelectorAll("#scenesBox .sceneRow").forEach((r, i) => {
      r.querySelector(".no").textContent = (i + 1) + ".";
    });
  },

  // 返回 [{say, layout}]：保留 AI 的版式，不再退化成纯字符串数组
  getScenes() {
    return [...document.querySelectorAll("#scenesBox .sceneRow")]
      .map((r) => ({
        say: (r.querySelector("textarea").value || "").trim(),
        layout: (r.dataset.layout || "").trim(),
      }))
      .filter((s) => s.say);
  },

  // 逐句字数之和（用 say 字段）
  _chars() {
    return this.getScenes().reduce((a, s) => a + s.say.length, 0);
  },

  estSecs() {
    // 3.1.5 实测校准：云端 flash TTS 实际 ~4.1 字/秒（38 字 → 9.23s 成片），
    // 旧值 3.4 会把短文案估长 ~20%，恰好躲过 ±30% 预检下限后仍被 QC 判时长不达标。
    return Math.max(1, Math.round(this._chars() / 4.0));
  },
  costSecs() {
    const secs = this.estSecs();
    // 数字人 / 画中画 1:1；纯图文 / 实景混剪 / 播客 0.2x（R3 口径）
    return MODE_ONE_TO_ONE[this.mode] ? secs : Math.max(1, Math.ceil(secs * 0.2));
  },
  est() {
    $("estTxt").textContent = `≈ ${this.estSecs()} 秒成片 · 预计消耗 ${this.costSecs()} 秒余额`;
  },
  estCost() {
    $("costTxt").textContent = this.costSecs();
    $("bal2").textContent = $("credits").textContent;
  },

  async aiScript(variants) {
    const topic = $("topic").value.trim();
    if (!topic) return this.toast("请先填写主题", true);
    variants = variants || 1;
    const btn = variants > 1 ? $("btnScript3") : $("btnScript");
    if (btn) { btn.disabled = true; }
    const oldLabel = btn ? btn.innerHTML : "";
    if (btn) btn.innerHTML = "生成中…";
    try {
      const r = await wc("POST", "/api/script", {
        topic: topic, video_type: this.type, duration_key: this.dur,
        sentences: DUR_SENTENCES[this.dur] || 7,
        variants: variants,
      });
      if (!r || !r.ok) return this.toast((r && r.msg) || "生成失败", true);
      // 多版：服务端返回 variants 列表（每版 {title,cover_title,caption,hashtags,scenes}）
      const vers = (r.variants && r.variants.length) ? r.variants : [r];
      this._applyVersion(vers[0]);
      this.perPlatform = r.per_platform || null;
      if (variants > 1 && vers.length > 1) {
        this.versions = vers;
        this._renderVersions(vers);
      } else {
        this.versions = null;
        const vg = $("verGrid"); if (vg) vg.style.display = "none";
      }
      this.toast(variants > 1 ? ("已生成 " + vers.length + " 版，点卡片采用") : "文案已生成，可逐句修改");
    } catch (e) { this.toast(String(e), true); }
    finally {
      if (btn) { btn.disabled = false; btn.innerHTML = oldLabel; }
    }
  },

  /** 把一版文案套进表单（标题/封面大字/发布文案/话题/口播稿）。 */
  _applyVersion(v) {
    if (!v) return;
    $("title").value = v.title || "";
    $("coverTitle").value = v.cover_title || "";
    $("caption").value = v.caption || "";
    $("hashtags").value = v.hashtags || "";
    const box = $("scenesBox");
    box.innerHTML = "";
    (v.scenes || []).forEach((s) => this.addScene(s.text || s.say || "", s.layout || ""));
    if (!box.children.length) this.addScene("");
    this._updProjName();
    this.schedulePreview();
  },

  /** 渲染三版文案卡：点选采用，带「收藏」按钮。 */
  _renderVersions(vers) {
    const grid = $("verGrid");
    if (!grid) return;
    grid.innerHTML = "";
    grid.style.display = "grid";
    vers.forEach((v, i) => {
      const d = document.createElement("div");
      d.className = "verCard" + (i === 0 ? " on" : "");
      const head = document.createElement("div");
      head.className = "vHead";
      const t = document.createElement("span");
      t.className = "vTitle";
      t.textContent = "版本 " + (i + 1) + " · " + (v.title || "（无标题）").slice(0, 14);
      const fav = document.createElement("button");
      fav.className = "ghost";
      fav.style.padding = "3px 8px";
      fav.textContent = "收藏";
      fav.onclick = (e) => { e.stopPropagation(); this._favVersion(v); };
      head.appendChild(t); head.appendChild(fav);
      const body = document.createElement("div");
      body.className = "vBody";
      body.textContent = (v.scenes || []).map((s) => s.text || s.say || "").join("\n");
      d.appendChild(head); d.appendChild(body);
      d.onclick = () => {
        grid.querySelectorAll(".verCard").forEach((x) => x.classList.remove("on"));
        d.classList.add("on");
        this._applyVersion(v);
        this.toast("已采用版本 " + (i + 1));
      };
      grid.appendChild(d);
    });
  },

  async _favVersion(v) {
    try {
      const r = await wc("POST", "/api/relay", {
        action: "favorites_add",
        args: { kind: "script", payload: { title: v.title, caption: v.caption,
                 hashtags: v.hashtags, scenes: v.scenes, cover_title: v.cover_title } },
      });
      if (r && r.ok) this.toast("已收藏到收藏夹");
      else this.toast((r && r.msg) || "收藏失败", true);
    } catch (e) { this.toast("收藏失败：" + e, true); }
  },

  /** 收藏当前工作台文案。 */
  async favScript() {
    const scenes = this.getScenes();
    if (!scenes.length) return this.toast("还没有文案可收藏", true);
    await this._favVersion({ title: $("title").value.trim(), caption: $("caption").value.trim(),
      hashtags: $("hashtags").value.trim(), cover_title: $("coverTitle").value.trim(), scenes: scenes });
  },

  // ── 音色 / 试听 / 克隆 ─────────────────────────────────────
  async refreshVoices() {
    const v = await wc("GET", "/api/voices");
    if (!v || !v.presets) return;
    this.voices = v;
    if (v.voice_enroll_cost) {
      ["enrollCost", "enrollCost2", "enrollCost3", "footEnroll"].forEach((id) => {
        if ($(id)) $(id).textContent = v.voice_enroll_cost;
      });
    }
    if (v.voice_max && $("voiceMax")) $("voiceMax").textContent = v.voice_max;
    this.renderVoices();
  },

  renderVoices() {
    const box = $("voiceList");
    box.innerHTML = "";
    // 缺陷修复：只删不加导致点击后无任何行高亮（状态已换但用户看不到反馈）
    const select = (el) => box.querySelectorAll(".voiceRow").forEach((x) => x.classList.toggle("on", x === el));
    (this.voices.presets || []).forEach((p) => {
      const d = document.createElement("div");
      d.className = "voiceRow" + (p.key === this.voiceKey && !this.voiceId ? " on" : "");
      d.innerHTML = '<span>🎙️ </span><span class="tag">预设</span>'
        + '<div class="act"><button class="ghost">▶ 试听</button></div>';
      d.querySelector("span").appendChild(document.createTextNode(p.label || p.key));
      d.onclick = () => { select(d); this.voiceId = null; this.voiceKey = p.key; this._rememberVoice(); };
      d.querySelector(".act button").onclick = (e) => { e.stopPropagation(); this.preview(p.key); };
      box.appendChild(d);
    });
    (this.voices.cloned || []).forEach((c) => {
      const d = document.createElement("div");
      d.className = "voiceRow" + (c.voice_id === this.voiceId ? " on" : "");
      d.innerHTML = '<span>🎙️ </span><span class="tag">克隆</span>'
        + '<div class="act"><button class="ghost">▶ 试听</button><button class="ghost">删除</button></div>';
      d.querySelector("span").appendChild(document.createTextNode(c.name || "我的音色"));
      d.onclick = () => { select(d); this.voiceId = c.voice_id; this.voiceKey = ""; this._rememberVoice(); };
      const btns = d.querySelectorAll(".act button");
      btns[0].onclick = (e) => { e.stopPropagation(); this.preview(c.voice_id); };
      btns[1].onclick = async (e) => {
        e.stopPropagation();
        if (!confirm(`删除音色「${c.name}」？已扣秒不退。`)) return;
        const r = await wc("DELETE", "/api/voice/" + encodeURIComponent(c.voice_id));
        this.toast(r && r.ok ? "已删除" : ((r && r.msg) || "删除失败"), !(r && r.ok));
        // 删的正是当前选中的克隆音色 → 必须清引用并回落预设，否则下次生成必报「音色不存在」
        if (r && r.ok && this.voiceId === c.voice_id) {
          this.voiceId = null;
          this.voiceKey = "亲切女声";
        }
        await this.refreshVoices();
        if (r && r.ok) await this.refreshState();
      };
      box.appendChild(d);
    });
    if (!box.children.length) box.innerHTML = '<p class="hint">音色列表加载中…</p>';
  },

  // ── 设置：输出目录 / 默认音色 / 默认形象 / 默认参数 ──────────
  async loadSettings() {
    const r = await wc("GET", "/api/settings");
    if (!r || !r.ok) return;
    this.settings = r.settings || {};
    this.builtinAvatars = r.avatars || [];
    this.outDir = r.out_dir || "";
    this.settingsFile = r.file || "";
    this._applySettings();
    // WP22：最近一次设置自动恢复（只含风格/背景/音色/字体/作者标识/画幅）
    await this.applyLastPreset(true);
  },

  /** 把全局默认套进当前工作台（用户仍可在第三步临时改）。 */
  _applySettings() {
    const s = this.settings || {};
    if (DURATIONS.indexOf(s.default_duration) >= 0) this.dur = s.default_duration;
    if (TYPES.indexOf(s.default_type) >= 0) this.type = s.default_type;
    if (MUSICS.indexOf(s.default_music) >= 0) this.music = s.default_music;
    if (MUSIC_ENERGIES.indexOf(s.default_music_energy) >= 0) this.musicEnergy = s.default_music_energy;
    if (ASPECTS[s.default_aspect]) this.aspect = s.default_aspect;
    if (s.default_voice_id) { this.voiceId = s.default_voice_id; this.voiceKey = ""; }
    else if (s.default_voice) { this.voiceId = null; this.voiceKey = s.default_voice; }
    if (!this.avatar && s.default_avatar) this.avatar = s.default_avatar;
    this._opts("optDur", DURATIONS, this.dur, (v) => { this.dur = v; this.est(); });
    this._opts("optType", TYPES, this.type, (v) => { this.type = v; });
    this._opts("optMusic", MUSICS, this.music, (v) => { this.music = v; this.musicTrack = ""; this.loadMusicList(); });
    this._opts("optMusicEnergy", MUSIC_ENERGIES, this.musicEnergy, (v) => { this.musicEnergy = v; });
    this._renderBgmTxt();
    this._opts("optAspect", Object.values(ASPECTS), ASPECTS[this.aspect], (v) => {
      this.aspect = Object.keys(ASPECTS).find((k) => ASPECTS[k] === v) || "portrait";
    });
    this.renderVoices();
    this.renderAvatarGallery();
    this.est();
  },

  _fillSel(id, arr, cur) {
    const el = $(id);
    if (!el) return;
    el.innerHTML = "";
    arr.forEach((v) => {
      const o = document.createElement("option");
      o.value = v; o.textContent = v;
      el.appendChild(o);
    });
    if (cur && arr.indexOf(cur) >= 0) el.value = cur;
  },

  async saveSettings(patch) {
    const r = await wc("POST", "/api/settings", { settings: patch || {} });
    if (r && r.ok) {
      this.settings = r.settings || this.settings;
      this.builtinAvatars = r.avatars || this.builtinAvatars;
      this.outDir = r.out_dir || this.outDir;
    }
    return r;
  },

  /** 音色选过一次就记住（设置里 remember_voice=0 可关）。 */
  _rememberVoice() {
    if (this.settings && this.settings.remember_voice === "0") return;
    this.saveSettings({
      default_voice: this.voiceKey || "亲切女声",
      default_voice_id: this.voiceId || "",
    });
  },

  /** 内置主播形象库（带水印的第三方样张后端已过滤，不进列表）。 */
  renderAvatarGallery() {
    const box = $("avatarPick");
    if (box) {
      box.innerHTML = "";
      (this.builtinAvatars || []).forEach((a) => {
        const d = document.createElement("div");
        d.className = "avatarThumb" + (this.avatar === a.id ? " on" : "");
        d.title = a.name;
        d.innerHTML = `<img src="${furl(a.path)}"><span>${a.name}</span>`;
        d.onclick = () => {
          this.avatar = a.id;
          box.querySelectorAll(".avatarThumb").forEach((x) => x.classList.remove("on"));
          d.classList.add("on");
          const txt = $("avatarTxt");
          if (txt) txt.textContent = "✅ 已选内置形象：" + a.name;
        };
        box.appendChild(d);
      });
      if (!box.children.length) {
        box.innerHTML = '<p class="hint" style="margin:0">没有内置形象，请上传照片</p>';
      }
    }
    const sb = $("setAvatarPick");
    if (sb) {
      sb.innerHTML = "";
      (this.builtinAvatars || []).forEach((a) => {
        const d = document.createElement("div");
        const cur = this._avatarDraft || (this.settings || {}).default_avatar;
        d.className = "avatarThumb" + (cur === a.id ? " on" : "");
        d.title = a.name;
        d.innerHTML = `<img src="${furl(a.path)}"><span>${a.name}</span>`;
        d.onclick = () => {
          this._avatarDraft = a.id;
          sb.querySelectorAll(".avatarThumb").forEach((x) => x.classList.remove("on"));
          d.classList.add("on");
        };
        sb.appendChild(d);
      });
    }
  },

  showSettings() {
    const s = this.settings || {};
    $("setOutDir").value = this.outDir || s.out_dir || "";
    const sv = $("setVoice");
    sv.innerHTML = "";
    (this.voices.presets || []).forEach((p) => {
      const o = document.createElement("option");
      o.value = p.key; o.textContent = p.label;
      sv.appendChild(o);
    });
    (this.voices.cloned || []).forEach((c) => {
      const o = document.createElement("option");
      o.value = "id:" + c.voice_id; o.textContent = c.name + "（克隆）";
      sv.appendChild(o);
    });
    sv.value = s.default_voice_id ? ("id:" + s.default_voice_id) : (s.default_voice || "亲切女声");
    this._fillSel("setDur", DURATIONS, s.default_duration);
    this._fillSel("setType", TYPES, s.default_type);
    this._fillSel("setMusic", MUSICS, s.default_music);
    this._fillSel("setMusicEnergy", MUSIC_ENERGIES, s.default_music_energy);
    this._fillSel("setAspect", Object.keys(ASPECTS).map((k) => ASPECTS[k]),
                  ASPECTS[s.default_aspect] || ASPECTS.portrait);
    this._avatarDraft = s.default_avatar || "";
    this.renderAvatarGallery();
    this.loadAuthorBadge();
    this.loadPresets();
    this.loadAigc().then(() => {
      const mo = $("setMaterialOk"), wm = $("setAigcWm");
      if (mo) mo.checked = !!this.aigcState.materialOk;
      if (wm) wm.checked = !!this.aigcState.watermark;
      const t = $("setAigcTxt");
      if (t) t.textContent = this.aigcState.materialOk
        ? "素材授权：已确认（数字人/画中画/播客可出片）"
        : "素材授权：未确认（数字人/画中画/播客出片前会再询问）";
    });
    $("setFile").textContent = this.settingsFile ? ("设置文件：" + this.settingsFile) : "";
    this.loadByok();
    $("mSettings").classList.add("on");
  },

  // ── BYOK 社区版（开源核心+闭源服务，老板 12-13 拍板）──────────
  async loadByok() {
    try {
      const r = await wc("GET", "/api/byok");
      if (r && r.ok) {
        this.byok = r;
        $("setAiMode").value = r.mode === "byok" ? "byok" : "hosted";
        $("setDsKey").value = r.deepseek_key || "";    // 打码值（sk-ab***xyz）
        $("setDskKey").value = r.dashscope_key || "";
        this.aiModeChange();
      }
    } catch (e) { /* worker 未起时静默 */ }
  },

  aiModeChange() {
    const byok = ($("setAiMode") && $("setAiMode").value) === "byok";
    $("byokForm").style.display = byok ? "" : "none";
    $("upgradeBtn").style.display = byok ? "" : "none";
    const b = this.byok || {};
    if (byok) {
      $("byokTip").textContent = b.enabled
        ? "当前：社区版生效（DeepSeek " + (b.has_deepseek ? "已配置" : "未配置") +
          " · DashScope " + (b.has_dashscope ? "已配置" : "未配置，用本地配音") + "）。密钥已打码，改动才覆盖。"
        : "尚未生效：填入 DeepSeek key 保存后自动切换（免激活零计费）。";
    } else {
      $("byokTip").textContent = "托管版：AI 文案与云端配音由服务端承担，无 key 无充值，按秒计费。";
    }
  },

  async showUpgrade() {
    $("mUpgrade").classList.add("on");
  },

  upgradeNow() {
    this.hide("mUpgrade");
    $("gate").classList.add("on");   // 复用账号登录/注册面板（12-05 账号体系）
  },

  // ── WP19 作者标识 ──────────────────────────────────────────
  async loadAuthorBadge() {
    const r = await wc("GET", "/api/author");
    this.authorBadge = (r && r.ok) ? r : { mode: "off", nickname: "", avatar: "" };
    const sel = $("setAuthorMode");
    if (sel) sel.value = this.authorBadge.mode || "off";
    const nick = $("setAuthorNick");
    if (nick) nick.value = this.authorBadge.nickname || "";
    const txt = $("setAuthorAvatarTxt");
    if (txt) txt.textContent = this.authorBadge.avatar
      ? ("已选头像：" + this.authorBadge.avatar.split(/[\\/]/).pop()) : "";
    this.authorModeChange();
  },

  authorModeChange() {
    const m = ($("setAuthorMode") && $("setAuthorMode").value) || "off";
    const needsNick = m === "both" || m === "nick";
    const needsAv = m === "both" || m === "avatar";
    if ($("setAuthorNick")) $("setAuthorNick").disabled = !needsNick;
    const b = $("setAuthorAvatarBtn");
    if (b) b.style.display = needsAv ? "" : "none";
  },

  async pickAuthorAvatar() {
    const r = await invoke("pick_images", { multi: false });
    if (r && r.ok && r.path) {
      this._authorAvatarDraft = r.path;
      const txt = $("setAuthorAvatarTxt");
      if (txt) txt.textContent = "已选头像：" + r.path.split(/[\\/]/).pop();
    }
  },

  async saveAuthorBadge() {
    const m = ($("setAuthorMode") && $("setAuthorMode").value) || "off";
    const body = { mode: m,
                   nickname: ($("setAuthorNick") && $("setAuthorNick").value.trim()) || "" };
    if (this._authorAvatarDraft) body.avatar = this._authorAvatarDraft;
    const r = await wc("POST", "/api/author", body);
    if (r && r.ok) this.authorBadge = r;
    return r;
  },

  async saveSettingsForm() {
    const v = $("setVoice").value;
    const patch = {
      out_dir: $("setOutDir").value.trim(),
      default_voice: v.indexOf("id:") === 0 ? "亲切女声" : v,
      default_voice_id: v.indexOf("id:") === 0 ? v.slice(3) : "",
      default_avatar: this._avatarDraft || "",
      default_duration: $("setDur").value,
      default_type: $("setType").value,
      default_music: $("setMusic").value,
      default_music_energy: $("setMusicEnergy").value,
      default_aspect: Object.keys(ASPECTS).find((k) => ASPECTS[k] === $("setAspect").value) || "portrait",
    };
    const r = await this.saveSettings(patch);
    if (r && r.ok) {
      await this.saveAuthorBadge();
      // BYOK 模式保存：打码值原样传回=不改动；真值/清空才覆盖（worker 端识别 ***）
      const wantByok = ($("setAiMode") && $("setAiMode").value) === "byok";
      const br = await wc("POST", "/api/byok", {
        enabled: wantByok,
        deepseek_key: ($("setDsKey") && $("setDsKey").value.trim()) || "",
        dashscope_key: ($("setDskKey") && $("setDskKey").value.trim()) || "",
      });
      if (br && br.ok) this.byok = br;
      else if (br && br.msg) { this.toast(br.msg, true); return; }
      // WP20 AIGC 合规：勾选变化才发；关水印带 confirm（设置里显式操作=责任确认）
      const wantMo = !!($("setMaterialOk") && $("setMaterialOk").checked);
      const wantWm = !!($("setAigcWm") && $("setAigcWm").checked);
      if (this.aigcState) {
        const body = {};
        if (wantMo !== !!this.aigcState.materialOk) body.material_ok = wantMo;
        if (wantWm !== !!this.aigcState.watermark) {
          body.watermark = wantWm;
          if (!wantWm) body.confirm = true;
        }
        if (Object.keys(body).length) {
          const ar = await wc("POST", "/api/aigc", body);
          if (ar && ar.ok) this.aigcState = { watermark: !!ar.watermark, confirmed: !!ar.confirmed, materialOk: !!ar.material_ok };
        }
      }
      await this.recordLastPreset();
      this.hide("mSettings");
      // 设置了默认形象就立刻用上，不用等重启
      if (this._avatarDraft) this.avatar = this._avatarDraft;
      this._applySettings();
      this.toast("设置已保存");
    } else {
      this.toast((r && r.msg) || "保存失败（目录可能不可写）", true);
    }
  },

  // ── WP22 配置预设：只存风格/背景/音色/字体/作者标识/画幅（绝不存标题正文）──
  currentPresetConfig() {
    const v = ($("setVoice") && $("setVoice").value) || (this.voiceId ? "id:" + this.voiceId : this.voiceKey);
    let badge = this.authorBadge || { mode: "off", nickname: "", avatar: "" };
    if ($("setAuthorMode")) badge = {
      mode: $("setAuthorMode").value,
      nickname: ($("setAuthorNick") && $("setAuthorNick").value.trim()) || "",
      avatar: this._authorAvatarDraft || badge.avatar || "",
    };
    return {
      style_id: this.styleId || "",
      style: ($("setMusic") && $("setMusic").value) || this.music || "",
      background: (this.settings && this.settings.default_bg_image) || this.bgId || "",
      voice_key: v && v.indexOf("id:") !== 0 ? v : "",
      voice_id: v && v.indexOf("id:") === 0 ? v.slice(3) : "",
      font: "",
      author_badge: badge,
      aspect: this.aspect || "portrait",
    };
  },

  async loadPresets() {
    const r = await wc("GET", "/api/presets");
    if (!r || !r.ok) return r || { ok: false };
    const sel = $("presetList");
    if (sel) {
      sel.innerHTML = '<option value="">— 选择预设（点击即套用）—</option>';
      (r.presets || []).forEach((p) => {
        const o = document.createElement("option");
        o.value = p.id; o.textContent = p.name;
        sel.appendChild(o);
      });
      sel.value = r.last_id || "";
    }
    const tip = $("presetTip");
    if (tip) tip.textContent = r.last_name
      ? ("最近一次设置：" + r.last_name + "（启动自动恢复）") : "";
    return r;
  },

  async recordLastPreset() {
    return wc("POST", "/api/presets/last", { config: this.currentPresetConfig() });
  },

  async savePreset() {
    const name = (($("presetName") && $("presetName").value) || "").trim();
    if (!name) return this.toast("请先给预设起个名字", true);
    const r = await wc("POST", "/api/presets", { name: name, config: this.currentPresetConfig() });
    if (!r || !r.ok) return this.toast((r && r.msg) || "保存失败", true);
    await this.loadPresets();
    this.toast(r.msg ? ("已保存：" + r.msg) : "已保存配置预设（标题正文不入库）");
  },

  async updatePreset() {
    const id = ($("presetList") && $("presetList").value) || "";
    if (!id) return this.toast("请先选中要更新的预设", true);
    const name = (($("presetName") && $("presetName").value) || "").trim();
    const body = { id: id, config: this.currentPresetConfig() };
    if (name) body.name = name;
    const r = await wc("POST", "/api/presets", body);
    if (!r || !r.ok) return this.toast((r && r.msg) || "更新失败", true);
    await this.loadPresets();
    this.toast("预设已更新");
  },

  async deletePreset() {
    const id = ($("presetList") && $("presetList").value) || "";
    if (!id) return this.toast("请先选中要删除的预设", true);
    if (!confirm("删除这个配置预设？（不影响任何标题/正文与成片）")) return;
    const r = await wc("DELETE", "/api/presets?id=" + encodeURIComponent(id));
    if (!r || !r.ok) return this.toast((r && r.msg) || "删除失败", true);
    await this.loadPresets();
    this.toast("预设已删除");
  },

  async applyPreset() {
    const id = ($("presetList") && $("presetList").value) || "";
    if (!id) return;
    const r = await wc("POST", "/api/presets/apply", { id: id });
    if (!r || !r.ok) return this.toast((r && r.msg) || "套用失败", true);
    await this._applyPresetConfig(r.config, false);
    this.toast("已套用配置预设");
  },

  async applyLastPreset(quiet) {
    const r = await wc("GET", "/api/presets");
    if (!r || !r.ok || !r.last) return false;
    await this._applyPresetConfig(r.last, !!quiet);
    return true;
  },

  async _applyPresetConfig(cfg, quiet) {
    if (!cfg || typeof cfg !== "object") return;
    if (cfg.style_id) {
      this.styleId = cfg.style_id;
      if (this.renderStyles) this.renderStyles();
    }
    if (cfg.style && MUSICS.indexOf(cfg.style) >= 0) {
      this.music = cfg.style;
      if ($("setMusic")) $("setMusic").value = cfg.style;
    }
    if (cfg.aspect && ASPECTS[cfg.aspect]) {
      this.aspect = cfg.aspect;
      if ($("setAspect")) $("setAspect").value = ASPECTS[cfg.aspect];
    }
    if (cfg.voice_id) { this.voiceId = cfg.voice_id; this.voiceKey = ""; }
    else if (cfg.voice_key) { this.voiceId = null; this.voiceKey = cfg.voice_key; }
    if ($("setVoice")) {
      $("setVoice").value = this.voiceId ? ("id:" + this.voiceId) : (this.voiceKey || "");
    }
    if (cfg.background && this.settings) this.settings.default_bg_image = cfg.background;
    if (cfg.author_badge) {
      let b = cfg.author_badge;
      if (typeof b === "string") { try { b = JSON.parse(b); } catch (e) { b = {}; } }
      if (b && typeof b === "object") {
        const r = await wc("POST", "/api/author", b);
        if (r && r.ok) this.authorBadge = r;
        if ($("setAuthorMode")) $("setAuthorMode").value = this.authorBadge.mode || "off";
        if ($("setAuthorNick")) $("setAuthorNick").value = this.authorBadge.nickname || "";
        this.authorModeChange();
      }
    }
    this._opts("optMusic", MUSICS, this.music, (v) => { this.music = v; this.musicTrack = ""; this.loadMusicList(); });
    this._opts("optAspect", Object.values(ASPECTS), ASPECTS[this.aspect], (v) => {
      this.aspect = Object.keys(ASPECTS).find((k) => ASPECTS[k] === v) || "portrait";
    });
    this.renderVoices();
    this.est();
    if (!quiet && this.renderBackgrounds) this.renderBackgrounds();
  },

  async pickOutDir() {
    let path = "";
    try {
      const cur = ($("setOutDir") && $("setOutDir").value.trim()) || this.outDir || "";
      const r = await invoke("pick_folder", { initial: cur || null });
      if (r && r.ok) path = r.path || "";
    } catch (e) {
      path = (prompt("输入输出目录（绝对路径，例如 D:\\短视频）") || "").trim();
    }
    if (!path) return;
    const r = await this.saveSettings({ out_dir: path });
    if (r && r.ok) {
      this.outDir = r.out_dir || path;
      $("setOutDir").value = this.outDir;
      this.toast("输出目录已设为 " + this.outDir);
    } else {
      this.toast("目录不可写，请换一个", true);
    }
  },

  openOutDir() {
    if (this.outDir) invoke("open_path", { path: this.outDir }).catch(() => {});
  },

  async cleanCache() {
    const t = $("cleanCacheTxt");
    if (t) t.textContent = "清理中…";
    const r = await wc("POST", "/api/cache/clean", {});
    if (r && r.ok) {
      if (t) t.textContent = `已删 ${r.files || 0} 个文件 / ${r.dirs || 0} 个目录，释放 ${r.freed_mb || 0} MB`;
      this.toast("缓存已清理");
    } else {
      if (t) t.textContent = "";
      this.toast((r && (r.msg || r.error)) || "清理失败", true);
    }
  },

  async preview(target) {
    if (!target) return;
    if (this._previewing) return;          // 防连点：并发试听会互删缓存文件
    this._previewing = true;
    this.toast("合成试听中…");
    try {
      // 用用户当前第一句文案试听：才能验证多音字纠偏；无文案时后端回退固定句
      const first = this.getScenes()[0];
      const text = first ? first.say : "";
      const r = await wc("POST", "/api/preview", { target: target, text: text });
      if (!r || !r.ok || !r.wav) return this.toast((r && r.msg) || "试听失败，请稍后重试", true);
      const player = $("player");
      player.src = furl(r.wav);
      player.play().catch(() => this.toast("试听已生成，点播放器重试", true));
    } finally {
      this._previewing = false;
    }
  },

  showClone() {
    $("cloneErr").style.display = "none";
    $("cloneName").value = "";
    this.cloneWav = "";
    $("recTxt").textContent = "点击开始录音（最短 10 秒，最长 30 秒）";
    $("recDot").classList.remove("rec");
    $("mClone").classList.add("on");
  },

  hide(id) {
    $(id).classList.remove("on");
    if (id === "mClone" && this.recOn) this.recStop();
  },
  showBuy() { $("mBuy").classList.add("on"); this.refreshState(); },

  async recToggle() {
    if (!this.recOn) {
      // rec_start 需 path：传空串，Rust 侧默认落 %TEMP%\WeikeClone\wktb_rec_*.wav
      const r = await invoke("rec_start", { path: "" });
      if (!r || !r.ok) return this.toast((r && r.msg) || "录音启动失败", true);
      this.recOn = true;
      this.recPath = r.path;
      this.recT0 = Date.now();
      $("recDot").classList.add("rec");
      $("recTxt").textContent = "录音中 0.0 秒…（点红点结束）";
      this.recTimer = setInterval(() => {
        const n = (Date.now() - this.recT0) / 1000;
        $("recTxt").textContent = `录音中 ${n.toFixed(1)} 秒…（点红点结束）`;
        if (n >= 31) this.recStop();
      }, 100);
    } else this.recStop();
  },

  async recStop() {
    if (!this.recOn) return;
    clearInterval(this.recTimer);
    this.recOn = false;
    $("recDot").classList.remove("rec");
    const secs = (Date.now() - this.recT0) / 1000;
    try {
      const r = await invoke("rec_stop");
      if (!r || !r.ok) return this.toast((r && r.msg) || "录音保存失败", true);
      if (secs < 9.5) {
        this.cloneWav = "";                  // 短录音不得留存：内容已写盘，登记按钮必须禁用
        $("cloneErr").textContent = `只录了 ${secs.toFixed(1)} 秒，请重录（≥10 秒）`;
        $("cloneErr").style.display = "block";
        $("recTxt").textContent = `只录了 ${secs.toFixed(1)} 秒，请重录（≥10 秒）`;
        return;
      }
      this.cloneWav = r.path;
      $("recTxt").textContent = `✅ 已录 ${(r.seconds || secs).toFixed(1)} 秒，填好名字点「登记」`;
    } catch (e) { this.toast("录音保存失败：" + e, true); }
  },

  // ── 配乐：情绪卡 + 强度 + 换一首 + 用户自有音乐 ──────────────
  _renderBgmTxt() {
    const el = $("bgmTxt");
    if (!el) return;
    if (this.customBgm) {
      el.textContent = "当前：自有音乐 " + this.customBgm.split(/[\\/]/).pop();
    } else if (this.musicTrack) {
      // 列表选曲：显示曲名（从列表 DOM 取，或存 dir 时同时存 title）
      const row = document.querySelector('.music-row[data-dir="' + this.musicTrack.replace(/"/g, '\\"') + '"] span');
      const name = row ? row.textContent : this.musicTrack;
      el.textContent = "当前：" + name + " · " + this.musicEnergy;
    } else {
      el.textContent = "当前：" + this.music + " · " + this.musicEnergy;
    }
    const clr = $("btnClearBgm");
    if (clr) clr.disabled = !this.customBgm;
  },

  async musicSwap() {
    if (this.customBgm) return this.toast("已选自有音乐，点「清除上传」才能换曲库曲目");
    const b = $("btnMusicSwap");
    if (b) b.disabled = true;
    try {
      const r = await wc("POST", "/api/music/preview", {
        mood: this.music, energy: this.musicEnergy, exclude: this._musicExclude,
      });
      if (!r || !r.ok) return this.toast((r && r.msg) || "曲库不可用", true);
      const player = $("player");
      player.src = furl(r.wav);
      player.play().catch(() => this.toast("已找到曲目，点播放器重试", true));
      this._musicExclude.push(r.title || "");
      if (this._musicExclude.length > 5) this._musicExclude.shift();
      this.toast("试听：" + (r.title || "曲库曲目"));
    } finally {
      if (b) b.disabled = false;
    }
  },

  /** 加载按情绪筛选的曲目列表（列表选曲）。失败静默——曲库为空时列表区显示提示。 */
  async loadMusicList() {
    const box = $("musicList");
    if (!box) return;
    try {
      const r = await wc("POST", "/api/music/list", { mood: this.music });
      const tracks = (r && r.ok && Array.isArray(r.tracks)) ? r.tracks : [];
      if (!tracks.length) {
        box.innerHTML = '<p class="hint" style="padding:4px 8px">该情绪暂无曲目，生成时自动按风格配乐。</p>';
        return;
      }
      box.innerHTML = tracks.map((t) =>
        '<div class="music-row" data-dir="' + t.dir.replace(/"/g, '&quot;') + '"'
        + ' onclick="App.selectMusicTrack(\'' + t.dir.replace(/'/g, "\\'") + '\')"'
        + ' style="display:flex;align-items:center;gap:8px;padding:6px 8px;cursor:pointer;'
        + 'border-radius:6px;' + (this.musicTrack === t.dir ? 'background:var(--accent-bg,#e8f0fe)' : '') + '">'
        + '<button class="ghost" style="padding:2px 6px;font-size:12px;flex-shrink:0"'
        + ' onclick="event.stopPropagation();App.previewTrack(\'' + t.dir.replace(/'/g, "\\'") + '\')">▶</button>'
        + '<span style="flex:1;font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">'
        + t.title + '</span>'
        + (this.musicTrack === t.dir ? '<span class="chip" style="font-size:11px;padding:1px 6px">✓ 已选</span>' : '')
        + '</div>'
      ).join("");
    } catch (e) {
      box.innerHTML = '<p class="hint" style="padding:4px 8px">曲目列表加载失败，生成时仍会自动配乐。</p>';
    }
  },

  /** 列表点选：选中/取消选中一首曲（再点已选的取消，回退自动选曲）。 */
  selectMusicTrack(dir) {
    if (this.musicTrack === dir) {
      this.musicTrack = "";
      this.toast("已取消选曲，恢复自动配乐");
    } else {
      this.musicTrack = dir;
      this.toast("已选中曲目，生成时用这首");
    }
    this.loadMusicList(); // 重渲染高亮
    this._renderBgmTxt();
  },

  /** 精确试听列表里的某一首（不走盲选）。 */
  async previewTrack(dir) {
    try {
      const r = await wc("POST", "/api/music/preview", { track: dir });
      if (!r || !r.ok) return this.toast((r && r.msg) || "曲目不可用", true);
      const player = $("player");
      player.src = furl(r.wav);
      player.play().catch(() => this.toast("已生成试听，点播放器重试", true));
    } catch (e) {
      this.toast("试听失败：" + (e.message || e), true);
    }
  },

  async pickBgm() {
    const r = await invoke("pick_audio");
    if (!r || !r.ok) return;
    if (r.path && r.path.length > 0) {
      this.customBgm = r.path;
      this._renderBgmTxt();
      this.toast("已选择自有音乐，生成时会做首尾淡入淡出并给人声让位");
    }
  },

  clearBgm() {
    this.customBgm = "";
    this._renderBgmTxt();
    this.toast("已清除上传，恢复自动选曲");
  },

  async pickAudio() {
    const r = await invoke("pick_audio");
    if (r && r.ok) {
      this.cloneWav = r.path;
      $("recTxt").textContent = "✅ 已选择文件：" + r.path.split(/[\\/]/).pop();
    }
  },

  async enroll() {
    if (await this._proGate()) { this.hide("mClone"); return; }  // 克隆音色=托管专属
    const name = $("cloneName").value.trim();
    const err = (m) => { $("cloneErr").textContent = m; $("cloneErr").style.display = "block"; };
    if (!name) return err("请先给音色起个名字");
    if (!this.cloneWav) return err("请先录音或上传 10~30 秒人声");
    $("btnEnroll").disabled = true;
    try {
      const r = await wc("POST", "/api/voice/enroll", { name: name, audio_path: this.cloneWav });
      if (!r || !r.ok) return err((r && r.msg) || "登记失败");
      const cost = this.voices.voice_enroll_cost || 5;
      this.toast(`克隆成功「${name}」（扣 ${r.charged != null ? r.charged : cost} 秒）`);
      this.hide("mClone");
      await this.refreshVoices();
      await this.refreshState();
    } catch (e) { err(String(e)); }
    finally { $("btnEnroll").disabled = false; }
  },

  // ── 素材 ──────────────────────────────────────────────────
  async pickAvatar() {
    const r = await invoke("pick_images", { multi: false });
    if (r && r.ok) {
      this.avatar = r.path;
      $("avatarTxt").textContent = "✅ " + r.path.split(/[\\/]/).pop();
      // 自定义照片与内置形象互斥：清掉高亮，避免看着像还选着内置
      document.querySelectorAll("#avatarPick .avatarThumb").forEach((x) => x.classList.remove("on"));
    }
  },
  async pickProducts() {
    const r = await invoke("pick_images", { multi: true });
    if (r && r.ok && r.paths && r.paths.length) {
      this.products = r.paths.slice();
      this.thumbs("productThumbs", this.products);
    }
  },
  async pickImages() {
    const r = await invoke("pick_images", { multi: true });
    if (r && r.ok && r.paths && r.paths.length) {
      this.images = r.paths.slice();
      this.thumbs("imageThumbs", this.images);
    }
  },
  async pickVideos() {
    const r = await invoke("pick_videos");
    if (r && r.ok && r.paths && r.paths.length) {
      this.videos = r.paths.slice(0, 20);
      this.videoChips();
    }
  },

  // ── WP17 讲义课件 ──────────────────────────────────────────
  async pickLecture() {
    const r = await invoke("pick_lecture");
    if (!r || !r.ok || !r.path) return;
    this.toast("正在导入课件…", false);
    const res = await wc("POST", "/api/lecture/import", { path: r.path });
    if (!res || !res.ok) { this.toast((res && res.msg) || "课件导入失败", true); return; }
    this.lecture = res.slug;
    this.lectureMeta = res;
    this.lectureScript = {};
    this.renderLecturePages();
    this.toast("已导入 " + res.page_count + " 页，逐页补讲稿后出片");
  },

  renderLecturePages() {
    const box = $("lecturePages");
    const txt = $("lectureTxt");
    if (txt) txt.textContent = this.lectureMeta
      ? ("已导入《" + (this.lectureMeta.title || "课件") + "》· " + this.lectureMeta.page_count + " 页")
      : "未导入课件";
    if (!box) return;
    box.innerHTML = "";
    const pages = (this.lectureMeta && this.lectureMeta.pages) || [];
    pages.forEach((pg) => {
      const d = document.createElement("div");
      d.className = "lecPage";
      d.style.cssText = "display:flex;gap:8px;align-items:flex-start;margin-top:8px;text-align:left";
      const img = document.createElement("img");
      img.src = furl(pg.image);
      img.style.cssText = "width:72px;height:auto;border-radius:6px;flex:none";
      const ta = document.createElement("textarea");
      ta.rows = 2;
      ta.value = this.lectureScript[pg.index] || (pg.text || "").split("\n")[0] || "";
      ta.placeholder = "第 " + pg.index + " 页讲稿";
      ta.style.cssText = "flex:1;font-size:12px";
      ta.oninput = () => { this.lectureScript[pg.index] = ta.value; };
      d.appendChild(img); d.appendChild(ta);
      box.appendChild(d);
    });
  },

  async aiLectureScript(ev) {
    if (ev) ev.stopPropagation();
    if (!this.lecture) { this.toast("请先上传课件", true); return; }
    this.toast("AI 正在逐页补讲稿…", false);
    const res = await wc("POST", "/api/lecture/script", { slug: this.lecture });
    if (!res || !res.ok) { this.toast((res && res.msg) || "补讲稿失败", true); return; }
    const sc = res.script || {};
    Object.keys(sc).forEach((k) => { this.lectureScript[k] = sc[k]; });
    this.renderLecturePages();
    this.toast(res.source === "ai" ? "讲稿已补全（AI）" : "服务不可用，已用课件原文兜底");
  },
  videoChips() {
    // 视频没法直接出缩略图，用文件名芯片展示（可删）
    const box = $("videoThumbs");
    if (!box) return;
    box.innerHTML = "";
    this.videos.forEach((p, i) => {
      const d = document.createElement("span");
      d.className = "vchip";
      const nm = p.split(/[\\/]/).pop();
      d.innerHTML = `🎞 ${nm.length > 22 ? nm.slice(0, 20) + "…" : nm}<button class="x">✕</button>`;
      d.querySelector(".x").onclick = (ev) => { ev.stopPropagation(); this.videos.splice(i, 1); this.videoChips(); };
      box.appendChild(d);
    });
    if (this.videos.length) {
      const c = document.createElement("span");
      c.className = "hint";
      c.textContent = `已选 ${this.videos.length} 段`;
      box.appendChild(c);
    }
  },
  thumbs(id, paths) {
    const box = $(id);
    box.innerHTML = "";
    paths.slice(0, 12).forEach((p, i) => {
      const d = document.createElement("span");
      d.className = "thumb";
      d.innerHTML = `<img src="${furl(p)}"><button class="x">✕</button>`;
      d.querySelector(".x").onclick = (ev) => { ev.stopPropagation(); paths.splice(i, 1); this.thumbs(id, paths); };
      box.appendChild(d);
    });
  },

  // ── 生成 / 进度 ────────────────────────────────────────────
  buildParams() {
    // WP17 讲义课件：讲稿来自逐页输入（lectureScript），否则走常规 getScenes()
    const scenes = (this.mode === "lecture" && Object.keys(this.lectureScript || {}).length)
      ? Object.keys(this.lectureScript).sort((a, b) => a - b).map((k) => ({ text: this.lectureScript[k] }))
      : this.getScenes();
    return {
      mode: this.mode,
      scenes,
      title: $("title").value.trim(),
      cover_title: $("coverTitle").value.trim(),
      // WP18：封面模板 / 署名 / 0.15s 片头
      cover_template: ($("coverTemplate") ? $("coverTemplate").value : ""),
      cover_sign: ($("coverSign") ? $("coverSign").value.trim() : ""),
      cover_intro: !!($("coverIntro") && $("coverIntro").checked),
      caption: $("caption").value.trim(),
      hashtags: $("hashtags").value.trim(),
      video_type: this.type,
      duration_key: this.dur,
      voice_key: this.voiceKey,
      voice_id: this.voiceId,
      music_style: this.music,
      music_energy: this.musicEnergy,
      music_track: this.musicTrack || "",
      custom_bgm: this.customBgm,
      aspect: this.aspect,
      avatar_path: this.avatar,
      product_images: this.products,
      user_images: this.images,
      videos: this.mode === "mixcut" ? this.videos : [],
      fancy_words: ($("fancyWords") ? $("fancyWords").value.trim() : ""),
      fancy_style: ($("fancyStyle") ? $("fancyStyle").value : "金亮"),
      style_id: this.styleId || "",          // WP14：视觉风格（覆盖链路，后端 style_id 优先）
      subtitle_lang: this.subLang || "zh",   // WP5：双语字幕 zh|en|zh-en
      avatar_exposure: this.exposure || "full", // WP6：数字人出镜 full|key（计费后置）
      // WP17 讲义课件：slug + 逐页讲稿（讲稿经 scenes.say 传入，pipeline 按 index 回填）
      lecture: this.mode === "lecture" ? (this.lecture || "") : "",
      lecture_voice_mode: "script",
    };
  },

  /** 草稿/成片落库。idOverride 显式指定记录 id（0=新建），不传则跟随 curProject。 */
  async saveDraft(status, result, idOverride) {
    try {
      const r = result || {};
      const id = (idOverride !== undefined && idOverride !== null)
        ? Number(idOverride) : (this.curProject || 0);
      const p = {
        id: id,
        created_at: "", updated_at: "",
        mode: this.mode,
        topic: $("topic").value.trim(),
        title: $("title").value.trim(),
        cover_title: $("coverTitle").value.trim(),
        caption: $("caption").value.trim(),
        hashtags: $("hashtags").value.trim(),
        scenes_json: JSON.stringify(this.getScenes()),
        video_type: this.type, duration_key: this.dur,
        voice_key: this.voiceKey, voice_id: this.voiceId || "",
        music_style: this.music, aspect: this.aspect,
        avatar_path: this.avatar,
        images_json: JSON.stringify({ products: this.products, images: this.images,
          videos: this.videos,
          music_energy: this.musicEnergy, custom_bgm: this.customBgm, job_key: this._curJobKey || "",
          fancy_words: ($("fancyWords") ? $("fancyWords").value.trim() : ""),
          fancy_style: ($("fancyStyle") ? $("fancyStyle").value : "金亮") }),
        status: status || "draft",
        video_path: r.video_path || "",
        cover_path: r.cover_path || "",
        caption_path: r.caption_path || "",
        charged_seconds: Number(r.charged) || 0,
        duration_sec: Number(r.duration) || 0,
        qc_ok: r.qc ? (r.qc.ok === true || r.qc.pass === true ? true : false) : null,
        qc_report: r.qc ? JSON.stringify(r.qc) : "",
        error: r.error || "",
      };
      const newId = await invoke("history_save", { project: p });
      if (newId > 0 && id === 0) this.curProject = newId;   // 仅新建时绑定
      return newId;
    } catch (e) {
      console.warn("草稿保存失败", e);
      return 0;
    }
  },

  /** 生成前统一校验，问题一次性列全（不要逐个弹）。返回错误文案或空串。 */
  _validate() {
    const errs = [];
    const scenes = this.getScenes();
    if (!this.modePicked) errs.push("未选择出片模式");
    if (!scenes.length) errs.push("口播文案为空");
    if (scenes.length > 40) errs.push(`口播稿 ${scenes.length} 句，超过 40 句`);
    // 缺陷②修复：文字驱动型模式（图文/数字人/画中画/播客）成片时长≈口播稿朗读时长，
    // 与所选时长档强绑定。若估算秒数明显偏离该档（超出 ±30% 容差带），提前拦截，
    // 避免白跑几分钟本地渲染后仍被 QC 判「时长不达标」返工到底不扣秒。
    // 讲义/混剪时长由课件页数与实拍素材决定，不受此约束，跳过。
    if (["graphic", "avatar", "pip", "podcast"].indexOf(this.mode) >= 0 && scenes.length) {
      const nominal = parseInt(this.dur, 10) || 0;
      const estSec = this.estSecs();
      if (nominal > 0 && (estSec < nominal * 0.7 || estSec > nominal * 1.3)) {
        errs.push(`口播稿约 ${estSec} 秒，与所选「${this.dur}」差距过大，请精简/补充文案或改选时长档`);
      }
    }
    if (!$("title").value.trim()) errs.push("视频标题为空");
    if (this.mode !== "graphic" && this.mode !== "mixcut" && !this.avatar) errs.push("未选择数字人形象照片");
    if (this.mode === "pip" && !this.products.length) errs.push("未选择商品图");
    if (this.mode === "mixcut" && !this.videos.length) errs.push("未选择实拍视频素材");
    const ct = $("coverTitle").value.trim();
    // WP18：3 行 × 每行 24 字；用换行/| 显式分行时按总长 72 字校验。
    if (ct.replace(/[|\n｜]/g, "").length > 72) errs.push(`封面大字 ${ct.length} 字，超过 3 行 × 24 字`);
    if (scenes.some((s) => s.say.length > 300)) errs.push("有单句超过 300 字，请拆分");
    return errs.join("；");
  },

  async generate() {
    // 同步互斥：必须早于任何 await，否则 refreshState（1~8 秒）期间双击会起两个任务
    if (this.busy) return this.toast("正在生成，请稍候", true);
    this.busy = true;
    $("btnGen").disabled = true;

    const bad = this._validate();
    if (bad) {
      this.busy = false; $("btnGen").disabled = false;
      return this.toast(bad, true);
    }
    // WP20 素材授权预检：数字人/画中画/播客首次使用需确认一次（worker 侧同样硬校验）
    if (["avatar", "pip", "podcast"].indexOf(this.mode) >= 0) {
      const ok = await this.ensureMaterialOk();
      if (!ok) {
        this.busy = false; $("btnGen").disabled = false;
        return;
      }
    }
    try {
      // 生成前强制刷新真实余额（避免启动快照误判）
      await this.refreshState();
      const bal = this.state.credits;
      // 预检用宽松下界：前端按 3.4 字/秒估算偏高，严格比较会误拦余额够用的用户
      if (bal >= 0 && bal < 1) {
        this.busy = false; $("btnGen").disabled = false;
        return this.toast(`余额不足：当前 ${bal} 秒。请先充值`, true);
      }
      const params = this.buildParams();
      $("errBox").style.display = "none";
      $("result").classList.remove("on");
      $("progIn").style.width = "0%";
      $("progTxt").textContent = "准备中…";

      // 锁定本次任务归属：中途点历史回填也不会把结果写进别人的记录
      this.jobProject = this.curProject || 0;
      // 批2B 幂等键：崩溃续作用被中断的同键（服务端 24h 内回放、不重复扣）；
      // 用户主动改一版重生成则换新键正常扣费。键随 running 草稿存进 images_json。
      if (this._resumeJobKey) {
        params.job_key = this._resumeJobKey;
        this._resumeJobKey = null;
      } else {
        params.job_key = "wb-" + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
      }
      this._curJobKey = params.job_key;
      const draftId = await this.saveDraft("draft", null, this.jobProject);
      if (draftId > 0 && !this.jobProject) this.jobProject = draftId;

      const r = await wc("POST", "/api/generate", { params: params });
      if (!r || !r.ok) {
        this.busy = false; this.jobProject = null;
        $("btnGen").disabled = false;
        $("progTxt").textContent = "待生成";
        return this.toast((r && r.msg) || "无法开始", true);
      }
      // 批2A：worker 已接单 → 标 running。若此后台风崩溃/强退，下次启动出现恢复横幅
      this.saveDraft("running", null, this.jobProject);
      this.pollMiss = 0;
      clearInterval(this.polling);
      this.polling = setInterval(() => this.poll(), 900);
    } catch (e) {
      this.busy = false; this.jobProject = null;
      $("btnGen").disabled = false;
      this.toast("生成启动失败：" + e, true);
    }
  },

  async poll() {
    const s = await wc("GET", "/api/progress");
    if (!s) {
      // 连续失联（worker 崩溃/重启）→ 释放按钮，不让界面永久卡死
      this.pollMiss = (this.pollMiss || 0) + 1;
      if (this.pollMiss >= 8) {
        clearInterval(this.polling);
        this.saveDraft("failed", { error: "渲染服务失联，任务已中断" }, this.jobProject || this.curProject || 0);
        this.busy = false; this.jobProject = null;
        $("btnGen").disabled = false;
        $("progTxt").textContent = "任务失联";
        this.toast("渲染服务失联，任务可能已中断（未扣费）。请重试", true);
      }
      return;
    }
    this.pollMiss = 0;
    if (s.pct >= 0) {
      $("progIn").style.width = Math.max(2, s.pct) + "%";
      $("progTxt").textContent = `${s.pct}% · ${s.stage}`;
    }
    if (s.error) {
      clearInterval(this.polling);
      this.busy = false;
      $("btnGen").disabled = false;
      $("errBox").textContent = s.error;
      $("errBox").style.display = "block";
      $("progTxt").textContent = "失败";
      // 失败记录带原因；用 jobProject 定位本次任务，不覆盖其它记录
      await this.saveDraft("failed", { error: s.error }, this.jobProject);
      this.jobProject = null;
      // 失败后必须刷新余额：用户要知道有没有被扣钱
      await this.refreshState();
      return;
    }
    if (s.result) {
      clearInterval(this.polling);
      this.busy = false;
      $("btnGen").disabled = false;
      $("progIn").style.width = "100%";
      // 缺陷①修复：成片已交付但质检未过（返工到底仍超时长等）时，顶部不能再写「完成 ✅」，
      // 否则与下方「⚠ 质检未通过」黄条自相矛盾。qc 缺失（老数据）不误报，仍按完成显示。
      const qcFailed = s.result && s.result.qc && s.result.qc.ok !== true && s.result.qc.pass !== true;
      $("progTxt").textContent = qcFailed ? "已出片 · 质检未通过" : "完成 ✅";
      this.showResult(s.result);
      await this.saveDraft("done", s.result, this.jobProject);
      this.jobProject = null;
      // 关键：本条已完成，清除项目绑定 → 下次生成 INSERT 新记录，不再覆盖上一条
      this.curProject = null;
      await this.refreshState();
    }
  },

  showResult(r) {
    this.outDir = r.video_path || "";
    this.lastResult = r;
    if (r.video_path) $("resVideo").src = furl(r.video_path);
    $("resCap").textContent =
      (r.title || "") + "\n\n" + (r.caption || "") + (r.hashtags ? "\n\n" + r.hashtags : "");
    // 质检结果：通过=绿字；不通过=醒目黄条（老板口径：应已自动返工到通过，到这里仍不过=返工超限）
    const qc = r.qc || null;
    if (qc) {
      const okQc = qc.ok === true || qc.pass === true;
      $("resQc").textContent = (okQc ? "✅ 质检通过 " : "⚠ 质检未通过 ") + (qc.report || "");
      $("resQc").className = okQc ? "qcOk" : "qcWarn";
    } else {
      $("resQc").textContent = "";
      $("resQc").className = "";
    }
    $("result").classList.add("on");
    $("btnOpenDir").style.display = "inline-block";
    this.renderPublishPanel();
    this.loadRecut(r.out_dir || "");
    // 缺陷①修复：质检明确未过时 toast 不能报「成片完成」，与黄条保持一致口径；qc 缺失不误报
    const qcExplicitFail = qc && qc.ok !== true && qc.pass !== true;
    if (!qcExplicitFail) {
      this.toast(`成片完成！本条消耗 ${r.charged != null ? r.charged : "?"} 秒`);
    } else {
      this.toast("已出片，但质检未通过（本条未扣秒），可改文案后重做", true);
    }
  },

  copyText(text) {
    invoke("publish_copy", { text: text })
      .then(() => this.toast("已复制到剪贴板"))
      .catch((e) => this.toast("复制失败：" + e, true));
  },
  copyCap() { this.copyText($("resCap").textContent); },

  openOut() {
    if (!this.outDir) return this.toast("尚无成片", true);
    invoke("reveal_path", { path: this.outDir }).catch((e) => this.toast("打开目录失败：" + e, true));
  },

  // ── 半自动发布（分平台文案编辑/复制 + 打开官方后台 + 发布包 ZIP）──
  // 红线：不存 Cookie、不 DOM 注入、不自动代发；URL 只来自 Rust 白名单。
  async refreshPlatforms() {
    try { this.platforms = await invoke("publish_platforms") || []; }
    catch (e) { this.platforms = []; }
  },
  ppLabel(key) {
    const map = { douyin: "抖音", wechat_channels: "视频号", xiaohongshu: "小红书", bilibili: "B站", kuaishou: "快手" };
    const p = (this.platforms || []).find((x) => x.key === key);
    return (p && p.label) || map[key] || key;
  },
  renderPublishPanel() {
    const box = $("perPlatformBox");
    if (!box) return;
    box.innerHTML = "";
    this.ppEdit = {};
    const r = this.lastResult || {};
    ["douyin", "wechat_channels", "xiaohongshu", "bilibili", "kuaishou"].forEach((key) => {
      const src = (this.perPlatform && this.perPlatform[key]) || null;
      const tags = r.hashtags || $("hashtags").value || "";
      const dT = (src && src.title) || r.title || $("title").value || "";
      const dCap = (src && src.body) || (r.caption || $("caption").value || "") + (tags ? "\n" + tags : "");
      this.ppEdit[key] = { title: dT, body: dCap };
      const card = document.createElement("div");
      card.className = "ppCard";
      const head = document.createElement("div");
      head.className = "ppHead";
      const b = document.createElement("b");
      b.textContent = this.ppLabel(key);
      const copyBtn = document.createElement("button");
      copyBtn.textContent = "📋 复制此平台";
      copyBtn.onclick = () => this.copyPlatform(key);
      const openBtn = document.createElement("button");
      openBtn.className = "ghost";
      openBtn.textContent = "🌐 打开后台";
      openBtn.onclick = () => this.publishOpen(key);
      head.appendChild(b);
      head.appendChild(copyBtn);
      head.appendChild(openBtn);
      const ti = document.createElement("input");
      ti.className = "ppTitle";
      ti.placeholder = "标题";
      ti.value = dT;
      ti.oninput = () => { this.ppEdit[key].title = ti.value; };
      const ta = document.createElement("textarea");
      ta.className = "ppBody";
      ta.rows = 3;
      ta.placeholder = "正文 + 话题";
      ta.value = dCap;
      ta.oninput = () => { this.ppEdit[key].body = ta.value; };
      card.appendChild(head);
      card.appendChild(ti);
      card.appendChild(ta);
      box.appendChild(card);
    });
    $("btnExportZip").style.display = r.video_path ? "inline-block" : "none";
  },
  ppText(key) {
    const e = this.ppEdit[key] || { title: "", body: "" };
    return e.title ? e.title + "\n\n" + e.body : e.body;
  },
  copyPlatform(key) { this.copyText(this.ppText(key)); },
  async publishOpen(key) {
    // 先复制该平台文案，再打开发布后台；由用户手动上传成片。
    try { await invoke("publish_copy", { text: this.ppText(key) }); } catch (e) { /* 继续打开后台 */ }
    try { await invoke("publish_open", { key: key }); this.toast("该平台文案已复制，后台已打开，请手动上传成片"); }
    catch (e) { this.toast("打开后台失败：" + e, true); }
  },
  async exportZip() {
    const r = this.lastResult || {};
    if (!r.video_path) return this.toast("尚无成片", true);
    const texts = Object.keys(this.ppEdit || {}).map((k) => ({
      platform: this.ppLabel(k), title: this.ppEdit[k].title || "", body: this.ppEdit[k].body || "",
    }));
    try {
      const zp = await invoke("publish_export_zip", {
        bundle: {
          video: r.video_path,
          cover: r.cover_path || null,
          subs: null,
          caption: $("resCap").textContent || "",
          texts: texts,
        },
      });
      this.toast("发布包已导出");
      invoke("reveal_path", { path: zp }).catch(() => { /* 定位失败不影响导出结果 */ });
    } catch (e) { this.toast("导出失败：" + e, true); }
  },

  // ── 批4 精剪：句级删减重渲染（不重扣费，输出 video-cutN.mp4）──
  // 交付区「✂ 精剪」→ 拉句子清单 → 勾选保留 → 起后台任务走 /api/progress 轮询。
  resetRecut() {
    this.recutDir = ""; this.recutSents = []; this.recutKeep = [];
    const box = $("recutBox"); if (box) box.style.display = "none";
    const btn = $("btnRecut"); if (btn) btn.style.display = "none";
  },
  async loadRecut(dir) {
    // dir = 成片所在目录（含 parts/recut.json）。探测到素材才显示按钮。
    this.recutDir = dir || "";
    this.recutSents = []; this.recutKeep = [];
    const btn = $("btnRecut");
    if (!btn) return;
    if (!this.recutDir) { btn.style.display = "none"; return; }
    const s = await wc("POST", "/api/recut/info", { out_dir: this.recutDir });
    if (s && s.ok && Array.isArray(s.sentences) && s.sentences.length) {
      this.recutSents = s.sentences;
      btn.style.display = "inline-block";
    } else {
      btn.style.display = "none";
    }
  },
  toggleRecut() {
    if (this.busy) return this.toast("正在生成，请稍候", true);
    const box = $("recutBox");
    if (!this.recutSents.length) return this.toast("这条成片不支持精剪", true);
    if (box.style.display === "none") {
      this.recutKeep = this.recutSents.map((s) => s.i); // 默认全选
      this.renderRecutList();
      box.style.display = "block";
    } else {
      box.style.display = "none";
    }
  },
  renderRecutList() {
    const list = $("recutList");
    list.innerHTML = "";
    this.recutSents.forEach((s) => {
      const row = document.createElement("label");
      row.className = "recutItem";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = this.recutKeep.indexOf(s.i) >= 0;
      cb.onchange = () => {
        if (cb.checked) { if (this.recutKeep.indexOf(s.i) < 0) this.recutKeep.push(s.i); }
        else this.recutKeep = this.recutKeep.filter((x) => x !== s.i);
        this.recutKeep.sort((a, b) => a - b);
      };
      const txt = document.createElement("span");
      txt.textContent = `${s.i + 1}. [${(+s.start).toFixed(1)}~${(+s.end).toFixed(1)}s] ${s.text}`;
      row.appendChild(cb); row.appendChild(txt);
      list.appendChild(row);
    });
  },
  async runRecut() {
    if (this.busy) return this.toast("正在生成，请稍候", true);
    if (!this.recutDir) return this.toast("无精剪素材", true);
    if (!this.recutKeep.length) return this.toast("请至少勾选一句", true);
    const keep = this.recutKeep.slice();
    const s = await wc("POST", "/api/recut", { out_dir: this.recutDir, keep: keep });
    if (!s || !s.ok) return this.toast("精剪启动失败：" + ((s && s.msg) || "未知"), true);
    this.busy = true;
    $("btnRecutGo").disabled = true;
    $("btnGen").disabled = true;
    $("recutProg").textContent = "精剪中…";
    clearInterval(this.recutPoll);
    this.recutPoll = setInterval(() => this.pollRecut(), 900);
  },
  async pollRecut() {
    const s = await wc("GET", "/api/progress");
    if (!s) { $("recutProg").textContent = "失联，重试中…"; return; }
    if (s.error) {
      clearInterval(this.recutPoll); this.recutPoll = null;
      this.busy = false; $("btnRecutGo").disabled = false; $("btnGen").disabled = false;
      $("recutProg").textContent = "";
      this.toast("精剪失败：" + s.error, true);
      return;
    }
    if (s.pct >= 0) $("recutProg").textContent = `${s.pct}% · ${s.stage}`;
    if (s.result) {
      clearInterval(this.recutPoll); this.recutPoll = null;
      this.busy = false; $("btnRecutGo").disabled = false; $("btnGen").disabled = false;
      $("recutProg").textContent = "完成 ✅";
      const r = s.result;
      // 切成片预览 + 记住新目录（可继续精剪出 cutN+1）
      if (r.video_path) $("resVideo").src = furl(r.video_path);
      $("resQc").textContent = (r.qc && r.qc.ok) ? "✅ 精剪版质检通过" :
        ("⚠ 精剪版质检：" + ((r.qc && r.qc.report) || "未执行"));
      $("resQc").className = (r.qc && r.qc.ok) ? "qcOk" : "qcWarn";
      if (this.lastResult) this.lastResult.video_path = r.video_path;
      this.outDir = r.video_path || this.outDir;
      this.toast(`精剪完成：${r.sentences} 句 · ${r.duration}s（未扣费）`);
      await this.loadRecut(this.recutDir); // 刷新（cut 文件不覆盖原 parts）
    }
  },

  // ── 历史抽屉 ──────────────────────────────────────────────
  async showHistory() {
    $("mHistory").classList.add("on");
    await this.renderHistory();
  },
  async renderHistory() {
    const box = $("historyList");
    box.innerHTML = '<p class="hint">加载中…</p>';
    if (!this.histChecked) this.histChecked = new Set();
    const folder = ($("histFolder") && $("histFolder").value) || "";
    const status = ($("histStatus") && $("histStatus").value) || "all";
    let list = [], folders = [];
    try {
      const r = await wc("GET", "/api/history?folder=" + encodeURIComponent(folder) +
                         "&status=" + encodeURIComponent(status));
      if (!r || !r.ok) throw new Error((r && r.msg) || "读取失败");
      list = r.items || []; folders = r.folders || [];
    } catch (e) { box.innerHTML = '<p class="hint">历史加载失败：' + e + "</p>"; return; }
    const fsel = $("histFolder");
    if (fsel) {
      const cur = fsel.value;
      [...fsel.querySelectorAll("option")].filter((o) => o.dataset.dyn).forEach((o) => o.remove());
      folders.forEach((name) => {
        const o = document.createElement("option");
        o.value = name; o.textContent = "作品夹：" + name; o.dataset.dyn = "1";
        fsel.appendChild(o);
      });
      fsel.value = cur;
    }
    const selTxt = $("histSelTxt");
    if (selTxt) selTxt.textContent = "已选 " + this.histChecked.size + " 条";
    if (!list.length) { box.innerHTML = '<p class="hint">没有符合条件的历史。生成后会自动存草稿。</p>'; return; }
    box.innerHTML = "";
    list.forEach((p) => {
      const d = document.createElement("div");
      d.className = "histItem";
      const cb = document.createElement("input");
      cb.type = "checkbox"; cb.checked = this.histChecked.has(p.id);
      cb.onchange = () => {
        if (cb.checked) this.histChecked.add(p.id); else this.histChecked.delete(p.id);
        if (selTxt) selTxt.textContent = "已选 " + this.histChecked.size + " 条";
      };
      d.appendChild(cb);
      // 封面：文件丢失时给占位，不裂图
      const img = document.createElement("img");
      if (p.cover_path) {
        try { img.src = furl(p.cover_path); } catch (e) { img.src = ""; }
        img.onerror = () => { img.style.opacity = ".25"; img.title = "封面文件已丢失"; };
      } else {
        img.style.opacity = ".25";
        img.title = "无封面";
      }
      const info = document.createElement("div");
      info.className = "info";
      const h4 = document.createElement("h4");
      h4.textContent = p.title || p.topic || "（无标题）";
      const meta = document.createElement("p");
      const lost = p.status === "done" && p.video_path && !p._exists;
      // _exists 由后端返回时可用；未返回时不判定，避免误标
      meta.textContent =
        `${MODE_LABEL[p.mode] || p.mode} · ${p.duration_key || "-"} · ${p.status}` +
        (lost ? " · 成片文件丢失" : "") +
        `\n扣 ${p.charged_seconds || 0} 秒 · ${(p.created_at || "").slice(0, 16).replace("T", " ")}` +
        (p.folder ? `\n作品夹：${p.folder}` : "") +
        (p.error ? `\n失败原因：${p.error}` : "");
      meta.style.whiteSpace = "pre-line";
      const row = document.createElement("div");
      row.className = "row";
      ["回填参数", "播放", "目录", "复制文案", "换封面", "删除", "反馈"].forEach((label) => {
        const b = document.createElement("button");
        b.className = "ghost";
        b.textContent = label;
        row.appendChild(b);
      });
      info.appendChild(h4); info.appendChild(meta); info.appendChild(row);
      d.appendChild(img); d.appendChild(info);

      const btns = row.querySelectorAll("button");
      btns[0].onclick = () => { this.restoreProject(p); this.hide("mHistory"); };
      btns[1].onclick = () => {
        if (!p.video_path) return this.toast("该记录无成片" + (p.error ? "：" + p.error : ""), true);
        $("resVideo").src = furl(p.video_path);
        $("resCap").textContent = (p.title || "") + "\n\n" + (p.caption || "") + (p.hashtags ? "\n\n" + p.hashtags : "");
        $("resQc").textContent = p.qc_report ? ("质检：" + p.qc_report) : "";
        this.outDir = p.video_path;
        // 批1-B：历史记录进交付区也要有分平台面板（无 per_platform 时按通用文案回落）
        this.lastResult = { video_path: p.video_path, cover_path: p.cover_path,
                            title: p.title, caption: p.caption, hashtags: p.hashtags };
        this.perPlatform = null;
        $("result").classList.add("on");
        this.renderPublishPanel();
        // 批4：历史成片也尝试加载精剪素材（parts 与 video 同目录）
        this.loadRecut((p.video_path || "").replace(/[\\/][^\\/]+$/, ""));
        this.goto("p4");
        this.hide("mHistory");
      };
      btns[2].onclick = () => {
        const dir = p.video_path || p.cover_path;
        if (!dir) return this.toast("无文件路径", true);
        invoke("reveal_path", { path: dir }).catch((e) => this.toast(String(e), true));
      };
      btns[3].onclick = () => this.historyCopy(p);
      btns[4].onclick = () => this.historyCover(p);
      btns[5].onclick = async () => {
        if (!confirm("删除这条历史记录？（不删除磁盘成片）")) return;
        try {
          await invoke("history_delete", { id: p.id });
          // 删的正是当前绑定记录 → 必须清空，否则后续保存 UPDATE 影响 0 行会静默失效
          if (this.curProject === p.id) this.curProject = null;
          if (this.jobProject === p.id) this.jobProject = null;
          this.histChecked.delete(p.id);
          await this.renderHistory();
        } catch (e) { this.toast("删除失败：" + e, true); }
      };
      btns[6].onclick = () => this.openFeedback(p);
      if (p.video_path) img.onclick = btns[1].onclick;
      box.appendChild(d);
    });
  },

  // ── WP22 作品夹 / 历史增强：归档、批量 ZIP、复制原文案、换封面 ──
  async historyFolder() {
    const ids = [...(this.histChecked || [])];
    if (!ids.length) return this.toast("请先勾选历史记录", true);
    const raw = (($("histNewFolder") && $("histNewFolder").value) || "").trim();
    if (!raw) return this.toast("请填写作品夹名称（填「未归档」可移出作品夹）", true);
    const folder = raw === "未归档" ? "" : raw;
    const r = await wc("POST", "/api/history/folder", { ids: ids, folder: folder });
    if (!r || !r.ok) return this.toast((r && r.msg) || "归档失败", true);
    this.histChecked.clear();
    this.toast(folder ? ("已归入作品夹：" + folder) : "已移出作品夹");
    await this.renderHistory();
  },

  async historyZip() {
    const ids = [...(this.histChecked || [])];
    if (!ids.length) return this.toast("请先勾选要打包的历史（最多 200 条）", true);
    const r = await wc("POST", "/api/history/zip", { ids: ids });
    if (!r || !r.ok) return this.toast((r && r.msg) || "打包失败", true);
    this.toast("已打包 " + r.count + " 条成片");
    invoke("reveal_path", { path: r.zip_path }).catch(() => { /* 定位失败不影响导出 */ });
  },

  async historyCopy(p) {
    const r = await wc("GET", "/api/history/copy?id=" + encodeURIComponent(p.id));
    if (!r || !r.ok) return this.toast((r && r.msg) || "读取文案失败", true);
    this.copyText(r.text || "");
  },

  async historyCover(p) {
    try {
      const pick = await invoke("pick_images", { multi: false });
      if (!pick || !pick.ok || !pick.path) return;
      const r = await wc("POST", "/api/history/cover", { id: p.id, cover_path: pick.path });
      if (!r || !r.ok) return this.toast((r && r.msg) || "换封面失败", true);
      this.toast("封面已更新（只改历史记录，不重生成成片）");
      await this.renderHistory();
    } catch (e) { this.toast("换封面失败：" + e, true); }
  },

  restoreProject(p) {
    if (this.busy) return this.toast("正在生成，请等当前视频完成后再回填", true);
    // 回填 = 继续改这一版（下次生成 UPDATE 这条）。想新建请用「再做一条」。
    this.curProject = p.id;
    this.mode = p.mode || "graphic";
    this.dur = p.duration_key || this.dur;
    this.type = p.video_type || this.type;
    this.music = p.music_style || this.music;
    try {
      const _m = JSON.parse(p.images_json || "{}");
      this.musicEnergy = _m.music_energy || "标准";
      this.customBgm = _m.custom_bgm || "";
      if ($("fancyWords")) $("fancyWords").value = _m.fancy_words || "";
      if ($("fancyStyle")) $("fancyStyle").value = _m.fancy_style || "金亮";
    } catch (e) { this.musicEnergy = "标准"; this.customBgm = ""; }
    this.aspect = p.aspect || this.aspect;
    this.voiceKey = p.voice_key || "亲切女声";
    this.voiceId = p.voice_id || null;
    this.avatar = p.avatar_path || "";
    $("topic").value = p.topic || "";
    $("title").value = p.title || "";
    $("coverTitle").value = p.cover_title || "";
    $("caption").value = p.caption || "";
    $("hashtags").value = p.hashtags || "";
    // 展示态必须与实际状态同步：无形象照片时清掉「✅ xxx.jpg」
    const _bav = (this.builtinAvatars || []).find((x) => x.id === this.avatar);
    $("avatarTxt").textContent = this.avatar
      ? ("✅ " + (_bav ? ("内置形象：" + _bav.name) : this.avatar.split(/[\\/]/).pop()))
      : "未选择形象照片";
    let imgs = { products: [], images: [], videos: [] };
    try { imgs = JSON.parse(p.images_json || "{}"); } catch (e) { /* ignore */ }
    this.products = imgs.products || [];
    this.images = imgs.images || [];
    this.videos = imgs.videos || [];
    this.thumbs("productThumbs", this.products);
    this.thumbs("imageThumbs", this.images);
    this.videoChips();
    let scenes = [];
    try { scenes = JSON.parse(p.scenes_json || "[]"); } catch (e) { /* ignore */ }
    const box = $("scenesBox");
    box.innerHTML = "";
    (scenes.length ? scenes : [""]).forEach((s) => {
      if (typeof s === "string") this.addScene(s, "");
      else this.addScene(s.text || s.say || "", s.layout || "");
    });
    this._opts("optDur", DURATIONS, this.dur, (v) => { this.dur = v; this.est(); });
    this._opts("optType", TYPES, this.type, (v) => { this.type = v; });
    this._opts("optMusic", MUSICS, this.music, (v) => { this.music = v; this.musicTrack = ""; this.loadMusicList(); });
    this._opts("optMusicEnergy", MUSIC_ENERGIES, this.musicEnergy, (v) => { this.musicEnergy = v; });
    this._renderBgmTxt();
    this._opts("optAspect", Object.values(ASPECTS), ASPECTS[this.aspect], (v) => {
      this.aspect = Object.keys(ASPECTS).find((k) => ASPECTS[k] === v) || "portrait";
    });
    this.pickMode(this.mode);
    this.renderVoices();          // 音色高亮必须跟着回填后的 voiceKey/voiceId 刷新
    this.goto("p2");
    this.toast("历史参数已回填（将继续改这一版）；想新建请点「再做一条」");
  },

  // ── 批2A：中断任务恢复（上次生成中崩溃/强退 → 启动横幅一键续作）──
  async _checkResume() {
    try {
      const list = await invoke("history_list", { limit: 50 }) || [];
      const p = list.find((x) => x.status === "running");
      if (!p) return;
      const bar = $("resumeBar");
      bar.innerHTML = "";
      const txt = document.createElement("span");
      txt.textContent = "⚠ 上次任务「" + (p.title || p.topic || "未命名") + "」在生成过程中被中断，可以继续这一版";
      const b1 = document.createElement("button");
      b1.textContent = "继续这个任务";
      b1.onclick = () => this._resumeProject(p);
      const b2 = document.createElement("button");
      b2.className = "ghost";
      b2.textContent = "放弃";
      b2.onclick = async () => {
        try { await invoke("history_save", { project: Object.assign({}, p, { status: "failed", error: "用户放弃续作" }) }); }
        catch (e) { /* 标记失败不阻塞关闭横幅 */ }
        bar.style.display = "none";
        this.toast("已放弃该任务，可在历史里找回参数");
      };
      bar.appendChild(txt);
      bar.appendChild(b1);
      bar.appendChild(b2);
      bar.style.display = "flex";
    } catch (e) { /* 历史不可用不阻塞启动 */ }
  },
  _resumeProject(p) {
    $("resumeBar").style.display = "none";
    try {
      const m = JSON.parse(p.images_json || "{}");
      if (m.job_key) this._resumeJobKey = m.job_key; // 续用幂等键：中断前已扣的秒不重扣
    } catch (e) { /* 无键则本轮按新提交计费 */ }
    this.restoreProject(p);
    this.goto("p3");
    this.toast("参数已回填：核对无误后点「开始生成」继续（Vidu 失败服务端已自动退回，重复提交不会白扣）");
  },

  // ── 批2C：任务内容问题反馈（自动附加诊断元数据，走 relay 落库）──
  async openFeedback(p) {
    const text = (prompt("内容问题反馈：说说这条成片哪里不对（画面/配音/字幕/封面等）。将自动附带本机诊断信息，仅用于官方排障。") || "").trim();
    if (!text) return;
    let diag = {};
    try {
      const d = await wc("GET", "/api/diag");
      if (d && d.ok) diag = d;
    } catch (e) { /* 诊断拿不到也照常提交 */ }
    const meta = {
      mode: p.mode, status: p.status, duration_key: p.duration_key,
      charged: p.charged_seconds, qc_ok: p.qc_ok, qc_report: p.qc_report,
      error: p.error || "",
      diag: { worker: diag.version || "", python: diag.python || "",
              ffmpeg: diag.ffmpeg, ffprobe: diag.ffprobe, kokoro: diag.kokoro,
              shell: this.version, credits: this.state.credits },
    };
    const r = await wc("POST", "/api/relay", {
      action: "feedback",
      args: { payload: { project_id: String(p.id || ""), title: p.title || p.topic || "",
                         text: text, meta: JSON.stringify(meta) } },
    });
    if (r && r.ok) this.toast("反馈已提交，感谢帮助我们把片子做得更好");
    else this.toast((r && (r.msg || (r.data && r.data.msg))) || "反馈提交失败，请稍后再试", true);
  },

  /** 再做一条：先问清是新建空白 / 沿用参数新建 / 继续改这一版。 */
  newProject() {
    if (this.busy) return this.toast("正在生成，请稍候", true);
    $("mNew").classList.add("on");
  },

  startNew(kind) {
    if (kind === "same") {
      this.hide("mNew");
      this.goto("p2");
      return this.toast("继续修改当前项目，生成后会覆盖这一版");
    }
    this.curProject = null;
    this.jobProject = null;
    $("result").classList.remove("on");
    $("errBox").style.display = "none";
    this.resetRecut();
    if (kind === "blank") {
      ["topic", "title", "coverTitle", "caption", "hashtags"].forEach((id) => { if ($(id)) $(id).value = ""; });
      if ($("fancyWords")) $("fancyWords").value = "";
      $("scenesBox").innerHTML = "";
      ["blank", "blank", "blank"].forEach(() => this.addScene(""));
      this.images = []; this.products = []; this.avatar = ""; this.videos = [];
      this.perPlatform = null; this.ppEdit = {}; this.lastResult = null;
      this.thumbs("productThumbs", this.products);
      this.thumbs("imageThumbs", this.images);
      this.videoChips();
      this.renderAvatarGallery();
    }
    this.hide("mNew");
    this.goto("p2");
    this.toast(kind === "blank" ? "已新建空白项目" : "已新建一条，参数沿用当前设置，可直接修改后生成");
  },

  // ── 读音纠偏 ──────────────────────────────────────────────
  async loadPron() {
    const r = await wc("GET", "/api/pronunciation");
    this.pronRules = (r && r.rules) || {};
  },
  async showPron() {
    $("mPron").classList.add("on");
    this.renderPron();
  },
  renderPron() {
    const box = $("pronList");
    box.innerHTML = "";
    const entries = Object.entries(this.pronRules);
    if (!entries.length) { box.innerHTML = '<p class="hint">暂无纠偏规则，添加一条试试（如 重庆 → 虫庆）。</p>'; return; }
    entries.forEach(([k, v]) => {
      const row = document.createElement("div");
      row.className = "pronRow";
      [["k", k], ["arrow", "→"], ["v", v]].forEach(([cls, text]) => {
        const span = document.createElement("span");
        span.className = cls;
        span.textContent = text;
        row.appendChild(span);
      });
      const del = document.createElement("button");
      del.className = "x";
      del.title = "删除";
      del.textContent = "✕";
      del.onclick = () => { delete this.pronRules[k]; this.renderPron(); };
      row.appendChild(del);
      box.appendChild(row);
    });
  },
  pronAdd() {
    const k = $("pronK").value.trim();
    const v = $("pronV").value.trim();
    if (!k || !v) return this.toast("原文和替换都要填", true);
    this.pronRules[k] = v;
    $("pronK").value = "";
    $("pronV").value = "";
    this.renderPron();
  },
  async pronSave() {
    const r = await wc("POST", "/api/pronunciation", { rules: this.pronRules });
    if (!r || !r.ok) return this.toast((r && r.msg) || "保存失败", true);
    this.pronRules = r.rules || this.pronRules;
    this.toast("读音纠偏已保存，试听与成片自动生效");
    this.hide("mPron");
  },

  // ── WP20 AIGC 合规：水印 / 素材授权（worker /api/aigc）──
  async loadAigc() {
    try {
      const r = await wc("GET", "/api/aigc");
      if (r && r.ok) this.aigcState = { watermark: !!r.watermark, confirmed: !!r.confirmed, materialOk: !!r.material_ok };
    } catch (e) { /* 保底：按未授权处理，出片前弹窗兜底 */ }
    if (!this.aigcState) this.aigcState = { watermark: true, confirmed: false, materialOk: false };
    return this.aigcState;
  },
  /** 出片前预检：数字人/画中画/播客未授权时弹窗，Promise<true=已授权可继续 / false=取消>。 */
  ensureMaterialOk() {
    if (this.aigcState && this.aigcState.materialOk) return Promise.resolve(true);
    $("matErr").style.display = "none";
    $("matOk").checked = false;
    $("mMaterial").classList.add("on");
    return new Promise((resolve) => { this._matResolve = resolve; });
  },
  async confirmMaterial() {
    if (!$("matOk").checked) {
      $("matErr").textContent = "请先勾选同意，或点「取消」返回";
      $("matErr").style.display = "block";
      return;
    }
    const r = await wc("POST", "/api/aigc", { material_ok: true });
    if (!r || !r.ok) {
      $("matErr").textContent = (r && r.msg) || "授权写入失败，请稍后重试";
      $("matErr").style.display = "block";
      return;
    }
    this.aigcState = { watermark: !!r.watermark, confirmed: !!r.confirmed, materialOk: !!r.material_ok };
    this.toast("已授权，本次及后续数字人出片不再询问");
    this.hide("mMaterial");
    if (this._matResolve) { const f = this._matResolve; this._matResolve = null; f(true); }
  },
  _cancelMaterial() {
    this.hide("mMaterial");
    if (this._matResolve) { const f = this._matResolve; this._matResolve = null; f(false); }
  },

  // ── 更新 / 诊断 ───────────────────────────────────────────
  async checkUpdate() {
    $("mUpdate").classList.add("on");
    $("updateInfo").textContent = "正在检查…";
    let v = null;
    try { v = await invoke("check_update"); }
    catch (e) { $("updateInfo").textContent = "检查失败：" + e; return; }
    if (!v || !v.latest_version) {
      $("updateInfo").textContent = "已是最新版本（或暂未发布更新）。";
      return;
    }
    const cmp = (a, b) => {
      const pa = String(a || "0").split(".").map(Number);
      const pb = String(b || "0").split(".").map(Number);
      for (let i = 0; i < 3; i++) { if ((pa[i] || 0) !== (pb[i] || 0)) return (pa[i] || 0) - (pb[i] || 0); }
      return 0;
    };
    const newer = cmp(v.latest_version, this.version) > 0;
    let html = `<p>当前 v${this.version} · 最新 v${v.latest_version}${newer ? "（有新版本）" : "（已是最新）"}</p>`;
    if (v.installer && v.installer.notes) html += `<p class="hint">${v.installer.notes}</p>`;
    if (v.hotfix && v.hotfix.notes) html += `<p class="hint">热更：${v.hotfix.notes}</p>`;
    if (newer && v.installer && v.installer.url) {
      html += `<p class="hint">请到官网/客服下载 v${v.latest_version} 安装包升级（更新需老板发令）。</p>`;
    }
    $("updateInfo").innerHTML = html;
  },

  async diag() {
    try {
      const p = await invoke("diag_export");
      this.toast("诊断已导出：" + p);
    } catch (e) { this.toast("导出失败：" + e, true); }
  },

  // ── WP14 · 定位选题（p0，免费不扣秒）─────────────────────
  async genPosition() {
    const industry = ($("posIndustry") || {}).value || "";
    if (!industry) return this.toast("请先选择行业", true);
    const note = ($("posNote") || {}).value || "";
    const btn = $("btnPosition"); if (btn) btn.disabled = true;
    try {
      const r = await wc("POST", "/api/relay", {
        action: "position",
        args: { industry: industry, goal: note },
      });
      const card = r && r.ok ? r.data && r.data.card : null;
      if (!card) return this.toast((r && (r.msg || (r.data && r.data.msg))) || "定位生成失败", true);
      $("posAudience").textContent = card.audience || "—";
      $("posPersona").textContent = card.persona || "—";
      $("posDiff").textContent = card.differentiation || "—";
      $("posPillars").textContent = (card.pillars || []).join(" · ") || "—";
      $("posCard").style.display = "block";
      this.toast("定位卡已生成，可继续生成选题");
    } catch (e) { this.toast("定位生成失败：" + e, true); }
    finally { if (btn) btn.disabled = false; }
  },

  async genTopics() {
    const industry = ($("posIndustry") || {}).value || "";
    if (!industry) return this.toast("请先选择行业", true);
    const box = $("topicsBox");
    box.innerHTML = '<div class="hint">选题生成中…</div>';
    try {
      const r = await wc("POST", "/api/relay", {
        action: "topics",
        args: { industry: industry, count: 6 },
      });
      const topics = r && r.ok && r.data ? r.data.topics : null;
      if (!topics || !topics.length) {
        box.innerHTML = '<div class="hint">选题生成失败，请稍后再试。</div>';
        return;
      }
      box.innerHTML = "";
      topics.forEach((t) => {
        const d = document.createElement("div");
        d.className = "topicCard";
        const title = document.createElement("div");
        title.className = "tTitle";
        title.textContent = t.title || "";
        const hook = document.createElement("div");
        hook.className = "tHook";
        hook.textContent = t.hook ? ("钩子：" + t.hook) : "";
        const cover = document.createElement("div");
        cover.className = "tCover";
        cover.textContent = (t.cover_text ? ("封面大字：" + t.cover_text) : "") +
                            (t.angle ? ("　·　" + t.angle) : "");
        const use = document.createElement("button");
        use.className = "ghost";
        use.style.marginTop = "8px";
        use.textContent = "用它写文案 →";
        use.onclick = () => this.useTopic(t);
        d.appendChild(title); d.appendChild(hook); d.appendChild(cover); d.appendChild(use);
        box.appendChild(d);
      });
    } catch (e) { box.innerHTML = '<div class="hint">选题生成失败：' + e + "</div>"; }
  },

  /** 把选题填进第三步并自动生成文案。 */
  useTopic(t) {
    $("topic").value = t.title || "";
    if (t.cover_text) $("coverTitle").value = t.cover_text;
    this.goto("p2");
    this.aiScript(1);
  },

  // ── WP14 · 风格网格（/api/styles，缩略图本地渲染不扣费）──
  async loadStyles() {
    if (this.stylesLoaded) return;
    const grid = $("styleGrid");
    if (!grid) return;
    grid.innerHTML = '<div class="hint">风格目录加载中…</div>';
    try {
      const r = await wc("GET", "/api/styles");
      const styles = r && r.ok ? r.styles : null;
      if (!styles || !styles.length) {
        grid.innerHTML = '<div class="hint">风格目录不可用（可在生成后重试）。</div>';
        return;
      }
      this.styles = styles;
      this.stylesLoaded = true;
      this.renderStyles();
    } catch (e) {
      grid.innerHTML = '<div class="hint">风格目录加载失败：' + e + "</div>";
    }
  },

  renderStyles() {
    const grid = $("styleGrid");
    if (!grid) return;
    grid.innerHTML = "";
    // 分类胶囊（全选 + 各类）
    const cats = [...new Set(this.styles.map((s) => s.category || "其它"))];
    const catBox = $("styleCats");
    if (catBox) {
      catBox.innerHTML = "";
      const mk = (label, val) => {
        const b = document.createElement("button");
        b.className = "opt" + (this._styleCat === val ? " on" : "");
        b.textContent = label;
        b.onclick = () => { this._styleCat = val; this.renderStyles(); };
        catBox.appendChild(b);
      };
      mk("全部", "");
      cats.forEach((c) => mk(c, c));
    }
    const list = this.styles.filter((s) => !this._styleCat || (s.category || "其它") === this._styleCat);
    list.forEach((s) => {
      const d = document.createElement("div");
      d.className = "styleCard" + (this.styleId === s.id ? " on" : "");
      const img = document.createElement("img");
      img.className = "thumb";
      img.loading = "lazy";
      if (s.thumb) { try { img.src = furl(s.thumb); } catch (e) { img.src = ""; } }
      img.alt = s.name;
      const nm = document.createElement("div");
      nm.className = "sName";
      nm.textContent = s.name;
      const ct = document.createElement("div");
      ct.className = "sCat";
      ct.textContent = s.category || "";
      const ov = document.createElement("div");
      ov.className = "playOv";
      ov.innerHTML = '<svg class="ic lg" viewBox="0 0 24 24"><polygon points="6 3 20 12 6 21 6 3"/></svg>';
      d.appendChild(img); d.appendChild(nm); d.appendChild(ct); d.appendChild(ov);
      d.title = (s.desc || s.name) + "（点选用 · 悬停预览）";
      d.onclick = () => this.applyStyle(s.id);
      d.onmouseenter = () => this._styleHover(s);
      d.onmouseleave = () => { /* 悬停样片暂留，不抢预览栏 */ };
      grid.appendChild(d);
    });
  },

  _styleHover(s) {
    // 悬停：把该风格封面塞进预览栏「成片」Tab（本地渲染缓存，不扣费）
    if (this.prevKind !== "video") return;
    this._renderPreview("video", s.id);
  },

  applyStyle(id) {
    this.styleId = id;
    document.querySelectorAll(".styleCard").forEach((el) => el.classList.remove("on"));
    const st = this.styles.find((x) => x.id === id);
    // 高亮当前卡
    document.querySelectorAll(".styleCard").forEach((el) => {
      const nm = el.querySelector(".sName");
      if (nm && st && nm.textContent === st.name) el.classList.add("on");
    });
    this.toast("已选用风格：" + (st ? st.name : id));
    this.schedulePreview();
  },

  // ── WP21 · 背景图中心（40 张自产，点选即作为本次出片底图）──
  async loadBackgrounds() {
    const grid = $("bgGrid");
    if (!grid) return;
    try {
      const r = await wc("GET", "/api/backgrounds");
      this.backgrounds = r && r.ok ? (r.backgrounds || []) : [];
      if (!this.backgrounds.length) { grid.innerHTML = '<div class="hint">背景目录不可用</div>'; return; }
      const cats = [...new Set(this.backgrounds.map((b) => b.category || "其它"))];
      const box = $("bgCats");
      if (box) {
        box.innerHTML = "";
        const mk = (label, val) => {
          const b = document.createElement("button");
          b.className = "opt" + (this._bgCat === val ? " on" : "");
          b.textContent = label;
          b.onclick = () => { this._bgCat = val; this.renderBackgrounds(); };
          box.appendChild(b);
        };
        mk("全部", ""); cats.forEach((c) => mk(c, c));
      }
      this.renderBackgrounds();
    } catch (e) {
      grid.innerHTML = '<div class="hint">背景目录加载失败：' + e + "</div>";
    }
  },

  renderBackgrounds() {
    const grid = $("bgGrid");
    if (!grid) return;
    grid.innerHTML = "";
    const list = this.backgrounds.filter((b) => !this._bgCat || b.category === this._bgCat);
    list.forEach((b) => {
      const d = document.createElement("div");
      d.className = "bgCard" + (this.bgId === b.id ? " on" : "");
      const img = document.createElement("img");
      img.loading = "lazy"; img.alt = b.name;
      try { img.src = furl(b.thumb); } catch (e) { img.src = ""; }
      const nm = document.createElement("div");
      nm.className = "sName"; nm.textContent = b.name;
      d.appendChild(img); d.appendChild(nm); d.title = b.source || "";
      d.onclick = () => this.useBackground(b);
      grid.appendChild(d);
    });
  },

  async useBackground(b) {
    try {
      const r = await wc("POST", "/api/backgrounds/use", { id: b.id });
      if (!r || !r.ok) { this.toast("选用背景失败：" + ((r && r.msg) || ""), true); return; }
      this.bgId = b.id;
      document.querySelectorAll(".bgCard").forEach((el) => el.classList.remove("on"));
      this.renderBackgrounds();
      this.toast("已选用背景：" + (b.name || b.id));
    } catch (e) { this.toast("选用背景失败：" + e, true); }
  },

  // ── WP14 · 右常驻预览栏（防抖 400ms，本地渲染不扣费，R7）─
  prevTab(t) {
    this.prevKind = t;
    document.querySelectorAll(".prevTab").forEach((el) => el.classList.toggle("on", el.dataset.t === t));
    this.renderPreviewNow();
  },

  schedulePreview() {
    clearTimeout(this._prevTimer);
    this._prevTimer = setTimeout(() => this.renderPreviewNow(), 400);
  },

  renderPreviewNow() {
    const stage = $("prevStage");
    if (!stage) return;
    const t = this.prevKind;
    if (t === "music") return this._renderPreview("music");
    // 未选模式时给占位
    if (!this.modePicked && t !== "sub") {
      stage.innerHTML = '<div class="placeholder">选好模式与风格后，这里实时出图</div>';
      return;
    }
    this._renderPreview(t, this.styleId);
  },

  async _renderPreview(kind, styleId) {
    const stage = $("prevStage");
    if (!stage) return;
    const meta = $("prevMeta");
    // 缺陷修复：慢响应乱序覆盖——切 Tab 后上一个慢请求（如样片首渲 10s+）晚到，
    // 会把当前 Tab 的内容/占位盖成旧结果。序号守卫：只有最新一次请求才允许写 DOM。
    const seq = (this._prevSeq = (this._prevSeq || 0) + 1);
    const stale = () => seq !== this._prevSeq;
    const text = (this.getScenes()[0] || {}).say || ($("topic") || {}).value || "";
    const title = ($("title") || {}).value || "";
    const coverTitle = ($("coverTitle") || {}).value || "";
    const aspect = this.aspect || "portrait";
    // 骨架屏
    stage.innerHTML = '<div class="skel"></div>';
    try {
      if (kind === "cover") {
        const r = await wc("POST", "/api/cover/preview", {
          style_id: styleId || "aurora-film", aspect: aspect, title: title,
          cover_title: coverTitle, text: text,
          template: ($("coverTemplate") ? $("coverTemplate").value : ""),
          sign: ($("coverSign") ? $("coverSign").value.trim() : ""),
        });
        if (stale()) return;
        if (r && r.ok && r.cover) {
          stage.innerHTML = "";
          const img = document.createElement("img");
          try { img.src = furl(r.cover); } catch (e) { img.src = r.cover; }
          stage.appendChild(img);
          if (meta) meta.textContent = "封面预览 · " + (this.styles.find((s) => s.id === (styleId || "aurora-film")) || {}).name || "";
        } else {
          stage.innerHTML = '<div class="placeholder">封面预览不可用</div>';
        }
      } else if (kind === "sub") {
        const r = await wc("POST", "/api/subtitle/preview", {
          aspect: aspect, text: text || "这是一句字幕样式预览",
          fancy_words: ($("fancyWords") || {}).value || "", fancy_style: ($("fancyStyle") || {}).value || "金亮",
        });
        if (stale()) return;
        if (r && r.ok && r.image) {
          stage.innerHTML = "";
          const img = document.createElement("img");
          try { img.src = furl(r.image); } catch (e) { img.src = r.image; }
          stage.appendChild(img);
          if (meta) meta.textContent = "字幕样式预览（花字：" + (($("fancyStyle") || {}).value || "金亮") + "）";
        } else {
          stage.innerHTML = '<div class="placeholder">字幕预览不可用</div>';
        }
      } else if (kind === "video") {
        const r = await wc("POST", "/api/style/preview", {
          style_id: styleId || "aurora-film", aspect: aspect, text: text,
          title: title, cover_title: coverTitle,
        });
        if (stale()) return;
        if (r && r.ok && r.video) {
          stage.innerHTML = "";
          const v = document.createElement("video");
          v.controls = true;
          v.muted = true;
          v.loop = true;
          v.play().catch(() => {});
          try { v.src = furl(r.video); } catch (e) { v.src = r.video; }
          stage.appendChild(v);
          if (meta) meta.textContent = "风格动态样片 · 静音 · 约 6 秒 · 不扣费";
        } else {
          stage.innerHTML = '<div class="placeholder">样片渲染中或不可用</div>';
        }
      } else if (kind === "music") {
        stage.innerHTML = '<div class="placeholder">配乐：' + this.music + " · " + this.musicEnergy +
          '<br><button class="ghost" style="margin-top:12px" onclick="App.musicSwap()">▶ 试听当前配乐</button></div>';
        if (meta) meta.textContent = "配乐试听走本地曲库 / 云端 flash，试听不扣秒";
      }
    } catch (e) {
      if (stale()) return;
      stage.innerHTML = '<div class="placeholder">预览失败：' + e + "</div>";
    }
  },

  // ── WP14 · 抽屉 / 弹窗：样片墙 / 文案库 / 收藏 / 邀请 / 团队 / 账单 / 消息 ─
  async showSamples() {
    $("mSamples").classList.add("on");
    const box = $("samplesList");
    box.innerHTML = '<div class="hint">样片加载中…</div>';
    try {
      const r = await wc("GET", "/api/samples");
      const samples = r && r.ok ? r.samples : null;
      if (!samples || !samples.length) { box.innerHTML = '<div class="hint">样片墙暂不可用。</div>'; return; }
      box.innerHTML = "";
      samples.forEach((s) => {
        const d = document.createElement("div");
        d.className = "card hov";
        const img = document.createElement("img");
        img.className = "thumb";
        img.loading = "lazy";
        img.style.borderRadius = "8px";
        // 样片没有静态缩略图，用风格缩略图兜底
        const st = this.styles.find((x) => x.id === s.style_id);
        if (st && st.thumb) { try { img.src = furl(st.thumb); } catch (e) {} }
        img.alt = s.title;
        const nm = document.createElement("div");
        nm.className = "sName";
        nm.textContent = s.title || "";
        const ct = document.createElement("div");
        ct.className = "sCat";
        ct.textContent = (s.industry || "") + (st ? (" · " + st.name) : "");
        const use = document.createElement("button");
        use.className = "ghost";
        use.style.marginTop = "8px";
        use.textContent = "用同款文案";
        use.onclick = () => this.useSample(s);
        d.appendChild(img); d.appendChild(nm); d.appendChild(ct); d.appendChild(use);
        box.appendChild(d);
      });
    } catch (e) { box.innerHTML = '<div class="hint">样片加载失败：' + e + "</div>"; }
  },

  /** 样片墙「用同款文案」：填主题 + 选用该风格 + 载入口播稿。 */
  useSample(s) {
    this.hide("mSamples");
    if (s.style_id) this.applyStyle(s.style_id);
    $("topic").value = s.topic || s.title || "";
    $("title").value = s.title || "";
    $("coverTitle").value = s.cover_title || "";
    $("caption").value = s.caption || "";
    $("hashtags").value = s.hashtags || "";
    const box = $("scenesBox");
    box.innerHTML = "";
    (s.scenes || []).forEach((sc) => this.addScene(sc.text || sc.say || "", sc.layout || ""));
    if (!box.children.length) this.addScene("");
    this.pickMode("graphic");
    this.goto("p2");
    this.toast("已载入样片文案，可微调后生成");
  },

  async showCopyLib() {
    if (await this._proGate()) return;   // 社区版无文案库（服务端能力）→ 引导升级
    $("mCopyLib").classList.add("on");
    this._clPage = 1;
    await this.loadCopyLib(false);
  },
  // Pro 功能闸门：BYOK 社区版弹升级引导，托管版放行。返回 true=已拦截
  async _proGate() {
    if (!(this.byok && this.byok.mode === "byok")) return false;
    try {
      const r = await wc("GET", "/api/byok");  // 刷新态（可能刚升级回托管）
      if (r && r.ok) this.byok = r;
    } catch (e) { /* 忽略 */ }
    if (!(this.byok && this.byok.mode === "byok")) return false;
    $("mUpgrade").classList.add("on");
    return true;
  },
  async loadCopyLib(more) {
    const box = $("copyLibList");
    if (!more) box.innerHTML = '<div class="hint">加载中…</div>';
    const q = ($("clQ") || {}).value || "";
    try {
      const r = await wc("POST", "/api/relay", {
        action: "copy_library",
        args: { q: q, page: this._clPage || 1, size: 20 },
      });
      const data = r && r.ok ? r.data : null;
      const items = data && data.items ? data.items : [];
      if (!more) box.innerHTML = "";
      if (!items.length && !more) { box.innerHTML = '<div class="hint">文案库暂无匹配内容。</div>'; return; }
      items.forEach((it) => {
        const d = document.createElement("div");
        d.className = "itemRow";
        const head = document.createElement("div");
        head.className = "iHead";
        const t = document.createElement("span");
        t.className = "iTitle";
        t.textContent = it.title || "";
        const tag = document.createElement("span");
        tag.className = "chip";
        tag.textContent = (it.industry || "") + (it.kind ? (" · " + it.kind) : "");
        head.appendChild(t); head.appendChild(tag);
        const body = document.createElement("div");
        body.className = "iBody";
        body.textContent = it.text || "";
        const use = document.createElement("button");
        use.className = "ghost";
        use.style.marginTop = "8px";
        use.textContent = "采用到工作台";
        use.onclick = () => this.useCopyLib(it);
        d.appendChild(head); d.appendChild(body); d.appendChild(use);
        box.appendChild(d);
      });
      // 分页
      this._clPage = (data && data.page) || 1;
      this._clTotal = (data && data.total) || 0;
      const shown = ((this._clPage || 1) * 20);
      if (this._clTotal > shown) {
        const moreBtn = document.createElement("button");
        moreBtn.className = "ghost";
        moreBtn.style.margin = "12px auto";
        moreBtn.textContent = "加载更多";
        moreBtn.onclick = () => { this._clPage = (this._clPage || 1) + 1; this.loadCopyLib(true); };
        box.appendChild(moreBtn);
      }
    } catch (e) { box.innerHTML = '<div class="hint">文案库加载失败：' + e + "</div>"; }
  },
  useCopyLib(it) {
    this.hide("mCopyLib");
    $("topic").value = it.title || "";
    $("title").value = it.title || "";
    // 文案库 text 通常是一整段；按句号拆成口播句
    const text = it.text || "";
    const sents = text.split(/[。！？\n]+/).map((x) => x.trim()).filter(Boolean);
    const box = $("scenesBox");
    box.innerHTML = "";
    (sents.length ? sents : [""]).forEach((s) => this.addScene(s, ""));
    wc("POST", "/api/relay", { action: "copy_library_use", args: { id: it.id } }).catch(() => {});
    this.goto("p2");
    this.toast("已采用文案库内容，可微调后生成");
  },

  async showFavorites() {
    $("mFav").classList.add("on");
    const box = $("favList");
    box.innerHTML = '<div class="hint">加载中…</div>';
    try {
      const r = await wc("POST", "/api/relay", { action: "favorites_list", args: { limit: 50 } });
      const data = r && r.ok ? r.data : null;
      const items = data && data.items ? data.items : [];
      if (!items.length) { box.innerHTML = '<div class="empty"><svg class="ic" viewBox="0 0 24 24"><path d="M12 3l2.7 5.5 6 .9-4.3 4.2 1 6-5.4-2.8-5.4 2.8 1-6L3.3 9.4l6-.9z"/></svg>还没有收藏。生成文案后点「收藏」存到这里。</div>'; return; }
      box.innerHTML = "";
      items.forEach((it) => {
        const p = it.payload || {};
        const d = document.createElement("div");
        d.className = "itemRow";
        const head = document.createElement("div");
        head.className = "iHead";
        const t = document.createElement("span");
        t.className = "iTitle";
        t.textContent = p.title || (it.kind === "topic" ? "选题" : "文案");
        const tag = document.createElement("span");
        tag.className = "chip";
        tag.textContent = it.kind === "script" ? "文案" : (it.kind === "topic" ? "选题" : "收藏");
        head.appendChild(t); head.appendChild(tag);
        const body = document.createElement("div");
        body.className = "iBody";
        body.textContent = it.kind === "topic"
          ? ((p.hook || "") + (p.angle ? (" · " + p.angle) : ""))
          : (p.caption || (p.scenes || []).map((s) => s.text || s.say || "").join(" "));
        const use = document.createElement("button");
        use.className = "ghost";
        use.style.marginTop = "8px";
        use.textContent = "采用";
        use.onclick = () => this.useFav(it);
        d.appendChild(head); d.appendChild(body); d.appendChild(use);
        box.appendChild(d);
      });
    } catch (e) { box.innerHTML = '<div class="hint">收藏加载失败：' + e + "</div>"; }
  },
  useFav(it) {
    this.hide("mFav");
    const p = it.payload || {};
    if (it.kind === "topic") {
      $("topic").value = p.title || "";
      if (p.cover_text) $("coverTitle").value = p.cover_text;
      this.goto("p2");
      this.aiScript(1);
      return;
    }
    $("title").value = p.title || "";
    $("caption").value = p.caption || "";
    $("hashtags").value = p.hashtags || "";
    if (p.cover_title) $("coverTitle").value = p.cover_title;
    const box = $("scenesBox");
    box.innerHTML = "";
    (p.scenes || []).forEach((s) => this.addScene(s.text || s.say || "", s.layout || ""));
    if (!box.children.length) this.addScene("");
    this.goto("p2");
    this.toast("已采用收藏文案");
  },

  // ── 邀请有礼（界面不出现「提现」「佣金」字样，R：老板 12-06 定版）──
  async showReferral() {
    if (await this._proGate()) return;   // 社区版无邀请体系（服务端能力）→ 引导升级
    $("mReferral").classList.add("on");
    try {
      const r = await wc("POST", "/api/relay", { action: "referral", args: {} });
      const d = r && r.ok ? r.data : null;
      if (!d) { this.toast((r && r.msg) || "邀请信息加载失败", true); return; }
      this.referral = d;
      $("refSignup").textContent = d.signup_bonus != null ? d.signup_bonus : 60;
      $("refReward").textContent = d.reward_seconds != null ? d.reward_seconds : 60;
      $("refPendingN").textContent = d.invited_pending || 0;
      $("refSuccessN").textContent = d.invited_success || 0;
      $("refPendSec").textContent = d.pending_seconds || 0;
      $("refEarnSec").textContent = d.earned_seconds || 0;
      $("refCode").value = d.code || "";
      $("refShare").textContent = d.share_text || "";
    } catch (e) { this.toast("邀请信息加载失败：" + e, true); }
  },
  copyRefCode() {
    const code = ($("refCode") || {}).value || "";
    if (!code) return;
    this.copyText(code);
  },
  copyRefShare() {
    const txt = ($("refShare") || {}).value || $("refShare").textContent || "";
    if (!txt) return;
    this.copyText(txt);
  },

  // ── 团队（WP13 未做，占位抽屉）──
  showTeam() { $("mTeam").classList.add("on"); },

  // ── 积分账单（WP10）──
  showBilling() {
    $("mBilling").classList.add("on");
    this.billPage = 1;
    this.loadBilling(false);
  },
  async loadBilling(more) {
    const box = $("billList");
    if (!more) { box.innerHTML = '<div class="hint">加载中…</div>'; this.billPage = 1; }
    try {
      const r = await wc("POST", "/api/relay", { action: "billing", args: { page: this.billPage, size: 20 } });
      const data = r && r.ok ? r.data : null;
      const items = data && data.items ? data.items : [];
      if (!more) box.innerHTML = "";
      if (!items.length && !more) { box.innerHTML = '<div class="empty"><svg class="ic" viewBox="0 0 24 24"><path d="M6 2h12v20l-3-2-3 2-3-2-3 2z"/><path d="M9 8h6M9 12h6"/></svg>还没有账单记录。生成第一条成片后会出现在这里。</div>'; return; }
      items.forEach((it) => {
        const d = document.createElement("div");
        d.className = "itemRow";
        const head = document.createElement("div");
        head.className = "iHead";
        const delta = Number(it.delta) || 0;
        const dl = document.createElement("span");
        dl.className = delta >= 0 ? "deltaPos" : "deltaNeg";
        dl.textContent = (delta >= 0 ? "+" : "") + delta + " 秒";
        const reason = document.createElement("span");
        reason.className = "iTitle";
        reason.style.marginLeft = "8px";
        reason.textContent = it.reason || "";
        const tm = document.createElement("span");
        tm.className = "iTime";
        tm.textContent = (it.ts || "").slice(0, 16).replace("T", " ");
        head.appendChild(dl); head.appendChild(reason); head.appendChild(tm);
        const body = document.createElement("div");
        body.className = "iBody";
        body.textContent = "余额 " + (it.balance_after != null ? it.balance_after : "—") + " 秒";
        d.appendChild(head); d.appendChild(body);
        box.appendChild(d);
      });
      this.billTotal = (data && data.total) || 0;
      const shown = this.billPage * 20;
      const moreBtn = $("btnBillMore");
      if (moreBtn) moreBtn.style.display = this.billTotal > shown ? "inline-flex" : "none";
    } catch (e) { box.innerHTML = '<div class="hint">账单加载失败：' + e + "</div>"; }
    this.billPage += 1;
  },
  async exportBilling() {
    try {
      const r = await wc("POST", "/api/relay", { action: "billing_csv", args: { page: 1, size: 200 } });
      const csv = r && r.ok ? r.data : "";
      if (!csv) { this.toast("导出失败：没有账单数据", true); return; }
      const blob = new Blob(["\uFEFF" + csv], { type: "text/csv;charset=utf-8" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = "微客AI-积分账单.csv";
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 2000);
      this.toast("账单 CSV 已导出");
    } catch (e) { this.toast("导出失败：" + e, true); }
  },

  // ── 消息中心（WP11）──
  async showNotifications() {
    $("mNotif").classList.add("on");
    const box = $("notifList");
    box.innerHTML = '<div class="hint">加载中…</div>';
    try {
      const r = await wc("POST", "/api/relay", { action: "notifications", args: { unread: false, limit: 50 } });
      const data = r && r.ok ? r.data : null;
      const items = data && data.items ? data.items : [];
      this.notifCache = items;
      if (!items.length) { box.innerHTML = '<div class="empty"><svg class="ic" viewBox="0 0 24 24"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.7 21a2 2 0 0 1-3.4 0"/></svg>暂无消息。充值到账、生成失败退还等通知会出现在这里。</div>'; this.refreshNotifBadge(); return; }
      box.innerHTML = "";
      items.forEach((n) => {
        const d = document.createElement("div");
        d.className = "itemRow" + (n.read ? "" : " unread");
        const head = document.createElement("div");
        head.className = "iHead";
        const t = document.createElement("span");
        t.className = "iTitle";
        t.textContent = n.title || "";
        const tm = document.createElement("span");
        tm.className = "iTime";
        tm.textContent = (n.created_at || "").slice(0, 16).replace("T", " ");
        head.appendChild(t); head.appendChild(tm);
        const body = document.createElement("div");
        body.className = "iBody";
        body.textContent = n.body || "";
        d.appendChild(head); d.appendChild(body);
        if (!n.read) {
          d.style.cursor = "pointer";
          d.onclick = () => this._markRead([n.id]);
        }
        box.appendChild(d);
      });
      this.refreshNotifBadge();
    } catch (e) { box.innerHTML = '<div class="hint">消息加载失败：' + e + "</div>"; }
  },
  async _markRead(ids) {
    if (!ids || !ids.length) return;
    try { await wc("POST", "/api/relay", { action: "notifications_read", args: { ids: ids } }); } catch (e) {}
    this.showNotifications();
  },
  async readAllNotif() {
    try { await wc("POST", "/api/relay", { action: "notifications_read_all", args: {} }); } catch (e) {}
    this.showNotifications();
    this.toast("已全部标记已读");
  },
  async refreshNotifBadge() {
    try {
      const r = await wc("POST", "/api/relay", { action: "notifications", args: { unread: true, limit: 1 } });
      const data = r && r.ok ? r.data : null;
      const n = data && data.unread_count ? data.unread_count : 0;
      const badge = $("notifBadge");
      if (badge) {
        badge.textContent = n > 99 ? "99+" : n;
        badge.style.display = n > 0 ? "inline-block" : "none";
      }
    } catch (e) { /* 角标失败不影响使用 */ }
  },

  // ── 抖音链接提取（WP9，douyin.com 白名单，失败不编造）──
  showExtract() { $("extractErr").style.display = "none"; $("extractUrl").value = ""; $("mExtract").classList.add("on"); },
  async runExtract() {
    const url = ($("extractUrl") || {}).value.trim();
    if (!url) { $("extractErr").textContent = "请粘贴抖音作品链接"; $("extractErr").style.display = "block"; return; }
    const btn = $("btnExtract"); if (btn) btn.disabled = true;
    $("extractErr").style.display = "none";
    try {
      const r = await wc("POST", "/api/relay", { action: "extract", args: { url: url } });
      const data = r && r.ok ? r.data : null;
      const text = data && (data.text || data.caption || data.content);
      if (!text) {
        $("extractErr").textContent = (data && data.msg) || "未能提取，请直接粘贴文案";
        $("extractErr").style.display = "block";
        return;
      }
      this.hide("mExtract");
      // 填进口播稿（按句拆）
      const sents = String(text).split(/[。！？\n]+/).map((x) => x.trim()).filter(Boolean);
      const box = $("scenesBox");
      box.innerHTML = "";
      (sents.length ? sents : [String(text)]).forEach((s) => this.addScene(s, ""));
      this.goto("p2");
      this.toast("已提取文案，请改写后使用（不要直接搬运）");
    } catch (e) {
      $("extractErr").textContent = "未能提取，请直接粘贴文案";
      $("extractErr").style.display = "block";
    } finally { if (btn) btn.disabled = false; }
  },

  // ── 批量生成（WP4 基础设施：/api/batch → 串行队列 → ZIP）──
  showBatch() {
    $("mBatch").classList.add("on");
    $("batchList").innerHTML = "";
    $("batchHint").textContent = "";
    if (!this.modePicked) this.pickMode("graphic");
  },
  async runBatch() {
    const raw = ($("batchTopics") || {}).value || "";
    const topics = raw.split(/\n+/).map((x) => x.trim()).filter(Boolean).slice(0, 20);
    if (!topics.length) { $("batchHint").textContent = "请先填至少一个主题"; return; }
    if (this.busy) { $("batchHint").textContent = "当前有单条任务在跑，请先等它完成"; return; }
    const btn = $("btnBatchGo"); if (btn) btn.disabled = true;
    $("batchHint").textContent = "正在为每个主题生成文案并加入队列…";
    const list = $("batchList");
    list.innerHTML = "";
    // 逐条：生成文案 → 组 job → 提交批量
    const jobs = [];
    const rows = [];
    for (const tp of topics) {
      const row = document.createElement("div");
      row.className = "batchRow";
      const nm = document.createElement("span");
      nm.textContent = tp;
      const stt = document.createElement("span");
      stt.className = "bStat";
      stt.textContent = "排队中";
      row.appendChild(nm); row.appendChild(stt);
      list.appendChild(row);
      rows.push({ topic: tp, row: row, st: stt });
      jobs.push({ topic: tp });
    }
    try {
      // 先为每个主题生成文案（mock 下秒回；真实下走 DeepSeek）
      for (let i = 0; i < jobs.length; i++) {
        rows[i].st.textContent = "生成文案中…";
        const r = await wc("POST", "/api/script", {
          topic: jobs[i].topic, video_type: this.type, duration_key: this.dur,
          sentences: DUR_SENTENCES[this.dur] || 7,
        });
        if (!r || !r.ok) { rows[i].st.textContent = "文案失败"; rows[i].row.classList.add("err"); continue; }
        jobs[i].scenes = r.scenes || [];
        jobs[i].title = r.title || jobs[i].topic;
        jobs[i].cover_title = r.cover_title || "";
        jobs[i].caption = r.caption || "";
        jobs[i].hashtags = r.hashtags || "";
      }
      const ok = jobs.filter((j) => j.scenes && j.scenes.length);
      if (!ok.length) { $("batchHint").textContent = "全部主题文案生成失败"; return; }
      // 组装 batch 参数：沿用当前模式/风格/参数
      const base = this.buildParams();
      const batchJobs = ok.map((j) => Object.assign({}, base, {
        topic: j.topic, scenes: j.scenes, title: j.title,
        cover_title: j.cover_title, caption: j.caption, hashtags: j.hashtags,
      }));
      $("batchHint").textContent = "提交批量队列（" + batchJobs.length + " 条）…";
      const br = await wc("POST", "/api/batch", { name: "批量-" + Date.now(), jobs: batchJobs });
      if (!br || !br.ok) { $("batchHint").textContent = (br && br.msg) || "批量提交失败"; return; }
      const bid = br.batch_id;
      $("batchHint").textContent = "队列已提交，逐条出片中…";
      await this._pollBatch(bid, rows, ok);
    } catch (e) {
      $("batchHint").textContent = "批量失败：" + e;
    } finally { if (btn) btn.disabled = false; }
  },
  async _pollBatch(bid, rows, jobs) {
    let done = 0, tries = 0;
    const timer = setInterval(async () => {
      tries++;
      const s = await wc("GET", "/api/batch/status/" + encodeURIComponent(bid));
      if (!s || !s.ok) {
        if (tries > 200) { clearInterval(timer); $("batchHint").textContent = "批量状态查询失败"; }
        return;
      }
      const items = s.items || [];
      items.forEach((it, i) => {
        if (!rows[i]) return;
        const state = it.state || it.status || "";
        rows[i].st.textContent = state === "done" ? "完成 ✅" : (state === "error" || state === "failed" ? "失败" : (state || "处理中"));
        rows[i].row.classList.toggle("done", state === "done");
        rows[i].row.classList.toggle("run", state === "running" || state === "pending");
        rows[i].row.classList.toggle("err", state === "error" || state === "failed");
      });
      done = items.filter((it) => (it.state || it.status) === "done").length;
      $("batchHint").textContent = "已完成 " + done + " / " + jobs.length;
      const allDone = items.length && items.every((it) => { const st = it.state || it.status; return st === "done" || st === "error" || st === "failed"; });
      if (allDone || tries > 600) {
        clearInterval(timer);
        // 打包下载
        try {
          const z = await wc("POST", "/api/batch/zip", { batch_id: bid });
          if (z && z.ok && z.zip) {
            $("batchHint").textContent = "全部完成，已打包。点「打开目录」查看";
            this.outDir = z.zip;
            invoke("reveal_path", { path: z.zip }).catch(() => {});
          } else {
            $("batchHint").textContent = "出片完成（打包失败，可在输出目录查看）";
          }
        } catch (e) { $("batchHint").textContent = "出片完成（打包失败）"; }
      }
    }, 2000);
  },

  // ── WP14 · 新手 3 步引导（记住到 settings，可关闭）──
  _GUIDE: [
    { title: "欢迎来到微客AI工作台", body: "三步出一条成片：定位选题 → 选模式风格写文案 → 生成。右侧预览栏实时出图、不扣费。" },
    { title: "选模式与风格", body: "五种模式：纯图文 / 数字人 / 画中画 / 实景混剪 / 播客。选好后再挑一个视觉风格，右侧立刻看到效果。" },
    { title: "生成与交付", body: "点「开始生成」出片，完成后一键复制文案、打开目录、导出发布包。随时看账单和消息。" },
  ],
  maybeShowGuide() {
    // 已在 settings 里关掉就不再弹
    if (this.settings && this.settings.guide_done === "1") return;
    this.guideStep = 0;
    this._renderGuide();
    $("guideOv").classList.add("on");
  },
  _renderGuide() {
    const g = this._GUIDE[this.guideStep] || this._GUIDE[0];
    $("guideTitle").textContent = g.title;
    $("guideBody").textContent = g.body;
    $("guideStep").textContent = (this.guideStep + 1) + " / " + this._GUIDE.length;
  },
  guideNext() {
    this.guideStep++;
    if (this.guideStep >= this._GUIDE.length) return this.guideSkip();
    this._renderGuide();
  },
  guideSkip() {
    $("guideOv").classList.remove("on");
    this.saveSettings({ guide_done: "1" });
  },

  /** 退出前清理轮询/订单监听，由 Rust on_window_event 负责停 worker。 */
  cleanup() {
    clearInterval(this.polling);
    for (const id of Array.from(this.orderWatch)) {
      // 各 watchOrder 自建 timer，随窗口销毁自然结束；此处仅清空登记。
      this.orderWatch.delete(id);
    }
    if (this.recOn) this.recStop();
  },
};

window.App = App;
window.addEventListener("DOMContentLoaded", () => { App.init(); });
window.addEventListener("beforeunload", (e) => {
  // 生成中关窗 = 任务被杀、_work 残留、云端任务孤儿，必须二次确认
  if (App.busy) {
    e.preventDefault();
    e.returnValue = "正在生成视频，关闭会中断本次任务。确定关闭？";
    return e.returnValue;
  }
  App.cleanup();
});
