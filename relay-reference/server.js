// 微客AI 工作台 · 自建中转参考实现（协议演示，非生产）
// ============================================================
// AGPL-3.0。实现客户端（app/relay_client.py）托管态所需的最小端点集，
// 零第三方依赖（仅 Node 内置模块 + JSON 文件存储），docker-compose 一键起。
//
// 密钥纪律：DeepSeek/DashScope key 只从环境变量读取，绝不落盘、绝不进日志。
//
// 已实现（覆盖 BYOK 之外的托管主链路）：
//   POST /api/device/register     设备注册（幂等，返回体验余额）
//   GET  /api/balance             余额 {credits}
//   GET  /api/pricing             价目 {unit, plans, graphic_rate, features}
//   POST /api/script              AI 文案（转发 DeepSeek，注入短视频编导约束）
//   POST /api/tts                 云端配音（转发 DashScope SpeechSynthesizer）
//   POST /api/charge_video        纯图文按秒记账（服务端 max(1, ceil(secs*0.2))）
//   POST /api/credits/freeze      预扣冻结
//   POST /api/credits/settle      按成片真实时长结算（多退少不补）
//   POST /api/credits/unfreeze    失败解冻
//   POST /api/redeem              卡密兑换（JSON 卡池）
//   GET  /api/order/:id           订单查询（示例直接置 paid）
// 未实现（留给生产扩展）：账号体系/短信、克隆音色、ASR/审片、文案库、收藏、
//   邀请、账单导出、团队钱包、热更清单、幂等重放、限流。生产请自建或接托管。
//
// 鉴权：注册返回 device_token，之后所有计费请求带 X-Device-Token 头。
const http = require("http");
const fs = require("fs");
const path = require("path");
const crypto = require("crypto");

const PORT = Number(process.env.PORT || 8787);
const DATA_DIR = process.env.DATA_DIR || path.join(__dirname, "data");
const DEEPSEEK_KEY = process.env.DEEPSEEK_KEY || "";
const DASHSCOPE_KEY = process.env.DASHSCOPE_KEY || "";
const DEEPSEEK_URL = process.env.DEEPSEEK_URL || "https://api.deepseek.com/chat/completions";
const DASHSCOPE_TTS_URL =
  process.env.DASHSCOPE_TTS_URL ||
  "https://dashscope.aliyuncs.com/api/v1/services/audio/tts/SpeechSynthesizer";
const GRAPHIC_RATE = 0.2;
const TTS_PRESET_VOICES = {
  "亲切女声": "longanhuan_v3.1", "温暖女声": "longanlingxin_v3.1",
  "活泼女声": "longanfengyue_v3.1", "沉稳男声": "xunanchuan_v3.1",
};

fs.mkdirSync(DATA_DIR, { recursive: true });
const DB_FILE = path.join(DATA_DIR, "db.json");
function db() {
  try { return JSON.parse(fs.readFileSync(DB_FILE, "utf-8")); }
  catch { return { devices: {}, cards: { "WELCOME-60": 60 } }; }
}
function save(d) {
  const tmp = DB_FILE + ".tmp";
  fs.writeFileSync(tmp, JSON.stringify(d, null, 2));
  fs.renameSync(tmp, DB_FILE);
}
const now = () => new Date().toISOString().replace("T", " ").slice(0, 19);

function json(res, code, body) {
  const raw = JSON.stringify(body);
  res.writeHead(code, { "Content-Type": "application/json; charset=utf-8" });
  res.end(raw);
}
function readBody(req, limit = 26214400) {
  return new Promise((resolve, reject) => {
    let n = 0; const chunks = [];
    req.on("data", (c) => { n += c.length; if (n > limit) reject(new Error("body_too_large")); else chunks.push(c); });
    req.on("end", () => resolve(Buffer.concat(chunks).toString("utf-8")));
    req.on("error", reject);
  });
}
function auth(req, d) {
  const tok = req.headers["x-device-token"] || "";
  const dev = d.tokens && d.tokens[tok];
  return dev ? dev.device_id : null;
}

