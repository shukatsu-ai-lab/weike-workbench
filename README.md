# 微客AI · 自媒体全能工作台（开源版）

> 一句话生成可发布的短视频：AI 文案 → 配音 → 渲染 → 字幕/封面/质检，全流程桌面端完成。
> AGPL-3.0 开源 · Windows · 自带密钥（BYOK）直连官方 API，或本地纯离线出片。

## 这是什么

自媒体内容生产工具：给它一个主题，它产出一条**可直接发布**的竖版/横版短视频 + 封面 + 发布文案。

- **AI 文案**：接入 DeepSeek，按短视频编导方法论出分镜脚本（含钩子开场、五平台发布文案、话题标签）
- **配音**：本机 Kokoro 离线语音（64 音色，零网络零费用），或 DashScope 云端音色（BYOK）
- **渲染引擎**：Skia 静帧合成 + Ken Burns 动势 + xfade 转场 + 动效版式（数字滚轮/打字机/撒花/盖章）+ 动效音效轨（whoosh/impact/ding 等纯合成，零版权风险）
- **字幕**：ASS 精确对齐配音起止，双语字号自适应，多音字纠偏（念对音、字幕不错字）
- **质检**：成片自动过三指标 QC（亮度/内容/字幕位置），不过闸自动返工
- **四种出片模式**：纯图文 0.2x 计量 / 实景混剪 / 数字人 / 画中画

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
- **托管模式（可选）**：自建中转服务（协议见 `relay_client.py` 各端点注释），零配置计费/克隆音色等运营能力。

**纯离线出片**：不填任何 key 也能用 —— 自己写文案 + Kokoro 本地配音，全流程不联网。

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
  miaochu_engine/       # 渲染引擎核心
    visual.py           #   Skia 版式（8 电影主题 + odometer/typing/confetti/stamp 动效版式）
    engine.py           #   ffmpeg 合成（zoompan/xfade/混音/loudnorm）
    sfx.py              #   动效音效轨（7 种纯合成音效，确定性 RNG）
    subs.py             #   ASS 字幕（双语字号自适应/花字）
    tts.py              #   本地 Kokoro 引擎加载与回退链
    qc.py               #   质检三指标 + ffprobe 兜底
    music.py            #   曲库（自有+CC0，见 music/）
  assets/               # 字体（OFL/免费商用）/音效/背景（许可见 ASSET-LICENSES.md）
desktop/                # Tauri 2 (Rust) 桌面壳
  ui/                   # 零构建静态前端
  src-tauri/src/
    worker.rs           # Python 子进程守护 + token 握手
    license.rs          # Ed25519 离线激活（公钥内置；社区版可换自签公钥）
    updater.rs          # 热更包 SHA256+Ed25519 fail-closed 校验
    audio_rec.rs        # cpal 16kHz 录音（克隆音色用）
    history.rs          # SQLite 草稿箱/历史
    publish.rs          # 一键复制+五平台创作页直达
music/                  # 曲库采集脚本（bgm_fetch.py）
```

## 安全与隐私设计

- **客户端零内置密钥**：没有任何 API key / token 打包进源码或安装包；BYOK 的 key 只存本机，永不写入日志
- **本地服务鉴权**：worker 只监听 127.0.0.1，所有请求强制 `X-Worker-Token` 校验
- **热更 fail-closed**：更新包 SHA256 + Ed25519 双校验，任一不符即拒绝
- **素材不出门**：图像/音频只在本地渲染与显式上传的云端接口之间流转

## 许可

- 代码：**AGPL-3.0**（见 LICENSE）。用本仓库代码提供网络服务需同样开源（含修改版）。
- 商业授权另议：需要闭源/商业许可（不受 AGPL 约束）请联系仓库所有者。
- 内置资产：字体/音效/背景均为 OFL、Apache-2.0、CC0/CC-BY 或自有素材，逐项见 `app/assets/ASSET-LICENSES.md` 与 `THIRD-PARTY-NOTICES.txt`。

## Roadmap

- [ ] macOS / Linux 壳
- [ ] 模板市场（社区共建）
- [ ] 英文 UI 与多语种配音
- [ ] 自建中转服务参考实现（docker-compose 一键起）

---

*本项目由 微客AI 团队发起。若对你有用，欢迎 star ⭐ / 提 issue / 提 PR。*
