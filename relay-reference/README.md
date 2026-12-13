# 微客AI 工作台 · 自建中转参考实现（协议演示，非生产）

用**零第三方依赖**的 Node 单文件（`server.js`）复刻托管态中转服务的最小协议面，
让开源版客户端（`app/relay_client.py`，`RELAY_BASE` 默认 `http://127.0.0.1:8787`）
在完全自建的后端上跑通「注册 → 余额 → AI 文案 → 云端配音 → 按秒记账 → 结算/解冻」全链路。

> ⚠️ **这是参考实现，不是生产代码**：JSON 文件存储、无账号体系、无限流、
> 订单接口示例固定返回 `paid`。接真实用户收费前请换数据库、加鉴权限流、接真实支付。

## 已实现端点

| 端点 | 方法 | 说明 |
|---|---|---|
| `/api/device/register` | POST | 设备注册（幂等），返回 `device_token` + 体验余额（60 秒） |
| `/api/balance` | GET | 余额 `{credits, available, frozen}` |
| `/api/pricing` | GET | 价目 `{unit, graphic_rate, plans, features}`（无需鉴权） |
| `/api/script` | POST | AI 文案：注入短视频编导约束后转发 DeepSeek，返回 `title/cover_title/caption/hashtags/scenes[].layout` |
| `/api/tts` | POST | 云端配音：转发 DashScope `SpeechSynthesizer`，返回 `audio_url`（WAV 24kHz） |
| `/api/charge_video` | POST | 纯图文按秒记账，服务端算价 `max(1, ceil(secs*0.2))` |
| `/api/credits/freeze` | POST | 预扣冻结（失败保护） |
| `/api/credits/settle` | POST | 按成片真实时长结算，多退少不补 |
| `/api/credits/unfreeze` | POST | 生成失败解冻 |
| `/api/redeem` | POST | 卡密兑换（JSON 卡池，自带一张 `WELCOME-60`） |
| `/api/order/:id` | GET | 订单查询（示例固定 `paid`，勿直接用于收费） |

计费端点均要求请求头 `X-Device-Token`（注册时下发）。

**未实现**（生产自行扩展）：账号体系/短信、克隆音色、ASR 审片、文案库/收藏、
邀请返利、账单导出、团队钱包、热更清单（`/api/version`）、幂等重放、限流。

## 三步跑起来

```bash
# 1. 配置密钥（只进环境变量，绝不落盘、绝不进日志）
cp .env.example .env     # 填入你的 DEEPSEEK_KEY / DASHSCOPE_KEY

# 2. 启动
docker compose up -d     # 或：node server.js

# 3. 验证
curl http://127.0.0.1:8787/api/pricing
```

客户端指向它：工作台「设置 → AI 服务模式」留空密钥即走托管态；
或环境变量 `WK_RELAY_BASE=http://127.0.0.1:8787`。

## 协议要点（与 `app/relay_client.py` 对齐）

- **文案协议**：客户端预期 `{title, cover_title, caption, hashtags, scenes:[{text, layout}]}`；
  `layout ∈ {hero, comparison, flow, stat}` 由客户端引擎选版式，服务端只做推荐。
- **配音协议**：请求 `{text, voice}`，`voice` 是中文预设名（亲切女声/温暖女声/活泼女声/沉稳男声），
  参考实现内置映射到 DashScope 音色 ID；响应 `{audio_url}` 客户端自行下载。
- **计费协议**：双档同币种=秒。纯图文按 `0.2x` 服务端计价（客户端只报秒数）；
  数字人/画中画走 freeze→settle/unfreeze（1:1），结算按成片真实时长，多退少不补。
- **密钥纪律**：`DEEPSEEK_KEY`/`DASHSCOPE_KEY` 只从环境变量读取，不落盘不进日志——
  与客户端「零密钥」红线同源，BYOK 用户的 key 存在用户本机 `byok.json`，同样不经本服务。

## 目录

```
relay-reference/
├─ server.js          # 全部逻辑（单文件，~250 行）
├─ docker-compose.yml
├─ .env.example
└─ data/db.json       # 运行时生成（已 gitignore），设备/余额/冻结/卡池
```
