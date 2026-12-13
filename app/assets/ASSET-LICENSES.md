# 微客AI 自媒体全能工作台 · 内置资产许可声明

本文件随安装包分发，对外声明 `app/assets/` 下所有第三方与自有资产的来源与许可。
合规原则：只随包携带**明确可商用**或**自有**资产；来源不明的美术图（含竞品 IP 形象、Logo）一律不带入。

## 1. 字体（fonts/）

| 文件 | 字族 | 许可 | 来源 |
|---|---|---|---|
| DouyinMeihao.ttf | DouyinSans 抖音美好体 | 见 DouyinMeihao-LICENSE.txt | bytedance/fonts |
| ZCOOLQingKeHuangYou-Regular.ttf | 站酷庆科黄油体 | SIL OFL 1.1（见同名 -LICENSE.txt） | google/fonts |
| ZCOOLKuaiLe-Regular.ttf | 站酷快乐体 | SIL OFL 1.1（见同名 -LICENSE.txt） | google/fonts |
| LXGWZhenKaiGB-Regular.ttf | 霞鹜臻楷 GB | SIL OFL 1.1（见同名 -LICENSE.txt） | lxgw/LxgwZhenKai |
| YouSheBiaoTiHei.ttf | 优设标题黑 | 免费商用（个人/企业均可） | 优设网 |
| DingTalkJinbu.ttf | 钉钉进步体 | 免费商用 | 钉钉 DINGTalk |

> 字体仅用于视频画面文字渲染，未修改字体文件本身。SIL OFL 1.1 全文见各 `-LICENSE.txt`。

## 2. 音效（sfx/，19 个 MP3）

来源：`hyperframes` v0.8.140 的 `skills/media-use/audio/assets/sfx/` 目录。
许可：**Apache License 2.0**（源包 `package.json` 明确标注 license=Apache-2.0，仓库 github.com/heygen-com/hyperframes）。
用途：转场/卡点轻音效，混入成片时统一压低至 -10dB。

## 3. 数字人预设形象（avatars/）

- `avatar-女-01.png` / `avatar-男-01.png`：微客AI 自有形象素材（本项目生成/采购，用于数字人口播预设）。
- `preset-03.png` / `preset-04.png`：微客AI 自产写实商务人像（AI 生成，归属本公司）。

## 4. 背景图 / 空镜视频（backgrounds/、bg_videos/）

共 **40 张 16:9 背景**，全部微客AI 自产，无第三方版权约束：

- 既有 4 张：`glass-slate.png`、`ink-forest.png`、`silk-rose.png`、`stone-warm.png`（程序化 Skia 生成 / AI 生成）。
- 新增 36 张：`minimal-* / tech-* / warm-* / nature-* / business-* / gradient-*`，由 `generate_backgrounds.py` 程序化生成（逐张登记在 `backgrounds/backgrounds.json`，含分类、路径、缩略图、来源）。
- 分类：极简 / 科技 / 暖色 / 自然 / 商务 / 纯色渐变（各 6 张），另有既有自产 4 张。
- 缩略图在 `backgrounds/thumbs/`，同样由本脚本生成；未使用 Pixabay/Mixkit 等禁止再分发素材。

## 5. 未随包的资产（明确排除）

- 竞品「秒出片」客户端内的 `zlb_*`（宅老板 IP 形象/Logo）、`motion_curated/*.png`、`lingdong_*.png`、`chat_record_poc/avatars/*.jpg` 均为闭源商业包美术资产，**未拷贝、未使用**，仅参考其配色/版式规格由自产资产替代。
- 竞品内嵌 Chromium / Paraformer ASR / Playwright 代发模块**未引入**，本客户端坚持轻量化。

---
生成日期：2026-12-04 · 微客AI 合规自检