// ── AI 文案：复刻客户端预期协议（scenes/layout/五平台文案由客户端引擎消化）──
function buildScriptPrompt(topic, sentences, videoType, durationKey, persona) {
  const HOOKS = {
    "知识口播": "先给结论再给理由，第一句就要有信息量",
    "带货种草": "痛点反问开场，第二句立即给解决方案",
    "门店日常": "一句话带出一个真实场景，用细节打动人",
    "促销播报": "数字和利益点前置，第一句就报出折扣或价格",
    "品牌宣言": "一句立场贯穿全片，语气沉稳有力",
    "动态PPT": "结论先行，一页一个要点，条理清楚",
    "纸片故事": "像贴便签一样开场，轻松亲切",
  };
  const hook = HOOKS[videoType] || HOOKS["知识口播"];
  let sys = "你是短视频编导。根据主题写口播分镜脚本，输出严格 JSON："
    + '{"title":"短视频标题(不超过20字)","cover_title":"封面大字(不超过10字)",'
    + '"caption":"可直接复制的发布文案","hashtags":"#话题1 #话题2 #话题3",'
    + '"scenes":[{"text":"第N句台词","layout":"hero|comparison|flow|stat"}]}'
    + `。共 ${sentences} 句，每句 12~20 字，口语化、有钩子。视频类型=${videoType}（${hook}），`
    + `时长档=${durationKey}。layout 按内容选：观点用 hero，对比用 comparison，`
    + `步骤用 flow，数字价格用 stat。hashtags 给 3~5 个。只输出 JSON，不要解释。`;
  if (persona) sys += ` 人设要求：${persona}——语气、用词与视角必须体现该人设。`;
  return sys;
}

async function callUpstream(url, key, payload, timeoutMs = 60000) {
  const ac = new AbortController();
  const timer = setTimeout(() => ac.abort(), timeoutMs);
  try {
    const r = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: "Bearer " + key },
      body: JSON.stringify(payload),
      signal: ac.signal,
    });
    const text = await r.text();
    let data; try { data = JSON.parse(text); } catch { data = {}; }
    return { ok: r.ok, status: r.status, data };
  } finally { clearTimeout(timer); }
}

