# Tela Desktop · 项目设计文档

> 项目代号：**Tela Desktop**（暂定）
> 文档版本：v1.0 · 2026-12-06
> 关联文档：[features.md](./features.md)（功能清单，本文的需求基线）
> 上游引擎：[sfumato-ai/tela](https://github.com/sfumato-ai/tela) · 基线版本 `v0.4.34`
> 基座项目：`../win-demo-app`（Windows 安装器 + PyInstaller + 硬件探测）
> 状态：**M0 + M1 + M2 + M3 已实现**（应用版本 `0.3.4`）；本文其余章节仍是设计目标，未落地的部分见各处的「实现现状」注记
>
> **阅读方式（2026-12-09）**：本文是架构与设计的**权威说明**，但不是实现快照。
> 已交付范围以 [README.md](./README.md) 的功能列表与 [AGENTS.md](./AGENTS.md) 的「当前状态」为准；
> 实际端点以 [docs/api.md](./docs/api.md) 为准（本文 §6.2 的端点表含尚未实现的设计项）。
> 凡是本文与代码冲突的地方，**以代码为准**，并在下文对应位置加了「实现现状」注记。

---

## 0. 决策摘要（相对 features.md 的变化）

| 议题 | features.md 待确认项 | 本设计结论 | 落地 |
|---|---|---|---|
| 引擎分发 | 是否内置 tela | **可选内置**构建时的最新稳定版（`-EngineDir`）；设置页可检查更新、安装、切换、回滚 | ✅ |
| 引擎回滚 | 未定义 | 始终保留**最近一个**旧版本作为备份；回滚即与当前版本互换 | ✅ |
| UI 技术栈 | tkinter 还是 WebView2 | **WebView2**（EdgeChromium 内核），Python 侧用 pywebview 承载 | ✅ |
| 前后端通信 | 未定义 | 本地 HTTP + SSE 事件流（不用 `js_api` 传大消息） | ✅ |
| 视频预览 | ffmpeg 抓帧或内嵌 WebView2 | **WebView2 内嵌 `<video>` 原生播放**。缩略图：检测到 ffmpeg 时抽帧，否则视频/音频返回 415，前端显示占位 | ✅ |
| 前端框架 | 未定义 | React 18 + TypeScript + Vite + Tailwind + Radix 原语 | ✅ |
| 应用状态存储 | JSON 或 SQLite | **SQLite（stdlib）+ 每任务 `job.json` 快照** | ✅ |
| 视觉风格 | 未定义 | Modern Dark / 电影感深色 + 琥珀色强调，密度档 8/10 | ✅ |

---

## 目录

1. [项目概述](#1-项目概述)
2. [需求基线](#2-需求基线)
3. [架构决策记录（ADR）](#3-架构决策记录adr)
4. [总体架构](#4-总体架构)
5. [目录与文件布局](#5-目录与文件布局)
6. [后端设计](#6-后端设计)
7. [前端设计](#7-前端设计)
8. [打包与分发](#8-打包与分发)
9. [安全与隐私](#9-安全与隐私)
10. [可观测性与诊断](#10-可观测性与诊断)
11. [测试策略](#11-测试策略)
12. [里程碑与工作分解](#12-里程碑与工作分解)
13. [风险与缓解](#13-风险与缓解)
14. [附录](#14-附录)

---

## 1. 项目概述

### 1.1 一句话定义

**把 tela 的命令行能力，封装成一个"选素材 → 写提示词 → 校验 → 出片 → 复现"的 Windows 桌面工作台，并让引擎与模型像应用内组件一样可安装、可更新、可回滚。**

### 1.2 目标

| # | 目标 | 可衡量标准 | 现状 |
|---|---|---|---|
| G1 | 零命令行完成一次生成 | 新用户 10 分钟内跑出第一个 mp4 | ✅ 真机跑通（t2v 73 帧） |
| G2 | 运行前拦截硬约束 | features.md §6 的 30 条规则 100% 有 UI 反馈，阻断项不进入子进程 | ✅ |
| G3 | 产物可复现 | 每个产物可由 `job.json` 还原为一条可直接执行的命令 | ✅ |
| G4 | 长任务可控 | 取消 3 秒内结束进程树；崩溃后队列状态可恢复且不误判完成 | ✅（显存检查未做） |
| G5 | 引擎可运维 | 内置即用；检查更新 → 校验 → 原子切换 → 一键回滚，全程不碰命令行 | ✅ |
| G6 | 原生体验 | 内嵌视频播放 ✅、拖放 ❌、系统通知 ❌（只有应用内 toast）、任务栏进度 ❌、深色标题栏 ✅ | ⚠️ 部分 |

### 1.3 非目标（本期边界）

- 节点图 / 连线工作流编辑器
- 模型训练、LoRA 训练、数据集管理
- 云端账号、计费、远程 GPU
- 视频剪辑时间线 / NLE
- CPU 推理；A100 / H100 支持；官方发布包含 `sm_75` 内核（RTX 20 / GTX 16 需自编译）
- Linux / macOS 客户端

已交付（0.7.0）：提示词助手。云端自定义 OpenAI 兼容端点 + 本地 llama.cpp 双通道，
按 `h3-prompt-writing` 技能生成 H3 提示词；工作台弹窗与工具中心 `#/tools/prompt`
共用；运行时依赖（llama.cpp / FFmpeg）在向导与设置页检测/安装。长视频分窗与
故事板逐镜后置到下一阶段。

### 1.4 目标用户

| 角色 | 关注点 | 设计含义 |
|---|---|---|
| AI 视频创作者 | 出片速度、参考一致性、批量 seed | 工作台要快，参数有推荐值，队列要稳 |
| 技术型用户 / Agent 开发者 | 命令可复制、参数完整、API 可调 | 命令预览 ✅、配方导出 ❌、serve 控制台 ✅（无在线试调） |
| 小型工作室 | 多项目、素材复用、团队交接 | 作品库 ✅、标签（编辑 ✅ / 过滤 ❌）、`job.json` 可移植 ✅ |
| 排障者 | 为什么失败、显存够不够 | 分级诊断 ✅、显存曲线 ❌（只有预估）、日志与诊断包 ✅ |

---

## 2. 需求基线

功能全集见 [features.md](./features.md) §5（约 110 条，P0/P1/P2 分级）。本文只固定**范围与优先级边界**，不重复逐条验收标准。

### 2.1 MVP（M1）必须包含

| 域 | 内容 |
|---|---|
| 环境 | GPU/驱动/sm 架构判定与阻断、`doctor --json` 可视化、ffmpeg 检测（仅 PATH） |
| 引擎 | 内置引擎（可选）、版本展示、检查更新、安装/切换/回滚（含备份）、本地 zip 导入 |
| 模型 | 扫描（主根 + 可选只读 ComfyUI 目录）、缺失检测、可解析性校验、推荐包下载（断点续传 + 校验）、ComfyUI 复用（DiT / LoRA 走绝对路径） |
| 生成 | Ref2VA 角色替换、I2V 单图动画、16.82 MP 静图、六段式提示词编辑器 |
| 校验 | §6 全量规则 + 字段定位 + 一键修复 |
| 运行 | 队列、日志、取消、失败诊断（**显存采样未做**） |
| 结果 | 图片查看、视频内嵌播放、一键复现、作品库索引 |
| 外壳 | 单实例、设置、日志、安装/卸载（**拖放未做**） |

### 2.2 迭代增量

> 编号对应 §12：M2 已交付、M3 已交付（含缺口）、M4 已交付、**M5 的故事板与 RefMod 部分已交付**
> （`0.6.0` 故事板；RefMod 2026-12-14）、M5 的其余项与 M6 未开始。

- **M4**：FL2VA / T2V / 首尾帧 / pi-H3 / Viggle Remake 全模式（按模式引导 + 一键载入示例）、批量矩阵、命名模板、失败策略、队列导入导出、配方库 —— **已交付**
- **M5**：故事板编辑器 —— **已交付（`0.6.0`）**；RefMod 构建向导与管理 —— **已交付（2026-12-14）**；局部重绘 / FaceFix —— **已交付（2026-12-18，`0.13.0`）**；长视频自动分窗与 H04 画刷 —— **未做**
- **M6**：`serve` 控制台、`quantize`、i18n、便携模式（诊断包与 3 条快捷键已做）

### 2.3 关键约束（来自上游，不可协商）

| 约束 | 内容 |
|---|---|
| 硬件 | 仅 `sm_75 / sm_86 / sm_89 / sm_120 / sm_121`；驱动支持 CUDA 12.8+；`sm_75`（RTX 20 / GTX 16）需 tela 0.5.20+ 且自编译 75 内核，官方包不可一键安装 |
| 输出 | 视频帧数 `1` 或 `17k+5`；宽高为 32 的倍数 |
| 互斥 | 首/尾帧 与 `--ref` 图片/视频互斥；`--pins` 与首/尾帧互斥 |
| 量化 | `w4a4` 与 `vae-video-dec=int4` 仅 Ada/Ampere（`sm_86/89`），Blackwell 与 `sm_75` 均拦；`nvfp4*`、`attn=fp4` 仅 Blackwell |
| 提示词 | 含对白/演唱建议使用 `<d>[语言] …</d>`；引用 `<Picture N>` 不得超出素材槽 |
| 引擎 | 不自带模型；不自动下载权重；模型根只写 `$TELA_MODELS` |

---

## 3. 架构决策记录（ADR）

### ADR-001 · UI 采用 WebView2，Python 通过 pywebview 承载

- **背景**：基座是 tkinter；但本项目需要视频播放、富文本编辑器、复杂拖拽与高密度布局，tkinter 实现成本高、观感差。
- **决策**：使用 **WebView2（EdgeChromium）** 渲染前端；Python 侧用 [pywebview](https://pywebview.flowrl.com/) 的 `edgechromium` 后端创建原生窗口并加载本地 HTTP 地址。
- **理由**：
  - Win10 1903+ / Win11 普遍已带 Evergreen WebView2 Runtime（随 Edge 分发），安装成本低。
  - 原生 `<video>` 直接播放 tela 输出的 H.264 mp4，可拖动进度、逐帧、倍速，**替代 ffmpeg 抓帧预览**。
  - Chromium 的 DevTools 可调试（开发态 F12），前端可用现代工具链。
  - 窗口仍是原生 Win32 窗口，可设深色标题栏、任务栏进度、系统通知。
- **代价**：依赖 WebView2 Runtime；pywebview 引入 pythonnet/.NET 依赖；打包需带前端产物。
- **备选与否决**：
  - Electron：多一套 Node/Chromium 运行时，安装包 +150 MB，且与 Python 后端跨进程通信更绕 → 否决。
  - 纯 WebView2 COM 直连（comtypes）：控制力最强，但要自己实现窗口、消息循环、DPI、生命周期 → 成本过高。
  - tkinter：无法满足视频与编辑器体验 → 否决。
- **兜底**：检测不到 WebView2 Runtime 时，安装器提供离线 Evergreen 安装；用户拒绝则应用以 `--browser` 模式用 Edge `--app` 打开同一前端（功能可用，窗口集成降级）。

### ADR-002 · 本地 HTTP + SSE，而不是 pywebview `js_api`

- **背景**：`js_api` 适合零散调用，但日志流、进度、批量事件需要持续推送；且大量消息走 JS 桥会阻塞 UI 线程。
- **决策**：启动一个**仅绑定 127.0.0.1 的 FastAPI/uvicorn 服务**，前端由同一服务托管；REST 负责命令，SSE 负责事件流。
- **收益**：
  - 前后端彻底解耦，前端可在普通浏览器开发调试（`--browser`）；这也是将来上 Playwright E2E 的可行路径（**目前尚未配置**）。
  - 大文件（视频/图片）走 HTTP Range，天然支持拖动播放。
  - SSE 断线自动重连，配合 `Last-Event-ID` 补发日志。
- **安全**：随机端口 + 同源会话 Cookie + Origin 校验 + 变更请求自定义头（见 §9）。

### ADR-003 · 前端：React + TypeScript + Vite + Tailwind + Radix

- **决策**：
  - React 18 + TypeScript（严格模式）
  - Vite 构建，产物为纯静态文件，由后端托管
  - Tailwind CSS v4 + CSS 变量设计令牌
  - Radix Primitives（Dialog / Popover / Tooltip / Tabs / Select / Toast）保证键盘与 ARIA
  - Zustand（UI 态）+ TanStack Query（服务端态）+ SSE → store/query（实时态）
  - **实际只用**：`lucide-react`（统一描边图标，**不使用 emoji 作为结构图标**）、原生 `<textarea>`、分页 + 「加载更多」
  - **没有引入**：CodeMirror 6（提示词编辑器是 textarea）、react-virtuoso（列表不虚拟化）、uPlot（没有显存曲线）
- **理由**：生态成熟、包体可控、无需在运行时引入 Node；Radix 直接满足可访问性要求。
- **约束**：不引入重型 UI 套件（MUI/AntD），避免主题被绑架与包体膨胀。

### ADR-004 · 状态存储：SQLite + 任务快照

- **决策**：应用状态用 SQLite（Python 标准库 `sqlite3`）；每个任务额外写一份人类可读的 `job.json`。
  **注意**：**没有开 WAL**（默认 journal 模式，`timeout=10.0` 应对写锁）；`jobs` 与 `library` 是**两个独立的库文件**，不是一个库里的多张表。
- **理由**：
  - 作品库需要过滤、全文搜索、增量索引，JSON 在数千条后会退化。
  - `job.json` 作为**可移植的复现凭据**，可导出、可提交 issue、可被 CLI 直接消费。
- **约定**：数据库是索引与运行时状态，`job.json` 是事实快照；两者不一致时以磁盘产物 + `job.json` 为准并可重建索引。

### ADR-005 · 引擎目录：版本化安装 + 单备份槽

- **决策**：引擎不放在应用目录内，独立为 `engines/tela/versions/<ver>/`；`state.json` 记录 `active` 与 `backup`；**最多保留两个版本**。
- **理由**：满足"更新后可回滚，仅保留最近一个备份"；应用升级不会覆盖引擎；切换是目录指针变更，无需复制大文件。
- **代价**：磁盘占用约为单版本的 2 倍（详见 §6.4.6）。

### ADR-006 · 不内嵌推理，只编排 CLI

- **决策**：GUI 永不加载 tela 的动态库（`libtela_w4a4`），只通过子进程与 HTTP 调用。
- **理由**：崩溃隔离、显存可回收、版本可切换、与 CLI 行为一致；避免 ABI 绑定。

### ADR-007 · 桌面密度排版（偏离 Web 的 16px 基准）

- **决策**：正文 13px / 行高 20px，控件高 30–32px，间距 4/8px 体系。
- **理由**：桌面工具一屏信息量大，16px 会导致面板拥挤与滚动疲劳；这是对 ui-ux-pro-max "移动端 16px" 规则的有意偏离，桌面端以 13px + 1.5 行高满足可读性。
- **补偿**：提供 100%–200% 缩放适配；所有正文对比度 ≥ 4.5:1（见 §7.2.3 实测值）。

---

## 4. 总体架构

### 4.1 分层图

```
┌───────────────────────────────────────────────────────────────────────────┐
│ 原生窗口层（Win32 / WinForms via pywebview）                                │
│  · 深色标题栏 · 单实例唤起 · 阻止休眠                                       │
├───────────────────────────────────────────────────────────────────────────┤
│ 前端（WebView2 · Chromium）                                                │
│  React SPA ── 设计系统 ── 页面 ── 组件                                     │
│  REST(命令) ↓        ↑ SSE(日志/进度/下载/引擎状态)                         │
├───────────────────────────────────────────────────────────────────────────┤
│ 本地 API 层（FastAPI + uvicorn · 127.0.0.1:随机端口 · 同源会话）             │
│  路由 / 校验 / 规格解析 / 事件总线 / 静态资源 / 媒体 Range                   │
├───────────────────────────────────────────────────────────────────────────┤
│ 领域服务层                                                                 │
│  EngineManager  ModelCatalog  Downloader/Downloads  JobRunner              │
│  SpecService    Validator     Library     Thumbs   Diagnostics             │
├───────────────────────────────────────────────────────────────────────────┤
│ 基础设施                                                                   │
│  SQLite · 文件原子写 · 日志 · 子进程/Job Object                            │
├───────────────────────────────────────────────────────────────────────────┤
│ 外部进程                                                                   │
│  tela.exe（render / doctor / refmod / serve；quantize 尚未接入） · ffmpeg/ffprobe│
└───────────────────────────────────────────────────────────────────────────┘
```

> **实现现状（2026-12-15）**：`ServeManager` 已在 `app/serve.py`（serve 控制台 `0.9.0` 交付）；
> 仍然**没有** nvidia-smi 采样、DPAPI；`ModelManager` 实际是 `app/models.py` 的 `ModelCatalog`，
> 下载拆成 `manifest.py` / `downloader.py` / `downloads.py` / `modelplan.py` 四个模块；
> 缩略图是 `app/thumbs.py` 用 GDI+ 画的，不经过 ffmpeg。

### 4.2 进程与线程模型

| 执行体 | 归属 | 职责 | 关键约束 |
|---|---|---|---|
| 主线程 | pywebview | 创建窗口、运行 WinForms 消息循环 | 不做任何 I/O |
| uvicorn 线程 | 后端 | 处理 REST / SSE | 单 worker；asyncio 事件循环 |
| JobRunner 线程 | 每任务 1 个 | 启动子进程、读管道、解析进度、写日志 | 全局串行（GPU 独占） |
| Downloads 线程池 | 并发 **2** | 下载、校验、落盘 | 与渲染互不阻塞 |
| ~~Sampler 线程~~ | —— | ~~每 1s 调 `nvidia-smi`~~ | **未实现** |
| 缩略图 | 请求内同步生成（带磁盘缓存） | 图片 GDI+、视频 ffmpeg 抽帧，输出 PNG | 检测不到 ffmpeg 时视频/音频 415 |
| tela 子进程 | 每任务 1 个 | 推理 | 通过 Job Object 管理进程树 |
| tela serve 子进程 | 每个服务 1 个 | 常驻 HTTP 服务（`/health`、`/v1/*`、`/free`） | 通过 Job Object 管理；先 `/free` 再终止 |

**跨线程通信**：工作线程通过 `loop.call_soon_threadsafe()` 把事件投递到 asyncio 队列；SSE 生成器从队列消费。

### 4.3 启动时序

```
用户双击 TelaDesktop.exe
  ├─ 0. 设置 DPI 感知（PerMonitorV2）、加载配置（UTF-8 BOM 容错）
  ├─ 1. 获取单实例锁
  │      └─ 已存在 → 读取 instance.json → POST /window/focus（带会话令牌）→ 退出
  ├─ 2. 启动后端：绑定 127.0.0.1:0 → 得到端口 → 生成会话密钥
  ├─ 3. 打开 SQLite（建表 + 补列）→ 启动事件总线 → 恢复未完成任务标记
  ├─ 4. 快速自检（缓存优先）：引擎版本、GPU、模型根、ffmpeg
  │      └─ 缓存过期或硬件变化 → 后台刷新，不阻塞首屏
  ├─ 5. 创建 pywebview 窗口，加载 http://127.0.0.1:<port>/?v=<appver>
  ├─ 6. 前端首屏渲染（骨架屏）→ 拉取 /api/bootstrap
  └─ 7. 后台任务：检查引擎更新（12h 缓存）、扫描作品库增量
```

**首屏预算**：进程启动 → 可交互 ≤ 2.5s（不含 `doctor` 全量探测）。

### 4.4 一次生成的完整链路

```
[UI] 修改表单
  └─(防抖 250ms)→ POST /api/validate {spec}
        └─ 返回 issues[]（阻断/警告/提示 + field 路径 + 修复动作）
[UI] 点击「开始生成」
  ├─ POST /api/jobs {spec} → 201 {jobId}
  ├─ 服务端：落盘 job.json / assets/prompt.txt → 构建 argv → 再次校验 → 入队
  ├─ JobRunner：Popen(argv) → 分配 Job Object → 读 stdout/stderr（追加 --preview on）
  ├─ SSE: job.started → job.progress* → job.log* → job.finished
  └─ 完成后：探测产物（图片读头 / ffprobe 取时长）→ 写 artifacts → library 更新
[UI] 结果出现 → 可播放 / 一键复现 / 打开目录
```

### 4.5 关键设计原则落地

| 原则 | 实现 |
|---|---|
| CLI 唯一事实来源 | 所有推理参数由 `Spec → argv` 单向生成；不存在第二套逻辑 ✅ |
| 可复现 | `job.json` 固化 argv、spec、引擎版本、seed、耗时 ✅。**未固化**：GPU/驱动、峰值显存（不采样） |
| 校验先行 | 后端权威校验（34 条规则）✅。**未实现**：前端没有独立的「即时校验」，而是 250ms 防抖后调后端 |
| 硬件自适应 | `sm_arch` 判定 + 档位推荐 ✅。**未实现**：UI 没有 per-field 的「推荐值」徽标（只有模式切换套用推荐默认值） |
| 长任务友好 | 进程树可控 ✅、日志落盘 ✅、进度不伪造 ✅、崩溃可恢复 ✅ |
| 离线友好 | 引擎支持内置/本地 zip ✅；**ffmpeg 不内置**，模型**没有**离线导入；镜像切换 ✅ |
| 不接管系统 | 环境变量仅注入子进程 ✅；默认 127.0.0.1 ✅；无遥测 ✅ |

---

## 5. 目录与文件布局

### 5.1 代码仓库

> **实现现状（2026-12-09）**：下面是**设计时的目标结构**，实际仓库与之有出入，以 `AGENTS.md` §3 的目录地图为准。
> 主要差异：① 后端是**扁平的 `app/*.py`**，没有 `api/` 子包也没有 `util/` 子包（`server.py` 一个文件装全部路由）；
> ② `serve` 实际是扁平的 `app/serve.py`（不是图中的 `serve_manager.py`）、没有 `db.py`（SQLite 直连在 `jobs.py` / `library.py` 里）、
> 没有 `models.py` 的推荐包模块独立化（`manifest.py` + `modelplan.py` 承担）；
> ③ `config.py` **不是 pydantic**，是手写 JSON 深合并；④ 前端没有 `app/` / `features/` / `i18n/` 分层，
> 是 `src/pages` + `src/components` + `src/lib` + `src/stores`；⑤ `resources/models/manifest.json` 存在且已接入。
>
> **实现现状（2026-12-12，`0.6.0`）**：`app/tools.py` 是**新增的真实模块**（故事板存储
> `StoryboardStore`，`config/storyboards/<id>.json`），不是本图上 `app/api/` 里的 `tools.py`
> （路由仍集中在 `server.py`）。同样已存在但图上没画的：`pathalias.py` / `nvsmi.py` /
> `substitute.py` / `batchplan.py` / `queueio.py` / `presets.py` / `modelplan.py` / `thumbs.py` /
> `diagnose.py` / `jobprobe.py` / `drafts.py`。故事板页为
> `src/pages/Tools.tsx`、`src/pages/Storyboard.tsx` 与 `src/components/storyboard/`。

```
tela-gui/
├─ app/                         # Python 后端 + 启动器
│  ├─ main.py                   # 入口、单实例、窗口、生命周期
│  ├─ paths.py                  # 目录解析、原子写、BOM 兼容
│  ├─ config.py                 # 设置模型（pydantic）
│  ├─ hardware.py               # GPU/驱动/sm 架构/显存档位
│  ├─ engine.py                 # 定位、版本、能力、安装/切换/回滚
│  ├─ downloader.py             # HTTP Range、多连接、校验、镜像
│  ├─ models.py                 # 模型清单、扫描、缺失、推荐包
│  ├─ spec.py                   # 生成规格 dataclass + JSON Schema
│  ├─ command.py                # Spec → argv
│  ├─ validate.py               # 34 条规则
│  ├─ runner.py                 # 子进程、Job Object、日志、进度、显存
│  ├─ jobs.py                   # 队列、持久化、恢复
│  ├─ serve.py                  # tela serve 生命周期（实际落地名）
│  ├─ library.py                # 索引、缩略图、元数据
│  ├─ media.py                  # ffprobe、Range、缩略图
│  ├─ events.py                 # 事件总线 + SSE
│  ├─ db.py                     # SQLite 迁移与访问
│  ├─ api/                      # FastAPI 路由
│  │  ├─ system.py  engine.py  models.py  jobs.py
│  │  ├─ library.py  serve.py  tools.py  fs.py  settings.py
│  └─ util/                     # 子进程、哈希、DPAPI、通知
├─ web/                         # 前端
│  ├─ src/
│  │  ├─ app/                   # 路由、外壳、Providers
│  │  ├─ pages/                 # 7 个页面
│  │  ├─ components/            # 通用组件（见 §7.3）
│  │  ├─ features/              # generate / queue / library / assets / serve / settings
│  │  ├─ lib/                   # api client、sse、format、spec 类型
│  │  ├─ styles/                # tokens.css、globals.css
│  │  └─ i18n/                  # zh-CN、en-US
│  ├─ vite.config.ts
│  └─ package.json
├─ resources/
│  ├─ models/manifest.json      # 模型清单（仓库、文件、大小、SHA256、适用架构）
│  ├─ capabilities/flags.json   # GUI 认识的 flag 与版本区间
│  ├─ presets/                  # 推荐配方（角色替换、16MP、长视频…）
│  ├─ prompts/                  # 六段式骨架、官方示例
│  └─ icons/                    # 应用图标（ico/png）
├─ installer/                   # NSIS 脚本、语言文件、图片
├─ build.ps1                    # 构建流水线
├─ tests/                       # pytest + fixtures/fake_tela.py
├─ docs/                        # 设计、构建、排障
├─ features.md
└─ design.md
```

### 5.2 安装后目录

> **实现现状（2026-12-09）**：以 `app/paths.py` 为准。与下面草案的差异：
> ① **没有 `engines/ffmpeg/`**（ffmpeg 不内置）；② **没有 `config/secrets.dat`**（DPAPI 未实现，
> `secrets_path()` 只是预留）；③ 能力缓存是目录 `config/capabilities/`，不是单个 `<ver>.json`；
> ④ 任务索引是 `jobs/index.sqlite3`，作品索引是 `library/index.sqlite3`（不是 `library/library.db`，
> 也没有 `recipes` / `downloads` 表）；⑤ 缩略图是 `library/thumbs/` 下的 PNG 缓存（按 path/mtime/size 命中），
> 不是 `.webp`；⑥ 多了 `downloads/`（模型 `.part` 与 `.part.json`）和 `webview/`；
> ⑦ `prompt.txt` 落在 `jobs/<id>/assets/` 下，不是 job 目录根。

```
%LOCALAPPDATA%\TelaStudio\
├─ TelaDesktop.exe
├─ _internal\                         # PyInstaller onedir
├─ engines\
│  ├─ tela\
│  │  ├─ state.json                   # active / backup / installed / lastCheck
│  │  ├─ versions\0.4.34\             # tela.exe + 同包文件
│  │  ├─ versions\0.4.33\
│  │  ├─ .staging\                    # 解压中的临时目录（启动时清理）
│  │  └─ .downloads\                  # zip 与 .part
│  └─ ffmpeg\                         # ffmpeg.exe, ffprobe.exe, LICENSE
├─ config\
│  ├─ settings.json                   # 用户设置（无明文密钥）
│  ├─ secrets.dat                      # DPAPI 加密的 token
│  ├─ capabilities\<ver>.json         # 能力探测缓存
│  └─ instance.json                   # 运行中实例：端口 + 短期令牌
├─ jobs\<job-id>\
│  ├─ job.json                        # 规格 + argv + 环境快照
│  ├─ run.log
│  ├─ prompt.txt
│  └─ assets\                          # 遮罩副本、分窗提示词等
├─ library\
│  ├─ library.db                      # SQLite（jobs / artifacts / recipes / downloads）
│  └─ thumbs\<sha1>.webp
├─ logs\
│  ├─ app-2026-12-06.log
│  └─ crash-*.log
└─ webview\                            # WebView2 用户数据目录
```

**外部目录（共享，不随卸载删除）**

```
%USERPROFILE%\.tela\models\            # TELA_MODELS（可改）
├─ diffusion_models\  text_encoders\  vae\  loras\  refmods\
%USERPROFILE%\tela-output\             # TELA_OUTPUT_DIR（可改）
%USERPROFILE%\.cache\h3\               # TELA_CACHE（可改）
```

**卸载策略**：只删应用目录中的 `TelaDesktop.exe`、`_internal`、`engines`、`webview`；询问是否保留 `config / jobs / library / logs`；模型、输出、缓存永不删除。

---

## 6. 后端设计

### 6.1 启动器与单实例

**入口参数**

| 参数 | 用途 |
|---|---|
| 无 | 正常启动 |
| `--browser` | 不创建 WebView2 窗口，启动后端并用默认浏览器打开（兜底/调试） |
| `--no-window` | 只跑 API，不建窗口 |
| `--dev` | 打开 DevTools、放宽 CORS 到 `http://localhost:*`、不启用单实例 |
| `--port <n>` | 固定本地 API 端口（默认 0 = 随机空闲端口） |
| `--engine-dir <path>` | 链接外部 tela 目录（只读，等价于 `TELA_ENGINE_DIR`） |
| `--smoke-test` / `--smoke-out <file>` | 启动 → 打 `/api/health` → 退出；可把结果写成 JSON |
| `--minimized` | 窗口模式启动时最小化 |
| `--version` | 打印版本并退出 |

> **未实现**：`--engine <ver>`（临时指定引擎版本）与 `--reset-window`（重置窗口尺寸位置）。

**单实例**

1. 使用命名互斥量（`Global\TelaStudio-<用户SID哈希>`）判断是否已有实例。
2. 已存在 → 读 `config/instance.json`（含端口、`focusToken`、PID）→ `POST /api/window/focus`；失败则提示"已有实例正在运行"。
3. 文件权限：`instance.json` 仅当前用户可读；`focusToken` 每次启动轮换，5 分钟过期。
4. 正常退出时删除 `instance.json`；启动时发现 PID 不存在则视为陈旧文件并清理。

**关闭流程**

```
窗口 closing 事件
  ├─ 有运行中任务 → 模态确认：取消并退出 / 最小化继续 / 返回
  ├─ 停止 serve 子进程（3s 优雅 → 强杀）
  ├─ 取消下载任务（保留 .part 以便续传）
  ├─ 落盘草稿与队列状态 → 关闭 SSE → 停止 uvicorn → 释放互斥量
  └─ 超时 8s 强制退出，并写 crash 标记供下次诊断
```

### 6.2 本地 API

**通用约定**

- 基址：`http://127.0.0.1:<随机端口>`
- 认证：首次加载页面时服务端下发 `HttpOnly; SameSite=Strict` 会话 Cookie；所有变更请求（POST/PUT/DELETE）必须携带 `X-Tela-Client: studio`，服务端校验 `Origin`。
- 错误格式：

```json
{ "error": { "code": "ENGINE_NOT_FOUND", "message": "未找到 tela 引擎", "detail": "...", "actions": [{"label":"打开设置","route":"/settings/engine"}] } }
```

- 长操作一律"立即返回 + 事件推送"，不在 HTTP 请求里等待渲染完成。

**端点表**

> **实现现状（2026-12-09）**：下表是**设计目标**，实际已实现的端点以 [docs/api.md](./docs/api.md) 为准。
> 已落地：bootstrap、system/{hardware,doctor,ports,diagnostics,open-external}、engine 全套、models/{,scan,downloads*}、
> validate、jobs 全套 + batch、events、library 全套、files/{meta,stream,thumb}、media/{probe,preview,thumb}、
> fs/{pick,probe,open,reveal}、command/{preview,export}、spec/{modes,defaults,normalize}、specs CRUD、
> **storyboards 全套（9 条，见 `docs/api.md` §4.1，`0.6.0`）**、**refmods 全套（7 条，见 §4.2，2026-12-14）**、
> logs/tail、settings、window/focus、health、shutdown、instance。
> **未实现**：`/api/models/missing`、`/api/models/reveal`、`/api/packs`、`/api/downloads*`（改成了 `/api/models/downloads*`）、
> `/api/library/{id}/reveal`（改成了 `POST /api/jobs/{id}/reveal` 与 `POST /api/fs/reveal`）、`/api/library/reindex`（改成了 `POST /api/library/scan`）、
> `/api/thumb/{artifactId}`（改成了 `/api/files/thumb?path=`）、`/api/recipes*`、`/api/quantize`、`/api/serve*`。
> 创建 RefMod 的实际路径是 `POST /api/refmods`（不是设计早期写的 `/api/refmod`）。
> 另外 `/api/settings` 的写方法实际是 `PUT`（深合并 `{patch}` 或 `{settings}`）。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/bootstrap` | 首屏聚合：应用版本、硬件摘要、引擎状态、设置、任务计数、未完成项 |
| GET | `/api/system/hardware?refresh=1` | GPU、显存、驱动、CUDA 上限、sm 架构、主机内存 |
| GET | `/api/system/doctor?refresh=1` | 解析 `tela doctor --json`，返回结构化结果与问题项 |
| GET | `/api/system/ports?port=8765` | 端口占用检测（serve 用） |
| POST | `/api/system/diagnostics` | 生成诊断 zip，返回路径 |
| GET | `/api/engine` | 当前版本、备份版本、安装列表、最近检查时间 |
| POST | `/api/engine/check` | 请求 GitHub Releases（带 ETag 缓存），返回最新版与 release notes |
| POST | `/api/engine/install` | `{version}` 或 `{zipPath}`；异步，进度走 SSE |
| POST | `/api/engine/activate` | `{version}`；原子切换，成功后可回滚 |
| POST | `/api/engine/rollback` | 切回备份版本 |
| POST | `/api/engine/verify` | 重算哈希/试运行 `--version` |
| DELETE | `/api/engine/versions/{ver}` | 删除非活动、非备份版本（备份需先替换） |
| GET | `/api/engine/capabilities?version=` | 解析后的 flag 能力表 |
| GET | `/api/models` | 已安装模型（角色、精度、大小、来源根、状态） |
| POST | `/api/models/scan` | 重新扫描模型根 |
| GET | `/api/models/missing?mode=&pack=` | 当前模式/推荐包缺失文件与磁盘空间校验 |
| POST | `/api/models/reveal` | 打开模型所在目录 |
| GET | `/api/packs` | 推荐包定义与体积 |
| GET | `/api/downloads` | 下载队列 |
| POST | `/api/downloads` | `{items:[{modelId}]}` 入队 |
| POST | `/api/downloads/{id}/pause` · `/resume` · `/cancel` | 下载控制 |
| POST | `/api/validate` | `{spec}` → issues[]（权威校验） |
| POST | `/api/jobs` | 创建任务并入队 |
| GET | `/api/jobs?status=&limit=&cursor=` | 任务列表 |
| GET | `/api/jobs/{id}` | 任务详情（spec、argv、状态、指标） |
| POST | `/api/jobs/{id}/cancel` | 取消（进程树） |
| POST | `/api/jobs/{id}/retry` | 以同一 spec 新建任务 |
| DELETE | `/api/jobs/{id}` | 删除记录（可选删产物） |
| GET | `/api/events` | SSE：日志、进度、下载、引擎、serve、队列 |
| GET | `/api/library?query=&kind=&cursor=` | 作品列表 |
| GET | `/api/library/{id}` | 作品详情（含 job 关联） |
| POST | `/api/library/{id}/reveal` | 资源管理器定位 |
| POST | `/api/library/{id}/delete` | 删除到回收站（二次确认在前端）**（实现为 `DELETE /api/library/{id}?delete_file=`，直接 `unlink`，不进回收站）** |
| POST | `/api/library/reindex` | 重建索引 |
| GET | `/api/thumb/{artifactId}` | 缩略图（webp，带缓存头） |
| GET | `/api/files?scope=&path=` | 媒体文件（支持 Range；仅允许配置根内） |
| POST | `/api/fs/pick` | 调原生文件/目录选择框（`kind` = file / dir / save） |
| POST | `/api/fs/probe` | 路径存在性、大小、可写、媒体信息（ffprobe） |
| GET | `/api/recipes` · POST/PUT/DELETE | 配方 CRUD |
| GET | `/api/refmods` · GET `/api/refmods/limits` · POST `/api/refmods` · POST `/api/refmods/preflight` · GET `/api/refmods/{id}` · POST `/api/refmods/{id}/rename` · DELETE `/api/refmods/{id}` | RefMod 列表 / 构建入队 / 预检 / 重命名 / 回收站（见 `docs/api.md` §4.2） |
| POST | `/api/quantize` | 量化任务（type=quantize） |
| GET | `/api/serve` | 状态、PID、端口、健康、队列 |
| POST | `/api/serve/start` · `/stop` · `/free` | 服务控制 |
| GET | `/api/settings` · PUT | 读写设置 |
| POST | `/api/window/focus` | 单实例唤起（需令牌） |
| GET | `/api/health` | 后端自身健康（供启动探测） |

### 6.3 事件总线与 SSE 协议

> **实现现状（2026-12-09）**：实际事件比下表少。以 `app/events.py` / `app/server.py` / `app/downloads.py` 为准
> （`grep 'publish('` 可核对）：`engine.install.started` / `engine.state` / `engine.install.finished` /
> `engine.install.failed` / `engine.install.cancelled` / `engine.changed`、
> `job.created` / `job.started` / `job.log` / `job.progress` / `job.finished` / `job.failed` / `job.cancelled` / `job.deleted`、
> `model.download.state`。
> **没有**：`job.queued`（用 `job.created`）、`download.progress`、`queue.state`、`notice`。
> `serve.state` **已实现**（2026-12-15，`app/serve.py` 在状态变化时发布完整快照）。
> `job.progress` 载荷是 `jobId` / `phase` / `pct` / `step` / `total` / `message` / `ts`（**没有 fps / etaS / window**）；
> `job.finished` **没有** `peakVramMB`。

| 事件 | 载荷要点 | 频率控制 |
|---|---|---|
| `job.created` | jobId、mode、位置 | 立即 |
| `job.started` | jobId、pid、argv | 立即 |
| `job.progress` | jobId、phase、step、total、pct、message、ts | 250ms 或百分点变化 ≥1 才推 |
| `job.log` | jobId、seq、stream、line、level、ts | 批量 100ms 合并 |
| `job.finished` | jobId、status、durationS | 立即 |
| `job.failed` | jobId、error（code/message/detail） | 立即 |
| `job.cancelled` | jobId、durationS | 立即 |
| `job.deleted` | jobId | 立即 |
| `model.download.state` | id、state、error | 立即 |
| `engine.state` | phase、version、pct、message、state | 按阶段 |
| `engine.changed` | active、backup | 变更时 |
| `serve.state` | 完整 `ServeManager.status()` 快照（state / pid / port / health / error） | 状态变化时 |

**SSE 细节**

- 心跳：每 15s 发送注释行 `: ping`，防止空闲断连。✅
- 重连：浏览器 `EventSource` 自动重连；服务端保留**最近若干事件**，按 `Last-Event-ID` 补发。✅
  **未实现**：每任务的 5000 行日志环形缓冲（日志走 `/api/jobs/<id>/logs` 分页）。
- 顺序：`id:` 是进程内单调递增序号（**在内存里**，不落库）。
- 背压：单连接缓冲超过阈值时丢弃 debug 级日志并发送提示。**未实现**（没有 `notice` 事件）。`run.log` 文件始终完整。
- **新连接**（无 `Last-Event-ID` / `since`）只回放最近一条 `engine.state`，不重放历史通知——否则每次打开窗口会重复弹旧的"更新完成"。

### 6.4 引擎管理（核心）

#### 6.4.1 目录与状态

```
engines/tela/
├─ state.json
├─ versions/
│  ├─ 0.4.34/
│  │  ├─ tela.exe
│  │  ├─ tela_w4a4-windows-x86_64.dll
│  │  └─ ...
│  └─ 0.4.33/            # 备份（最多一个）
├─ .staging/<ver>-<rand>/
└─ .downloads/<ver>.zip  <ver>.zip.part
```

```json
{
  "schema": 1,
  "channel": "stable",
  "active": "0.4.34",
  "backup": "0.4.33",
  "installed": [
    { "version": "0.4.34", "slot": "active", "source": "bundled",
      "installedAt": "2026-12-06T10:00:00Z", "sha256": "…", "sizeBytes": 0,
      "verifiedAt": "2026-12-06T10:00:05Z" },
    { "version": "0.4.33", "slot": "backup", "source": "github",
      "installedAt": "2026-12-05T09:00:00Z", "sha256": "…", "sizeBytes": 0 }
  ],
  "lastCheck": { "at": "2026-12-06T09:00:00Z", "etag": "W/\"abc\"", "latest": "0.4.34" }
}
```

**不变量**

1. `versions/` 下最多两个目录：`active` 与 `backup`。
2. `backup` 可以为空（首次安装）。
3. `active` 必须存在且通过校验，否则应用进入"引擎不可用"状态并引导修复。
4. `state.json` 写入必须原子（临时文件 + `os.replace`）。

#### 6.4.2 内置最新版的打包方式

- 构建时 `build.ps1 -EngineDir <tela目录>`（或 `TELA_ENGINE_SOURCE`）用 `robocopy` 复制到 `build\payload\engines\tela\versions\<ver>\`，并从 `tela --version` 解析版本号。**不会**自动下载最新 release，也**不校验** `SHA256SUMS.txt`（那是应用内安装的路径）。
- NSIS 只有在该目录存在时才编译「内置 tela 引擎」组件，安装到 `$INSTDIR\engines\tela\`，首次启动由 `EngineManager` 发现并写入 `state.json`。
- 未指定 `-EngineDir` 时**不内置**，安装包更小，首次启动需在应用内下载引擎。

#### 6.4.3 检查更新

1. 请求 `GET https://api.github.com/repos/sfumato-ai/tela/releases/latest`（走 `download.proxy`）。**不用** `If-None-Match`/ETag，缓存完全靠 `state.json` 的 `lastCheck`（`checkedEpoch` + `latest`）。
2. 过滤：仅 stable（`prerelease=false`、`draft=false`）；需要资产 `tela-windows-x86_64.zip`；`SHA256SUMS.txt` 可选（缺失时退回 asset digest，取不到就只校验大小）。
3. 版本比较使用 semver；`latest == active` → "已是最新"；`latest < active` → 标记"当前为较新版本"。
4. 结果缓存 12 小时（`check_update(force=False)`）；手动点击"检查更新"走 `force=True`。
5. 展示 release notes，并标注包大小。**未实现**：Markdown 渲染与 HTML 消毒（按纯文本展示）、"预计下载时间"。

#### 6.4.4 安装与原子切换（关键算法）

> **实现现状（2026-12-09）**：算法骨架与下面一致（`EngineManager.install_release` / `install_zip`），
> 三个数字/细节要以代码为准：① 解压总量上限是 **3 GiB**（`safe_extract_zip` 的 `max_uncompressed` 默认值），不是 1.5 GB；
> ② 落位时 `os.replace` 被占用会**重试 5 次**（`_move_payload(attempts=5)`，短退避），不是 3 次；
> ③ **没有**「事务日志」——失败回滚靠「先把 payload 移进 staging、成功后才 rename 到 `versions/<ver>`」的顺序保证，
> 以及 `_prune()` 清理多余版本。占位目录命名是 `<epoch>-<hex8>`，不是 `<ver>-<rand>`。

```
install(versionOrZip):
  0. 前置检查
     ├─ 无运行中 job、无运行中的 serve（否则阻断并说明）
     ├─ 磁盘可用 ≥ zip 大小 + 解压预估 + 现有备份大小
     └─ 版本号合法、未安装
  1. 获取 zip
     ├─ 在线：断点续传下载到 .downloads/<ver>.zip，支持暂停/取消
     └─ 离线：用户选择本地 zip，复制到 .downloads/
  2. 完整性
     ├─ 优先 GitHub asset.digest（sha256:…）；否则解析 SHA256SUMS.txt
     ├─ 流式计算 SHA256 比对；不匹配 → 删除 .part 并报错（可重试）
     └─ 校验 zip 条目：拒绝绝对路径、`..`、符号链接、超长路径
  3. 解压到 .staging/<epoch>-<hex>/
     ├─ 逐条写入并统计大小；总量超阈值（**3 GiB**）中止
     └─ 结束后递归校验 tela.exe 存在
  4. 冒烟测试（staging 内）
     ├─ `tela.exe --version` → 输出必须包含目标版本
     ├─ `tela.exe --help` → 退出码 0，记录到能力表
     └─ 可选 `tela.exe doctor --json`（超时 60s，失败仅警告不阻断）
  5. 落位
     ├─ 把 payload 移到 versions/<ver>（同盘 rename，原子）
     └─ 若重命名失败（杀软占用）→ 重试 **5 次**，间隔短退避；仍失败则保留 staging 并报错
  6. 切换（activate）
     ├─ 若 state.active 存在：删除旧 backup 目录 → 将旧 active 重命名为 backup 槽
     ├─ 写入 state.json.tmp（active=ver, backup=旧 active）→ os.replace
     └─ 失败回滚：靠「成功落位前不动 state.json」+ 启动时 `_cleanup_staging()` 清理残留（**没有**事务日志文件）
  7. 清理
     ├─ 删除 zip（除非设置"保留下载包"）
     └─ 刷新能力表与前端状态
```

**关键点**

- **切换只改指针**，不复制大文件，因此毫秒级完成。
- 目录重命名要求目标路径不存在；备份槽必须先删除再替换（失败窗口由「先 staging 后落位」的顺序兜底）。
- 任何阶段失败都不得破坏当前可用版本。
- 全程事件：`engine.state {phase: download|verify|extract|smoke|activate, pct, message}`。

#### 6.4.5 回滚

- `rollback()`：若 `backup` 为空 → 按钮禁用并说明原因。✅
- 语义：**当前版本与备份版本互换**（active ↔ backup），因此回滚后仍可"再切回去"，且始终只有一个备份。✅
- 回滚前同样要求无运行任务（`ENGINE_BUSY`）；回滚后提示"已切换到 0.4.33，可再次回滚"。✅（**serve 运行中拒绝切换 / 回滚 / 删除**，返回 `SERVE_BUSY`，因为引擎文件被服务进程占用）
- `job.json` 记录创建时的引擎版本（`engineVersion`）。**未实现**：重跑时若 active 版本不同没有警告，也没有"切回旧版再跑"的快捷操作。

#### 6.4.6 磁盘与保留策略

| 项 | 估算 | 说明 |
|---|---|---|
| tela zip | ≈ 595 MB | 上游压缩包 |
| tela 解压后 | ≈ 0.8–1.5 GB | 以实测为准 |
| 双版本占用 | ≈ 1.6–3.0 GB | active + backup |
| ffmpeg 内置 | ≈ 80 MB | LGPL 构建 **（未实现：ffmpeg 不内置，不占安装包体积）** |
| 应用本体 | ≈ 80–120 MB | Python + 前端 + 依赖 |

- 设置页显示"引擎占用 / 可用空间"。**已实现**：引擎分区显示 `占用 X · 磁盘可用 Y`。**未实现**：低于 3 GB 时更新前警告。
- 提供"清理备份"操作（等价于关闭回滚能力），需二次确认。**未实现**。
- 下载缓存（`.downloads`）默认安装后删除；可在设置中保留以便离线重装。**已实现**（`engine.keepZip`；环境变量 `TELA_KEEP_ENGINE_ZIP=1` 优先级更高）。

#### 6.4.7 能力探测与 flag 门控

> **实现现状（2026-12-09）**：能力探测**已实现**，但比下面的设计简单，且**没有 `flags.json`**
> （`resources/capabilities/` 这个目录在仓库里不存在）：
> ① `EngineManager.capabilities()` 解析 `tela --help` / 子命令帮助得到 `flags` / `subcommands` 集合，
> 缓存到 `config/capabilities/<ver>.json`；② `runner` 只在能力含 `--preview` 时才追加 `--preview on`；
> ③ `/api/validate` 的 `_rule_flags`（`V27_FLAG_UNSUPPORTED`）拿 `build_args()` 的产物逐个 flag 比对
> 能力集合，未知 flag 直接**阻断**。**未实现**：`since` / `until` 版本区间门控、
> 「不存在的 flag → 隐藏控件」的逐控件门控、解析失败时的保守降级提示。

- 运行时将 `tela --help` / 子命令帮助解析为 `flagsPresent` 集合，缓存到 `config/capabilities/<ver>.json`。
- UI 行为：不存在的 flag 由校验规则 27 **阻断并给提示**（而不是隐藏控件）；版本低于 `since` 的灰显未实现。
- `HIDDEN_FLAGS`（`--spark*`、`--step-cache*`、`--encode-cache`、`--latent-upscaler`）是**豁免名单**：这些 flag 不参与规则 27 的未知检查（旧引擎帮助里可能不列）。

### 6.5 模型管理

#### 6.5.1 清单结构（`resources/models/manifest.json`）

```json
{
  "schema": 1,
  "models": [
    {
      "id": "dit-minimax-h3-int4",
      "role": "diffusion_model",
      "label": "MiniMax-H3 DiT INT4",
      "repo": "sfumato-ai/MiniMax-H3-INT4",
      "revision": "main",
      "file": "minimax_h3_int4.safetensors",
      "dir": "diffusion_models",
      "sizeBytes": 12680000000,
      "sha256": "…",
      "arch": ["sm_86", "sm_89", "sm_120", "sm_121"],
      "quantHint": { "dit": "w4a8" },
      "packs": ["minimal", "standard"],
      "license": "…",
      "homepage": "https://huggingface.co/sfumato-ai/MiniMax-H3-INT4"
    }
  ],
  "packs": {
    "minimal": { "label": "极简包", "modelIds": ["…"], "approxBytes": 30000000000 }
  }
}
```

- 清单**随安装包分发**（`resources/models/manifest.json`，打进 `_internal/resources/models/`）。
  **未实现**：从远端拉取清单与签名校验（`paths.models_manifest_path()` 只读内置那份）。
- 体积以清单为准；UI 显示"约 XX GB"，下载前用实际 `Content-Length` 校正。
- 实际字段与上面基本一致（`role` / `label` / `repo` / `revision` / `file` / `dir` / `sizeBytes` / `sha256` / `arch` / `packs` / `license` / `homepage`，另有 `fixedName`、`optional`、`quantHint`）。下载中心展开单个模型时会展示 `license` / `homepage`；资产列表本身没有详情抽屉（见 B08）。


#### 6.5.2 扫描与状态

- 扫描 `TELA_MODELS` 主根，外加用户显式配置的一个只读 ComfyUI 目录（`paths.comfyui`；自动探测只提供建议值，不自动并入）。引擎不读 `COMFYUI_MODELS`，这个环境变量对扫描没有作用。
- 角色子目录：`diffusion_models` / `text_encoders` / `vae` / `loras` / `refmods`。
- 状态判定：
  - `complete`：文件存在且大小匹配（默认）；开启严格模式时校验 SHA256。
  - `partial`：存在 `.part` / `.incomplete` 或大小不符。
  - `unknown`：清单外文件（仍可被选择，标记"未收录"）。
- 每个模型显示：名称、精度、大小、来源根（`root` + `isPrimary`：主根 / 只读外部目录）、适用架构、被哪些配方引用。
- 同名多根冲突：主根优先（`isPrimary`），外部同名文件标记为"外部目录"。
- **可解析性**：引擎对 `--checkpoint` / `--lora` / `--image-vae` 接受绝对路径，但对相对值只在 `<模型根>/<角色目录>/` 下查一层、不递归、不跨根。因此外部目录与嵌套子目录里的文件必须以绝对路径传给引擎（下拉里直接给绝对路径），校验侧对应 `V22_MODEL_UNRESOLVABLE`。
- **文本编码器与视频 VAE 不可跨根**：引擎按固定文件名从主根读取，外部目录里的同名文件不会被使用；校验侧对应 `V22_MODEL_ROOT_SCOPE`。主根里有该角色但文件名不是引擎要的固定文件名时，用 `tela doctor` 的 `models`（camelCase）判定为 `V22_MODEL_NAME_MISMATCH`。

#### 6.5.3 下载器

> **实现现状（2026-12-10）**：见 `app/downloader.py` / `app/downloads.py`。
> 与下表不一致处：**每文件只用单连接整文件 `Range` 续传**（不是 4 连接分段）；
> 全局并发固定 **2**（不可配）；**没有限速**；镜像走自己的 `download.mirror` → endpoint 映射
> （**不用 `HF_ENDPOINT`**）；`.part` / `.part.json` 放在数据目录 `downloads/` 而**不是**目标目录内，
> 完成后才落到 `<模型根>/<角色目录>/`；`.part.json` 记录 URL / ETag / 已下载字节与时间戳；
> 403 提示许可或令牌，404 提示镜像 / revision；失败按 2 s / 4 s 退避重试 3 次。
> **多连接 / 限速 / ETA / 并发可调已于 2026-12-10 移出计划**（不做）：单连接 + 并发 2 + 不限速是一个
> 有意的取舍，`download` 段只有 `mirror` / `proxy` 两个键；下表相应行保留为设计存档。

| 能力 | 设计 |
|---|---|
| 协议 | HTTPS，`Range: bytes=` 断点续传；每文件 4 连接（可配 1–8）**（未实现，实际单连接）** |
| 地址 | `https://huggingface.co/{repo}/resolve/{rev}/{file}?download=true`；镜像由 `download.mirror` 映射到 endpoint（`HF_ENDPOINT` 未使用） |
| 校验 | 先大小，后 SHA256（LFS oid 可直接作为期望值）；流式计算，不额外占磁盘。结果分 `sha256` / `md5`（纯 MD5 ETag）/ `size` 三档，不假装校验过 |
| 断点 | `.part` + `.part.json`（URL、ETag、已完成区间、时间戳），放在数据目录 `downloads/` |
| 恢复 | 启动时读 `downloads/<id>.part.json` 恢复字节数与 URL 上下文；源（repo / revision）变了就丢弃重下，同源则继续 Range |
| 并发 | 全局 2 个文件并发；每文件单连接；可暂停/恢复/取消 |
| 限速 | 可选（默认不限），令牌桶实现 **（不做，2026-12-10 移出计划）** |
| 代理 | 读取 `download.proxy`，注入下载器与 tela 子进程（`HTTP_PROXY` / `HTTPS_PROXY`） |
| 失败 | 退避重试 3 次（2 s / 4 s）；403 提示许可或令牌；404 提示镜像或 revision |
| 落盘 | `.part` 在数据目录 `downloads/`，完成后落到 `<模型根>/<角色目录>/`；同盘用 `os.replace`，跨盘退回复制 |

#### 6.5.4 缺失检测与推荐包

- 输入：当前 spec（模式 + 精度 + LoRA + 首尾帧/图像 VAE 等）。
- 解析所需文件：DiT、文本编码器、视频 VAE、图像 VAE（`--frames 1`）、LoRA、RefMod。
- 输出：缺失列表（含目标路径、大小）、总下载量。**未实现**：许可链接、磁盘余量判断（只有下载前探测目标可写）。
- 推荐包按 GPU 自动选择（`app/manifest.py` 的 `recommend_pack()`，见 features.md §8）：
  - ≥ 46000 MB 且 Blackwell → `nvfp4`
  - ≥ 16000 MB → `standard`
  - 其余 → `minimal`
- 用户可切换包；**未实现**：切换时展示体积差与预计首次出片时间。

### 6.6 规格模型与命令构建

#### 6.6.1 Spec 结构（权威定义）

> **实现状态（2026-12-09）**：与下面基本一致——`web/src/lib/types.ts` 的 `Spec` 与 `app/spec.py` 是双端实现，
> 字段名、模式 id 都对得上。差异：`output` 实际用 `aspect` + `megapixels` + `durationS` 推导 `size` / `frames`
> （`size` 保留为兼容字段）；`engine.version` 存在但**没有 UI 能选**（永远为空 → 用 active）。

```ts
type RefSlot = {
  id: string;                 // 稳定 id，用于 UI 排序与 diff
  kind: "image" | "video" | "audio";
  path: string;
  sizeExpr?: string;          // "0.92mp" | "512x512" | "0.28mp"
  pinnedIndex?: number;       // 来自 --pins 的顺序映射（UI 只读展示）
};

type Spec = {
  specVersion: 1;
  mode:
    | "ref2va-swap" | "ref2va-multi" | "i2v" | "t2v"
    | "fl2va-keyframes" | "image-16mp" | "image-4-8mp"
    | "pih3-fast" | "viggle-remake" | "long-video"
    | "storyboard" | "inpaint" | "refmod" | "quantize";

  engine: { version?: string };            // 空 = active
  model: {
    checkpoint?: string;
    preset?: string;
    loras: { path: string; strength?: number; mode?: "fold" | "branch" | "ref" | "none" }[];
    dwdAdapter?: string;
    imageVae?: "auto" | "off" | string;
  };

  refs: RefSlot[];
  firstFrame?: string;
  lastFrame?: string;
  refmods: { ref: string; strength?: number; copies?: number }[];

  prompt: { text: string; negative?: string; fileMode: true };
  output: {
    dir?: string; name?: string;
    size?: string; width?: number; height?: number;
    frames?: number; seed: number;
    crf?: number; pixFmt?: "yuv420p" | "yuv444p";
  };

  sampling: {
    sampler?: "lcm" | "euler" | "piflow";
    steps?: number; cfg?: number; shift?: string; knots?: string;
  };

  quant: Partial<Record<
    "dit" | "attn" | "attn-dense" | "attn-sparse" |
    "vae-video-enc" | "vae-video-dec" | "text",
    string
  >>;

  accel: {
    spark?: "on" | "off";
    sparkTopk?: number; sparkWarmup?: number; sparkMinRows?: number;
    stepCache?: "off" | "reuse" | "tea" | "taylor"; stepCacheThresh?: number;
    cudaGraph?: "off" | "on" | "auto";
    refCache?: string; refTokens?: string; refMask?: string; refVlmDrop?: "on" | "off";
    qkvChunk?: string; preloadCodecs?: boolean; encodeCache?: string;
  };

  memory: {
    vramBudget?: string;                      // auto | 6gb | 8gb | ...
    windowFrames?: number; windowOverlap?: number;
    windowBlend?: string; windowRope?: "local" | "global";
  };

  audio: { mode: "forced" | "generate" | "none" | "file"; path?: string };

  inpaint?: {
    canvas?: string; mask?: string;
    invert?: boolean; grow?: number; feather?: number;
    denoise?: number; diffDiffusion?: "auto" | "on" | "off"; facefix?: boolean;
    followCanvas?: boolean;      // 仅 mode=inpaint 生效：继承画布几何 / 帧数
  };

  storyboard?: {
    source: "inline" | "file";
    filePath?: string;
    shots: Shot[];
  };

  refmod?: {
    refs: RefSlot[]; size?: string; concept?: string;
    description?: string; retention?: string;
    mask?: string; maxSeconds?: number; frames?: number;
    dtype?: string; outName: string;
  };

  quantize?: {
    input: string; format: "int4" | "nvfp4";
    actScales?: string; hessians?: string;
    hadamard?: "none" | "16"; lora?: string; out: string;
  };

  advanced: { extraArgs?: string[] };          // 专家模式
};
```

> **实现现状（2026-12-18）**：`inpaint` 只在 `mode="inpaint"` 时被归一化并参与命令构建；
> 其它模式原样透传（不发 `--canvas` / `--mask` / `--facefix`）。`followCanvas` 缺省为 `true`：
> 视频画布继承帧数与 32 对齐几何，图片画布强制 `--frames 1`；关闭后才写显式
> `--size` / `--width` / `--height` / `--frames`。旧草稿没有该字段时按 `true` 处理。

#### 6.6.2 构建规则

> **实现状态（2026-12-09）**：`app/command.py` 的 `build_args()` 遵循下面全部规则；有测试覆盖
> （`tests/test_command.py` 的黄金用例）。**未实现**：`extraArgs` 与已生成 flag 的"同名冲突在 UI 阻断"——
> 冲突是交给校验规则 27 的（引擎不支持才算错，重复 flag 不报错，原样追加到末尾）。

- 输入：`Spec` + 引擎能力表 + 模型解析结果。
- 输出：`argv: string[]`（**绝不拼 shell 字符串**）。
- 规则：
  - 固定顺序：`render` → 模型 → 输入（refs / frames / canvas / shots）→ 提示词 → 采样 → 精度/加速 → 内存 → 输出 → 高级。
  - 路径保留原始值，不做引号处理；由 `subprocess` 负责。
  - `prompt` 与 `prompt-neg` 总以 `@<jobDir>/assets/prompt.txt` 传入，避免换行、引号、`%` 转义问题；`prompt.txt` 使用 UTF-8 无 BOM。
  - `--lora` 的 `strength` 仅在非默认时输出；`mode` 缺省时按 checkpoint 精度自动补（INT4/NVFP4 → `branch`）。
  - `frames` 合法性在 spec 层已吸附，builder 不再修正。
  - `mask` 修饰组合为 `<path>:invert:grow=8:feather=12`（顺序固定）。
  - `size` 与 `width/height` 互斥：有显式宽高时输出宽高。
  - `extraArgs` 追加到 argv 末尾，由校验规则 27 检查未知 flag。
- **命令预览**：前端展示可执行文件 + 参数的可视化转义版本（每行一个参数），并提供复制、导出 `.ps1` / `.bat`。

#### 6.6.3 示例（Ref2VA 角色替换）

```json
{
  "specVersion": 1,
  "mode": "ref2va-swap",
  "model": {
    "checkpoint": "minimax_h3_ref2va_int4.safetensors",
    "loras": [{ "path": "h3_swap_int4.safetensors", "strength": 0.9, "mode": "branch" }]
  },
  "refs": [
    { "id": "r1", "kind": "image", "path": "D:/assets/dama.png", "sizeExpr": "0.92mp" },
    { "id": "r2", "kind": "video", "path": "D:/assets/crush.mp4", "sizeExpr": "0.28mp" },
    { "id": "r3", "kind": "audio", "path": "D:/assets/crush.wav" }
  ],
  "prompt": { "text": "subject_definitions: …\nsummary: …", "fileMode": true },
  "sampling": { "sampler": "lcm", "steps": 6, "cfg": 1.0, "shift": "12/3" },
  "output": { "dir": "D:/out", "size": "0.92mp", "frames": 73, "seed": 42 },
  "audio": { "mode": "forced" },
  "quant": { "dit": "w4a8" }
}
```

### 6.7 校验规则引擎

#### 6.7.1 双端共享

> **实现现状（2026-12-12）**：**不是**双端共享。规则只在后端 `app/validate.py` 实现（34 条，含故事板的
> `V30`），前端没有 `resources/validation/rules.json`，也**没有 TS 侧规则**（`web/src/lib/spec.ts` 只有输入时的
> 吸附预览 `nearestGrid` / `nearest32`，不参与判定）。前端 250ms 防抖调 `/api/validate` 拿权威结果
> （故事板编辑器用 `/api/storyboards/preflight`，同一套规则）；`/api/jobs` 入队前再校验一次，
> 命中阻断即拒绝（`JOB_SPEC_BLOCKED`）。

- 目标（未实现）：规则元数据用 JSON 描述 + 双端同名实现 + CI 一致性测试。
- 实际：后端唯一权威；前端只做展示与快速预览。

#### 6.7.2 Issue 结构

> **实现现状**：字段与下面一致（`code` / `ruleId` / `level` / `field` / `message` / `hint` / `fix`），
> `fix.kind` 取值就是 `set | clear | download | openSettings | switchMode`。新增 `V22_*` 系列共用 ruleId 22。

```ts
type Issue = {
  code: string;                 // "V03_FRAMES_GRID"
  ruleId: number;               // features.md §6 的编号
  level: "block" | "warn" | "info";
  field?: string;               // "output.frames" / "refs.2.kind" / "inpaint.mask"
  message: string;              // 一句话说明现象
  hint?: string;                // 为什么
  fix?: {
    kind: "set" | "clear" | "download" | "openSettings" | "switchMode";
    label: string;
    value?: unknown;
    route?: string;
  };
};
```

**字段定位约定**：`field` 是 spec 的点路径；DOM 上带 `data-field="<field>"`。点击问题 → 找到该元素 → `scrollIntoView` → 聚焦 → 高亮。
**未实现**：`document.getElementById('f:<field>')` 这套 id 约定（实际用 `data-field` 属性选择）。

#### 6.7.3 分级与展示

| 级别 | 底部校验条 | 生成按钮 | 处理 |
|---|---|---|---|
| block | 红色计数 | 禁用（tooltip 说明） | 必须修复 |
| warn | 黄色计数 | 可用 | **未实现**：确认弹窗与"本次不再提醒"——警告不阻断，直接可点 |
| info | 灰色计数 | 可用 | 仅提示 |

**多错误**：底部展开为列表；点问题里的字段路径会 `scrollIntoView` + 闪一下（1.6s）。**未实现**：按字段顺序排序、"第一个问题"跳转按钮。
**自动修复**：对 `fix.kind ∈ {set, clear}` 的规则（帧数吸附、32 倍数取整、LoRA 补 `branch`、cfg≤1 清空负面提示词）给"修复"按钮；`openSettings` / `switchMode` / `download` 给跳转按钮。修复后重新校验。✅


### 6.8 任务运行器

#### 6.8.1 队列与调度

- 全局单 GPU 锁：同一时刻最多 1 个 `render` 任务（`JobRunner` 单 worker 线程串行消费）。✅
- `serve` 运行时：新建本地渲染任务 → 警告"serve 正在占用显存"。**已实现**（`V26_SERVE_RUNNING` 由 `ServeManager.is_running()` 驱动；工作台弹「停止 serve 并继续」，批量生成直接拒绝）。
- 队列状态机：

```
queued → running → succeeded
                 ├→ failed
                 └→ cancelled
queued → cancelled
running → interrupted（应用崩溃/被杀，重启后标记）
```

- 重启恢复：`running` 状态且 PID 已消失 → 标记 `interrupted`，不自动重跑；UI 提供"重跑"。✅
- 幂等：任务 id 为 UUID（`uuid4`）。**未实现** `clientRequestId`（重复提交会创建多个任务）。

#### 6.8.2 子进程启动

```python
argv = [tela_exe, *built_args]
env = os.environ.copy()
env.update(selected_env)          # TELA_*, 代理（HTTP(S)_PROXY）；仅注入子进程
env["NO_COLOR"] = "1"             # 日志去 ANSI，保留纯文本
proc = subprocess.Popen(
    argv,
    cwd=job_dir,
    env=env,
    stdout=subprocess.PIPE,
    stderr=subprocess.STDOUT,
    creationflags=CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
    bufsize=0,
)
assign_to_job_object(proc)        # 失败仅告警，降级为 taskkill
```

> **实现现状**：`env` 里**没有 `HF_*`**（`HF_ENDPOINT` / `HF_TOKEN` / `NO_PROXY` 都没实现），
> 只有 `TELA_MODELS` / `TELA_CACHE` / `TELA_OUTPUT_DIR` / `COMFYUI_MODELS` / `NO_COLOR`
> 以及非空时才注入的 `HTTP_PROXY` / `HTTPS_PROXY`。

- **实现现状**：runner 在引擎能力含 `--preview` 时**显式追加 `--preview on`**。真机 `tela 0.4.27` 实测：管道（非 TTY）下 `auto` 不输出任何进度，只有 `on` 才给 `step n/m` HUD。不传 `--preview off` 的顾虑（可能与未来版本行为冲突）仍然成立，所以只用 `on`，不用 `off`。
- **实现现状（采样预览，`0.12.1`）**：按引擎能力与资产选值——0.5.22 且模型根
  `vae_approx/`（或 `vae/`）有 `taeh3*.safetensors` 时追加 `--preview vae:fps=4`；
  缺文件或设置关闭时追加 `--preview linear`（HUD 仍承载 `step n/m`）；旧引擎回退 `on`。
  `app/preview.py` 同时支持 ANSI truecolor 半块与 Kitty APC 两种传输，约 4 帧/秒写入
  `<jobDir>/preview.png` 并发布 `job.preview`（含 `source` / `transport` / `fps`）；
  `GET /api/jobs/{id}/preview` 只服务该任务的文件。像素流不会进入 `run.log`，
  解析失败或设置关闭时只是没有预览，不影响渲染。ANSI 约 120–160 px 宽，Kitty 512/768 px
  长边，都是采样预览而不是最终画质。
- 输出按字节读取 → `utf-8` 解码（`errors="replace"`）→ 去 ANSI → 按 `\r` / `\n` 切行（支持进度行回车刷新）。
- 日志同时写 `run.log`（带时间戳与 stream 标记）与环形缓冲。

#### 6.8.3 取消与进程树

1. `TerminateJobObject(job)` → 覆盖 tela 及其 ffmpeg 子进程。
2. 等待 3s；未退出 → `taskkill /PID <pid> /T /F`。
3. 再等 2s；仍未退出 → 报告"取消失败"并保留 PID 供手动处理。
4. 清理：删除 `jobDir/tmp`；未完成的产物不进入作品库。

> **未实现**：第 5 步的显存释放检查（取消后不读 nvidia-smi，也不会提示"显存可能未释放"）。

#### 6.8.4 进度解析

| 来源 | 解析方式 | 展示 |
|---|---|---|
| `tela serve` | `GET /v1/videos/{id}` 的 `progress`（0–100） | **应用不消费**（服务页只展示端点；没有在线任务面板） |
| `tela render` 日志 | `app/jobprobe.py` 的正则：`step n/m`、`frame n/m`、`NN %`；无匹配时 `stage_of()` 映射成 `loading / encoding / decoding / saving` | 有匹配 → 阶段 + 百分比；无匹配 → 不确定进度条 + 已用时长 + 最近活动时间 |
| 文件增长 | 监控输出文件大小 | **未实现** |

**原则：不伪造百分比。** 无法解析时明确显示"进行中（无结构化进度）"。

> **实现现状**：**没有** `resources/progress/<ver>.json` 这种版本化正则配置——正则直接写在
> `app/jobprobe.py` 里。`done n/m` 完成行**刻意不解析**（它按「分窗口」计数，不是最终进度）。
> 下面的 JSON 只是当时的设计示意，仓库里不存在这个文件。

```json
{
  "patterns": [
    { "re": "\\[step\\s+(\\d+)/(\\d+)\\]", "phase": "denoise", "step": 1, "total": 2 },
    { "re": "window\\s+(\\d+)/(\\d+)", "phase": "window", "step": 1, "total": 2 },
    { "re": "(\\d+(?:\\.\\d+)?)\\s*(?:it/s|s/it)", "phase": "denoise", "rate": 1 }
  ],
  "phases": ["load", "encode", "denoise", "decode", "mux"]
}
```

#### 6.8.5 资源采样

> **未实现**：runner **不**采样显存。没有 nvidia-smi 轮询、没有指标曲线、没有峰值显存落库。
> 显存只有开跑前由 `app/estimate.py` 给出的**预估**。

- 设计目标：每 1s `nvidia-smi --query-gpu=memory.used,...`，采样序列入 SQLite，详情页画折线，保留峰值。
- 采样失败（驱动异常）→ 降级为"不可用"，不阻塞任务。

#### 6.8.6 失败诊断映射

> **实现现状**：`app/diagnose.py` 有 **17 条**规则（`JOB_OOM`、`JOB_DISK_FULL`、`JOB_PERMISSION`、
> `JOB_VAE_MISSING`、`JOB_TEXT_ENCODER_MISSING`、`JOB_PATH_UNENCODABLE`、`JOB_STORYBOARD_SHOT_INVALID`、
> `JOB_MODEL_MISSING`、`JOB_GPU_KERNEL_MISSING`、`JOB_GPU_UNSUPPORTED`、`JOB_DRIVER_OLD`、
> `JOB_FFMPEG_MISSING`、`JOB_UNPRUNED_FEATURE`、`JOB_UNPRUNED_ENGINE`、`JOB_WEIGHTS_CORRUPT`、
> `JOB_PROMPT_MISSING`、`JOB_BAD_ARGUMENT`）。
> 下表最后一行「退出码非 0 且无匹配」是回退行为，不是独立规则。**没有**「内置 ffmpeg 修复」这个动作
> （ffmpeg 不内置，提示文案是「把 ffmpeg.exe / ffprobe.exe 放进系统 PATH」）。

| 特征 | 诊断 | 建议动作 |
|---|---|---|
| `out of memory` / `cudaErrorMemoryAllocation` | 显存不足 | 降低分辨率/帧数、切 6–12 GB 档、开 spark、减窗口 |
| `no such file` + `diffusion_models` | 模型缺失 | 打开缺失模型下载 |
| `no kernel image is available` | 引擎包缺少当前架构内核（`JOB_GPU_KERNEL_MISSING`） | RTX 20 / GTX 16 按 `-DCMAKE_CUDA_ARCHITECTURES=75` 自编译并导入 zip；其他卡检查引擎包与驱动 |
| `CUDA driver version is insufficient` | 驱动过旧 | 打开 NVIDIA 驱动下载页 |
| `ffmpeg` / `ffprobe` not found | 编码器缺失 | **提示把 ffmpeg 放进 PATH**（不内置） |
| `safetensors` / `header` / `checksum` | 权重损坏 | 重新校验/下载 |
| `invalid value` / `unknown argument` | 参数不被当前引擎支持 | 打开能力表与命令预览 |
| `Access is denied` / `PermissionError` | 路径权限 | 换输出目录/以当前用户目录输出 |
| `No space left` | 磁盘满 | 清理缓存/换盘 |
| 退出码非 0 且无匹配 | 未知错误 | 展示原始末尾 50 行 + 导出诊断包 |

### 6.9 服务管理器（`tela serve`）

> **实现现状（2026-12-15，`0.9.0`）**：本节已落地为 `app/serve.py` 的 `ServeManager` 与
> `#/serve` 页面。真实引擎 0.5.18 已实测启动 / `/health` / `/free` / 停止；I05 在线试调仍未做。
> 与下文差异：就绪判定必须看 `ready === true`（引擎加载中也会回 200），`/free` 在加载中返回 500。

- 启动参数：`serve --listen 127.0.0.1:<port>` + checkpoint/quant/LoRA/`--preload-codecs` + CRF/pix-fmt。
- 启动流程：端口检测 → 拉取日志 → 轮询 `GET /health`（500ms 间隔，最长 120s）→ `ready`。
- 状态：`stopped` / `starting` / `ready` / `degraded` / `stopping` / `failed`。
- 面板展示：PID、端口、运行时长、VRAM、模型、`/health` 原始字段（折叠）、最近日志。
- 释放显存：`POST /free`，展示回收前后数值。
- 与本地渲染互斥：serve 运行时，工作台的"开始生成"变为提示入口；选择"停止 serve 并继续"会先优雅停止再入队。
- 局域网监听：需在设置中显式开启并二次确认，提示安全风险；默认仅 127.0.0.1。
- 退出应用：先 `POST /free` 再终止进程（3s 优雅 → 强杀）。

### 6.10 媒体与文件服务

- `/api/files` 仅允许 `TELA_OUTPUT_DIR`、`TELA_MODELS`、任务 `assets`、用户显式选择的只读目录。
  - 解析 `realpath` 后必须位于允许根内；拒绝 `..`、符号链接逃逸、Windows 设备路径（`\\?\`、`\\.\`）。
- 支持 `Range`（206），用于视频拖动；响应头包含 `Accept-Ranges`、`Content-Range`、`Cache-Control: private, max-age=3600`。
- 缩略图：
  - 图片：`app/thumbs.py` 用 **GDI+（ctypes）** 生成，**不是 Pillow**（没有新增依赖）；输出 PNG 缓存，不是 webp。
  - 视频：检测到 ffmpeg（设置指定 / 全局 `PATH` / 应用安装的 `tools/ffmpeg/bin`）时在 1 s 处抽一帧
    （短视频 seek 越界则回退 0 s），缩放为 PNG；没有 ffmpeg 时 `/api/files/thumb` 返回 415，前端显示占位。
  - 音频：没有画面可抽，始终 415 / 占位。
  - 缓存键：`path + mtime + size`；**没有 LRU 500 MB 清理**。
- ffprobe 结果：按需调用（`shutil.which("ffprobe")`），**没有 24h 缓存**；缺 ffprobe 时返回 `{}`。

### 6.11 数据模型（SQLite）

> **实现现状（2026-12-09）**：下面是**设计草案**，实际两套 schema 是分开的两个库，
> 且都只建了真正用到的表和列（以 `app/jobs.py` / `app/library.py` 的 `_SCHEMA` 为准）：
>
> - `jobs/index.sqlite3`：`jobs`（`id`、`status`、`mode`、`title`、`created_at`、`created_epoch`、
>   `started_at`、`finished_at`、`duration_s`、`exit_code`、`pid`、`engine_version`、`output_path`、
>   `error_json`、`spec_json`、`argv_json`）+ 索引 `jobs_status_created`。后续增量列由“打开时补列”迁移。
>   **没有** `artifacts` / `recipes` / `downloads` / `event_seq` 表；SSE 事件序号只在内存里。
> - `library/index.sqlite3`：`items`（`key`、`kind`、`width`、`height`、`frames`、`duration_s`、
>   `size_bytes`、`created_at`、`seed`、`prompt`、`model`、`mode`、`spec_json`、`argv`、
>   `favorite`、`tags`、`engine`、`elapsed_s`、`indexed_at`）+ `dismissed`（删除过的路径，避免重扫复活）。
>   **没有** `thumb_path`（缩略图走文件缓存 + 按 path/mtime/size 命中）。
> - 下载状态**不入库**：在内存里的 `DownloadsService`，`.part.json` 只记 URL / ETag / 字节数与时间戳。
> - **`peak_vram_mb` 没有实现**（runner 不采样显存），所以任务与作品都没有峰值显存字段。

```sql
-- 任务
CREATE TABLE jobs (
  id TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  started_at TEXT, finished_at TEXT,
  type TEXT NOT NULL,              -- render | refmod | quantize
  mode TEXT,
  status TEXT NOT NULL,            -- queued|running|succeeded|failed|cancelled|interrupted
  engine_version TEXT,
  spec_json TEXT NOT NULL,
  argv_json TEXT NOT NULL,
  output_path TEXT,
  seed INTEGER,
  duration_s REAL, peak_vram_mb INTEGER,
  error_code TEXT, error_excerpt TEXT,
  client_request_id TEXT UNIQUE
);
CREATE INDEX jobs_status_time ON jobs(status, created_at DESC);

-- 产物
CREATE TABLE artifacts (
  id TEXT PRIMARY KEY,
  job_id TEXT REFERENCES jobs(id) ON DELETE SET NULL,
  path TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL,              -- video | image
  width INTEGER, height INTEGER, frames INTEGER,
  duration_s REAL, size_bytes INTEGER,
  created_at TEXT NOT NULL,
  seed INTEGER, prompt TEXT,
  model TEXT, mode TEXT,
  thumb_path TEXT,
  favorite INTEGER DEFAULT 0
);
CREATE INDEX artifacts_time ON artifacts(created_at DESC);
CREATE INDEX artifacts_kind ON artifacts(kind);

-- 配方
CREATE TABLE recipes (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT,
  spec_json TEXT NOT NULL, created_at TEXT, updated_at TEXT
);

-- 下载
CREATE TABLE downloads (
  id TEXT PRIMARY KEY, model_id TEXT NOT NULL,
  url TEXT, target_path TEXT NOT NULL,
  total_bytes INTEGER, done_bytes INTEGER DEFAULT 0,
  state TEXT NOT NULL,             -- queued|running|paused|verifying|done|failed
  error TEXT, updated_at TEXT
);

-- 事件序号（SSE id）
CREATE TABLE event_seq (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, kind TEXT);

-- 搜索（FTS5 不可用时回退 LIKE）
CREATE VIRTUAL TABLE artifacts_fts USING fts5(
  prompt, model, mode, content='artifacts', content_rowid='rowid'
);
```

**迁移**：`PRAGMA user_version` 递增；每次启动在事务内执行迁移；失败则备份 db 并重建索引（提示用户）。

**搜索同步**：`artifacts_fts` 在 `artifacts` 插入/更新/删除时由应用层同步（或使用触发器）；若运行环境未编译 FTS5，自动降级为 `prompt LIKE ?` 并提示搜索能力受限。

**写入策略**：WAL + `synchronous=NORMAL`；批量写入合并（下载进度每 2s 一次）；日志不写库（只在文件与内存环形缓冲）。

### 6.12 设置与密钥

**settings.json（节选）**

> **实现现状（2026-12-10）**：以下 JSON 是**设计草案**。实际 `DEFAULT_SETTINGS`（`app/config.py`）只有
> `schema / paths{models,comfyui,cache,output} / engine{keepZip} / download{mirror,proxy} /
> ui{theme,language,checkOnStart,startPage,preventSleep} / library{sidecar}`。
> 没有 `network` 段（代理在 `download.proxy`）、没有 `engine.channel / autoCheck`（引擎没有发布通道概念；
> 启动检查更新在 `ui.checkOnStart`）、没有 `advanced` 段（`devtools` 从来没有读者，已删除；DevTools 仍只由
> `--dev` 打开）、没有 `download.connections / concurrency / limitMbps`、没有 `run` 段（阻止休眠在
> `ui.preventSleep`）、没有 `paths.strictModelsRoot`。前端 `web/src/lib/types.ts` 的 `SettingsFile` 必须与之同步。

```json
{
  "schema": 1,
  "paths": {
    "models": "", "comfyui": "", "cache": "", "output": "",
    "strictModelsRoot": false
  },
  "engine": { "channel": "stable", "autoCheck": true, "keepZip": false },
  "download": { "mirror": "huggingface", "connections": 4, "concurrency": 2, "limitMbps": 0 },
  "network": { "proxy": "", "noProxy": "127.0.0.1,localhost" },
  "ui": { "theme": "dark", "density": "compact", "language": "zh-CN", "reduceMotion": false },
  "run": { "defaultVramBudget": "auto", "blockSleep": true, "notify": true, "autoOpenResult": true },
  "advanced": { "devtools": false, "logLevel": "info" }
}
```

- 原子写：`settings.json.tmp` → `os.replace`；读取兼容 UTF-8 BOM。
- 密钥：`HF_TOKEN` 使用 Windows DPAPI（`CryptProtectData`，当前用户范围）存入 `secrets.dat`；永不写入日志、导出配置时脱敏。**（未实现）** `app/paths.py` 已经预留了 `secrets_path()`，但没有任何读写代码，也没有 DPAPI 调用；`HF_TOKEN` 目前完全不被支持。已实现的部分是诊断包脱敏（`server.py` 的 `_redact()` 把 `token` / `secret` / `password` / `apikey` 类键名替换成 `***`）。
- 配置导入/导出：导出为 JSON（不含密钥）；导入时校验 schema 并提示将覆盖项。**（未实现）**
- 环境变量面板：展示"本次生效环境"（键值表），敏感值显示为 `••••`；仅注入子进程，不修改系统环境。**（部分实现）** 设置页「路径」底部的「生效环境变量」表已展示 `TELA_MODELS` / `TELA_CACHE` / `TELA_OUTPUT_DIR` / `NO_COLOR` / `COMFYUI_MODELS` / `HTTP(S)_PROXY`，但**没有 `••••` 掩码**（代理以明文显示，因为它本来就写在 `settings.json` 里）。

---

## 7. 前端设计

> 设计依据：ui-ux-pro-max 检索结果（Modern Dark 风格、密度 8/10、Dashboard 字体配对）+ 桌面工具的实际信息密度。所有决定均以"高密度 + 低干扰 + 可键盘操作"为优先。

### 7.1 应用外壳

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ 原生标题栏（深色，DWM immersive dark）                                        │
├──────────┬───────────────────────────────────────────────────────────────────┤
│          │ 顶部状态条 48px                                                  │
│  侧边栏   │  GPU 型号 · 显存 · 驱动 · 引擎版本 · 模型状态 · 通知 · 设置         │
│  208px    ├───────────────────────────────────────────────────────────────────┤
│          │                                                                   │
│  生成     │                        页面内容区                                 │
│  队列     │                                                                   │
│  作品库   │                                                                   │
│  资产     │                                                                   │
│  工具     │                                                                   │
│  服务     │                                                                   │
│  设置     │                                                                   │
│          │                                                                   │
│  ──────   │                                                                   │
│  磁盘/版本 │                                                                   │
├──────────┴───────────────────────────────────────────────────────────────────┤
│ 底部操作条 40px：校验摘要 · 命令预览 · 日志 · 取消 / 开始生成                  │
└──────────────────────────────────────────────────────────────────────────────┘
```

- **最小窗口** 1280×800；默认 1440×900；记住位置但校验落在可见屏幕内。
- 侧边栏可折叠为 56px 图标栏（tooltip + 快捷键）；折叠状态持久化。
- 页面切换使用**手写 hash 路由**（`web/src/lib/router.ts`）。这里早期写的是 `createHashRouter`（React Router），**实际没有引入 React Router**：WebView2 无地址栏，自己解析 `location.hash` 最轻量，也避免多一层依赖。
- **单一主操作**：底部右侧"开始生成"是唯一主按钮；其他页面同理（队列=暂停、服务=启动）。
- 底部操作条始终可见，校验与运行状态不随页面滚动消失。

> **实现现状（2026-12-09）**：实际外壳与上图有出入，以代码为准。
> ① **没有独立的顶部状态条**：总览页（`#/`）用卡片展示 GPU / 驱动 / 引擎 / 模型状态，
> 各页面顶栏只有标题与页面级操作。② **底部操作条不是全局的**：它只存在于工作台
> （校验摘要 + 命令预览 + 开始生成）；队列详情把日志放在右侧面板。
> ③ 侧边栏折叠与宽度记忆已实现；导航项为 总览 / 生成 / 队列 / 作品库 / 资产 / 配方 / 工具 / 服务(M6) / 设置
> （工具是真实页 `#/tools`，故事板 / 提示词助手 / RefMod / 局部重绘 · FaceFix 均可用）。

### 7.2 设计系统

#### 7.2.1 色彩令牌

| 令牌 | 值 | 用途 | 对比度（实测） |
|---|---|---|---|
| `--bg` | `#0B0E14` | 应用底色 | — |
| `--bg-inset` | `#090C11` | 日志、编辑器、预览黑场 | — |
| `--surface-1` | `#11151D` | 面板、侧边栏 | — |
| `--surface-2` | `#161B24` | 卡片、输入框 | — |
| `--surface-3` | `#1C222D` | 弹层、悬浮、选中行 | — |
| `--border-subtle` | `#232A36` | 分隔线 | 非文本，装饰 |
| `--border` | `#2E3746` | 卡片、分隔线（装饰性） | 非文本，装饰 |
| `--border-strong` | `#3C4757` | 悬停、聚焦前状态 | 非文本 |
| `--border-control` | `#5A6A80` | 输入框、按钮等**可交互控件边界** | 3.13:1（surface-2），满足非文本 3:1 |
| `--text` | `#E8EDF5` | 正文 | 16.43:1（bg）· 14.69:1（surface-2） |
| `--text-muted` | `#9AA6B8` | 次要说明 | 7.84:1 · 7.01:1 |
| `--text-faint` | `#7A8698` | 占位、元信息 | 5.23:1 · 4.68:1 |
| `--accent` | `#F0B45E` | 主操作、活动导航 | 10.48:1 |
| `--accent-hover` | `#F7C377` | 主操作悬停 | 12.0:1 |
| `--accent-press` | `#D99E45` | 主操作按下 | — |
| `--on-accent` | `#1A1206` | 主按钮文字 | 10.06:1 |
| `--focus` | `#7FA6FF` | 焦点环（2px + 2px offset） | 8.10:1 |
| `--success` | `#3FB950` | 成功、就绪 | 6.80:1（surface-2） |
| `--warn` | `#D9A441` | 警告 | 7.68:1 |
| `--danger` | `#F85149` | 错误、危险按钮底 | 5.15:1 |
| `--danger-text` | `#FF7B72` | 错误文本 | 6.85:1 |
| `--info` | `#58A6FF` | 信息、链接 | 6.83:1 |

**用色规则**

- 琥珀色 `accent` 只用于：主按钮、活动导航指示、关键进度、选中强调。**不**用于成功状态（避免与绿色混淆）。
- 状态永远"颜色 + 图标 + 文案"三重编码，不单靠颜色。
- 大面积背景不使用高饱和色；日志中的错误行用左侧 2px 竖线 + 文本色，而非整行红底。
- 渐变仅用于预览空态与引导页（`linear-gradient(180deg, #0B0E14, #11151D)`），工作区保持纯色以防干扰内容判断。
- **浅色主题「晨曦」已实现**：暖纸底 `#F3EFE6` / 面板 `#FFFDF8` / 深墨文字 `#1E232B`；以 `html[data-theme="light"]` 覆盖语义令牌，组件不写死颜色。浅色下 `--accent` 为 `#955700`、`--accent-strong` 为 `#743F00`、`--focus` 为 `#1D4ED8`，控件边界 `#857D6F`；正文 / 次要文本在全部浅色表面上均 ≥4.5:1，控件边界 3.7:1。深色「夜幕」保持原电影感配色。
- **赛博主题「霓虹」已实现（2026-12-20）**：深空靛蓝底 `#070A14` / 面板 `#0C1322` / 卡片 `#111A2C`，正文冷白 `#E9F4FF`（15.6:1），次要文本 `#7E99BC`（5.9:1），控件边界 `#4A7AAE`（3.9:1），霓虹青 `#22D3EE` 仅用于主操作、活动导航、焦点环（9.6:1）与进度/选中态。品红只出现在 body 极低透明度的辉光里，不用作品红文字。叠层与面板用半透明深靛「玻璃」，`.app-shell::after` 一条 1px 霓虹渐变顶线；发光只加在主按钮、活动导航、卡片图标、进度条与 logo 上，表单区域保持平面以保证可读性。实心危险徽标用新增令牌 `--danger-ink`（`#2B0610`）而不是白字。

#### 7.2.2 字体与字号

| 角色 | 字体栈 | 字号/行高 | 字重 | 用途 |
|---|---|---|---|---|
| UI | `"Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI", sans-serif` | 13/20 | 400 | 正文、控件 |
| UI 强调 | 同上 | 13/20 | 600 | 分组标题、按钮 |
| 标题 2 | 同上 | 16/24 | 600 | 页面标题、卡片标题 |
| 标题 1 | 同上 | 20/28 | 600 | 向导、空态主标题 |
| 小字 | 同上 | 12/18 | 400 | 辅助说明、时间戳 |
| 微字 | 同上 | 11/16 | 500 | 徽标、表头（仅大写英文） |
| 等宽 | `"Cascadia Mono", "Consolas", "JetBrains Mono", monospace` | 12/18 | 400 | 命令、日志、路径、seed |
| 数字 | UI + `font-variant-numeric: tabular-nums` | 13/20 | 500 | 显存、耗时、帧数 |

- 不内置字体文件（避免 +10 MB 与许可问题），使用系统字体；中英文混排由 `Microsoft YaHei UI` 兜底。
- 日志默认 12px，可调 11/12/13；长行不换行、横向滚动，保留列对齐。
- 正文行宽在说明性面板限制 78ch；表单与日志不受限。

#### 7.2.3 间距、尺寸、圆角、阴影、动效

| 令牌 | 值 | 说明 |
|---|---|---|
| 间距阶 | 2 / 4 / 6 / 8 / 12 / 16 / 20 / 24 / 32 / 40 / 48 | 4 的倍数为主，2 用于图标对齐 |
| 控件高 | 28（sm）/ 32（md）/ 36（lg） | 桌面指针精度，非触摸 44 |
| 行高（表格） | 32（紧凑）/ 40（舒适） | 默认紧凑 |
| 圆角 | 4（徽标）/ 6（输入、按钮）/ 8（卡片）/ 10（弹层）/ 14（对话框） | 统一，不随机 |
| 边框 | 1px | 高 DPI 下使用 `0.5px` 视觉由缩放处理 |
| 阴影 1 | `0 1px 2px rgba(0,0,0,.40)` | 卡片悬浮 |
| 阴影 2 | `0 8px 24px rgba(0,0,0,.45)` | 弹层、命令面板 |
| 动效 快 | 120ms `cubic-bezier(.2,.8,.2,1)` | 悬停、按下 |
| 动效 标准 | 180ms 同上 | 展开、抽屉、切换 |
| 动效 慢 | 240ms 同上 | 对话框进入 |
| 减弱动效 | `prefers-reduced-motion: reduce` → 0ms | 同时提供应用内开关 |

- 只动 `transform` 与 `opacity`；不动宽高与布局。
- 面板展开使用高度过渡会引发布局抖动，改为内容淡入 + 即时占位。
- 骨架屏仅用于首屏与作品库缩略图；任务进度使用真实状态，不用假动画。

#### 7.2.4 图标与插图

- 统一 `lucide-react`，描边 1.5px，尺寸 16/18/20；**不使用 emoji 作为结构图标**。
- 状态图标固定：成功 `CheckCircle2`、警告 `AlertTriangle`、错误 `XCircle`、信息 `Info`、运行中 `Loader2`（旋转）。
- 空态插图使用线性几何图形 + 一句行动指引，不使用拟物插画。

#### 7.2.5 密度与布局规则

- 桌面密度档 8/10：面板内边距 12，卡片间距 8，表单行高 32。
- 三栏工作台可调整：左栏 320–480（默认 380），右栏 280–420（默认 320），中栏自适应最小 560。
- 分隔条可拖动，双击复位；宽度持久化。
- 断点：< 1360 隐藏右栏（改为抽屉）、< 1180 折叠侧边栏；不做移动端布局。

### 7.3 组件清单

> **实现现状（2026-12-09）**：实际组件在 `web/src/components/` 下，比这份清单朴素得多。
> **已实现**：`AppShell`、`Sidebar`、`TopBar`、`Toaster`、`Card`、`Badge`、`StatusPill`、`Button`、`IconButton`、
> `Field`、`Input`、`Select`、`PathPicker`、`Switch`、`Tooltip`、`Dialog`、`ConfirmDialog`、`EmptyState`、
> `Skeleton`、`IssueList`、`CommandBlock`、`LogPanel`、`MediaPreview`、`PromptEditor`（textarea）、`RefSlot`。
> **未实现**：`TopStatusBar`、全局 `BottomActionBar`、`SplitButton`、`SegmentedControl`、`Slider`、
> `KeyValueEditor`、`Sparkline`、`DropZone`、自定义 `VideoPlayer`、`ImageZoom`、`CompareSlider`、`Filmstrip`、
> `MaskCanvas`、`JsonEditor`、`CommandPalette`、`DataTable` / `VirtualGrid`、`EndpointDoc`。
> 也就是说：**拖放、遮罩画布、对比滑杆、命令面板、虚拟表格这些都不存在**。

| 组 | 组件 | 关键状态 / 说明 |
|---|---|---|
| 外壳 | `AppShell`、`Sidebar`、`TopBar` | 折叠、运行态 |
| 导航 | `NavItem`、模式卡片 + 下拉、`Tabs` | 键盘可达、分组 |
| 基础 | `Button`（primary/secondary/ghost/danger）、`IconButton`、`Switch`、`Select`、`Input` | 禁用态 + `aria-disabled` |
| 表单 | `Field`（label + 控件 + 提示 + 错误）、`PathPicker` | 标签始终可见；错误在字段下方 |
| 展示 | `Card`、`Badge`、`StatusPill`、进度条、`Tooltip`、`Kbd` | 数字等宽；无百分比时只显示阶段文案 |
| 媒体 | `RefSlot`、`MediaPreview` | 原生 `<video controls>`；图片直出 |
| 编辑器 | `PromptEditor`（textarea + 六段分区） | 草稿自动保存 |
| 反馈 | `InlineAlert`、`IssueList`、`Toast`、`ConfirmDialog`、`EmptyState`、`Skeleton` | `aria-live="polite"` |
| 浮层 | `Dialog`、`Tooltip` | Radix 焦点陷阱；Esc 关闭 |
| 专用 | 引擎版本卡、更新面板、下载卡、任务行、`LogPanel`、`CommandBlock` | 见页面规格 |

**组件契约**

- 所有交互元素必须有可见焦点环；禁止 `outline: none` 无替代。
- 所有图标按钮必须有 `aria-label` 与 tooltip。
- 所有异步按钮：点击后进入 loading（禁用 + spinner），失败恢复并就地显示错误。
- 所有破坏性操作：红色语义 + 二次确认 + 明确后果（是否删除文件）。

### 7.4 页面规格

#### 7.4.1 生成工作台（P0）

```
┌────────┬───────────────────────────────┬──────────────────────────────┬────────────────┐
│ 侧边栏  │ 左栏 380                       │ 中栏（预览舞台）               │ 右栏 320        │
│        ├───────────────────────────────┼──────────────────────────────┼────────────────┤
│ 生成 ●  │ [模式：角色替换 Ref2VA  ⌄]      │ 结果 | 参考 | 对比            │ 模型            │
│ 队列   │                               │ ┌──────────────────────────┐ │  checkpoint ▾   │
│ 作品库  │ 素材槽                         │ │                          │ │  LoRA  + 添加   │
│ 资产   │ ┌─ Picture 1 图片 ──────────┐  │ │                          │ ├────────────────┤
│ 工具   │ │ 缩略图  0.92mp  ⋮         │  │ │        预览画面           │ │ 采样            │
│ 服务   │ └───────────────────────────┘  │ │                          │ │  sampler ▾      │
│ 设置   │ ┌─ Video 1 引导视频 ────────┐  │ │                          │ │  steps  cfg     │
│        │ │ 缩略图  0.28mp  ⋮         │  │ │                          │ │  shift  knots   │
│ ─────  │ └───────────────────────────┘  │ └──────────────────────────┘ ├────────────────┤
│ 24G    │ [+ 添加素材]                   │ ▶ ─────●────── 00:03 / 00:03 │ 精度            │
│ 0.4.34 │                               │ 适应 · 1:1 · 循环 · 帧步进   │  dit / attn /   │
│        ├───────────────────────────────┤                              │  text ▾         │
│        │ 提示词  分区 | 源码            │ 元信息：1280×704 · 73 帧     ├────────────────┤
│        │ subject_definitions      0/∞  │ 4.2s · seed 42 · 12.1 GB     │ 加速 / 显存      │
│        │ summary                 0/∞  │                              │  spark 窗口     │
│        │ retention_analysis      0/∞  │                              ├────────────────┤
│        │ detailed_description    0/∞  │                              │ 输出            │
│        │ overall_soundscape      0/∞  │                              │  size frames    │
│        │ non_diegetic_music      0/∞  │                              │  seed 路径 crf  │
├────────┴───────────────────────────────┴──────────────────────────────┴────────────────┤
│ ✔ 通过  ⚠ 2  ⓘ 1     [命令预览] [日志]                          [取消]  [开始生成 Ctrl+↵] │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

**区域说明**

> **布局现状（2026-12-09）**：实际工作台是**两栏 + 底部条**（`workbench-grid`）：
> 左栏是 模式卡片 / 素材槽 / 提示词编辑器 / 参数面板，底部是校验摘要 + 命令预览 + 开始生成。
> **没有**独立的「预览舞台」中栏，也**没有**可拖动的三栏分隔条（宽度是固定的 CSS 栅格）；
> 结果预览在队列详情与作品库里。

1. **模式选择**
   - 顶部一排模式卡片，分三组：**核心模式**（文生视频+语音 / 单图动画 I2V / 首尾帧 FL2VA /
     多参考生视频 / 16.82 MP 静图 / 4–8 MP 静图）、**扩展视频**（角色替换 Ref2VA / 长视频 /
     pi-H3 1.5 快速）、**专业工具**（Viggle Remake / 量化）。故事板、RefMod 与局部重绘·FaceFix
     不在工作台卡片里：它们需要各自的整页编辑器（`#/tools/storyboard` / `#/tools/refmod` /
     `#/tools/inpaint`）。切换时套用该模式推荐默认值。
   - 新建工作台默认选中**多参考生视频**（`DEFAULT_MODE`，与 `web/src/lib/spec.ts` 的同名常量必须一致）。
   - **未实现**：命令面板式搜索、最近使用置顶；切换模式时也不保留跨模式字段。
2. **素材槽**
   - **按模式显示**（`inputs` 来自 `/api/spec/modes` 的 `MODE_META[mode].inputs`）：
     `refs` 模式显示「添加素材」+ 有序列表；`frames` 模式只显示「首帧」「尾帧」；
     两者都没有（文生视频 / pi-H3 / 故事板 / 量化）→ **整个卡片不渲染**。
     `long-video` 只要 `refs`（长视频可以挂参考素材，但不用首尾帧关键帧）。
     模式元数据还没加载完时按「都显示」处理，避免先闪一下空卡片。
   - 一条有序列表，按 `kind` 自动编号：图片 → `Picture 1..N`，第一个视频 → `Video 1`，第一个音频 → `Audio 1`。
   - 每项显示：缩略图、文件名、尺寸或时长、尺寸修饰 chip（`0.92mp` / `512x512`），以及上移/下移/移除。
   - **未实现**：拖拽排序、从资源管理器/作品库拖入、拖拽手柄、波形显示、"在资源管理器显示"的单项菜单。
   - 类型错误（把 mp4 放进只接受图片的模式）→ 拒绝并说明原因 ✅
   - 视频超过 1 个 → 警告"仅第一个视频作为 guide"。**未实现**
   - 槽位下方实时显示 `<Picture N>` 是否越界 ✅（由校验规则 `V19_PICTURE_RANGE` 承担）
   - **跨模式残留**：切换模式不会清空已有 refs / 首尾帧（模式卡片下方承诺「素材保留」），
     但 `build_args` 仍然会为它们输出 `--ref` / `--first-frame` / `--last-frame`。所以当当前模式
     不显示这些槽却有值时，卡片保留一条提示「仍会随命令提交」并提供「清空」，不让数据隐形生效。

3. **提示词编辑器**
   - 三种视图：
     - **分区模式（默认）**：六个折叠区，每区带标题、官方字段名、一句填写提示、字数；顶部有「插入六段骨架」按钮。
     - **源码模式**：普通 `<textarea>`（等宽字体 + 折行），**没有 CodeMirror、没有行号、没有语法高亮**。早期设计写的是 CodeMirror 6。
     - **分窗模式**（分窗渲染时出现，见下）：按 context window 逐段编辑。
   - 两视图通过解析 `key:` 行同步；无法解析时停在源码模式并提示"结构不完整，暂不能切换分区视图"，不丢内容。
   - **分窗 · N 窗**标签只在 `/api/validate` 的 `windowPlan.windows ≥ 2` 时出现：
     每个窗口一个输入框，标题标出该窗覆盖的时间区间
     （`k·stepFrames/24 .. (k·stepFrames+windowFrames)/24`，末窗按总时长裁切），
     空窗标黄、超出窗口数的段标「多余，会被忽略」，并提供「追加一段」与逐段删除。
     保存时用 ` || ` 把各段拼回 `prompt.text`——引擎按 `\s+\|\|?\s+` 切段，所以分隔符两侧必须留空格；
     空段直接丢弃（引擎把空段当不存在，写出去只会让段数错位）。
     窗口数与时间区间一律取自后端 `window_plan()`，前端不重复算，避免与引擎规划漂移。
     **未实现**：按段拖拽排序、把纯文本自动等分到各窗。后者**计划中**（2026-12-09 记）：
     切分规则没定（按 `[Shot N]` / 时间戳标记切，切不动再按段落均分），**后续可考虑接本地 LLM 改写**——
     让模型读整段脚本 + 窗口数 + 每窗时长，重写成分段提示词，而不是机械切句。
   - 顶部工具：引用计数（`<Picture N>`）、台词标签计数、字符数与行数、六段完成度、草稿状态。
   - 草稿 1.2s 防抖自动保存（存后端 `config/specs/<id>.json`，不是 localStorage）；运行前落盘 `prompt.txt`。
   - `Ctrl+Enter` 运行；**`Ctrl+S` 未实现**。

4. **预览舞台**
   - 现状（2026-12-09）：结果与素材预览都在工作台底部与队列/作品库详情里，**没有独立的「结果 / 参考 / 对比」三标签舞台**。
   - 视频播放使用原生 `<video controls>`，**没有自定义快捷键**（空格 / ←→ / `F` / `L` 都未实现，全屏与倍速用浏览器原生控件）。
   - 空态：显示"还没有结果" + 当前模式说明。
   - 生成中：显示进度、阶段、已用时间；**无结构化进度时不显示假百分比**。
   - **对比视图未实现**（M3 目标）。

5. **参数检查器**
   - 折叠分组：模型 / 采样 / 精度 / 加速 / 显存与窗口 / 音频 / 输出 / 高级。**已实现**（「专家模式」为附加 flags 文本区）。
   - 每个分组标题右侧：`推荐` 徽标（当值等于硬件推荐）或 `自定义`（被修改）+ 恢复按钮。**部分实现**：只有「采样」卡片右上角有一个「恢复推荐」按钮（回到该模式的推荐采样参数），**没有** per-field 的 `推荐`/`自定义` 徽标。
   - 每个控件：label、帮助 tooltip、错误文本。**部分实现**：有 label 与 `field-hint` 文案，**没有**含 CLI flag 名与官方文档链接的 tooltip。
   - 顶部搜索框：输入 flag 名或中文关键词过滤参数。**未实现**。
   - 精度下拉按 GPU 与 checkpoint 过滤：**未实现**（非法组合交给校验规则 `V15`/`V16` 阻断/警告，下拉本身不过滤）。
   - `cfg ≤ 1.0` 时负面提示词折叠并注明"cfg ≤ 1 时不生效"。**已实现**（负面提示词区块显示「（cfg ≤ 1.0，不生效）」）。
   - 显存预估卡片：显示"预计峰值 / 当前档位"，超预算时给建议。**部分实现**：有峰值预估胶囊与分级，**没有**历史同配置实测对比。
   - **时长控件按模式切换**：除长视频外都是 1–15 秒下拉预设（每个选项带推导出的帧数）；
     **长视频是手动输入的秒数框（1–300，默认 30 秒）**，失焦/回车提交并夹取到范围内。
     两个 bounds 与帧数推导都在 `durationBoundsFor()` / `framesForDuration()` 里，前端与
     `app/spec.py` 的 `duration_bounds()` / `frames_for_duration()` 一一对应。

6. **底部操作条与抽屉**
   - **实现现状**：只有工作台底部有一条（校验摘要 + 命令预览 + 开始生成）。日志抽屉在队列任务详情右侧，不是底部可拖拽抽屉。
   - 左：校验摘要（阻断 / 警告 / 提示数），点击展开 `IssueList`。**已实现**。
   - 中：`命令预览` 与 `日志` 两个抽屉开关；**日志抽屉未实现**（日志在队列页）。
   - 命令预览：每行一个参数、可复制、导出 `.ps1` / `.bat`。**已实现**；**「保存为配方」未实现**（配方管理整体未做）；顶部**不显示**"引擎 0.4.34 · 生效环境 3 项"。
   - 右：主按钮状态机
     - `block` → "无法生成"（禁用 + 点击弹出问题列表）**已实现**
     - `warn` → "开始生成"（点击先弹确认，列出警告）**未实现**（警告不阻断，直接可点）
     - `ready` → "开始生成"**已实现**
     - `running` → SplitButton："取消" + "复制为新任务"。**部分实现**：有取消；复制为新任务在队列页的已完成任务上。

7. **交互细节**
   - 所有路径选择使用原生对话框（后端 `POST /api/fs/pick`），同时支持手输。**已实现**（粘贴行为未单独处理）。
   - 输入框失焦时校验。**未实现**：校验由 Spec 变更 250ms 防抖触发，不是失焦。
   - 长任务运行时锁定影响结果的参数。**未实现**：运行中可以继续改草稿，没有「本次已锁定」提示。
   - 参数变更 250ms 防抖后触发校验与命令预览更新。**已实现**（`DEBOUNCE_MS`）。

#### 7.4.2 队列（P0）

| 区域 | 内容 |
|---|---|
| 工具栏 | **只有状态筛选 chips**（全部 / 运行中 / 已排队 / 已完成 / 失败 / 已取消）。**未实现**：暂停队列、恢复、全部取消、清理已完成、按模式筛选 |
| 列表 | 标题、状态、模式、进度条、耗时、产物缩略图、操作（取消 / 重试 / 删除）。**未实现**：引擎版本列、峰值显存列、提示词摘要列 |
| 详情 | 右侧面板：状态卡、运行信息（阶段 / step / 已运行 mm:ss）、日志面板、产物预览、诊断、命令 |
| 批量面板 | **只有 seed 扫描**（入队 N 个 + seed 步进），见 §7.5.5。多维矩阵/笛卡尔积预览未实现 |
| 空态 | "队列为空" + "去生成"按钮 |

- 运行中行顺序按创建时间；显示阶段与 step。**未实现**：钉在顶部、ETA、指标折线。
- 取消：行内按钮 → 二次确认 → 变灰为"取消中"。**已实现**。
- 失败行：显示错误标题 + 建议，展开可见日志尾部。**已实现**（诊断区 + 日志面板）。
- 重启后 `interrupted` 行有明确徽标与"重跑"按钮，不自动重跑。**已实现**。

#### 7.4.3 作品库（P0）

| 区域 | 内容 |
|---|---|
| 筛选栏 | 搜索（名称 / 提示词）、类型、模式、收藏、排序。**未实现**：日期范围、按模型过滤 |
| 视图 | **只有网格**（缩略图 + 时长/分辨率徽标）；没有列表视图，也没有切换 |
| 网格 | 分页 + 「加载更多」；**没有虚拟滚动**；悬停显示快速操作（播放、定位、复现） |
| 详情 | 右侧面板：大图/播放器、参数、命令行、引用素材、耗时、引擎版本、路径、收藏、标签编辑（2026-12-10 已实现）。**未实现**：峰值显存 |
| 批量 | 多选 → 删除（确认）、复制路径、导出元数据 **（未实现：目前只能逐条操作）** |
| 空态 | "还没有作品" + 输出目录路径 + "打开目录" + "去生成" |

- 从作品拖到素材槽 = 作为输入。**未实现**（拖放整体未做，见 L02）。
- 一键复现：加载 spec 到工作台。**已实现**；**「引擎 0.4.33 → 当前 0.4.34」的版本横幅未实现**。
- 缩略图缺失时显示类型占位。**已实现**（视频在检测到 ffmpeg 时抽帧；没有 ffmpeg 或音频显示占位而非报错）。

#### 7.4.4 资产（P0）

> **实现现状（2026-12-09）**：实际资产页**没有标签页**，是单页竖向分区：模型分组列表 → 推荐方案包 → 下载中心（`#/assets/downloads` 进入时自动展开并滚动到下载区）。
> RefMod / 缓存两个设计中的标签页**不存在**；「下载」设计成了页内一个区块，而不是第四个标签。

- 模型：
  - 顶部：重新扫描、打开模型根目录、「下载中心」开关、已配置根列表。**未实现**：严格单根开关、容量条（已用/可用）、独立的模型根选择器（改路径要去设置页）。
  - 列表按角色分组（DiT / 文本编码器 / VAE / LoRA / RefMod），列：名称、精度/量化徽标、大小、来源根（标记「外部目录」）。**未实现**：架构兼容列、引用数列。
  - 不兼容当前 GPU 的模型显示"不适用"徽标。**未实现**（交给校验规则拦）。
  - 缺失文件置顶，附下载按钮与总体积。**已实现**（推荐包 + 缺失列表 + 「去下载」）。
  - 详情抽屉。**部分实现**：下载中心可展开单个文件看目标路径 / revision / 许可 / 校验方式；资产列表本身没有详情抽屉。
- RefMod：**已交付（2026-12-14）**。资产页仍只有只读的 RefMod 角色分组；构建与列表管理在
  `#/tools/refmod`（见 §7.4.6），那里才有重命名 / 回收站。
- 缓存：**已实现**（2026-12-10）：资产页「缓存与磁盘」显示 `TELA_CACHE` 文件数 / 体积 / 最近写入，
  三个路径的磁盘条，清理走回收站（含 `CACHE_UNSAFE` 护栏）。**未实现**：缓存分类明细、重建代价估算。
- 下载：队列（进度、速度、暂停/恢复/取消）、镜像选择、推荐包一键补齐。**已实现**。**不做**（2026-12-10 移出计划）：剩余时间、历史失败、并发与限速设置入口。

#### 7.4.5 服务（P1）

> **实现现状（2026-12-15）**：**整页已交付**（`#/serve`，`0.9.0`）。下面的线框按已实现页面校准：
> 启动表单 / 状态卡 / 释放显存 / 端点表（带 curl 复制）/ 日志尾部 / 局域网二次确认都在；
> **在线试调表单未做**。`serve_running` 来自 `ServeManager.is_running()`，V26 与互斥提示真正生效。

```
┌──────────────────────────────┬──────────────────────────────────────────────┐
│ 状态卡                        │ 端点文档                                      │
│ ● ready   127.0.0.1:8765     │ GET  /health                                 │
│ PID 23144 · 运行 00:12:41     │ GET  /v1/models                              │
│ VRAM 18.4 / 24 GB            │ POST /v1/videos        （202 异步）           │
│ 队列：渲染 0 · 视频 1         │ GET  /v1/videos/{id}                         │
│ [释放显存] [停止服务]         │ GET  /v1/videos/{id}/content                 │
├──────────────────────────────┤ DELETE /v1/videos/{id}                       │
│ 启动参数                      │ POST /free                                   │
│ checkpoint / quant / lora    │                                              │
│ listen / preload-codecs      │ [展开参数说明] [复制 curl] [在线试调]          │
├──────────────────────────────┴──────────────────────────────────────────────┤
│ 服务日志（实时，可暂停/复制/清屏）                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

- 启动前：端口占用检测 + 显存提示；启动后轮询 `/health`，超时给出日志与建议。
- 未启动时显示"启动服务"与用途说明（ComfyUI / 脚本 / Agent 接入）。
- 与本地生成互斥的提示详见 §6.9。
- 局域网监听开关藏在"高级"，开启需输入确认短语并显示风险说明。

#### 7.4.6 工具（P1）

> **排期边界**：本页的入口有三项属于 **M5 · 创作增强**（RefMod / 故事板 / 局部重绘·FaceFix），
> 均已在 `0.13.0` 交付（局部重绘 / FaceFix 为 2026-12-18）。
> **量化向导虽然最终也放在工具页，但排期归 M6 · 平台化**（`tela quantize` 是与 serve 同批的平台能力），
> 所以工具页的预告里不列它。
>
> **实现现状（2026-12-18，局部重绘已交付）**：本页已交付为 `#/tools`（不再是 `#/soon/tools` 占位，
> 旧链接会重定向过来）。**故事板、提示词助手、RefMod 构建器与局部重绘 / FaceFix** 均可用；
> 局部重绘的独立页面是 `#/tools/inpaint`（画布 / 遮罩 / FaceFix / 原音轨 / 结果对比）。

| 工具 | 形态 | 要点 | 里程碑 |
|---|---|---|---|
| RefMod 向导 | 全页三步向导（`#/tools/refmod`） | **已交付（2026-12-14；`0.10.0` 补 F05）**：参考素材 → 概念/描述/保留度/尺寸 → 输出名与预检（路径、重名、预计体积/耗时）；右侧已有列表（重命名 / 回收站 / 定位）；规则 `V31`；页头批量创建（一图一任务，上限 50）与外部导入（校验 `refmod_meta`，同名可覆盖） | M5 ✅ |
| 故事板 | 全页编辑器 | **已交付（`0.6.0`，`#/tools/storyboard`）**：镜头卡片列表 + 横向时间轴；每镜 `prompt` / `frames` / `seconds` / `seed` / `prompt_neg`；三种时长模式（跟随全局 / 指定帧数 / 指定秒数）；导入导出 `storyboard.json`；整板一次渲染；规则 `V30`。**`prev` 串接未实现**——引擎 0.5.18 把 `prev` 当未知选项拒绝，各镜独立生成，界面明确标注不做首尾帧串接 | M5 ✅ |
| 局部重绘 / FaceFix | 全页工具（`#/tools/inpaint`） | **已交付（2026-12-18，`0.13.0`）**：图片 / 视频画布（`followCanvas`）、遮罩导入（白 / 黑 / 灰，alpha 忽略，JPG / WebP 归一为灰度 PNG）、`invert/grow/feather`、`denoise`、`diff-diffusion`、FaceFix（并集 bbox 裁剪放大回贴）、原音轨保留（无音轨自动 `none`）、结果对比；规则 `V34`。**H04 画刷绘制、逐帧视频遮罩与 latent 画布 UI 未做** | M5 ✅ |
| 量化 | 向导 | 输入 INT8、格式（INT4/NVFP4）、Hessian/act-scales、LoRA 折叠、输出；适用性检查；长任务进度 | **M6**（未做） |

#### 7.4.7 设置（P0）

左侧子导航 + 内容区（实际是顶部/左侧的 tab，key 为 `general` / `paths` / `engine` / `appearance` / `diagnostics` / `about`）：

| 分区 | 内容 |
|---|---|
| 通用 | 语言（仅简体中文，英文 P2）、启动页（总览 / 上次）、启动时检查引擎更新、渲染期间阻止休眠、重跑向导、快捷键表 |
| 路径 | 模型根、ComfyUI（只读复用）、缓存、输出、**网络代理**（`download.proxy`）、生效环境变量表、默认与检测 |
| 引擎（核心） | 当前版本卡、备份卡、检查更新、更新面板、版本切换、回滚、导入 zip、校验、磁盘占用与可用空间、保留引擎包 |
| 外观 | 主题（深色「夜幕」/ 浅色「晨曦」/ 赛博「霓虹」三卡片即时切换，顶栏按钮循环切肤）、日志字号（11–14）、减弱动效开关、当前主题的调色板与对比度展示 |
| 诊断 | 一键体检、doctor 原始输出（折叠）、导出诊断包、打开日志目录、复制支持信息 |
| 关于 | 版本、上游链接、第三方许可、无遥测声明 |

> **未实现**：独立的「下载」分区（下载源在**资产页下载中心底部**切换）。
> **清理备份**按钮也没做（只能看备份，不能主动丢弃）。
> ~~`library.sidecar` 与 `engine.channel` 后端读得到，但没有 UI~~（2026-12-10 修正：`sidecar` 已在
> 「设置 → 通用 → 作品库写入元数据旁车」提供开关并即时生效；`engine.channel` 与 `advanced.devtools`
> 根本没有读者，已从默认值与前端类型里删除）。

**引擎分区详细设计**

```
┌ 当前引擎 ────────────────────────────────────────────────┐
│ 0.4.34  stable · 内置 · 1.12 GB          [校验] [打开目录] │
│ 路径 engines\tela\versions\0.4.34\tela.exe                │
│ 能力：render / refmod / serve / doctor / quantize          │
├ 备份 ────────────────────────────────────────────────────┤
│ 0.4.33 · 1.10 GB · 2026-12-05           [回滚到此版本]     │
│ 回滚将把 0.4.34 变为备份（仍可再切回）                      │
├ 更新 ────────────────────────────────────────────────────┤
│ 已是最新（检查于 10:32）                  [检查更新]        │
│ 或：发现 0.4.35 · 612 MB · 预计 3 分钟   [查看说明] [更新]  │
└──────────────────────────────────────────────────────────┘
```

- 更新面板是模态但可后台化：下载/校验/解压/切换四阶段进度、可取消（切换阶段不可取消）、失败就地重试。
- 更新进行中：禁用"开始生成"与 serve 启动，顶部状态条显示引擎阶段。
- 导入 zip：文件选择 → 版本识别（从文件名或 `--version`）→ 走同一安装流水线。
- 版本切换：仅列出 `installed`；切换前检查无运行任务。
- 删除版本：仅允许删除既非 active 也非 backup 的版本（正常不会出现，作为清理残留用）。

### 7.5 关键交互流程

#### 7.5.1 首次启动向导

> **实现现状（2026-12-09）**：向导**只有 4 步**（`web/src/components/Onboarding.tsx` 的 `STEPS`）：
> `hardware` → `engine` → `paths` → `done`。设计稿里的「推荐包」与「跑一个示例」两步**不存在**——
> 推荐包在资产页的下载中心里，示例工程整体未做。
> 「每步可跳过」与「设置 → 通用 → 重新运行向导」已实现。

| 步骤 | 内容 | 行为 |
|---|---|---|
| 1 | 硬件概览 | 显示 GPU / 显存 / 驱动 / sm 架构；不支持硬件时给提示，但仍可继续（**没有**独立的「受限模式」页） |
| 2 | 引擎 | 显示引擎版本 / ABI / 路径，可「验证引擎」；缺失时可跳过，进入主界面后到 设置 → 引擎 安装 |
| 3 | 路径 | 模型根 + 输出目录（原生文件夹选择框），显示检测到的默认值 |
| 4 | 完成 | 汇总本次选择，进入总览 |

- 每步可跳过、可回到上一步；完成状态写入 settings；"设置 → 通用 → 重新运行向导"可重入。
- **未实现**：设计稿里"下载模型时可离开向导、下载在后台继续"——向导内没有下载入口。

#### 7.5.2 引擎更新（重点）

1. 设置 → 引擎 → "检查更新"；或启动时后台检查发现新版本 → **设置项徽标 + 应用内 toast**（没有顶部铃铛）。
2. 点击"查看说明"：右侧抽屉展示 release notes（消毒后的 Markdown）、版本号、发布日期、包大小、校验方式。
3. 点击"更新"：
   - 前置检查（无运行/排队任务；无运行中的 serve；磁盘充足未检查）→ 不满足则说明并给出解决入口（serve 运行中返回 `SERVE_BUSY`）。
   - 阶段 1 下载：进度、速度、暂停/取消。**未实现**：剩余时间。
   - 阶段 2 校验：SHA256，显示期望与实际前缀；失败 → "重试 / 取消"（**换镜像未实现**）。
   - 阶段 3 解压 + 冒烟：显示子步骤（解压、`--version`）。
   - 阶段 4 切换：毫秒级；成功 toast"已切换到 0.4.35，旧版 0.4.34 已保留为备份"。
4. 失败处理：任何阶段失败都保持旧版可用；错误面板含原因、日志片段、重试。
5. 回滚：设置 → 备份卡 → "回滚到此版本" → 确认（说明互换语义）→ 成功 toast。
6. 更新后首次生成：若 spec 中显式指定旧版本，提示是否切换；若使用 active，则直接使用新版并在 `job.json` 记录。**未实现**（没有版本提示）。

#### 7.5.3 生成主流程

```
选择模式 → 添加素材 → 写提示词 → 调整参数（或接受推荐）
   → 实时校验（阻断/警告）
   → 点击开始（warn 时确认）
   → 任务入队 → 运行（日志/进度/显存）
   → 完成：预览 + 自动索引 + 通知
   → 复现：从结果或作品库还原
```

- 若模型缺失：校验给出「去下载」入口，跳到资产页下载中心。**未实现**：把开始按钮直接变成"下载所需模型（12.4 GB）"并原地显示进度。
- 若显存预估超预算：底部出现琥珀色提示条并给建议。**部分实现**：有预估胶囊与分级，**没有**一键"应用建议"。
- 若 serve 正在运行：对话框三选一（停止并继续 / 取消 / 去服务页）。**已实现**（工作台 `ConfirmDialog`；批量生成直接拒绝）。

#### 7.5.4 取消

- 点击取消 → 按钮进入"取消中…"（禁用重复点击）→ 后端终止进程树 → SSE `job.cancelled` → 行状态变灰 → toast"已取消"。
- **未实现**：5s 未完成时出现"仍在停止，可强制结束"的强杀按钮（后端有 `taskkill /T /F` 兜底，但没有前端入口）；显存释放与否的提示也没有（不采样显存）。

#### 7.5.5 批量

> **实现现状（2026-12-12 起）**：批量矩阵已交付——`BatchModal` 支持 seed × 步数 × 采样器 × 尺寸 × CFG
> 的笛卡尔积（上限 50），并带命名模板与逐 job 失败策略；队列导出 / 导入也已交付。
> 计划中未做的只剩 CSV 导出。

- 目标形态：队列 → "批量" → 选择基准 spec → 勾选维度 → 输入值列表 → 预览笛卡尔积（前 20 条 + 总数）→ 命名模板 → 生成任务。
- 去重：相同 spec 哈希的任务自动跳过并提示。**未实现**
- 估算：总时长与磁盘。**未实现**
- 失败策略：继续 / 暂停 / 重试 N 次；汇总表导出 CSV。**未实现**

#### 7.5.6 断网与镜像

- 引擎检查更新失败：不打扰，启动检查静默失败。**未实现**：状态条"离线"标记与手动检查时的网络诊断（DNS/代理/证书）。
- 模型下载失败：保留 `.part`，可"重试 / 切换镜像"。**已实现**（失败按 2s / 4s 退避重试 3 次；列表显示错误原因）。
- 镜像切换只影响后续请求，不重置已完成区间（若 ETag 一致）。**已实现**（有测试覆盖）。

### 7.6 前端状态与数据流

```
                    ┌─────────────────────────────┐
   REST（TanStack）  │  server state cache         │
   GET/POST ────────▶│  bootstrap, models, jobs…   │──▶ 组件
                    └─────────────────────────────┘
   SSE ─────────────▶┌─────────────────────────────┐
   job.log/progress  │  live store（Zustand）       │──▶ 日志/进度组件（隔离渲染）
                     │  jobEvents / 进度 patch      │
                     └─────────────────────────────┘
   REST（草稿） ────▶┌─────────────────────────────┐
   1.2s 防抖保存     │  后端 config/specs/<id>.json│──▶ 工作台草稿
                     └─────────────────────────────┘
   localStorage ────▶┌─────────────────────────────┐
   布局偏好 + 上次页 │  ui store（Zustand persist） │──▶ 外壳
                     └─────────────────────────────┘
```

> **注意**：草稿**不在** localStorage，而是 1.2s 防抖写到后端 `config/specs/<id>.json`；
> localStorage 只存 `uiStore` 的偏好（`tela-ui`）与 `ui.startPage="last"` 时的页面 hash。

> **实现现状（2026-12-09）**：草图大体成立，但有出入——见下表。

| 状态 | 归属 | 说明 |
|---|---|---|
| 服务端实体 | TanStack Query | `lib/queries.ts`；`useBootstrap` / `useSettings` / `useJobs` / `useJob` / `useJobLogs` / `useValidation` / `useCommandPreview` 等 |
| 实时事件 | Zustand `liveStore` | `useServerEvents()` 把 SSE 映射到 store 与 Query 失效；`job.progress` 用 `setQueryData` 局部 patch，不整树刷新 |
| 工作台 Spec | Zustand `workbenchStore` | **草稿不放 localStorage**，而是 1.2s 防抖 `PUT /api/specs/<id>`（后端 `config/specs/<id>.json`）；`ui.startPage="last"` 才用 localStorage 记页面 hash |
| UI 状态 | Zustand `uiStore`（`persist`，key `tela-ui`，version 1） | 侧边栏折叠、`reduceMotion`、日志字号、向导是否已关闭；主题状态由 `lib/theme.ts` 管理，`ui.theme` 写入设置、`tela-theme` 仅作首屏缓存。**未持久化**：面板宽度、抽屉高度 |
| 表单校验 | 派生状态 | 防抖 **250ms** 后才打 `/api/validate`；不进入全局 store |
| 选中项 | 路由参数 | 作品用 `#/library/<id>`，任务用 `#/queue/<jobId>`，可深链（不是 `?id=` 查询串） |

> **未实现**：`draftStore` 的 `version` 迁移机制（工作台草稿走后端，不做本地迁移）、日志按 jobId 分片最多 5000 行的环形上限（当前是后端分页 + 前端增量拼接）。

**渲染性能约定**

- 日志组件按 `jobId` 取数据，不订阅整个 live store；新行增量追加。
- 进度只按 `jobId` 更新对应查询缓存。
- 大列表一律虚拟化。**未实现**：作品库是分页 + 「加载更多」、日志是后端分页、队列直接全量渲染（都没有虚拟化）。
- 图片 `loading="lazy"` + 固定宽高比占位。
- 禁止在渲染路径中做路径解析、日期格式化（预计算或 memo）。

### 7.7 可访问性

| 要求 | 落地 |
|---|---|
| 对比度 | 正文 ≥ 4.5:1（实测见 §7.2.1）；大字 ≥ 3:1；非文本控件边界 ≥ 3:1（聚焦态） |
| 键盘 | 全部功能可键盘到达；Tab 顺序与视觉一致；焦点环 2px `--focus` + 2px offset |
| 焦点管理 | 对话框打开聚焦首个可操作项；关闭归还触发元素。**未实现**：校验失败自动聚焦第一个错误字段 |
| 表单 | 每个输入有可见 `<label>`；错误 `aria-describedby`；帮助文本常驻 |
| 状态播报 | 任务开始/完成/失败用 `aria-live="polite"`（Toast 容器）；错误摘要用 `role="alert"` |
| 颜色 | 状态三重编码（图标 + 文案 + 颜色） |
| 动效 | 尊重 `prefers-reduced-motion`；应用内 `reduceMotion` 开关 |
| 缩放 | 125% / 150% / 200% 无横向滚动。**未在真机验证过 200%**（人工目测项） |
| 触控/指针 | 命中区 ≥ 32px（桌面），图标按钮扩展至 32×32 以上 |
| 快捷键 | 不与系统快捷键冲突。**未实现**：为 `Ctrl+Enter` 等提供菜单等价入口（只有提示文案） |

### 7.8 性能预算

| 指标 | 预算 | 测量方式 | 现状 |
|---|---|---|---|
| 首屏可交互 | ≤ 2.5s | 启动到 SSE 连接建立 | 未实测 |
| 路由切换 | ≤ 120ms | 页面骨架出现 | 未实测 |
| 表单输入响应 | ≤ 50ms | 按键到字符显示 | 未实测 |
| 校验 + 命令预览 | ≤ 100ms | 250ms 防抖后 | 未实测 |
| 日志吞吐 | 2000 行/秒不卡顿 | 批量 100ms | 未实测；**没有虚拟列表** |
| 作品库滚动 | 55fps+ | 5000 项虚拟网格 | **不适用**（分页加载，无虚拟网格） |
| 内存 | 空闲 ≤ 350MB | 不含 tela 子进程 | 未实测 |
| 前端包体 | ≤ 4MB（gzip） | 不含字体 | ✅ 实际 **157.79 kB gzip**（JS 523.43 kB + CSS 69.60 kB 未压缩） |

> 以上预算**没有任何自动化测量**；除包体外都是设计目标。

---

## 8. 打包与分发

### 8.1 构建流水线（`build.ps1`）

> **实现现状（2026-12-09）**：以 `build.ps1` 为准。与下表的关键差异：
> **没有阶段 3（ffmpeg）**——ffmpeg 不内置；阶段 2 的引擎是**可选**的（`-EngineDir` / `TELA_ENGINE_SOURCE`，
> 也可复用 `build/payload/engines` 缓存），**不会自动下载**；阶段 7 不生成 SHA256 与 release notes，
> 只把安装包同步到 `F:\TelaStudio-发布`（可用 `TELASTUDIO_RELEASE_DIR` 覆盖）。
> 另有 `-SkipWeb` / `-SkipApp` / `-NoInstaller` / `-Clean` 开关。

| 阶段 | 内容 | 失败处理 |
|---|---|---|
| 0 | 参数解析、清理、检查工具链（Node/pnpm/Python/PyInstaller/NSIS）、校验版本号一处一致 | 明确缺失项与安装提示 |
| 1 | 前端：`pnpm install --reporter=append-only` → `pnpm build`（内含 `tsc --noEmit`）→ `web/dist` | 中止，保留日志 |
| 2 | 引擎（**可选**）：`-EngineDir` 指定的目录用 `robocopy` 复制到 `build\payload\engines\tela\versions\<ver>`；未指定则**不内置**（首次启动可在应用内下载） | 中止；不生成半成品安装包 |
| ~~3~~ | ~~ffmpeg~~ | **不存在**（ffmpeg 不内置） |
| 4 | PyInstaller：onedir、`--windowed`、图标、版本信息、datas（`web/dist`、`resources/models/manifest.json`） | 中止 |
| 5 | 冒烟：启动构建产物 `--smoke-test`（起后端、跑 `/api/health`、退出） | 中止 |
| 6 | NSIS：`makensis`（UTF-8 BOM 脚本、外部 TEMP） | 中止 |
| 7 | 发布：复制安装包到工作区外目录 | — |

**继承自基座的硬约束**

- `.nsi` / `build.ps1` 必须保存为 **UTF-8 with BOM**。
- `makensis` 的 `TEMP`/`TMP` 必须指向**工作区之外**（沙箱 ACL 会导致 "Error writing temporary file"）。
- 安装包不要在开发工作区内双击运行；构建后复制到普通目录再测。
- PyInstaller `--windowed`；所有子进程 `CREATE_NO_WINDOW`，避免黑框。
- 子进程参数一律数组，不拼 shell 字符串。

### 8.2 PyInstaller 要点

> **实现现状（2026-12-09）**：以 `TelaDesktop.spec` 为准。主要差异：
> ① 产物名是 **`TelaDesktop`**，`APP_ID` 仍是 `TelaStudio`（注册表/升级身份）；新装默认目录
> `%LOCALAPPDATA%\TelaDesktop`，已装用户沿用注册表里的原目录；
> ② 图标是 `installer/icon.ico`（不是 `resources/icons/app.ico`）；
> ③ `--add-data` 只有 `web/dist` 与 `resources/models/manifest.json` 两项；
> ④ **没有** `payload/engines` 与 `payload/ffmpeg`（内置引擎由 NSIS 侧可选打包，ffmpeg 不内置）；
> ⑤ 用 `collect_all("webview")` 收 webview 的数据与动态库，并显式 hidden-import
> `clr` / `clr_loader` / `pythonnet` 与若干 uvicorn 子模块。

```
--name TelaDesktop
--onedir
--windowed
--icon installer/icon.ico
--add-data "web/dist;web/dist"
--add-data "resources/models/manifest.json;resources/models"
--hidden-import uvicorn.* (logging / loops.auto / protocols.http.auto / protocols.websockets.auto / lifespan.on)
--hidden-import webview.platforms.edgechromium / winforms, clr, clr_loader, pythonnet
--collect-submodules uvicorn
--collect_all webview
--exclude-module tkinter / matplotlib / pytest
```

- 保留 `pythonnet`/`clr` 相关程序集；pywebview 的 PyInstaller hook 需验证。
- `sys._MEIPASS` 与 onedir 路径统一由 `paths.py` 解析；资源只读，用户数据写 `%LOCALAPPDATA%`。
- 版本信息写入 exe（FileVersion / ProductVersion），模板 `installer/version_info.txt` → `build/version_info.txt`，与 `app/__init__.py`、`package.json`、NSIS `APP_VERSION` 一致，`build.ps1` 构建时断言前两者。

### 8.3 NSIS 安装器

| 项 | 设计 |
|---|---|
| 安装范围 | 当前用户（`$LOCALAPPDATA`），无需管理员；可选"为所有用户安装"（P2，需提权）。**当前只做按用户安装** |
| 组件 | 核心文件（必需）、内置引擎（可选，仅当 `build\payload\engines\tela` 存在时编译；提供轻量包）、桌面快捷方式、开始菜单。**没有 ffmpeg 组件**（ffmpeg 不内置） |
| WebView2 | 安装前检测；缺失则调用离线安装包 `installer\assets\MicrosoftEdgeWebView2Setup.exe`（静默），失败/拒绝则提示将以浏览器模式运行。**该离线包默认不在仓库里** |
| 磁盘检查 | 安装前计算所需空间，不足则阻断。**未实现** |
| 卸载 | 询问是否保留配置/任务/作品索引/日志；静默卸载（`/S`）默认保留；引擎与 webview 数据默认删除；模型/输出/缓存不动 |
| 快捷方式 | 开始菜单 + 可选桌面；卸载项写入 HKCU Uninstall |
| 语言 | 简体中文默认，英文可选（安装器语言文件） |
| 签名 | 安装包与主 exe 使用同一 Authenticode 证书签名。**未实现**（当前产物未签名，SmartScreen 可能拦截） |

**体积估算**

| 组成 | 压缩后 | 安装后 |
|---|---|---|
| Python 运行时 + 依赖 + 应用 | 45–70 MB | 120–180 MB |
| 前端静态资源 | ~0.6 MB | ~0.7 MB（`index-Bnh91zx1.js` 523 KB + CSS 70 KB） |
| tela 引擎（单版本） | ≈ 595 MB | ≈ 0.8–1.5 GB |
| ffmpeg + ffprobe | —（不内置） | — |
| **合计** | **≈ 650–750 MB** | **≈ 1.0–1.9 GB** |
| 双版本（含备份） | — | **≈ 1.9–3.4 GB** |

> 以上为估算，构建后以实测为准。**注意**：ffmpeg 不随安装包分发，所以实际体积比早期估算少约 80 MB。

### 8.4 发布与版本

- 应用版本遵循 SemVer；引擎版本独立记录。
- 发布产物：`TelaDesktop-Setup-<ver>.exe`（并同步一份到 `F:\TelaStudio-发布`）；`dist\TelaDesktop\` 仅作 NSIS 的输入目录，构建完成后移除，需要免安装目录时用 `build.ps1 -NoInstaller` / `-KeepApp`。
  **未实现**：便携 zip、`SHA256SUMS.txt`。
- Release notes 包含：应用变更、内置引擎版本、已知问题、升级注意事项（是否需要重下模型）。
- 自动更新（GUI 自身）为 P2，**未实现**；当前也不会提示"有新版本"。

---

## 9. 安全与隐私

### 9.1 威胁模型

| 威胁 | 场景 | 缓解 |
|---|---|---|
| 本机其他程序调用 API | 恶意脚本扫描 localhost 端口 | 随机端口 + 会话 Cookie + `Origin` 校验 + 变更请求自定义头 |
| 跨站请求伪造 | 浏览器访问恶意页面时向 localhost 发请求 | `SameSite=Strict` Cookie；拒绝非 `http://127.0.0.1:<port>` Origin |
| 路径穿越 | `/api/files?path=../../…` 读取任意文件 | 允许根白名单 + `realpath` 校验 + 拒绝设备路径/UNC |
| 命令注入 | 提示词或路径含 shell 元字符 | 从不使用 `shell=True`；argv 数组 |
| 恶意 zip | 引擎包包含 `..` 或绝对路径 | 解压前逐条校验，拒绝符号链接与越界路径 |
| 恶意媒体 | 构造的 mp4/png 触发解码器漏洞 | 媒体解析使用 ffprobe 子进程；预览限制在 WebView2 沙箱；不自动执行 |
| 供应链 | 下载源被篡改 | SHA256（优先 GitHub asset digest）+ 版本号与 `--version` 双重校验；仅允许 github.com / huggingface.co 及其镜像 |
| 令牌泄露 | HF token 出现在日志/导出 | DPAPI 存储；日志脱敏；导出配置剔除。**未实现**：没有 HF token，也没有 DPAPI；已实现的是诊断包 `_redact()`（按 `token`/`secret`/`password`/`apikey` 键名替换为 `***`） |
| 远程内容 | release notes 注入脚本 | Markdown 渲染后消毒（禁 script/iframe/on*），CSP 兜底。**未实现**：release notes 以纯文本展示，没有 Markdown 渲染 |

### 9.2 WebView2 加固

> **实现现状（2026-12-09）**：已实现 CSP、`--dev` 才开 DevTools、Origin 白名单、外部链接走系统浏览器（`/api/system/open-external`）、WebView2 用户数据目录固定在 `<数据目录>\webview`。**未实现**：右键"检查"禁用、`window.open`/下载拦截、媒体另存为走应用内对话框、权限请求默认拒绝、诊断页的"清除 WebView 数据"按钮。

- 发布模式禁用 DevTools（`--dev` 才开启）。
- 禁止外部导航：只允许应用 origin；外链用系统浏览器打开。
- CSP：`default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; object-src 'none'; frame-ancestors 'none'`。
- WebView2 用户数据目录固定在 `<数据目录>\webview`，退出时不清除。

### 9.3 隐私

- **无遥测、无统计上报、无账号体系**。
- 网络请求仅发生在：检查/下载引擎、下载模型（Hugging Face 或其镜像，可走代理）、下载客户端更新、按需下载依赖。**`tela serve` 只在本机/内网被调用，应用不主动外连**。
- 日志不记录提示词全文（提示词只落在 `job.json` / `assets\prompt.txt`，属于用户本地数据）；诊断包 `_redact()` 脱敏会话令牌。**未实现**：剔除路径中的用户名、可选包含提示词的开关。
- 许可证与来源：模型权重不随应用分发。**未实现**：模型详情页的 Hugging Face 链接与许可提示（没有详情页）。

---

## 10. 可观测性与诊断

### 10.1 日志

| 类型 | 位置 | 格式 | 轮转 |
|---|---|---|---|
| 应用日志 | `logs/app-YYYY-MM-DD.log` | 纯文本（时间、级别、logger、消息） | **10 MB × 4** |
| 任务日志 | `jobs/<id>/run.log` | 纯文本（时间戳 + stream + 行） | 单任务不轮转 |
| serve 日志 | `logs/serve-<时间戳>-<端口>.log` | 子进程 stdout + stderr（UTF-8 容错） | 每次启动新文件；页面读尾部 |
| 崩溃日志 | `%TEMP%\TelaDesktop-crash.log` | 异常栈 | 单文件覆盖写 |

- 应用日志级别**不可在设置切换**（`--dev` 时更啰嗦）；**没有** JSONL 格式。
- 日志查看器支持读尾部、打开日志目录、过滤（全部 / 错误 / 警告）、搜索、暂停滚动、复制。**未实现**：按行级别着色、把日志导出成文件（导出的是 `.ps1`/`.bat` 命令脚本，不是日志）。

### 10.2 诊断包

`POST /api/system/diagnostics` 生成 zip，落在 `<数据目录>\diagnostics\`：

```
tela-diagnostics-20261206-1032.zip
├─ meta.json              # app(version/pid/port)、platform、paths、settings(已脱敏)、engine、createdAt
├─ settings.redacted.json # 仅当 includeSettings（默认包含）
├─ doctor.json            # tela doctor --json（不可用时给 {"available": false, "error": …}）
├─ logs/app-*.log         # 最近 2 天的应用日志，仅当 includeLogs
└─ README.txt             # 说明包含/不包含什么
```

> **未实现**：`jobs-summary.json`（最近 20 个任务的 argv 与状态）、`crash/` 子目录、
> 生成前的「将包含哪些内容」勾选界面。**已实现**：`_redact()` 脱敏、诊断包不自动上传。

### 10.3 支持信息面板

设置 → 诊断顶部固定展示可一键复制的支持块：

```
Tela Desktop 0.3.4
Engine 0.4.27 (linked)  /  未安装
Windows 11 · RTX 5090 32GB · 驱动 13.0.15 · CUDA ceiling …
Models root: F:\Workspace\tela-models
ffmpeg: PATH（或「未找到」）
```

> **实现现状**：格式与上面接近但**没有** build 号（只有 `Tela Desktop <ver>`）；
> `ffmpeg:` 一行取自 `doctor` 的 `media.version`（**不是**"bundled 7.0.2"，ffmpeg 不内置，读不到时显示 `unknown`）。
> 支持信息卡片有「复制支持信息」按钮。

---

## 11. 测试策略

### 11.1 分层

| 层 | 工具 | 覆盖 |
|---|---|---|
| 单元（后端） | pytest | Spec→argv 黄金用例、28 条校验规则、引擎状态机、下载区间合并、路径安全、SQLite 迁移、进度正则 |
| 单元（前端） | **未建立**（设计为 Vitest） | 目前前端**没有任何单元测试框架**，也没有 ESLint / Prettier 配置。不要声称这些检查通过 |
| 集成 | pytest + 本地 HTTP 服务 | 下载器断点续传/校验/取消；SSE 重连与补发；文件 Range。`tests/hub_server.py` 提供本地假 Hub（Range / 206 / ETag / 404 / 断流） |
| 端到端 | **未建立**（设计为 Playwright） | 当前端到端由 pytest 在 Python 侧直接驱动 `AppContext` + `JobRunner` 完成（成功 / OOM / 取消 / 重试 / 中断恢复 / 复现），不经过浏览器 |
| 视觉 | **未建立** | 没有截图对比。`.tmp/real-e2e/` 下的真实出片脚本是手工验证用的生成物，不入库 |
| 安装 | 手工 + 脚本 | 干净 Win10/Win11、无 WebView2、无 ffmpeg、无 GPU、卸载保留数据（已验：静默安装 / 静默卸载保留用户数据） |
| 硬件 | 手工 | RTX 3060 12G / 4090 24G / 5090 32G 各跑一次 Ref2VA 与 16MP 静图（**只有 5090 跑过**） |

### 11.2 假引擎

> **实现现状（2026-12-09）**：**没有** `tests/fixtures/fake_tela.py`。假引擎是两套：
> ① `tests/conftest.py` 的 `make_engine_zip()` —— 造一个 release 形状的 zip（内含内容就是版本号的假 `tela.exe`），
> 配合 `fake_probe` fixture monkeypatch `run_capture`，让 `--version` / `doctor` 返回可信结果（用于引擎安装/回滚测试）；
> ② `tests/test_runner.py` 里的 `FAKE_ENGINE` —— 一个临时写出的 Python 脚本，通过 `exePath=sys.executable` +
> `prefixArgs=[script]` 冒充引擎，支持成功、OOM、参数错、HUD 进度、取消等分支（用于 JobRunner 测试）。
> 两者都**不依赖 GPU、真实引擎或网络**，但也没有 `--fail oom` 这种命令行注入开关。

- 目标形态：实现 `--version`、`--help`、`doctor --json`；`render` 解析 argv 输出模拟日志并按 `--frames`/`--size` 生成占位产物；支持 `--fail` 注入与 `--delay`；`serve` 提供 `/health`、`/free`、`/v1/videos` 最小实现。
- 假 Hub 已实现：`tests/hub_server.py` 提供本地 HTTP 服务（Range / 206 / ETag / 404 / 断流），下载测试用它而不是访问外网。

### 11.3 关键测试用例

> **现状**：1–7、9、10 都有对应的自动化测试（`test_validate.py`、`test_engine.py`、
> `test_jobs.py`、`test_runner.py`、`test_downloader.py`、`test_media.py`/`test_server.py`）。
> 8（进程树消失）在 `test_runner.py` 的 `test_cancel_running` 里测了状态与取消路径，但没有断言 ffmpeg 子进程；
> 11（SSE 断线重连）在 `test_events.py` 里测了重放，没有真的断线 10 秒；
> 12（200% 缩放）**没有自动化**，是人工目测项。

1. `frames=74` → 自动吸附 73 或 90，并产生 info；`frames=5` 合法。
2. 首帧 + `--ref` 图片 → block，field 指向 `refs.0`。
3. INT4 checkpoint + LoRA 未指定 mode → 自动补 `branch`。
4. Blackwell + `dit=w4a4` → block；Ampere + `nvfp4` → block。
5. 引擎安装到 90% 取消 → 旧版本仍可运行，无半成品目录。
6. 更新后回滚 → active/backup 互换且各只有一个。
7. 任务运行中杀进程 → 重启后 `interrupted`，无伪造产物。
8. 取消 30s 任务 → 3s 内进程树消失，ffmpeg 一并退出。
9. 下载中断 → 恢复后字节连续，SHA256 通过。
10. 路径 `..\..\Windows\win.ini` → 403。
11. SSE 断线 10s → 重连后日志无缺口（按 Last-Event-ID）。
12. 200% 缩放 → 底部按钮仍可见，无横向滚动。

### 11.4 质量门（合并前）

> **实际执行的口径（2026-12-09）**：只有下面标注 ✅ 的三条是真正的门；其余是设计目标，
> 对应工具在仓库里**并不存在**，别把它们当成会拦住你的检查。

- ✅ 后端 `python -m pytest -q` 全绿（当前 437 passed）。
- ✅ `pnpm exec tsc --noEmit` 无错误（`strict` + `noUnusedLocals` + `noUnusedParameters`）。
- ✅ `pnpm build` 通过（它会先跑 `tsc --noEmit` 再跑 Vite）。
- ❌ 前端 Vitest —— **未配置**。
- ❌ E2E 冒烟（Playwright）—— **未配置**。
- ❌ ESLint / Prettier —— **未配置**。
- ❌ Python `ruff` —— **未配置**（`requirements-dev.txt` 里只有 pytest）。
- ✅ 新增 flag 必须同时更新命令构建器测试与校验规则（如适用）。**注意**：仓库里**没有** `flags.json`（见 §6.4.7），别去找它。
- ✅ 修改安装器必须在干净 VM 上完整安装→运行→卸载。

---

## 12. 里程碑与工作分解

> 人力假设：1 名全栈 + 1 名前端（可并行）。周为估算，含自测。
>
> **交付现状（2026-12-18）：M0 / M1 / M2 / M3 / M4 已交付；M5 已交付故事板编辑器、RefMod 构建器
> 与局部重绘 / FaceFix（长视频自动分窗与 H04 画刷顺延）；M6 部分交付（serve 已交付，量化未做）。**
> 「已交付」里仍有缺口，逐条列在下面各节；版本记录与提交信息里的「M3」指**本节的 M3（模型资产 / 下载中心）**，
> 与 [features.md](./features.md) §11 的 M3（创作增强）不是一回事。

### M0 · 外壳与引擎（✅ 已交付）

| 任务 | 产出 | 状态 |
|---|---|---|
| 仓库骨架、构建脚本、PyInstaller + NSIS 跑通 | 可安装的空壳（WebView2 显示欢迎页） | ✅ |
| 本地 API 骨架、SSE、单实例、日志 | `/api/health`、事件流、日志落盘 | ✅ |
| 引擎目录、state.json、能力探测 | 读取内置/受管版本并展示 | ✅ |
| 设置页 + 引擎分区（检查更新/安装/切换/回滚/导入） | **完整引擎运维闭环**（重点） | ✅ |
| GPU/驱动/sm 判定、doctor 解析 | 总览页与阻断逻辑 | ✅ |

**出口**：干净机器安装后能看到硬件与引擎状态；能更新到假 release 并回滚。（已达成）

### M1 · 建模与校验（✅ 已交付）

| 任务 | 产出 | 状态 |
|---|---|---|
| Spec 数据模型、JSON Schema、草稿持久化 | 类型与迁移 | ✅（草稿是后端 JSON，无版本迁移） |
| 命令构建器 + 黄金测试 | 与 CLI 一致的 argv | ✅ |
| 30 条规则 + 双端一致性测试 | 校验 API 与前端内联提示 | ✅ |
| 素材槽、六段式编辑器、参数检查器 | 工作台可用（不含运行） | ✅ |

**出口**：任意配置都能生成正确命令并通过校验。（已达成）

### M2 · 运行与结果（✅ 已交付）

| 任务 | 产出 | 状态 |
|---|---|---|
| JobRunner、队列、取消、进程树、进度 | 可跑 fake 与真实引擎 | ✅（**显存采样未做**） |
| 日志面板、命令预览、失败诊断 | 排障体验 | ✅ |
| 结果预览（视频/图片）、作品库索引、一键复现 | 闭环 | ✅ |
| 队列持久化、崩溃恢复、通知 | 长任务可靠 | ✅（通知仅应用内 toast） |

**出口**：features.md §12 的场景 1、3、4、5、7、10 通过。（1、4、5、7、10 已过；3 因无显存曲线未完整验证）

### M3 · 模型资产（✅ 已交付，含缺口）

| 任务 | 产出 | 状态 |
|---|---|---|
| 模型扫描、缺失检测、推荐包 | 首次可用 | ✅（推荐包只有 minimal / standard / nvfp4） |
| 下载器（Range/校验/暂停/镜像/代理） | 30 GB 级下载可靠 | ✅（单连接、并发 2；多连接 / 限速 / ETA 已移出计划） |
| ComfyUI 复用、手动导入、删除/移动、缓存管理 | 资产页完整 | ✅ 2026-12-10：ComfyUI 只读复用 + 按角色导入（文件头校验）+ 回收站删除 + 同根移动 + 缓存统计/清理 + 磁盘用量。**离线 zip 导入未做** |

### M4 · 全模式与批量（✅ 已交付）

- FL2VA / T2V / 首尾帧 / pi-H3 / Viggle Remake / 长视频 —— **Spec 与 argv 早已支持**；M4 补的是
  **按模式的空素材引导 + 一键载入该模式的示例配方**。界面**仍然共用同一套工作台表单**，
  **没有**拆成 14 个页面；模式差异靠 `MODE_META[mode].inputs` 控制素材槽与默认值体现。
- 批量矩阵、命名模板、失败策略、队列导入导出 —— 已交付：
  - 命名模板：`app/substitute.py` 的 `substitute()` / `safe_output_name()` / `DEFAULT_NAME_TEMPLATE = "{mode}_{seed}"`；
    `default_output_path()` 优先 `output.name`，否则渲染 `output.nameTemplate`。占位符 `{mode}` `{seed}`
    `{steps}` `{frames}` `{size}` `{sampler}`；`{size}` 在 `prepare_spec` 丢弃 `output.size` 后回退成 `{width}x{height}`；
    非法模板返回 `None` 并被规则 29 `V29_OUTPUT_NAME_INVALID`（block）阻断。规则总数 **28 → 29**
    （M5 的故事板又加了规则 30，见下面 M5 一节）。
  - 失败策略：`JobRunner.submit(..., failure_policy="continue"|"stop")`，**逐 job** 存在 `_policies`，
    不是逐批次——一条批量的失败不会取消用户手动开始的任务；`stop` 只取消同样 `stop` 的排队任务。未知值 → `JOB_POLICY_INVALID`。
  - 批量矩阵：`app/batchplan.py` 的 `expand_matrix()`，seed × 步数 × 采样器 × 尺寸 × CFG 笛卡尔积，
    **seed-major**，上限 **50**；超限 → `JOB_BATCH_TOO_LARGE`，某轴值解析不了 → `JOB_BATCH_INVALID`。
  - 队列导入导出：`app/queueio.py`，`GET /api/queue/export` 只保留 `title` / `mode` / `spec`；
    `POST /api/queue/import`（schema 1、上限 50、单条坏 spec 跳过并回报 `skipped`）；
    空队列 → `QUEUE_EMPTY`（404），格式错 → `QUEUE_IMPORT_INVALID`（400）。
  - 前端：批量弹窗三标签（矩阵 / 命名 / 失败策略）；工作台加「配方」菜单；新增 `#/presets` 页。
- 显存/耗时预估 ✅（M2-D）、配方库 ✅（`app/presets.py`：`config/presets/<id>.json` + 5 个只读内置示例
  `example:t2v` / `example:i2v` / `example:fl2va` / `example:long-video` / `example:image`）、示例 ✅（内置示例，非独立「示例工程」）

### M5 · 创作增强（✅ 故事板已交付；其余未开始）

- **故事板编辑器 —— 已交付（`0.6.0`，2026-12-12）**：`#/tools` 工具页 + `#/tools/storyboard/<id>`
  编辑器（`web/src/pages/Tools.tsx` / `Storyboard.tsx` + `web/src/components/storyboard/`），
  后端 `app/tools.py`（`StoryboardStore`，`config/storyboards/<id>.json`，原子写、2 MiB 上限含 title、
  损坏跳过、id `sb-YYYYMMDD-HHMMSS-mmm-NNN`、拒绝 Windows 保留设备名含 `COM1–9` / `LPT1–9`）、
  8 条 `/api/storyboards*` 端点、规则 **30**（`V30_STORYBOARD_SHOTS` / `V30_STORYBOARD_UNSUPPORTED`，
  并从 `command.storyboard_payload` 复用逐镜结论）。命令层新增 `build_storyboard_args` /
  `build_spec_args` / `storyboard_payload` / `normalize_shot` / `stored_storyboard_path`，
  **`--shots` 与 `--prompt` 互斥**所以故事板渲染只发一条 `--shots @file`；`JobRunner` 把清洗后的
  镜头写到 `<job_dir>/assets/storyboard.json`，`--preview` 只在 `render` 子命令下追加。
  **`prev` 串接没有实现**：引擎 0.5.18 把 `prev` 当未知选项拒绝，各镜独立生成。
- RefMod 构建器 —— **已交付（2026-12-14）**：`#/tools/refmod` 全页三步向导 + 已有列表
  （重命名 / 回收站 / 定位）+ 规则 `V31` + 生成页挂载（strength / copies / 多选）。
  产物是 `<模型根>/refmods/<名字>.safetensors`，列表读引擎写入的 `refmod_meta`。
  **F05 已交付（`0.10.0`）**：批量创建与外部导入向导；不做缩略图。
- 局部重绘（遮罩导入/微调）、FaceFix —— **已交付（2026-12-18，`0.13.0`）**：`#/tools/inpaint`
  独立页（画布 / 遮罩 / FaceFix / 原音轨 / 结果对比，规则 `V34`）；**H04 画刷绘制、逐帧视频遮罩
  与 latent 画布 UI 未做**（工具页已不再是灰色占位）
- 对比视图 —— 收藏与标签编辑 ✅（2026-12-10），对比视图 ❌
- 长视频分窗提示词：编辑器 ✅（按窗口逐段写，用 ` || ` 拼接）；**计划中、暂不开发**——
  把整段提示词自动切分到 N 个窗口（规则未定），**后续可考虑接本地 LLM 按每窗时长改写**
- **不含量化**：`tela quantize` 是平台能力，归 M6（入口也在工具页，但不随 M5 交付）

### M6 · 平台化（🟡 部分交付）

- serve 控制台 —— **已交付（2026-12-15，`0.9.0`）**：`#/serve`、`app/serve.py`、5 条 `/api/serve*`；
  **在线试调未做**（端点卡只给 curl 复制）
- quantize 向导 —— 未做（UI 挂在工具页，排期归本里程碑）
- 诊断包 ✅、快捷键（3 条 ✅，其余 ❌）、i18n ❌、便携模式 ❌、性能打磨 —— 部分

---

## 13. 风险与缓解

| # | 风险 | 影响 | 概率 | 缓解 |
|---|---|---|---|---|
| R1 | 用户机器缺少 WebView2 Runtime | 无法启动窗口 | 中 | 安装器检测 + 离线安装包；`--browser` 兜底 |
| R2 | pywebview 与 PyInstaller/WebView2 版本兼容问题 | 打包失败/白屏 | 中 | M0 先做打包验证；锁定版本；保留原生窗口备选方案 |
| R3 | tela 更新引入不兼容 flag | 功能失效 | 中 | 能力探测 + 规则 27 阻断 + 基线锁定。**未实现**：更新前提示版本差异 |
| R4 | 安装包过大（≈650–750 MB） | 下载转化低 | 高 | 提供"轻量包"（不含引擎，首次启动下载）；清晰标注体积。**已实现**（`-EngineDir` 可选内置） |
| R5 | 双版本占用 3 GB+ | 磁盘不足 | 中 | 显示占用 ✅；**安装前检查与清理备份入口未实现** |
| R6 | 下载服务不稳定 / 镜像不可用 | 模型装不上 | 高 | 断点续传 ✅、重试 ✅、镜像切换 ✅、错误可行动 ✅；**离线导入 ❌** |
| R7 | 无结构化进度 | 用户焦虑 | 高 | 阶段 + 已用时间 + 最近活动 + 日志；不伪造百分比 ✅；向上游提 `--json` 事件（未提） |
| R8 | 取消后临时文件/显存残留 | 后续 OOM | 中 | Job Object + `taskkill /T /F` + 清理 ✅；**显存检查与提示未实现** |
| R9 | 600 MB 未签名 exe 触发 SmartScreen/杀软 | 安装受阻 | 高 | **未解决**：目前产物未签名，`build.ps1` 也不生成校验清单；正式发布需 Authenticode + `SHA256SUMS.txt` |
| R10 | ffmpeg 许可与分发 | 合规风险 | 低 | **不适用**：ffmpeg 不随应用分发，由用户自行安装 |
| R11 | 模型许可不明 | 合规风险 | 中 | 不内置权重 ✅、用户自行下载 ✅；**详情页展示来源与许可 ❌** |
| R12 | WebView2 视频编解码差异 | 部分 mp4 不能播 | 低 | tela 固定输出 H.264 yuv420p；异常时提供"用系统播放器打开" ✅ |
| R13 | 用户误删引擎/模型 | 无法运行 | 中 | 引擎校验与重装入口 ✅；模型可重新下载。**删除目前是 `unlink`，不进回收站**（未实现） |
| R14 | 端口被占用 / 防火墙弹窗 | 后端起不来 | 低 | 随机端口（默认 0 = 自动）+ 仅绑定 127.0.0.1 ✅；**没有端口重试循环** |
| R15 | 长任务期间系统休眠 | 任务中断 | 中 | `ES_SYSTEM_REQUIRED` 阻止休眠（默认**关**，需用户在设置里打开）；任务中断可恢复 ✅ |

---

## 14. 附录

### 附录 A · job.json 示例

> **实现现状**：实际字段见 `app/jobs.py` 的 `snapshot`：`schema` / `id` / `status` / `mode` / `title` /
> `createdAt` / `createdEpoch` / `startedAt` / `finishedAt` / `durationS` / `exitCode` / `pid` /
> `engineVersion` / `outputPath` / `spec` / `argv` / `display` / `artifacts` / `error` / `progress`。
> **没有** `peakVramMb`（不采样显存）、没有 `environment.gpu/vramMb/driver/os/env` 嵌套块
> （环境变量不落快照）、也没有 `engine.sha256`。

```json
{
  "schema": 1,
  "id": "9f2c…",
  "status": "succeeded",
  "mode": "ref2va-swap",
  "title": "dama crush",
  "createdAt": "2026-12-06T10:31:12Z",
  "createdEpoch": 1796543472.0,
  "startedAt": "2026-12-06T10:31:14Z",
  "finishedAt": "2026-12-06T10:33:02Z",
  "durationS": 108.4,
  "exitCode": 0,
  "pid": 23144,
  "engineVersion": "0.4.27",
  "outputPath": "D:\\out\\dama_crush_s42.mp4",
  "spec": { "…": "完整 Spec，见 §6.6.1" },
  "argv": [
    "tela", "render",
    "--checkpoint", "minimax_h3_ref2va_int4.safetensors",
    "--ref", "D:\\assets\\dama.png:0.92mp",
    "--ref", "D:\\assets\\crush.mp4:0.28mp",
    "--audio", "forced",
    "--prompt", "@prompt.txt",
    "--sampler", "lcm", "--steps", "6", "--cfg", "1", "--shift", "12/3",
    "--size", "0.92mp", "--frames", "73", "--seed", "42",
    "--quant", "dit=w4a8",
    "--preview", "on",
    "-o", "D:\\out\\dama_crush_s42.mp4"
  ],
  "display": "tela render …",
  "artifacts": [
    { "id": "art_…", "path": "D:\\out\\dama_crush_s42.mp4", "kind": "video",
      "width": 1280, "height": 704, "frames": 73, "durationS": 3.04, "sizeBytes": 4212331 }
  ],
  "error": null,
  "progress": { "phase": "saving", "pct": 100.0 }
}
```

### 附录 B · SSE 事件示例

> **实现现状**：`job.progress` 实际字段是 `jobId` / `phase` / `pct` / `step` / `total` / `message` / `ts`
> （**没有** `fps` / `etaS` / `window`）；`job.finished` 带 `jobId` / `status` / `durationS`，
> **没有** `peakVramMb`。`job.log` 字段与示例一致。

```
retry: 2000
id: 10431
event: job.progress
data: {"jobId":"9f2c…","phase":"denoise","step":4,"total":6,"pct":66.7,"message":"step 4/6","ts":"2026-12-06T10:32:58.120Z"}

id: 10432
event: job.log
data: {"jobId":"9f2c…","seq":812,"stream":"stdout","level":"info","line":"[step 4/6] sigma=0.421","ts":"2026-12-06T10:32:58.120Z"}

id: 10433
event: job.finished
data: {"jobId":"9f2c…","status":"succeeded","durationS":108.4}
```

### 附录 C · 快捷键

> **实现现状（2026-12-09）**：只有下表中标 ✅ 的三条真的接了 handler。
> 其余是设计目标，设置页的快捷键表里标着「后续」并置灰，**不要当成已实现**。

| 快捷键 | 作用 | 范围 | 状态 |
|---|---|---|---|
| `Ctrl+Enter` | 开始生成 | 工作台 | ✅ `Generate.tsx` |
| `Ctrl+,` | 打开设置 | 全局 | ✅ `App.tsx` |
| `F5` | 刷新当前数据（`invalidateQueries`，不重载界面、不丢草稿） | 全局 | ✅ `App.tsx` |
| `Esc` | 取消当前运行（需确认） | 全局 | 🚧 |
| `Ctrl+K` | 命令面板（切页、找参数、找作品） | 全局 | 🚧 |
| `Ctrl+S` | 保存当前配方 | 工作台 | 🚧 |
| `Ctrl+O` | 添加素材 | 工作台 | 🚧 |
| `Ctrl+Shift+O` | 打开输出目录 | 全局 | 🚧 |
| `Ctrl+L` | 清空日志视图 | 日志焦点 | 🚧 |
| `Ctrl+Shift+L` | 展开/收起日志抽屉 | 全局 | 🚧 |
| `Ctrl+1..7` | 切换一级页面 | 全局 | 🚧 |
| `F1` | 帮助（当前页） | 全局 | 🚧 |
| `Space` | 播放/暂停 | 播放器焦点 | 🚧（用原生 `<video>` 控件） |
| `←` / `→` | 上一帧/下一帧 | 播放器焦点 | 🚧 |
| `Shift+←` / `Shift+→` | ±1 秒 | 播放器焦点 | 🚧 |
| `Delete` | 删除选中（需确认） | 列表焦点 | 🚧 |

### 附录 D · 概念与术语

| 术语 | 含义 |
|---|---|
| Ref2VA | Reference-to-Video+Audio：以参考图/视频/音频驱动生成 |
| FL2VA | First/Last-frame-to-Video+Audio：首尾帧驱动 |
| I2V / T2V | 图生视频 / 文生视频 |
| RefMod | 预编码的可复用参考潜变量模块（`.safetensors`） |
| DiT | Diffusion Transformer，主模型 |
| sm_86 / 89 / 120 / 121 | NVIDIA 计算能力代号（Ampere / Ada / Blackwell） |
| w4a8 / nvfp4 / nvfp4a8 | 权重量化与激活精度组合 |
| Spark | 块稀疏注意力加速 |
| DWD | Decoder-free Video VAE 适配（pi-H3） |
| Warmup blend | 长视频分窗的串行预热 + 联合融合策略 |
| FaceFix | 基于遮罩包围盒的高细节局部重绘回贴 |
| Job Object | Windows 内核对象，用于管理并终止进程树 |

### 附录 E · 设计令牌（CSS 变量节选）

```css
:root[data-theme="dark"] {
  --bg: #0B0E14;
  --bg-inset: #090C11;
  --surface-1: #11151D;
  --surface-2: #161B24;
  --surface-3: #1C222D;
  --border-subtle: #232A36;
  --border: #2E3746;
  --border-strong: #3C4757;
  --border-control: #5A6A80;
  --text: #E8EDF5;
  --text-muted: #9AA6B8;
  --text-faint: #7A8698;
  --accent: #F0B45E;
  --accent-hover: #F7C377;
  --accent-press: #D99E45;
  --on-accent: #1A1206;
  --focus: #7FA6FF;
  --success: #3FB950;
  --warn: #D9A441;
  --danger: #F85149;
  --danger-text: #FF7B72;
  --info: #58A6FF;

  --font-ui: "Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI", sans-serif;
  --font-mono: "Cascadia Mono", "Consolas", "JetBrains Mono", monospace;

  --radius-sm: 4px;
  --radius-md: 6px;
  --radius-lg: 8px;
  --radius-xl: 10px;
  --radius-dialog: 14px;

  --space-1: 4px;
  --space-2: 8px;
  --space-3: 12px;
  --space-4: 16px;
  --space-6: 24px;
  --space-8: 32px;

  --dur-fast: 120ms;
  --dur-base: 180ms;
  --dur-slow: 240ms;
  --ease: cubic-bezier(.2, .8, .2, 1);
}
```

### 附录 F · 待确认问题（剩余）

> **已定项**：品牌名 `Tela Desktop`（安装标识 `TelaStudio`）、默认输出 `~/tela-output`、不内置示例素材、serve 局域网监听默认关闭（需设置显式开启 + 每次启动二次确认，已实现）。其余仍待定。

| # | 问题 | 建议 | 现状 |
|---|---|---|---|
| 1 | 品牌名与图标 | `Tela Desktop` 需确认上游商标与品牌使用许可 | 已用；许可未确认 |
| 2 | 代码签名证书 | 是否有 EV 证书；无则先发布并说明 SmartScreen 提示 | **未签** |
| 3 | 是否提供"轻量包" | 建议提供，引擎首次启动下载；与完整包共用安装器组件 | ✅ 已实现（`-EngineDir` 可选内置） |
| 4 | 英文 UI 的优先级 | 首版中文，`en-US` 资源同步维护但可不翻译全部错误文案 | 仅有中文；`en-US` 置灰 P2 |
| 5 | 默认输出目录 | 建议 `~/tela-output`（与 CLI 一致），首次向导可改 | ✅ |
| 6 | 是否内置示例素材 | 涉及肖像/版权，建议不内置，仅提供配方与占位说明 | ✅ 不内置（也没有示例工程） |
| 7 | serve 的局域网监听是否首版开放 | 建议仅高级+显式确认，默认关闭 | ✅ 默认关闭；设置显式开启 + 每次启动二次确认 |
| 8 | GUI 自动更新 | 建议 P2；首版仅提示新版本 | ✅ 已实现（M7，`0.8.0`） |

---

**文档结束。** 变更请更新版本号与修订记录；实现阶段的偏差应记录到 `docs/adr/` 或本文 ADR 章节。

