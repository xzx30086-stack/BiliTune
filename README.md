<p align="center">
  <img src="resources/icons/icon.png" alt="BiliTune Icon" width="96" />
</p>

# BiliTune · 哔哩拾音

> **B站改编曲智能识别、歌词读音打轴、封面裁剪与本地音乐库入库桌面工具**
> 开源许可证：`GPL-3.0-or-later`

## 界面预览

### 主界面（AI 主动识别与人工确认）
![BiliTune 主界面](docs/screenshots/main_ui.png)

### 歌词打轴与播放校对工作台（三步工作流 · 读音对齐 · 空格手动打轴）
![歌词打轴与播放校对工作台](docs/screenshots/lyrics_workbench.png)

### 设置页（yt-dlp 应用内双槽热更新）
![组件与更新设置页](docs/screenshots/settings_components.png)

## 核心特性

### 1. 原始音质零转码优先
- 默认拉取 B站 最高可用音频流（192K AAC `.m4a`、大会员 Hi-Res 无损 `.flac` 零转码脱壳重封装、可选杜比全景声），也支持按需转码为 `MP3` / `FLAC` / `M4A` / `Opus`。
- 内置 **`yt-dlp` 应用内双槽热更新**：B站 接口变更时可在「设置 → 组件与更新」中一键下载最新官方独立 `yt-dlp`（强制 `SHA2-256SUMS` 校验 + 探活），写入用户数据目录不改动安装目录，并支持随时一键回退至基线版。

### 2. AI 主动识别 + 人工确认把关
- 仅依据视频标题、分P名、简介、标签与置顶/热门评论，由兼容 OpenAI 接口的大模型（默认 DeepSeek）主动识别：
  - 区分 **改编/翻唱（arrangement）** 与 **原曲/原创/OST（original）**；
  - 严格区分 **AI 模型演唱（歌手写 UP 主，特色声线写进版本）** 与 **正式虚拟歌手（直接写虚拟歌手名）**；
  - 自动提取 `原曲名`、`版本`（无则省略括号）、`改编者`、`原作者`（原唱或游戏曲作曲者）与 `原曲出处`；
  - 低置信度字段自动琥珀色高亮并展示推理依据，支持勾选沉淀 **UP 主规律记忆**。

### 3. 全链路歌词打轴与内置播放校对工作台
- **多源歌词获取**：B站 UP主 CC 字幕（自动刷新过期签名）、网易云 / QQ音乐 / LRCLIB 原曲双语歌词检索、DeepSeek 从简介/热评提取歌词、DeepSeek 锁时间轴校对错别字。
- **「用户提供歌词 · 模型只负责时间轴」读音序列对齐**：
  - 将参考歌词与识别结果转为无调拼音 / 日文罗马音 / 英文词元，用半全局动态规划做读音序列对齐，即使翻唱变调、变速或方言同音错字也能精准落点，并输出逐行 `high / medium / low` 把握度。
  - 支持 **「只打声音时间」** 一键询问：翻唱/变调不改词直接参考原曲歌词对齐；全新填词/方言说书则用 `FSMN-VAD` + 短时能量谷值切出纯 `[mm:ss.xx]` 时间轴骨架。
  - 支持交替双行与同行分隔（`原文 ｜ 译文`）双语格式，保留双语同时间戳紧邻双行。
  - **独立隔离本地对齐组件**（支持 NVIDIA CUDA 加速与 CPU，一键无锁卸载）+ **可选云端打轴引擎**（OpenAI 兼容 `/audio/transcriptions`，本地先提轻量干声再上传）。
- **内置音频播放校对与空格手动打轴**：播放高亮、低把握行琥珀色定位、单行 `±0.1s / ±0.5s` 微调、「设为当前时间」、空白时间轴点听回车连打填词、空格键手动打轴。

### 4. 批量采集、封面裁剪与 Salt Player 深度适配
- 支持 B站 扫码登录、多P视频 / 合集 / 个人收藏夹批量展开与队列下载；互斥去重模式（本地记录去重 vs 待入库→出库收藏夹自动流转）与剪贴板监听。
- 三种封面模式实时预览：1:1 居中裁剪（默认）、高斯模糊背景填充、原始 16:9。
- 拖拽式文件名模板 + AI 帮写正则表达式；完美适配 **Salt Player（椒盐音乐）**：
  - 标题：`原曲名（版本）`（无版本时为 `原曲名`）
  - 艺术家：`改编者; 原作者`（在 Salt Player「设置 → 音乐库 → 自定义艺术家分隔符」中添加分号 `;` 即可原生拆分多艺术家）
  - 注释：写入 `原曲出处 + BV号 + 视频链接` 便于回溯
  - 歌词：默认内嵌 LRC，可选同时导出同名 `.lrc`

---

## 快速开始（源码运行）

### 环境要求
- Python 3.11+（建议在 `backend/.venv` 中安装依赖）
- Node.js 20+
- `ffmpeg`（放在 `resources/bin/` 或系统 PATH 中）

### 安装与启动

```bash
# 1. 安装后端依赖
cd backend
python -m venv .venv
.venv/Scripts/pip install -e ".[dev]"   # Windows
# .venv/bin/pip install -e ".[dev]"     # macOS / Linux

# 2. 安装前端与 Electron 依赖
cd ../frontend && npm install && npm run build
cd .. && npm install

# 3. 启动桌面应用（Windows 也可直接双击 根目录下的 `启动 BiliTune.bat`）
npm start
```

### 运行测试

```bash
backend/.venv/Scripts/python -m pytest backend/tests -q
```

### 打包桌面安装包

```bash
# 1. 构建后端独立 Sidecar（需先在 backend/.venv 中安装 pyinstaller）
npm run build:backend

# 2. 构建前端并打包对应平台安装包
npm run package:win    # Windows NSIS (.exe)
npm run package:mac    # macOS (.dmg)
npm run package:linux  # Linux (.AppImage / .deb)
```

---

## 合规与免责声明

本项目仅供个人学习、技术研究及个人合法访问范围内内容的本地资料整理备份使用。本工具不提供任何绕过数字版权管理（DRM）或付费权限的技术手段；大会员音质仅限用户使用本人合法账号凭据获取。请尊重原作者与改编创作者的著作权，切勿将导出的音频用于商业传播或非法分发。