const server = http.createServer(async (req, res) => {
  const u = new URL(req.url, "http://x");
  const p = u.pathname.replace(/\/+$/, "") || "/";
  let body = {};
  if (["POST", "PATCH", "PUT"].includes(req.method)) {
    try { body = JSON.parse((await readBody(req)) || "{}"); } catch { return json(res, 400, { error: "bad_json" }); }
  }
  let d = db();

  // ── 设备注册（幂等）──
  if (p === "/api/device/register" && req.method === "POST") {
    const id = String(body.device_id || "").slice(0, 64) || "dev-" + crypto.randomBytes(4).toString("hex");
    if (!d.devices[id]) d.devices[id] = { device_id: id, credits: 60, created_at: now() }; // 体验金 60 秒
    if (!d.tokens) d.tokens = {};
    const tok = d.devices[id].token || crypto.randomBytes(16).toString("hex");
    d.devices[id].token = tok;
    d.tokens[tok] = { device_id: id };
    save(d);
    return json(res, 200, { device_token: tok, credits: d.devices[id].credits });
  }

  const dev = auth(req, d);
  if (p !== "/api/pricing" && !dev) return json(res, 401, { error: "bad_device_token" });
  const rec = dev ? d.devices[dev] : null;

  if (p === "/api/balance" && req.method === "GET")
    return json(res, 200, { credits: rec.credits, available: rec.credits, frozen: 0 });

  if (p === "/api/pricing" && req.method === "GET")
    return json(res, 200, {
      unit: "秒", graphic_rate: GRAPHIC_RATE,
      plans: { p10: { seconds: 10, amount: 3 }, p50: { seconds: 50, amount: 15 }, p100: { seconds: 100, amount: 29 } },
      voice_enroll_cost: 5, voice_max_per_device: 5,
      features: { cloud_tts: !!DASHSCOPE_KEY, voice_clone: false },
      capabilities: {},
    });

  // ── AI 文案（转发 DeepSeek；客户端 BYOK 态不走这里）──
  if (p === "/api/script" && req.method === "POST") {
    if (!DEEPSEEK_KEY) return json(res, 503, { error: "not_configured", msg: "服务端未配置 DEEPSEEK_KEY" });
    const topic = String(body.topic || "").trim().slice(0, 200);
    if (!topic) return json(res, 400, { error: "bad_topic" });
    const sentences = Math.min(Math.max(Number(body.sentences || 7), 3), 20);
    const vt = String(body.video_type || "知识口播").slice(0, 20);
    const dk = String(body.duration_key || "30秒").slice(0, 8);
    const sys = buildScriptPrompt(topic, sentences, vt, dk, String(body.persona || "").slice(0, 500));
    const r = await callUpstream(DEEPSEEK_URL, DEEPSEEK_KEY, {
      model: process.env.DEEPSEEK_MODEL || "deepseek-chat",
      messages: [{ role: "system", content: sys }, { role: "user", content: "主题：" + topic }],
      response_format: { type: "json_object" }, temperature: 0.9, max_tokens: 2000,
    });
    if (!r.ok) return json(res, 502, { error: "llm_error", detail: String(r.status) });
    let out; try { out = JSON.parse(r.data.choices[0].message.content); } catch { return json(res, 502, { error: "llm_bad_shape" }); }
    const ALLOWED = new Set(["hero", "comparison", "flow", "stat"]);
    return json(res, 200, {
      title: String(out.title || topic).slice(0, 40),
      cover_title: String(out.cover_title || "").slice(0, 16),
      caption: String(out.caption || "").slice(0, 500),
      hashtags: String(out.hashtags || "").slice(0, 200),
      scenes: (out.scenes || []).slice(0, 20).map((s) => ({
        text: String(s.text || "").slice(0, 120),
        layout: ALLOWED.has(s.layout) ? s.layout : "",
      })),
    });
  }

  // ── 云端配音（转发 DashScope；WAV 24kHz）──
  if (p === "/api/tts" && req.method === "POST") {
    if (!DASHSCOPE_KEY) return json(res, 503, { error: "not_configured", msg: "服务端未配置 DASHSCOPE_KEY" });
    const text = String(body.text || "").trim();
    if (!text) return json(res, 400, { error: "text_required" });
    if (text.length > 300) return json(res, 400, { error: "text_too_long", max: 300 });
    const voice = TTS_PRESET_VOICES[body.voice] || String(body.voice || "亲切女声");
    const r = await callUpstream(DASHSCOPE_TTS_URL, DASHSCOPE_KEY, {
      model: "qwen-audio-3.1-tts-flash",
      input: { text, voice },
      parameters: { format: "wav", sample_rate: 24000 },
    });
    const url = r.data && r.data.output && r.data.output.audio && r.data.output.audio.url;
    if (!r.ok || !url) return json(res, 502, { error: "synth_failed" });
    return json(res, 200, { audio_url: url, voice });
  }

  // ── 计费：纯图文按秒（服务端 0.2 倍）──
  if (p === "/api/charge_video" && req.method === "POST") {
    const secs = Math.max(0, Number(body.seconds || 0));
    const charged = Math.max(1, Math.ceil(secs * GRAPHIC_RATE));
    if (rec.credits < charged) return json(res, 402, { error: "insufficient_credits", need: charged, have: rec.credits });
    rec.credits -= charged; save(d);
    return json(res, 200, { charged, balance: rec.credits });
  }

  // ── 预扣冻结 / 结算 / 解冻 ──
  if (p === "/api/credits/freeze" && req.method === "POST") {
    const secs = Math.max(0, Number(body.seconds || 0));
    const cost = Math.max(1, Math.ceil(secs * GRAPHIC_RATE));
    if (rec.credits < cost) return json(res, 402, { error: "insufficient_credits", need: cost, have: rec.credits });
    const freeze_id = "f" + crypto.randomBytes(6).toString("hex");
    rec.credits -= cost;
    (d.frozen = d.frozen || {})[freeze_id] = { device_id: dev, amount: cost, created_at: now() };
    save(d);
    return json(res, 200, { freeze_id, cost, available: rec.credits, frozen: cost });
  }
  if (p === "/api/credits/settle" && req.method === "POST") {
    const f = (d.frozen || {})[String(body.freeze_id || "")];
    if (!f || f.device_id !== dev) return json(res, 404, { error: "freeze_not_found" });
    const real = Math.max(1, Math.ceil(Number(body.seconds || 0) * GRAPHIC_RATE));
    const charged = Math.min(f.amount, real);
    const refund = f.amount - charged;
    rec.credits += refund; delete d.frozen[f.freeze_id || body.freeze_id]; save(d);
    return json(res, 200, { charged, refunded: refund, balance: rec.credits, frozen: 0 });
  }
  if (p === "/api/credits/unfreeze" && req.method === "POST") {
    const fid = String(body.freeze_id || "");
    const f = (d.frozen || {})[fid];
    if (!f || f.device_id !== dev) return json(res, 404, { error: "freeze_not_found" });
    rec.credits += f.amount; delete d.frozen[fid]; save(d);
    return json(res, 200, { balance: rec.credits });
  }

  // ── 卡密兑换（JSON 卡池：卡号→秒数）──
  if (p === "/api/redeem" && req.method === "POST") {
    const code = String(body.code || "").trim();
    const val = (d.cards || {})[code];
    if (val == null) return json(res, 404, { error: "card_not_found" });
    delete d.cards[code]; rec.credits += val; save(d);
    return json(res, 200, { added: val, balance: rec.credits });
  }

  // ── 订单查询（示例实现：下单即成功，接入真实支付前勿用于收费）──
  const mOrder = p.match(/^\/api\/order\/([A-Za-z0-9-]+)$/);
  if (mOrder && req.method === "GET")
    return json(res, 200, { order_id: mOrder[1], status: "paid", seconds: 0, amount: 0 });

  return json(res, 404, { error: "not_found" });
});

server.listen(PORT, "127.0.0.1", () => {
  console.log(`[relay-reference] listening http://127.0.0.1:${PORT}`);
  console.log(`  DEEPSEEK_KEY: ${DEEPSEEK_KEY ? "configured" : "missing"} | DASHSCOPE_KEY: ${DASHSCOPE_KEY ? "configured" : "missing"}`);
});
