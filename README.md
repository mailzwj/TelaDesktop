# Tela Desktop

Tela Desktop 是 [tela](https://github.com/sfumato-ai/tela) 推理引擎的 Windows 桌面工作台，把 tela 的
命令行能力翻译成一套本地 GUI：引擎安装与回滚、生成工作台、任务队列、模型资产与下载中心、作品库、
专业工具页与诊断，**全部跑在本机，没有遥测、不上传任何用户数据**。

联网只发生在这些场景：检查 / 下载 tela 引擎，从 Hugging Face 或其镜像下载模型权重，按需下载
llama.cpp / FFmpeg，以及**你主动使用云端提示词助手 / 素材理解**时把简短描述、参考图片或视频抽帧
发到你配置的端点。本地 llama.cpp 模式完全离线。

已接通的 CLI 能力：`render`（含 `render --shots` 的故事板整板渲染）、`refmod`、`doctor` 与
`serve`（本地服务控制台）。`quantize` 只有 Spec / argv 层支持，还没有 GUI 向导。

| | |
| --- | --- |
| 当前版本 | **`0.19.0`**（2026-12-26），发布包见 [GitHub Releases](https://github.com/mailzwj/TelaDesktop/releases/latest) |
| 平台 | Windows 10/11 x64，NVIDIA RTX 20/30/40/50 系与 GTX 16 系（`sm_75` / `sm_86` / `sm_89` / `sm_120` / `sm_121`）；`sm_75` 需用 tela 源码自编译含 75 内核的引擎 |
| 形态 | 单实例桌面进程，WebView2 窗口 + 本地 FastAPI，SPA 与 API 同源 |
| 许可 | 本项目 Apache-2.0；tela 引擎与其模型权重另有协议，见[协议与上游依赖](#协议与上游依赖) |

**文档导航**：[`docs/usage.md`](docs/usage.md)（工作台、队列、引擎更新、启动排障、已知限制）·
[`docs/api.md`](docs/api.md)（本地 API 端点表、鉴权、错误信封、SSE 事件）·
[`design.md`](design.md)（架构与里程碑）· [`features.md`](features.md)（功能清单与 MVP 边界）·
[`docs/history.md`](docs/history.md)（逐条交付与验证日志）· [`AGENTS.md`](AGENTS.md)（开发约定与不变量）

## 安装必读

- **Release 安装包只包含 GUI 应用本身**：不包含运行所需的依赖（如 llama.cpp、audio.cpp、FFmpeg 等），也不包含任何模型。首次使用仍需按应用引导安装依赖并准备模型文件。
- 作者整理了一套上手资源整合包（包含上述依赖与起步模型），可前往 [夸克网盘](https://pan.quark.cn/s/1fd797694789) 获取。**声明**：虽然整合包中的资产都是开源资产，但不代表可以完全自由使用；适用范围请严格遵守对应项目的开源协议，本应用不能作为授权凭据。
- 依赖项目原始链接：
  - [llama.cpp](https://github.com/ggml-org/llama.cpp)
  - [audio.cpp](https://github.com/0xShug0/audio.cpp)
  - [FFmpeg](https://github.com/FFmpeg/FFmpeg)

## 一眼能做什么

- **引擎**：发现、检查更新、断点续传下载、SHA256 校验、安全解压、`--version` 冒烟、原子落位，
  单备份回滚、外部只读链接与能力探测；有任务运行时安装/切换一律 409。
- **极简生成**：`#/generate/minimal` 固定 checkpoint / LoRA / `euler` / 8 步 / SelfLift `5+3 / 2×`，
  只保留模式、素材、提示词、宽高比、0.2–1.0 MP 分辨率与时长；「必读」列出依赖模型和目录结构。
- **MV 制作**：`#/generate/mv` 歌曲音频 + 歌手参考图 → 内嵌 `h3-mv-spec-v2` 技能生成结构化分镜 →
  逐镜复用原音频渲染并截帧落盘 → ffmpeg 拼接并替换完整歌曲；支持可切换基础模型 / 画幅 / 分辨率、
  中途终止与继续、项目持久化与最近项目列表；渲染设置展示模型依赖并提供「必读」弹窗。
- **生成工作台**：17 种 Spec 模式中的 12 张卡片、素材槽（图片 / 视频 / 音频，顺序即 `<Picture N>`，支持拖入与点击插入引用）、
  六段式提示词、参数面板、36 组 125 条硬约束校验、命令预览与 `.ps1` / `.bat` 导出、草稿自动保存。
- **队列与作品库**：串行 GPU 独占队列、实时采样预览（TAEH3 / ANSI / Kitty）、日志流与 22 类失败诊断、
  作品自动索引、缩略图缓存、一键复现与 RenderSpec 1:1 回放。
- **专业工具页**：故事板编辑器、提示词助手（云端 / 本地 llama.cpp，含素材理解）、RefMod 构建器、
  配音（`--dub`）、局部重绘 / FaceFix，各有整页编辑器。
- **音频**：`#/audio/asr` 语音识别（音频 / 视频抽取 → 纯文本或 SRT，Qwen3-ASR + ForcedAligner）、
  `#/audio/clone` 音色克隆（参考音色 + 参考内容（可一键 ASR 提取）+ 最多 1000 字目标文本 → WAV，可切换
  `audio_models/tts` 下的 IndexTTS2.5 / CosyVoice3 / F5-TTS 等模型）；模型位于 `{TELA_MODELS}/audio_models/`，产物隔离在
  `{TELA_OUTPUT_DIR}/audio/{asr,clone}/`。
- **平台化**：`tela serve` 控制台、客户端自更新、三套皮肤（夜幕 / 晨曦 / 霓虹）、诊断包、
  Windows 通知与任务栏进度。

## 界面预览

![Tela Desktop 任务队列页：已完成任务、运行信息与视频产物预览](docs/preview.png)

任务队列页：左侧是工作区导航与硬件 / 引擎状态，中间是任务列表，右侧是选中任务的状态、运行信息、
日志与产物预览。图片显示缩略图，视频可直接播放；完整参数与一键复现入口在作品库。

## 快速开始（开发）

要求：

- Windows 10/11 x64
- Python 3.12+（开发环境使用 3.14）
- Node.js 18+，pnpm 10+
- Microsoft Edge WebView2 Runtime（Win11 通常已内置）

安装依赖：

```powershell
python -m pip install -r requirements.txt
python -m pip install -r requirements-dev.txt   # pytest
cd web
pnpm install
```

启动后端 + WebView2：

```powershell
python -m app.main
```

前端热更新（后端固定 8765，Vite 在 5173 代理 `/api`）：

```powershell
python -m app.main --no-window --dev --port 8765
cd web
pnpm dev
```

链接本机已有的 tela（只读，不参与版本管理）：

```powershell
python -m app.main --engine-dir "F:\Workspace\tela-windows-x86_64"
```

其他入口：

```powershell
python -m app.main --browser        # 默认浏览器模式
python -m app.main --no-window      # 只跑 API
python -m app.main --no-window --host 0.0.0.0 --port 8800   # 局域网访问（仅可信内网，需要访问口令）
python -m app.main --smoke-test     # 启动、健康检查、退出
python -m app.main --smoke-test --smoke-out build\smoke.json
```

### 局域网模式的边界

默认只监听 `127.0.0.1`。传 `--host 0.0.0.0`（或设 `TELA_BIND`）才会暴露到内网；此时还需用
`TELA_ALLOW_ORIGINS` 登记浏览器实际使用的来源（如 `http://192.168.1.6:8800`），否则写操作会被
CSRF 校验拒绝。`--host` 只能与 `--no-window` / `--browser` 搭配：窗口模式始终加载本机地址，
在那里绑定内网地址会被拒绝并退出。

`--dev` 也不能和非回环地址同时使用（开发模式关闭会话校验并开放 `/api/docs`，等同于没有鉴权）。
**非回环绑定必须有访问口令**：没设 `TELA_SHARED_SECRET` 时应用会生成一个、存进
`config/secrets.json`，并在控制台打印「局域网访问口令: …」；别的设备要先用该口令打开一次首页。
脚本 / curl 调 API 时除了会话令牌，还要带 `X-Tela-Access`。

**仅限可信内网**：接口不带 TLS，会话 cookie 只发给本机来源或过了口令门的请求；请用防火墙把来源
限制在固定网段。需要远程访问请走反向代理 + HTTPS + 访问控制，并让代理转发 `X-Forwarded-For`
（带转发头的请求不会被当成本机）。详见 [`docs/usage.md`](docs/usage.md)。

访问凭据有两层，缺哪层报哪个错：

- `tela_session` cookie 装的是会话令牌的 HMAC 派生值（不是令牌本身；`X-Tela-Token` 头仍接受
  原始令牌，脚本照旧用），只发给本机来源或过了口令门的请求。派生值只保证「从 cookie 反推
  令牌」不成立——**cookie 本身就是凭据**，拿到它就能以该会话的身份调用整套 API，泄露后果
  与泄露令牌相同。
- `tela_access` cookie 是口令门的通过凭证：值由进程内随机密钥算出，与口令无关，截获推不出口令，
  进程重启后失效。

| 情况 | 响应 |
| --- | --- |
| 没带访问口令 | `401 ACCESS_DENIED`（页面路径返回口令页） |
| 过了口令门但没有会话凭据 | `403 AUTH_REQUIRED` |
| 同一来源连续猜错口令 5 次 | `429 ACCESS_LOCKED`（带 `Retry-After`，60 秒后解锁） |

源码模式的数据目录是仓库下的 `.devdata/`，可用 `TELA_DATA_DIR` 覆盖。

## 测试

```powershell
python -m pytest -q
```

测试使用假的 `tela.exe` 与 monkeypatch 的 `run_capture`，不需要下载约 600 MB 引擎，也不需要 GPU
或网络。`tests/conftest.py` 的 `make_engine_zip()` 会生成带假 `tela.exe` 的 release 结构。
0.13.2 时全量为 **1234 passed**。

主要覆盖范围：

- **引擎**：安装 / 升级 / 单备份回滚 / 删除保护 / 外部只读；zip 路径穿越、绝对路径、符号链接拒绝；
  缓存复用、失败保留缓存、移动锁重试、版本与冒烟失败不污染当前版本。
- **基础设施**：设置深合并、API 鉴权与来源白名单、bootstrap 形状、诊断 zip 脱敏、SPA 托管、
  SSE 重放与心跳、客户端自更新检查 / 下载 / 安装编排。
- **Spec 与校验**：归一化与恶意输入防护、模型扫描、按引擎版本的能力门控、命令构建与预览、
  36 组校验规则的主要分支（含故事板 `V30`、RefMod `V31`、复现/高级控制 `V32`、SelfLift `V33`、
  局部重绘 `V34`、空提示词 `V35`、Ideogram `V36` 与 0.6.1 的 64 镜头上限）。
- **工作台**：草稿存储（id 校验、体积上限、损坏容忍、往返）、媒体探测与预览白名单、
  显存 / 耗时预估、批量矩阵、队列导入导出、配方库、输出文件名模板。
- **任务**：进度解析（不伪造、不越界）、失败诊断映射、任务存储（快照 / 日志分页 / 恢复 /
  索引重建 / 并发读写不 404 / UTC 耗时）、JobRunner（成功 / OOM / 参数错 / 取消 / 串行 /
  缺引擎 / 重试 / 逐 job 失败策略 / 事件 / 关闭清理）。
- **作品库与资产**：增量扫描、幂等、缺失清理、收藏标签、旁车、spec 往返、路径白名单；
  Range 206、缩略图缓存、越权 403；下载清单解析、推荐包、ETag / SHA256 校验、断点续传与镜像切换。
- **专业工具**：故事板 `--shots` argv 黄金用例（9 条端点）、RefMod argv / 元数据 / 批量与导入、
  提示词库与提示词助手（含 dub / FaceFix 分支与输出语言）、局部重绘的蒙版与 `V34`。
- **平台化**：`tela serve` 状态机与互斥、TAEH3 / Kitty 预览解码、未剪枝检查点拦截、
  不支持硬件时的启动阻断与安装拦截。

**沙箱注意**：pytest 按 `mode=0700` 建临时目录，受限环境下会直接报
`PermissionError: [WinError 5]`（不是代码问题）。以完整权限运行，或把 `--basetemp` 指向可写位置。
`pnpm build` 需要 spawn 子进程并捕获管道，在受限沙箱里会 `spawn EPERM`，同样需要完整权限环境。

改前端后至少运行：

```powershell
cd web
pnpm exec tsc --noEmit
pnpm build
```

`pnpm build` 会先跑 `tsc --noEmit` 再跑 Vite。注意在 PowerShell 中直接管道到 `Select-Object`
可能把 stderr 当成错误并让 `$LASTEXITCODE` 看起来是 1；需要可靠退出码时用
`pnpm build; $LASTEXITCODE` 或 `cmd /c pnpm build`。

## 打包与构建

```powershell
.\build.ps1                                  # 前端 + 应用 + NSIS 安装包
.\build.ps1 -SkipWeb                         # 复用 web\dist
.\build.ps1 -SkipApp                         # 复用已有的 dist\TelaDesktop（需 -NoInstaller/-KeepApp 保留）
.\build.ps1 -KeepApp                         # 安装包构建后保留 dist\TelaDesktop
.\build.ps1 -EngineDir "F:\Workspace\tela-windows-x86_64"  # 内置该 tela 引擎
.\build.ps1 -NoInstaller                     # 只出 dist\TelaDesktop
.\build.ps1 -Clean                           # 清理后重建
```

产物：

- `dist\TelaDesktop-Setup-<version>.exe` —— NSIS 安装包（唯一发布产物）
- `F:\TelaStudio-发布\...` —— 工作区外的发布副本（便于直接双击安装，可用
  `TELASTUDIO_RELEASE_DIR` 覆盖）

`dist\TelaDesktop\` 只是 NSIS 的输入目录：安装包生成并同步后由 `build.ps1` 删除，
`dist` 只保留安装包。需要免安装目录做冒烟或调试时，用 `-NoInstaller` 或 `-KeepApp`。

说明：

- `build.ps1` 会校验 `-Version`、`app/__init__.py`、`web/package.json` 三处版本一致，并生成
  PyInstaller 版本资源 `build\version_info.txt`。改版本时四处（含 NSIS 的 `APP_VERSION` /
  `APP_VERSION4`）一起改。
- 不传 `-EngineDir` 时安装包不内置引擎（约 20 MB），首次启动在「设置 → 引擎」下载。传入时会把
  整个引擎复制到 `build\payload\engines\tela\versions\<ver>`，安装器提供「内置 tela 引擎」可选组件。
- `installer\installer.nsi` 与 `build.ps1` 必须保持 **UTF-8 with BOM**。
- 沙箱环境下 makensis 直接从工作区运行会报 mmap / 输出文件错误；构建脚本会把 NSIS 复制到系统
  临时目录后运行，产物仍输出到 `dist\`。
- 构建前先关闭正在运行的 `TelaDesktop.exe`，否则删除 `dist\TelaDesktop` 时日志文件被占用。
- `dist\`、`build\`、`web\dist\`、`.devdata\`、`web\node_modules\` 都是生成物，已在 `.gitignore`
  中，不要手改。

## 目录与数据

### 源码结构

```text
app/                     Python 后端
  main.py                入口：参数、单实例、启动 uvicorn、WebView2 窗口
  server.py              FastAPI 工厂、鉴权中间件、REST、SSE、SPA、诊断 zip
  spec.py                模式元数据、默认值、归一化与自动吸附
  validate.py            36 组校验规则（V01–V36）、Issue 分级与修复建议
  command.py             Spec → tela argv、命令预览与 .ps1/.bat 格式化
  models.py / modelfiles.py   模型根扫描、角色分组、精度与布局探测、缺失检测
  manifest.py / modelplan.py  下载清单解析与「当前 spec 还缺哪些模型」
  downloader.py / downloads.py  断点续传与下载中心队列
  engine.py              引擎发现/下载/校验/解压/落位/激活/回滚/删除/doctor
  runner.py              串行 JobRunner：子进程 + Job Object、日志流、进度、取消
  preview.py             TAEH3 / ANSI 半块 / Kitty APC → PNG 的实时预览解码（标准库 zlib）
  jobs.py                任务索引（SQLite）+ job.json 快照 + run.log + 启动恢复
  library.py / thumbs.py 作品库索引、元数据旁车、缩略图缓存
  estimate.py            显存 / 耗时预估
  renderspec.py          从成品内嵌元数据还原参数，供 1:1 回放
  serve.py               tela serve 生命周期：启动 / /health 轮询 / 释放显存 / 停止 / 日志
  tools.py               故事板存储（config/storyboards/<id>.json）
  refmods.py             RefMod 产物扫描、元数据、重命名 / 回收站
  inpaint.py             局部重绘 / FaceFix 画布与蒙版探测、落盘、预检
  presets.py / promptlib.py   配方库与提示词库（内置只读 + 用户片段）
  prompts.py             提示词助手编排（云端 / 本地、修复重试、SSE）
  prompt_h3.py / prompt_dub.py / prompt_facefix.py   三种模式的提示词规范与校验
  prompt_language.py     AI 优化输出语言（中文 / English）
  assetvision.py         参考素材理解：图片转码、视频抽帧、音频元数据、缓存
  llm_cloud.py / llm_local.py / llm_common.py    LLM 双通道与 llama-server 生命周期
  updater.py / updateservice.py  客户端自更新检查、下载、安装编排
  deps.py / depservice.py        llama.cpp / audio.cpp / FFmpeg 检测与一键安装
  audio.py / audiorunner.py      audio.cpp 模型解析、SRT 生成、音频任务串行执行
  hardware.py / netutil.py / nvsmi.py / pathalias.py   环境探测与兼容层
  config.py / paths.py / secrets.py / util.py          设置、数据目录、密钥、通用工具
tests/                   pytest（不依赖真实引擎或 GPU）
web/                     React 18 + TypeScript + Vite 前端
  src/pages/             Overview / Generate / AudioAsr / AudioClone / Queue / Library / Assets /
                         Presets / Tools / Storyboard / RefMod / Inpaint / Dub / PromptAssistant /
                         Serve / Tutorials / Settings
  src/components/        AppShell、workbench/、queue/、library/、storyboard/、refmod/、
                         inpaint/、prompt/、audio/、assets/、settings/
  src/lib/               api、queries、spec、router、useEvents、theme、mask、promptLanguage
  src/stores/            Zustand：ui / live / toasts / workbench / update / mv
resources/models/manifest.json   内置模型下载清单
resources/skills/h3-prompt-writing/   H3 提示词技能（含 SOURCE.md 来源与 sha256）
resources/tutorials/     内置视频教程清单 manifest.json 与每集抖音二维码 t01.png … t08.png
installer/               NSIS 脚本、许可证、图标、版本资源模板
docs/                    api.md（端点表）、usage.md（使用与排障）、history.md（交付日志）、
                         releases/（各版本发布说明）
build.ps1                构建流水线
TelaDesktop.spec         PyInstaller 配置（onedir、windowed）
main.py                  PyInstaller 入口（窗口版异常落盘）
```

### 前端路由

手写 hash 路由，不引入 React Router：

| 路由 | 页面 |
| --- | --- |
| `#/` | 总览 |
| `#/generate/minimal` | 极简生成（固定 8 步 / euler / SelfLift 2×） |
| `#/generate/mv`、`#/generate/mv/<projectId>` | MV 制作（分镜 → 逐镜生成 → 合成） |
| `#/generate/workbench`、`#/generate` | 生成工作台（旧 `#/generate` 兼容） |
| `#/queue`、`#/queue/<jobId>` | 任务队列 |
| `#/library`、`#/library/<itemId>` | 作品库 |
| `#/assets`、`#/assets/downloads` | 模型资产（后者展开下载中心） |
| `#/presets` | 配方库 |
| `#/audio/asr`、`#/audio` | 音频 · 语音识别（音频 / 视频 → 纯文本或 SRT） |
| `#/audio/clone` | 音频 · 音色克隆（参考音色 + 文本 → WAV） |
| `#/tools` | 工具页（故事板、提示词助手、RefMod、配音、局部重绘均可用） |
| `#/tools/storyboard` | 故事板工具入口（新建 / 最近的故事板） |
| `#/tools/storyboard/new`、`#/tools/storyboard/recent` | 新建故事板 / 最近的故事板列表 |
| `#/tools/storyboard/<id>` | 故事板编辑器（打开指定故事板） |
| `#/tools/refmod` | RefMod 构建向导（三步 + 已有列表 + 批量 / 导入） |
| `#/tools/prompt` | 提示词助手全页 |
| `#/tools/dub` | 配音页（单视频 + 提示词，只重生成音频） |
| `#/tools/inpaint` | 局部重绘 / FaceFix（画布 / 遮罩 / 参数 / 前后对比） |
| `#/serve` | `tela serve` 控制台（启停 / `/health` / 释放显存 / 端点表 / 局域网开关） |
| `#/tutorials` | 使用教程（侧栏「设置」下方的视频教程二维码，点击打开抖音 / 浏览器） |
| `#/settings`、`#/settings/<tab>` | 设置：`general` / `paths` / `engine` / `tools`（依赖）/ `prompt` / `appearance` / `diagnostics` / `about` |
| `#/soon/<key>` | 旧链接兼容层，统一重定向到 `#/serve`（`#/soon/tools` → `#/tools`） |

快捷键 `Ctrl+1…8` 按侧栏顺序跳转：总览 / 生成 / 队列 / 作品库 / 资产 / 配方 / 工具 / 设置。

### 安装后的数据布局

按用户安装，新装默认 `%LOCALAPPDATA%\TelaDesktop`（`APP_ID` 仍是 `TelaStudio`；老用户由注册表
沿用原安装目录原地升级，数据不迁移、不丢失）：

```text
TelaDesktop.exe
TelaDesktop.exe.config   WebView2 / CLR 加载配置（缺它时部分目录会降级到浏览器）
_internal\           运行时、web/dist
engines\tela\        受管引擎
  versions\<ver>\
  state.json
  .downloads\ .staging\ .trash\
config\              设置、实例锁、能力缓存
  settings.json      用户设置
  specs\<id>.json    生成工作台草稿
  storyboards\<id>.json  故事板（镜头列表 + 渲染 spec）
  presets\<id>.json  配方
  prompts\<id>.json  提示词库片段
  secrets.json       API Key（不进入设置导出与诊断包）
logs\                轮转日志
webview\             WebView2 用户数据
jobs\                任务快照与索引
  index.sqlite3      可重建的查询索引
  <jobId>\job.json   事实快照：spec、argv、状态、产物
          run.log    stdout + stderr 合并日志
          assets\    prompt.txt、prompt-neg.txt；故事板任务另写 storyboard.json
library\             作品库索引与缩略图缓存
downloads\           模型下载的 .part / .part.json / .state.json（不进模型根）
```

内置的模型下载清单随应用分发在 `resources\models\manifest.json`（`_internal\resources\models\`），
记录每个模型的仓库、仓库内路径、目标角色目录与可选 SHA256；下载落盘到 `<模型根>\<角色目录>\`，
未完成的 `.part` 留在 `downloads\`，所以半截文件不会被扫描成可用模型。

### 模型根与引擎读取规则

模型、输出、缓存默认位于用户目录（`~/.tela/models`、`~/.cache/h3`、`~/tela-output`），可通过
`TELA_MODELS`、`TELA_CACHE`、`TELA_OUTPUT_DIR` 覆盖。模型根可在「设置 → 路径」指向任意目录；
另外还能指定一个**只读的 ComfyUI 模型目录**（`~/ComfyUI/models`、`~/Documents/ComfyUI/models` 会
被自动探测，也可以手填）：该目录下的 DiT 与 LoRA 会并入工作台与故事板的模型选择器（可按文件夹
分类、按文件名自动打标签、搜索与收藏），选中后以**绝对路径**传给引擎，文件本身不会被复制或改写。

引擎的读取规则：

- `--checkpoint` / `--lora` / `--image-vae` 既接受绝对路径，也接受相对 `TELA_MODELS` 的文件名；
- **文本编码器与视频 VAE 按固定文件名读取**。0.5.22 及以前的引擎只从模型根读取，不递归子目录、
  也不跨根查找，应用会在入队前拦下缺失文件；从 0.6.1 起，引擎还会回退到 `COMFYUI_MODELS` 与
  Hugging Face 缓存查找，这类问题降为 V22 警告（仍推荐把固定名文件放在主模型根）。
  所以只把模型根指向 ComfyUI 目录通常会缺 `vae/minimax_h3_video_vae_int8_convrot.safetensors`
  这类文件：0.5.22 及以前会被校验直接拦下，0.6.1+ 只给警告并提示回退查找。

DiT 支持两种格式：剪枝检查点（含 `adaln_t_table`），以及 tela **0.5.21+** 可直接加载的未剪枝
Comfy-Org 检查点（`minimax_h3_{fl2va,ref2va}_{bf16,int8_convrot}.safetensors`）。后者在加载时把
AdaLN 投影成 rank-8，不增加运行时显存。选择 checkpoint 时应用会按文件名里的精度自动对齐
`quant.dit`；未剪枝文件在 0.5.21 以下会被校验拦下（`V22_CHECKPOINT_UNPRUNED_UNSUPPORTED`），
并且不支持 `--dwd-adapter`、ControlNet 与作用于 AdaLN 的 LoRA。

另一条模型线是 Ideogram 4.6：需要 `ideogram4` 检查点、`text_encoders/qwen3vl_8b_*` 文本编码器与
`vae/flux2-vae.safetensors`。主模型根里放这三类文件即可；tela 0.6.1+ 还会从 `COMFYUI_MODELS`
与 Hugging Face 缓存回退查找，固定文件名不匹配在 0.6.1 上只给警告。权重位于 gated 的
Hugging Face 仓库，需登录后手动下载，命令见 [`docs/usage.md`](docs/usage.md) 的「Ideogram 4.6 图像」。

模型、输出与缓存都在安装目录之外，不随卸载删除。交互式卸载会询问是否保留
`config / jobs / library / logs`；静默卸载（`Uninstall.exe /S`）没有交互机会，**默认保留**这些
用户数据。引擎与 WebView 数据始终随应用删除。

所有配置写入都是「临时文件 + 原子替换」；设置结构变更时同步更新 `web/src/lib/types.ts` 的
`SettingsFile`。

## 功能列表

图例：✅ 已完成 · 🚧 计划中 · 🚫 明确不做

### 安装、环境与引擎

| 状态 | 功能 |
| --- | --- |
| ✅ | NSIS 按用户安装 / 卸载，自定义目录、快捷方式，卸载可保留用户数据 |
| ✅ | 首次启动向导（硬件 → 引擎 → 路径 → 完成；可跳过、可从设置重跑） |
| ✅ | GPU / 显存 / 驱动 / 计算能力 / CUDA 上限 / 内存检测，`tela doctor --json` 映射 |
| ✅ | 单实例桌面外壳，WebView2 失败时降级到默认浏览器 |
| ✅ | 本地 API：仅 `127.0.0.1`、会话 Cookie、Origin 白名单、CSP、SSE |
| ✅ | 引擎发现、检查更新、断点续传下载、SHA256 校验、安全解压、`--version` 冒烟、原子落位 |
| ✅ | 引擎激活、单备份回滚、删除非活动版本、外部只读链接、能力（flags / 子命令）探测 |
| ✅ | 有任务运行时引擎操作返回 `409 ENGINE_BUSY`；启动时检查更新（12h 缓存，只提示） |
| ✅ | 客户端自更新：启动时检查 GitHub Release、顶栏提醒、更新说明弹窗、一键下载并静默安装；有任务运行或排队时阻止安装；源码 / 免安装目录版只提示手动下载 |
| ✅ | 路径与模型根管理、ComfyUI 目录只读复用（DiT / LoRA 以绝对路径借用）、网络代理（「设置 → 路径 → 网络代理」写 `download.proxy`）与镜像切换（下载中心底部）；两者只注入下载器与 tela 子进程 |
| ✅ | 诊断：支持信息、doctor、日志查看、可脱敏的诊断 zip |
| ✅ | 局域网访问（`--host` + 来源登记 + 可选访问口令与限速），仅限可信内网 |
| ✅ | 可选内置 tela 引擎的安装包组件 |
| ✅ | 推荐引擎 tela 0.6.1（`ideogram` 模式从 0.5.21 起启用）；0.6.1 起 H3 故事板 `--shots` 上限 64 镜，模型解析会回退 `COMFYUI_MODELS` 与 Hugging Face 缓存 |
| 🚧 | 不支持硬件（A100 / H100 等）的启动阻断 —— 阻断、支持范围解释与安装拦截均有自动化测试覆盖，仍缺真实机器验证；RTX 20 / GTX 16（`sm_75`）受支持但官方包无内核，一键安装/更新被拒、仅允许导入自编译 zip |

### 模型与资产

| 状态 | 功能 |
| --- | --- |
| ✅ | 模型扫描与角色分组（DiT / 文本编码器 / VAE / LoRA / RefMod），精度与量化徽标 |
| ✅ | 空角色与关键缺失提示、定位文件、复制路径、重新扫描 |
| ✅ | ComfyUI 目录复用：DiT / LoRA 并入模型选择器并标记「外部目录」，以绝对路径传给引擎；未剪枝 Comfy-Org 检查点在 tela 0.5.21+ 上可直接加载（标记「未剪枝」，自动对齐 `quant.dit`） |
| ✅ | 模型选择器（工作台 / 故事板）：checkpoint 与 LoRA 弹窗按文件夹分类、按文件名自动标签（精度 / 用途 / 步数 / 加速）、搜索、来源筛选、排序与收藏（后端持久化） |
| ✅ | 入队前拦截引擎取不到的模型：缺文件、相对路径越界、只存在于外部目录、文件名不匹配 |
| ✅ | 下载中心：清单驱动的模型下载、整文件断点续传、`Content-Length` / ETag / 可选 SHA256 校验、2 文件并发、暂停 / 继续 / 取消、自动重试、官方与 hf-mirror 镜像切换 |
| ✅ | 推荐方案包：按显存与架构自动推荐极简 / 标准 / Blackwell NVFP4 包，一键补齐缺的文件 |
| ✅ | 入队前提示缺模型：`/api/validate` 附带清单计划，工作台「去下载」直连下载中心 |
| ✅ | 手动导入模型：资产页按角色选择本地文件复制进模型根，`.safetensors` 先校验文件头，同名不覆盖；导入区提供 tela 官方与 MiniMax H3 基础模型的夸克网盘链接 |
| ✅ | 删除 / 移动模型：删除走 Windows 回收站（可还原），同根内可换角色目录，只读目录一律拒绝 |
| ✅ | 缓存与磁盘：缓存文件数 / 体积 / 最近写入，缓存 / 模型根 / 输出目录三条磁盘用量，一键清理缓存（移入回收站，带护栏） |
| 🚫 | 不做：每文件多连接分段下载、限速、剩余时间估算、下载并发可调（单连接 + 并发 2 是有意取舍；引擎 zip 导入已支持，模型侧没有离线导入） |
| 🚧 | LoRA 管理、从 ComfyUI 目录直接复制模型、低空间预警 |

### 生成工作台

| 状态 | 功能 |
| --- | --- |
| ✅ | Spec 共 17 种模式；工作台 12 张卡片分「核心模式 / 扩展视频 / 专业工具」三组，新建时默认选中**多参考生视频**；故事板、RefMod、局部重绘、配音与回放有各自的整页入口 |
| ✅ | Ideogram 4.6 图像（`ideogram`）：0 张参考图 = 文生图、1–3 张图片参考 = 编辑，单帧 PNG；`snapback auto/on/off`、`followRefSize`、`euler` / 12 步 / CFG 1.0、`quant dit/text` 支持 `int8` / `bf16`；模型来自 Hugging Face gated 仓库，需手动下载 |
| ✅ | 素材槽：图片 / 视频 / 音频（原生选择对话框、从作品库选，或从资源管理器拖入桌面 WebView2 窗口），顺序即 `<Picture N>`，图片尺寸修饰（`:max` / `:0.92mp`），上下排序；点击素材可把引用插入提示词光标处 |
| ✅ | 六段式提示词分区编辑与纯文本双向同步、`@` 选择素材、彩色 `<Picture>` / `<Video>` / `<Audio>` 引用标签、台词标签计数、引用一致性检查 |
| ✅ | 参数面板：checkpoint / text-encoder（可选，支持主模型根与 ComfyUI 只读目录，选中后以 `--text-encoder` 传给引擎）/ LoRA / 采样 / 输出 / 分部件精度 / 加速与显存 / 专家模式 |
| ✅ | 帧数网格吸附、尺寸 32 倍数强制，输入时给预览提示，权威值来自后端 |
| ✅ | 36 组 125 条硬约束分级校验、定位到控件、一键修复 |
| ✅ | 命令预览（argv / 展示串 / PowerShell / 批处理）与 `.ps1` / `.bat` 导出 |
| ✅ | 草稿自动保存（1.2 秒防抖）、另存为、删除 |
| ✅ | 显存与耗时预估，随帧数 / 步数 / 分辨率 / 精度单调变化并分级 |
| ✅ | 批量 seed 入队（≤50，整批共用一次校验） |
| ✅ | 批量矩阵：seed × 步数 × 采样器 × 尺寸 × CFG 五轴笛卡尔积，上限 50 |
| ✅ | 输出文件名模板（`{mode}` `{seed}` `{steps}` `{frames}` `{size}` `{sampler}`），非法模板由校验阻断 |
| ✅ | 失败即停：失败策略逐任务生效，`stop` 只取消同批排队任务，不影响手动开始的任务 |
| ✅ | 队列导入导出（schema 1，≤50 条，坏 spec 单条跳过） |
| ✅ | 配方与示例：保存 / 加载 / 删除配方，5 个只读内置示例一键载入 |
| ✅ | 故事板编辑器（`#/tools/storyboard`）：多镜卡片 + 时间轴、每镜时长三选一、镜间串接、per-shot 参考、可选全局参考（`--ref`）、语音生成模式、`V30` 校验、导入导出 `storyboard.json`、整板一次渲染 |
| ✅ | MV 制作（`#/generate/mv`）：歌曲音频 + 歌手参考图 → `h3-mv-spec-v2` 结构化分镜（先预览、确认后落盘）→ 逐镜毫秒切片复用原音频、`ceil(duration*24)` 截帧、完成即落盘可预览、可终止/继续 → ffmpeg 拼接并替换完整歌曲；基础模型 / 画幅 / 分辨率可在首镜成功前切换，项目与最近列表持久化 |
| ✅ | 提示词助手：工作台「AI 优化」弹窗与工具中心 `#/tools/prompt`；云端自定义 OpenAI 兼容端点或本地 llama.cpp，生成 T2VA / I2VA / FL2VA / L2VA / Ref2VA 的 H3 提示词；参考素材可先做「素材理解」（图片转码 / 视频 5–10 帧 / 音频元数据 + 手写），结果作为 `subject_definitions` 与首尾帧描述的输入 |
| ✅ | 提示词库：工作台提示词卡「提示词库」，保存片段 / 整段、标签与搜索、追加或替换插入、导入导出 JSON，内置 7 条只读模板（含「配音 · 声音层」） |
| ✅ | 配音：`#/tools/dub` 单视频 + 提示词，只重生成音频；提示词区「AI 优化」按 `--dub` 规范改写（只写声音层、`<d>[语言]` 台词、2–3 词/秒），规范见 [`docs/usage.md`](docs/usage.md) |
| ✅ | AI 优化输出语言：H3 / 配音 / FaceFix 均可选中 / English，设置里可保存默认值，`meta.outputLanguage` 回显 |
| ✅ | 运行时依赖：首次向导与设置页检测 llama.cpp / audio.cpp / FFmpeg，全局已装直接复用，未装可一键安装到应用目录；audio.cpp 支持指定本地目录 / `audiocpp_cli.exe` |
| ✅ | 音频 · 语音识别（`#/audio/asr`）：选择音频或视频（视频先经 FFmpeg 提取 16 kHz 音轨），用 audio.cpp 的 Qwen3-ASR 转写；支持纯文本与 SRT 字幕（Qwen3-ForcedAligner 词级时间轴），SRT 需显式选择语言 |
| ✅ | 音频 · 音色克隆（`#/audio/clone`）：参考音色 + 参考内容（可一键用 ASR 提取）+ 最多 1000 字目标文本，从 `audio_models/tts/` 检测并切换 TTS 模型（IndexTTS2.5 / CosyVoice3 / F5-TTS 等，语言随模型更新），分段合成并输出 WAV 到 `{TELA_OUTPUT_DIR}/audio/clone/<jobId>/` 与任务产物 |
| ✅ | RefMod：`#/tools/refmod` 三步构建向导（参考 → 概念/保留度 → 预检），已有列表支持重命名 / 回收站 / 定位；生成页可挂载多个 RefMod（strength / copies） |
| ✅ | RefMod 批量创建（一图一任务，最多 50）与外部 `.safetensors` 导入（校验 `refmod_meta`，同名可覆盖） |
| ✅ | 局部重绘 / FaceFix（`#/tools/inpaint`）：图片 / 视频画布（跟随画布几何）、遮罩导入与 `invert/grow/feather`、`denoise` / `diff-diffusion`、FaceFix、原音轨保留、结果对比；规则 `V34`。**未做**：画刷绘制、逐帧视频遮罩、latent 画布 UI |
| ✅ | 高级控制：`--guidance` / `--slg` / `--dial`、`:prompt` 引用、RenderSpec 复现与 1:1 回放、`--extend` 续写、SelfLift 两段式 `--latent-upscaler` |
| 🚧 | 独立示例工程、跨盘 RefMod 移动 / 批量删除 |
| 🚧 | 长视频分窗与故事板逐镜的批量提示词生成（后置） |

### 队列与作品库

| 状态 | 功能 |
| --- | --- |
| ✅ | 串行队列（GPU 独占）、入队即校验、取消整棵进程树、重试为新任务 |
| ✅ | 进度解析 `step n/m` / `frame n/m` / `NN %`，解析不到只显示阶段与已运行时长，不伪造百分比 |
| ✅ | 任务详情实时预览：tela 0.5.22 TAEH3 神经解码，约 4 帧/秒；ANSI 半块 120–160 px 或 Kitty 512–768 px，缺解码器时自动回退线性估算（不是最终画质；可下载解码器 / 可关闭） |
| ✅ | 采样预览卡顿恢复：单飞取帧、端点读入内存返回、SSE / 轮询按 `seq` 单调合并，慢机只跳帧不冻屏 |
| ✅ | 日志流（ANSI / OSC / Kitty APC 与控制帧去噪）、过滤、搜索、暂停滚动、复制 |
| ✅ | 失败诊断：22 类常见错误映射为中文可行动建议（含未剪枝 checkpoint 的版本 / 功能限制） |
| ✅ | 崩溃恢复：`running` 但进程已消失的任务标记为 `interrupted` |
| ✅ | 任务完成 / 失败 / 取消的应用内通知；渲染期间可阻止系统睡眠 |
| ✅ | 作品库自动索引（SQLite + 元数据旁车）、网格、过滤、详情、收藏与标签编辑 |
| ✅ | 批量删除：队列与作品库进入选择模式，只选当前已加载结果；队列仅已结束任务可删，作品库只移除索引、保留磁盘文件；删除后刷新列表 |
| ✅ | 缩略图磁盘缓存（图片 GDI+；视频在检测到 ffmpeg 时抽帧，否则保持播放图标占位）、Range 流式播放、一键复现、删除（可选连文件一起删，不进回收站） |
| ✅ | RenderSpec：从 PNG / MP4 / safetensors 内嵌元数据载入参数，支持 1:1 回放；输出区可选择是否写入渲染元数据 |
| ✅ | 记住上次页面（页面级 hash，默认关闭） |
| 🚧 | 对比视图、评分、其它批量操作（标签 / 取消 / 删除磁盘文件）与分享 |
| 🚧 | 任务依赖、定时开始 |

### 平台化

| 状态 | 功能 |
| --- | --- |
| ✅ | 引擎检查更新与版本回滚；安装成功后保留引擎包的开关 |
| ✅ | 三套皮肤——深色「夜幕」/ 浅色「晨曦」/ 赛博「霓虹」——与换肤（设置 → 外观或顶栏循环切换）、设计令牌、可访问性（Radix / 键盘焦点 / Tooltip） |
| ✅ | 配方库（`#/presets`）：用户配方存 `config/presets/`，另有 5 个只读内置示例 |
| ✅ | 任务结束的 Windows 通知（窗口不在前台时）与任务栏进度条；可在「设置 → 通用」关闭 |
| ✅ | `tela serve` 控制台（`#/serve`）：启停、`/health` 状态、释放显存、端点表、局域网二次确认、与渲染互斥 |
| ✅ | 使用教程（`#/tutorials`，侧栏「设置」下方）：按顺序展示 `resources/tutorials/` 的 8 集视频教程二维码，可放大扫码或用浏览器打开抖音链接 |
| 🚧 | `tela serve` 在线试调表单（端点卡目前只提供 curl 复制） |
| 🚧 | `tela quantize` 向导（工具页已留位，排期归平台化） |
| 🚧 | 其余快捷键（`Ctrl+K` / `Ctrl+O` / `Ctrl+L` / `F1` / `Esc`；已实现 `Ctrl+Enter`、`Ctrl+S`、`Ctrl+,`、`Ctrl+1…8`、`F5`）、多语言、便携模式 |
| 🚧 | Authenticode 代码签名（安装包与 exe 目前未签名） |

明确不做：节点图 / 连线工作流、模型训练、视频剪辑时间线、云端推理、CPU 推理，以及 Linux / macOS GUI。

### 已知限制

- **非受支持硬件未做真机验证**：启动阻断、支持范围解释、引擎安装拦截与显存预估降级都有自动化测试，
  但开发者手上只有 RTX 5090；A100 / H100 等仍需真实机器验证。`sm_75`（RTX 20 / GTX 16）的
  自编译内核路径同样缺少本机真实硬件验证。
- **提示词助手没有端到端渲染验收**：本地 llama.cpp 与云端 mock 均已实测，但生成的 H3 / 配音 /
  FaceFix 提示词还没有交给真实 tela 渲染评估效果，在真实模型上的 OOM 边界也未验证。
- **模型没有离线 zip 导入**，`quantize` 与 `serve` 在线试调仍是计划项。
- 安装包与 exe **未签名**，Windows SmartScreen 可能提示未知发布者。

## 协议与上游依赖

### 本项目协议

本项目使用 **Apache License 2.0** 协议，全文见 [`LICENSE`](LICENSE)。安装器在许可页展示同一份协议
（`installer\LICENSE.txt`），并在其后列出第三方组件说明。

### tela 引擎

本项目的推理能力全部来自上游 tela 引擎，GUI 不加载 tela 动态库、不做 ABI 绑定，只通过子进程调用
`tela.exe`。tela 是独立项目，**自动遵循 tela 官方的开源协议**，与本项目的 Apache-2.0 无关，也不因
本项目而改变：

- 官方仓库：[sfumato-ai/tela](https://github.com/sfumato-ai/tela)
- 协议：**Sfumato AI — Tela (Business Source License 1.1)**，许可方为 ScrapeGraphAI Inc.
  （d/b/a Sfumato AI）。个人、学术 / 非营利研究，以及总营收、外部融资、运营预算三项的最高值低于
  100 万美元的主体可免费用于生产；达到或超过该门槛需要商业授权（另有 60 天过渡期）。该版本在首次
  公开分发 4 年后（Change Date：2030-12-07）转为 Apache License 2.0。
- 注意：该协议只覆盖软件本体，**不授予第三方模型权重的任何权利**。
- 以官方仓库的 `LICENSE` 为准：<https://github.com/sfumato-ai/tela/blob/main/LICENSE>

使用 tela 前请自行阅读并遵守上述协议；本项目的 Apache-2.0 声明**不覆盖** tela 二进制。

### 引擎来源

Tela Desktop 本身不打包 tela 引擎（除非构建时显式传入 `-EngineDir`）。运行时按以下方式之一取得
引擎，并统一记录在 `engines\tela\state.json`：

| 来源 | 说明 |
| --- | --- |
| GitHub Release 下载 | 默认路径。资产名以 `windows-x86_64.zip` 结尾，可选 `SHA256SUMS.txt` 校验；Range 断点续传，安全解压后 `--version` 冒烟再原子落位 |
| 安装包内置 | 构建时 `-EngineDir <tela目录>`，安装器提供「内置 tela 引擎」可选组件 |
| 本地 zip 导入 | `POST /api/engine/install { zipPath }` |
| 外部只读链接 | `--engine-dir` 或 `TELA_ENGINE_DIR`，标记 `source=linked`，禁用安装 / 删除 |

运行引擎还需要的环境条件：

- NVIDIA 驱动（tela 自带 CUDA 内核，不依赖系统 CUDA 工具包）
- ffmpeg / ffprobe（用于视频封装、探测与作品库视频缩略图）。**安装包不预装**：应用与引擎按
  「设置里指定的路径 → 全局 `PATH` → 应用安装的 `tools/ffmpeg/bin`」查找 `ffmpeg.exe` /
  `ffprobe.exe`，也可以在「设置 → 依赖」一键安装；都没有时 `doctor` 与失败诊断会报
  `JOB_FFMPEG_MISSING`，作品库视频缩略图保持播放图标占位。
- 模型权重：**不随安装包分发**，默认从 Hugging Face 取得并放在 `~/.tela/models`；权重继承
  MiniMax-H3 Community License，与引擎协议相互独立。

### 其他第三方组件

| 组件 | 协议 |
| --- | --- |
| FastAPI / uvicorn / httpx / pywebview | 各自的 MIT / BSD 类协议 |
| React、TypeScript、Vite、Tailwind CSS v4、Radix Primitives、TanStack Query、Zustand、lucide-react | 各自的 MIT 协议 |
| Microsoft Edge WebView2 Runtime | Microsoft Edge WebView2 Runtime 许可条款 |
| llama.cpp | MIT（按需下载，未内置） |
| audio.cpp | Apache 2.0（按需下载，未内置；音频模型另行放置，未随应用分发） |
| FFmpeg | LGPL 2.1+ 核心 / GPL 构建（按需下载，未内置） |
| h3-prompt-writing 技能文本 | 随应用分发，来源见 `resources/skills/h3-prompt-writing/SOURCE.md` |

安装器会把上述组件的归属说明附在许可页末尾（`installer\LICENSE.txt`）。

## 版本记录

当前 `0.19.0`（2026-12-26）。最近几个版本的要点：

- **0.19.0** —— 新增 Ideogram 4.6 图像模式（`ideogram`：0 张参考图 = 文生图、1–3 张图片参考 =
  编辑，单帧 PNG，`snapback` / `followRefSize`，`euler` / 12 步 / CFG 1.0，`quant.dit` 仅
  `int8` / `bf16`）；模型扫描、doctor 与能力探测识别 `ideogram4` 家族；规则 36（`V36_*`）与
  Ideogram 专用命令白名单；推荐引擎基线升到 tela 0.6.1（`ideogram` 从 0.5.21 起可用），
  0.6.1 起 H3 故事板 `--shots` 上限 64 镜、模型根固定名问题降为 warn 并提示 `COMFYUI_MODELS` /
  Hugging Face 缓存回退；资产页新增 gated 权重手动下载指引；Ideogram 任务隐藏引擎尚不支持
  逐采样图预览的「采样预览」卡。未在真实 tela 0.6.1 与 Ideogram 权重上做真机验收。
- **0.18.2** —— 侧栏「设置」下方新增「使用教程」（`#/tutorials`）：按 `resources/tutorials/manifest.json`
  的顺序展示 8 集视频教程二维码，点击放大扫码，或用系统浏览器打开抖音链接；二维码通过需要登录的
  `GET /api/tutorials/{id}/qr` 提供，源文件随安装包分发。分镜生成期间切换页面不再丢失任务
  （MV 步骤/输入/草稿与生成状态迁入全局 store），切回「MV 制作」仍能看到进行中的生成，完成后直接
  进入分镜预览。
- **0.18.1** —— 工作台与故事板的 checkpoint / LoRA 改用共享选择弹窗：文件夹分类、按文件名自动标签
  （精度 / 用途 / 步数 / 加速）、搜索、来源筛选、排序与收藏（后端 `config/model-prefs.json` 持久化）；
  checkpoint 选中后仍自动对齐 `quant.dit`，旧草稿缺失值仍以「旧值，请重选」保留；修复故事板全局素材行
  操作按钮在侧栏内被裁切；任务队列与作品库支持批量删除（队列只删记录、作品库只移除索引，
  磁盘产物均保留）；作品库无内置预览类型改为系统保存框「导出」，音频预览支持应用内「播放」。
- **0.18.0** —— 支持 Turing（`sm_75`）并提示自编译引擎：官方包不含 75 内核，`sm_75` 禁用一键
  安装/更新、保留导入 zip；`no kernel image` 独立诊断；`sm_75` 的 `w4a4` / `int4` 解码与旧引擎
  版本校验补齐。
- **0.13.2** —— 修复采样预览卡顿后停在静帧且无法恢复：取帧改单飞循环，预览端点读入内存返回，
  SSE / 轮询按 `seq` 单调合并。
- **0.13.1** —— 资产页新增 tela 官方 / MiniMax H3 基础模型网盘链接；所有 AI 优化增加中文 / English
  输出语言与默认值；本地 llama.cpp 支持 mmproj 选择；加固本地模型中文提示词的格式归一化与重试。
- **0.13.0** —— 局部重绘 / FaceFix：`#/tools/inpaint` 整页、`app/inpaint.py`、规则 `V34`、
  `POST /api/inpaint/mask`；`inpaint` 退出工作台模式选择器。
- **0.12.x** —— SelfLift 潜空间放大（`V33`）；TAEH3 实时预览（ANSI / Kitty、可下载解码器、
  缺解码器回退线性）；未剪枝 Comfy-Org 检查点直接加载；`--dub` 配音规范与配音页 AI 优化。
- **0.11.0** —— 受管引擎升级到 tela 0.5.22，补齐故事板串接、`:prompt`、RenderSpec 复现 / 回放、
  `--guidance` / `--slg` / `--dial`、`--extend` 与 `--dub`。
- **0.10.x** —— 提示词库 C07、RefMod F05、任务详情采样预览、素材槽「从作品库选」、提示词助手素材理解。

更早的版本见 [`docs/releases/`](docs/releases/)；逐条交付记录与历史验证日志见
[`docs/history.md`](docs/history.md)。已发布包与资产校验值以
[GitHub Releases](https://github.com/mailzwj/TelaDesktop/releases) 为准。

## 共建邀请

Tela Desktop 是一个仍在快速成型的个人项目，欢迎任何人参与——无论你写代码、做设计、写文档，还是
只是把用得不顺手的地方讲清楚。

### 特别欢迎的方向

- **不支持硬件的验证**：阻断逻辑已经写好并有自动化测试（`sm_80` 上下文下启动阻断、引擎安装返回
  `ENGINE_GPU_UNSUPPORTED`、显存预估降级为 `block`），但开发者手上只有 RTX 5090。A100 / H100 等
  未验证机型的真实表现需要有人帮忙跑一遍，尤其是「真实硬件上不会冒出裸 CUDA 报错」这一条目前
  只有应用层入队校验兜底。`sm_75` 已纳入支持，但官方包不含 75 内核，需要自编译引擎（导入 zip）；
  RTX 20 / GTX 16 的真实运行结果同样欢迎反馈。
- **下载中心的边界**：已支持清单驱动下载、整文件断点续传、镜像切换与校验。多连接分段下载、限速与
  剩余时间**已明确不做**；欢迎用真实的大文件验证极端网络下的续传。
- **本地 LLM 提示词助手**：集成 llama.cpp 做提示词优化 / 扩写，与渲染任务互斥（渲染前卸载本地
  模型，`LLM_RENDER_BUSY`）。真实模型下的显存边界与生成质量仍需更多样本。
- **专业工具页**：故事板、提示词助手、RefMod、配音与局部重绘 / FaceFix 都已交付；画刷绘制与逐帧
  视频遮罩仍未做，量化向导按平台化排期。
- **真实引擎下的边界情况**：不同驱动版本、长视频、超大分辨率、显存不足的失败路径。

### 怎么参与

- 发现 bug 或有想法：开 [Issue](https://github.com/mailzwj/TelaDesktop/issues)，尽量附上系统信息、
  `tela --version` 和复现步骤。诊断包（设置 → 诊断）会把 `token` / `secret` / `password` /
  `apikey` 这类键名替换成 `***`，但路径与日志原文仍会保留，分享前请自己扫一眼。
- 想改代码：先开 Issue 说一下方向，避免和正在进行的工作撞车；然后 Fork、在分支上改、提 Pull Request。
- 提交前请确认：
  - `python -m pytest -q` 全绿；
  - `cd web; pnpm exec tsc --noEmit` 通过；
  - 涉及后端 API 时，`docs/api.md` 与 `web/src/lib/api.ts`、`types.ts` 同步；
  - 没有把计划中的功能写成已实现。

仓库里的 [`AGENTS.md`](AGENTS.md) 记录了架构约定、必须保持的不变量（安全边界、引擎安装流水线、
进度不伪造等）和已知易踩坑点，动手前值得先读一遍。

### 关于 AI 辅助开发

本项目在开发过程中大量使用 AI 编码代理，`AGENTS.md` 就是为此写的。如果你也用 AI 工具参与，请让它
先读 `AGENTS.md`——里面的不变量都是踩过坑总结出来的，绕过去很容易引入回归。

## 赞助

一分也是爱！你的支持，是 TelaDesktop 下一个版本的开发基石。

![赞助](docs/sponsor.png)
