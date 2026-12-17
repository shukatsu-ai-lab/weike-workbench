# 微客AI · 自媒体全能工作台（开源版）

> 一句话生成可发布的短视频：AI 文案 → 配音 → 渲染 → 字幕/封面/质检，全流程桌面端完成。

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-green.svg)](app/requirements.txt)
[![Tauri 2](https://img.shields.io/badge/Tauri-2-orange.svg)](desktop/src-tauri)

**官网 / 下载 / 商业授权**

- 🌐 官网：<https://zmtgo.cn/zmtgo/>
- ⬇️ Windows 安装包（开箱即用，注册送体验秒数）：<https://zmtgo.cn/zmtgo/download.html>
- 📦 开源版 Release：<https://github.com/shukatsu-ai-lab/weike-workbench/releases>
- 🤝 商业授权（闭源 / 白标 / SaaS）：[提 Issue 咨询](https://github.com/shukatsu-ai-lab/weike-workbench/issues/new?title=%E5%95%86%E4%B8%9A%E6%8E%88%E6%9D%83%E5%92%A8%E8%AF%A2)
- 🤖 MCP Server（让 Claude / Cursor / WorkBuddy 直接调用出片）：[mcp/README.md](mcp/README.md)

![界面与成片效果](docs/screenshots.png)

▶ **[25 秒实机 demo](docs/demo.mp4)** —— 手写 7 句脚本 + Kokoro 本地配音 + 励志配乐，纯图文模式 0.2x 计量，全程离线出片。

## 这是什么

自媒体内容生产工具：给它一个主题，它产出一条**可直接发布**的竖版/横版短视频 + 封面 + 发布文案。

- **AI 文案**：接入 DeepSeek，按短视频编导方法论出分镜脚本（含钩子开场、五平台发布文案、话题标签）
- **配音**：本机 Kokoro 离线语音（64 音色，零网络零费用），或 DashScope 云端音色（BYOK）
- **渲染引擎**：Skia 静帧合成 + Ken Burns 动势 + xfade 转场 + 动效版式（数字滚轮/打字机/撒花/盖章）+ 动效音效轨（纯合成、零版权风险）
- **字幕**：ASS 精确对齐配音起止，双语字号自适应，多音字纠偏（念对音、字幕不错字）
- **质检**：成片自动过三指标 QC（亮度/内容/字幕位置），不过闸自动返工
- **四种出片模式**（开源版）：纯图文 0.2x 计量 / 实景混剪 / 数字人 / 画中画

完整商业版（官网下载）另含：播客、讲义课件、21 种风格、克隆音色、批量 20 条、行业文案库、团队共享钱包、AIGC 合规标识、卡密充值等。

## 三分钟跑通

```bash
# 1. 环境：Windows + Python 3.10+ + ffmpeg（在 PATH 或设 FFMPEG_HOME）
# 2. 安装依赖
cd app
pip install -r requirements.txt        # skia-python / numpy / jieba 等
# 3. 起本地服务
python worker_server.py                # 打印 WORKER_READY {port, token}
# 4. 桌面壳（可选，推荐）
cd ../desktop/src-tauri
cargo build --release                  # Rust + Tauri 2，产物 WeikeWorkbench.exe
```

首次使用在 **设置 → AI 服务模式** 里：

- **社区版 · 自带密钥（默认推荐）**：填入你的 [DeepSeek](https://platform.deepseek.com) API key（文案必需）；选填 [DashScope](https://bailian.console.aliyun.com) key（云端配音）。key 只存本机 `byok.json`，不经过任何第三方服务器。不填 DashScope 时配音自动走本机 Kokoro（完全离线）。
- **托管模式（可选）**：自建中转服务。仓库附带 [relay-reference/](relay-reference/)——零依赖 Node 参考实现（docker-compose 一键起），覆盖注册/余额/文案/配音/冻结结算全套协议，见 [relay-reference/README.md](relay-reference/README.md)。
- **官方托管版**：直接用官网安装包，手机号登录，秒数余额跟账号走，无需配置任何密钥。

**纯离线出片**：不填任何 key 也能用 —— 自己写文案 + Kokoro 本地配音，全流程不联网。

## 接入 AI 助手（MCP）

仓库自带零依赖 MCP Server，把本地工作台的「文案 → 出片 → 查进度」暴露给支持 MCP 的客户端：

```json
{
  "mcpServers": {
    "weike": {
      "command": "node",
      "args": ["<仓库路径>/mcp/server.js"]
    }
  }
}
```

可用工具：`weike_health`、`weike_state`、`weike_pricing`、`weike_script`、`weike_generate`、`weike_progress`、`weike_voices`。
详细配置（Claude Desktop / Cursor / WorkBuddy / Codex）见 [mcp/README.md](mcp/README.md)。

## 目录结构

```
app/
  worker_server.py      # 本地 HTTP 服务（127.0.0.1，token 鉴权）：任务调度/进度/设置
  pipeline.py           # 出片主管道：文案→配音→渲染→字幕→封面→质检→记账
  byok.py               # BYOK 直连：DeepSeek 文案 + DashScope TTS（key 只存本机）
  relay_client.py       # 托管模式客户端（自建中转协议）
  license_bridge.py     # 激活桥（社区版免激活桩）
  pronunciation.py      # 多音字纠偏词典
  ext/                  # 扩展模块（背景/批量/内容增强）
  miaochu_engine/       # 渲染引擎核心（Skia 版式 / ffmpeg 合成 / 音效 / ASS 字幕 / QC）
  assets/               # 字体（OFL/免费商用）/音效/背景（许可见 ASSET-LICENSES.md）
desktop/                # Tauri 2 (Rust) 桌面壳
  ui/                   # 零构建静态前端
  src-tauri/src/        # worker 守护 / 录音 / SQLite 历史 / 热更验签 / 发布辅助
mcp/                    # MCP Server：让 AI 助手调用本地出片能力（零依赖 Node）
relay-reference/        # 自建中转参考实现（docker-compose 一键起）
docs/                   # 截图与 demo 视频
```

## 离线模型与音色库（不随仓库分发）

本机 Kokoro 配音需要下载模型与音色库（约 324MB，**不入仓库**，路径已被 .gitignore 忽略）：

```
app/miaochu_engine/model/    # kokoro.onnx + voices.bin
app/miaochu_engine/voices/   # 64 音色 .pt 声纹
app/voice/                   # 克隆音色声纹缓存（运行时生成）
```

首次运行引擎会引导补齐；字体/音效/背景等小资产随仓库分发。

## 安全与隐私设计

- **客户端零内置密钥**：没有任何 API key / token 打包进源码或安装包；BYOK 的 key 只存本机，永不写入日志
- **本地服务鉴权**：worker 只监听 127.0.0.1，所有请求强制 `X-Worker-Token` 校验
- **热更 fail-closed**：更新包 SHA256 + Ed25519 双校验，任一不符即拒绝
- **素材不出门**：图像/音频只在本地渲染与显式上传的云端接口之间流转

## 许可与商业授权

- 代码：**AGPL-3.0**（见 [LICENSE](LICENSE)）。用本仓库代码提供网络服务需同样开源（含修改版）。
- **商业授权另议**：需要闭源 / 白标 / SaaS / 私有化交付且不希望受 AGPL 约束，请[提 Issue 联系我们](https://github.com/shukatsu-ai-lab/weike-workbench/issues/new?title=%E5%95%86%E4%B8%9A%E6%8E%88%E6%9D%83%E5%92%A8%E8%AF%A2)，详见 [COMMERCIAL.md](COMMERCIAL.md)。
- 内置资产：字体/音效/背景均为 OFL、Apache-2.0、CC0/CC-BY 或自有素材，逐项见 `app/assets/ASSET-LICENSES.md` 与 `THIRD-PARTY-NOTICES.txt`。

## Roadmap

- [x] 自建中转服务参考实现（relay-reference）
- [x] MCP Server（接入 Claude / Cursor / WorkBuddy）
- [ ] macOS / Linux 壳
- [ ] 模板市场（社区共建）
- [ ] 英文 UI 与多语种配音

English summary: [README_EN.md](README_EN.md)

---

*本项目由 微客AI 团队发起。若对你有用，欢迎 star ⭐ / 提 issue / 提 PR。*
