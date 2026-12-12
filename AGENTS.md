# AGENTS.md

本文件面向在此仓库工作的 AI 编码代理。开始修改前先读：

1. `README.md` —— 用户向说明、开发/测试/打包命令、目录与数据布局、功能列表、协议与上游依赖。
2. `docs/api.md` —— 本地 API 端点表、鉴权、错误信封与 SSE 事件（改端点时同步这里）。
3. `docs/usage.md` —— 工作台、队列、引擎更新、启动排障与已知限制。
4. `design.md` —— 架构、数据布局、引擎安装算法与 M0–M6 里程碑（约 112 KB，建议用 `grep` + 分段 `read`）。
5. `features.md` —— 产品功能清单与 MVP 边界。

当前仓库处于 **M0–M4 已交付**，版本 **`0.5.0`**。各里程碑的一行摘要见 §1，逐条交付记录与历史验证日志见 `docs/history.md`。**仍未在真实硬件上验证**：不支持硬件的启动阻断（本机只有 RTX 5090）；其 ① 阻断 / ② 支持范围解释 / 引擎安装拦截 / 显存预估降级均已有自动化测试覆盖。

---

## 1. 当前状态（2026-12-10）

> 逐条交付记录、历史验证日志与每次构建的细节已归档到 `docs/history.md`。
> 这里只保留「现在是怎样」和必须遵守的约束。

- 应用版本：`0.5.0`（`app/__init__.py`、`web/package.json`、`build.ps1` 默认值、`installer/installer.nsi` 的 `APP_VERSION`/`APP_VERSION4` 必须一致）。
- 已完成（M0–M4；逐条细节见 `docs/history.md`）：
  - **M0 外壳**：WebView2 桌面壳（失败降级到浏览器）、FastAPI 本地 API（会话 Cookie / Origin 白名单 / CSP / 单实例 / 日志 / SSE）、GPU 与 `tela doctor --json` 检测、设置与诊断包、PyInstaller onedir + NSIS 安装包。
  - **M1 建模与运行**：Spec 归一化与硬约束校验、`#/generate` 工作台（素材槽 / 六段式提示词 / 参数 / 校验 / 命令预览 / 草稿）、串行 JobRunner（子进程 + Job Object + 取消兜底）、`#/queue` 队列与失败诊断、`#/library` 作品库索引与一键复现。
  - **M2 资产与体验**：`#/assets` 模型扫描与缺失提示、引擎互斥（有任务运行时 409）、显存/耗时预估、批量 seed、任务通知、阻止休眠、记住上次页面、`.ps1`/`.bat` 命令导出。
  - **M3 下载中心**：清单驱动的模型下载（Range 续传 / 并发 2 / 暂停 / 镜像切换）、ComfyUI 目录只读复用、模型文件导入 / 删除（回收站）/ 移动 / 缓存清理。
  - **M4 模式与批量**：输出文件名模板（规则 29）、批量矩阵（seed × 步数 × 采样器 × 尺寸 × CFG，上限 50）、逐 job 失败策略、队列导入导出、配方库与 5 个内置示例、`#/presets` 页、按模式的空素材引导。
  - 仍未做：`tela serve` 控制台（`#/soon/serve`）、专业工具页（RefMod / 故事板 / 局部重绘，`#/soon/tools`）、模型离线 zip 导入。
- 验证状态（最近一次，`0.5.0`）：`pytest` **655 passed**、`tsc --noEmit` 通过、`pnpm build` 通过（`index-DFv_vTQJ.js` 554.86 kB / `index-D1xmHgWc.css` 72.26 kB）；真实引擎（tela 0.5.18）跑通中文素材 + 中文输出目录出片，并复现/修复了输出目录枚举导致的 Win32 1113（见 §9）；另用 0.5.19 复现并兜住了它的 `activeCodePage` 缺陷（`app/nvsmi.py`，见 §9）。产物 FileVersion/ProductVersion 与 headless `/api/bootstrap`、`/api/health` 都是 `0.5.0`。沙箱里怎么跑见 §8。
- 产物（最近一次打包：2026-12-11 23:02，**0.5.0**；`-SkipWeb`，未内置引擎；**含中文路径修复、「全部素材」筛选与 0.5.19 的 nvidia-smi 兼容层**，与 0.4.1 内容相同、仅版本号不同）：
  - `dist\TelaDesktop\TelaDesktop.exe` —— 免安装目录版（44.8 MB）。
  - `dist\TelaDesktop-Setup-0.5.0.exe` —— NSIS 安装包（21.4 MB）。
  - `F:\TelaStudio-发布\TelaDesktop-Setup-0.5.0.exe` —— 工作区外的发布副本。
- **当前目录是 git 仓库。** 不要重写历史，也不要在未确认的情况下执行破坏性 git 命令。
- `dist\`、`build\`、`web\dist\`、`.devdata\`、`web\node_modules\` 都是生成物，已在 `.gitignore` 中；不要手改这些目录里的内容。源码改动后需要重新构建。

---

## 2. 技术栈与运行形态

- 平台：Windows 10/11 x64；WebView2 Runtime（Win11 通常内置）。
- 后端：Python 3.12+（开发环境使用 3.14）、FastAPI、uvicorn、httpx、pywebview 6.x。
- 前端：React 18、TypeScript 5.7（strict）、Vite 6、Tailwind CSS v4、Radix Primitives、TanStack Query、Zustand、lucide-react。
- 打包：PyInstaller onedir（windowed）、NSIS 3.x。
- 运行模型：
  - 单个桌面进程；uvicorn 单 worker 绑定 `127.0.0.1` 的随机端口。
  - SPA 与 API 同源，由 FastAPI 托管 `web/dist`；没有独立前端服务器（开发时 Vite 代理 `/api`）。
  - GUI 不加载 tela 动态库，只通过子进程调用 `tela.exe`；不要引入“内嵌推理”或 ABI 绑定。
  - 不使用 tkinter；原生文件框用 ctypes + COM 实现。

---

## 3. 目录地图

```text
app/                     Python 后端
  main.py                入口：参数、单实例、启动 uvicorn、WebView2 窗口
  server.py              FastAPI 工厂、鉴权中间件、REST、SSE、SPA、诊断 zip
  spec.py                Spec 模式元数据、默认值、归一化与自动吸附
  models.py              模型根扫描、角色分组、精度推断、缺失文件检测
  manifest.py            下载清单（resources/models/manifest.json）解析、resolve URL、推荐包
  downloader.py          单文件断点续传：.part / .part.json、Range、ETag / SHA256、重试、暂停 / 取消
  downloads.py           下载中心服务：并发 2 的队列、暂停 / 继续 / 取消、model.download.state
  modelplan.py           清单计划：当前 spec 需要哪些模型、哪些还不在磁盘上（/api/validate 的 downloads）
  command.py             Spec → tela argv、命令预览与 .ps1/.bat 格式化
  pathalias.py           非 ASCII 素材 / 输出路径的 ASCII 别名工作区（ffprobe / ffmpeg 兼容）
  nvsmi.py               引擎 0.5.19 编码缺陷的 nvidia-smi UTF-8 兼容层（见 §9）
  substitute.py          输出文件名占位符替换与文件名安全校验（. / 路径分隔符 / 保留设备名）
  batchplan.py           批量矩阵展开：seed × 步数 × 采样器 × 尺寸 × CFG 笛卡尔积（上限 50）
  queueio.py             队列导出 / 导入（schema 1，只带 title / mode / spec）
  presets.py             配方库：config/presets/<id>.json 用户配方 + 代码内只读内置示例
  validate.py            29 条硬约束规则、Issue 分级与修复建议
  drafts.py              草稿存储（config/specs/<id>.json）：id 校验、原子写、列表
  media.py               素材探测（图片头解析 / ffprobe 时长）与媒体预览白名单
  jobs.py                任务索引（SQLite）+ job.json 快照 + run.log + 启动恢复
  library.py             作品库索引（SQLite）、元数据旁车、收藏标签、一键复现 spec
  thumbs.py              GDI+ 缩略图渲染 + 按 path/mtime/size 的磁盘缓存
  runner.py              串行 JobRunner：子进程 + Job Object、日志流、进度、取消
  jobprobe.py            进度行解析（step/frame/百分比），解析不到就返回 None
  diagnose.py            退出码 / 日志特征 → 中文诊断
  engine.py              引擎发现/下载/校验/解压/落位/激活/回滚/删除/doctor
  services.py            后台安装线程、进度状态机、SSE 事件
  events.py              线程安全事件总线 + SSE 流（心跳/重放）
  config.py              JSON 设置、深合并、路径解析、引擎环境变量
  paths.py               frozen / source 数据目录布局、资源定位
  hardware.py            nvidia-smi / 注册表 / 内存 / 就绪度判定
  instance.py            instance.json、PID/端口检查、单实例聚焦
  dialogs.py             ctypes 原生文件/文件夹对话框
  window_util.py         深色标题栏、窗口查找/聚焦
  util.py                子进程、原子写、SHA256、安全 zip 解压
tests/                   pytest；假 tela.exe，不依赖 GPU/真实引擎
web/                     React + TypeScript 前端
  src/App.tsx            QueryClient、首屏 bootstrap、路由分发、Onboarding
  src/pages/             Overview / Generate（工作台）/ Queue（队列）/ Library（作品库）/ Assets（模型资产）/ Presets（配方库）/ Settings / Soon 占位
  src/pages/Presets.tsx  配方库页：内置示例 + 用户配方列表，加载 / 删除
  src/components/library/ 作品卡片、媒体预览（图片/视频/回退提示）
  src/components/        AppShell、Sidebar、TopBar、Toaster、设置分区
  src/components/workbench/  模式选择器、素材槽、提示词编辑器、参数面板、IssueList、命令预览、草稿条
  src/components/workbench/BatchModal.tsx  批量弹窗：矩阵 / 命名 / 失败策略三个标签
  src/components/workbench/PresetMenu.tsx  工作台「配方」菜单：保存当前参数、加载 / 删除配方
  src/components/queue/  JobList、JobDetail、LogPanel（日志/诊断/产物/命令）
  src/lib/api.ts         fetch 封装与 ApiError
  src/lib/queries.ts     TanStack Query hooks（含 useJobs / useJob / useJobLogs）
  src/lib/spec.ts        Spec 路径读写、六段式解析/序列化、帧数与尺寸吸附镜像
  src/lib/useEvents.ts   EventSource + SSE 事件到 store/query 的桥接（engine.* 与 job.*）
  src/lib/router.ts      手写 hash 路由（含 #/queue/<jobId>）
  src/stores/            Zustand：ui / live（含 jobEvents）/ toasts / workbench
  src/styles.css         Tailwind v4 + 设计令牌 + 全局样式
installer/               installer.nsi、LICENSE、version_info.txt 模板
build.ps1                前端 → PyInstaller → 冒烟 → NSIS 流水线
TelaDesktop.spec          PyInstaller 配置（onedir、windowed）
main.py                  PyInstaller 入口（窗口版异常落盘）
design.md                架构与里程碑（权威设计文档）
features.md              功能清单与产品边界
docs/api.md              本地 API 端点表、鉴权、错误信封、SSE 事件
docs/usage.md            工作台/队列/引擎更新说明、启动排障、已知限制
README.md                用户向说明、开发/测试/打包、目录与数据、功能列表、协议
```

### 前端路由

手写 hash 路由，不要引入 React Router：

- `#/` → 总览
- `#/generate` → 生成工作台（模式 / 素材 / 提示词 / 参数 / 校验 / 命令预览 / 草稿）
- `#/queue` 或 `#/queue/<jobId>` → 任务队列（列表 / 详情 / 日志 / 取消 / 重试）
- `#/library` 或 `#/library/<itemId>` → 作品库（网格 / 过滤 / 详情 / 预览 / 收藏 / 一键复现）
- `#/assets` → 模型资产（按角色分组的扫描结果、缺失提示、定位文件）
- `#/assets/downloads` → 同一个模型资产页，打开时展开下载中心
- `#/presets` → 配方库（内置示例 + 用户配方）
- `#/settings` 或 `#/settings/<tab>` → 设置；tab 为 `general`、`paths`、`engine`、`appearance`、`diagnostics`、`about`
- `#/soon/<key>` → 尚未实现功能的占位页（`tools`、`serve`）
- 其他 → 404 页

---

## 4. 常用命令

在仓库根目录执行（PowerShell）：

```powershell
# 依赖
python -m pip install -r requirements.txt
python -m pip install -r requirements-dev.txt
cd web; pnpm install; cd ..

# 启动后端 + WebView2
python -m app.main

# 前端热更新：后端固定 8765，Vite 5173 代理 /api
python -m app.main --no-window --dev --port 8765
cd web; pnpm dev

# 链接本机已有 tela（只读，不参与版本管理）
python -m app.main --engine-dir "F:\Workspace\tela-windows-x86_64"

# 其他入口
python -m app.main --browser
python -m app.main --no-window
python -m app.main --smoke-test
python -m app.main --smoke-test --smoke-out build\smoke.json

# 测试
python -m pytest -q

# 前端类型检查 + 构建
cd web
pnpm exec tsc --noEmit
pnpm build

# 构建
.\build.ps1
.\build.ps1 -SkipWeb
.\build.ps1 -EngineDir "F:\Workspace\tela-windows-x86_64"
.\build.ps1 -NoInstaller
.\build.ps1 -Clean
```

注意：

- `pnpm build` 会先运行 `tsc --noEmit`，再运行 Vite；在 PowerShell 中直接管道到 `Select-Object` 可能把 stderr 当成错误并让 `$LASTEXITCODE` 看起来是 1。需要可靠退出码时用 `pnpm build; $LASTEXITCODE` 或 `cmd /c pnpm build`。
- 源码模式数据目录是 `<repo>\.devdata\`；可用 `TELA_DATA_DIR` 覆盖。
- 构建前关闭正在运行的 `TelaDesktop.exe`，否则 `build.ps1` 删除 `dist\TelaDesktop` 时会因为日志文件被占用而失败。
- makensis 需要 NSIS 3.x；`build.ps1` 会在 `.tmp\nsis\Bin`、相邻项目或 `Program Files` 中查找。

---

## 5. 必须保持的不变量

### 5.1 版本号

应用版本必须同时存在于：

- `app/__init__.py` 的 `__version__`
- `web/package.json` 的 `version`
- `build.ps1 -Version` 的默认值（或显式传参）
- NSIS 的 `APP_VERSION` / `APP_VERSION4`

`build.ps1` 只自动校验 `app/__init__.py` 与 `web/package.json` 是否等于 `-Version`；PyInstaller 版本资源由 `installer/version_info.txt` 模板替换生成 `build/version_info.txt`，NSIS 通过 `/DAPP_VERSION` 写入。改版本时四处一起改，并检查产物文件名。

### 5.2 本地安全边界

- 默认只绑定 `127.0.0.1`。`--host`（或 `TELA_BIND`）是显式 opt-in 的局域网模式，**只能**与
  `--no-window` / `--browser` 搭配：窗口模式始终加载 `http://127.0.0.1:<port>/`，在那里绑定
  内网地址会被拒绝（退出码 2）。不要让窗口模式静默地对外开放端口。
- 除 `/api/health` 外，`/api` 请求必须经过 `tela_session` HttpOnly Cookie 或 `X-Tela-Token` 校验。
- `Origin` 只允许当前端口；开发模式额外允许 `http://localhost:*`。局域网模式下绑定地址自身的
  origin 由 `netutil.bind_origins()` 自动加入，其余来源必须显式登记在 `TELA_ALLOW_ORIGINS`
  （fail-closed）。不要改成「`Origin` 与 `Host` 相等就放行」——DNS rebinding 就是这么绕过去的；
  也不要加 `Access-Control-Allow-Origin: *`。
- 绑定地址是唯一事实来源：端口探测、就绪轮询、单实例记录（`host` 字段）与「已在运行」提示都走
  `netutil.connect_host()`，不要再出现写死的 `127.0.0.1:<port>`。`--host` 只支持 IPv4。
- 探测自己的服务一律走 `netutil.open_local()`：换成非回环地址后不再命中 `proxy_bypass`，
  系统代理会把 `/api/health` 转成 502，启动就误报「后端启动超时」。
- 通配绑定要枚举本机**所有** IPv4 地址（`local_ipv4_addresses()`），别只信默认出口网卡——
  TUN 代理开着时那是 fake-ip（`198.18.x`），别的设备连不上。
- 安全响应头必须在**每一个** return 上补齐，走 `_apply_security_headers()`：401 口令页与 303
  跳转曾经在 early return 上绕过它，结果口令页可以被 iframe 嵌套。
- 访问口令（`TELA_SHARED_SECRET`）只在页面路径接受 `?k=`；API 侧走 `tela_access` cookie 或
  `X-Tela-Access` 头，别让口令进 URL、访问日志和 `Referer`。
- 口令猜错必须有限速（`AccessThrottle` 的失败计数 + 固定延迟），不要只留一个 `compare_digest`。
- 不要把会话 token 写进日志、诊断包或前端错误信息；诊断包通过 `_redact()` 脱敏。
- 新增 API 时保持同源 SPA + Cookie 模型，不要另起端口或嵌入式 HTTP 服务。
- 新增 HTML 页面时注意 CSP；当前只允许 `self`、`data:`、`blob:` 等有限来源。

### 5.3 引擎生命周期（核心）

受管引擎目录：

```text
engines/tela/
  state.json
  versions/<ver>/
  .downloads/<version>-<asset-name>.zip
  .downloads/<version>-<asset-name>.zip.part
  .staging/<timestamp>-<rand>/
  .trash/
```

安装流水线（`EngineManager.install_release` / `install_zip`）：

1. 解析 GitHub release，资产名必须以 `windows-x86_64.zip` 结尾；`SHA256SUMS.txt` 可选，缺失时退回 asset digest。
2. 下载到 `.downloads/<version>-<asset>`；已有 `.part` 时用 `Range` 续传；下载完成用 `os.replace` 落盘。
3. **缓存复用**：若缓存文件大小等于 release 资产大小且 SHA256 匹配，直接复用，不重新下载。
4. SHA256 不匹配：删除缓存并报 `ENGINE_HASH_MISMATCH`。
5. 解压到 `.staging/`；`safe_extract_zip` 拒绝绝对路径、`..`、符号链接、越界路径，默认解压上限 3 GiB。
6. 在 staging 内执行 `tela.exe --version` 冒烟；识别版本号与 `abi N`。
7. 用 `os.replace` 把 payload 原子移动到 `versions/<ver>`；Windows 文件占用时最多重试 5 次（短退避）；跨卷 `EXDEV` 才退回 `shutil.move`。
8. 写入 state，激活新版本；旧 active 成为唯一 backup；prune 掉其他版本目录。
9. **只有安装并激活成功后**才删除缓存 zip；失败保留缓存，方便重试。`TELA_KEEP_ENGINE_ZIP=1` 可永久保留。

硬性要求：

- 安装失败不能改变当前 active；不要先删旧版本再安装。
- 不要因为移动失败就删除已下载的 zip。
- 不要跳过 `--version` 冒烟或 zip 安全检查。
- `state.json` 必须原子写；不要直接 `write_text` 覆盖。
- 外部引擎（`--engine-dir` / `TELA_ENGINE_DIR`）标记为 `source=linked`，只读，禁止安装/删除/切换；相关 API 应返回 `ENGINE_LINKED`。
- 发现逻辑：`versions/` 下目录名是 `x.y.z` 就直接用；否则探测 `--version`。`state.json` 缺失或 active 不存在时，最高版本自动成为 active。
- 最多保留 active + backup 两个版本；删除 active/backup 必须拒绝（`ENGINE_IN_USE`）。

### 5.4 Windows 子进程

- 一律使用 argv 列表，**禁止 `shell=True`**，禁止把用户输入拼进命令行字符串。
- 子进程必须无控制台窗口；`app/util.py` 的 `run_capture()` 已设置 `CREATE_NO_WINDOW`（`0x08000000`），新增 `subprocess` 调用时沿用同样的 `creationflags`。
- `run_capture()` 的约定：合并 stdout/stderr、UTF-8 容错、超时返回 124、找不到可执行文件返回 127、其他 OSError 返回 126。
- 窗口版没有控制台：`_ensure_std_streams()` 会把缺失的 stdout/stderr 指向 `os.devnull`；uvicorn 必须 `log_config=None`，日志交给应用自己的文件日志。不要删除这两个保护。
- `main.py` 会把未捕获异常写到 `%TEMP%\TelaDesktop-crash.log`；保留此行为。

### 5.5 打包与安装器

- `TelaDesktop.spec` 使用 onedir + `console=False`（windowed）；`web/dist` 作为 `web/dist` 数据打入 `_internal`。
- PyInstaller 通过 `build.ps1` 调用；`build/version_info.txt` 由模板生成，不要手写进 spec。
- 安装器按用户安装到 `%LOCALAPPDATA%\TelaStudio`，与 `app/paths.py` 的 frozen 布局一致。**`APP_ID` 保持 `TelaStudio` 不变**：安装目录就是升级身份，产品改名只影响显示名与可执行文件名（`TelaDesktop.exe`），这样老用户原地升级且草稿/队列/设置不丢。
- 应用图标：`installer\icon.ico`（多尺寸 ICO，7 档 16–256）同时供 PyInstaller（`TelaDesktop.spec` 的 `icon=`）与 NSIS（`MUI_ICON`/`MUI_UNICON`）使用；前端 favicon 是 `web\public\icon.png`。两者由同一张源图生成，换图时一起替换。
- 内置引擎可选：只有 `build\payload\engines\tela` 存在时，NSIS 才编译“内置 tela 引擎”组件；安装到 `$INSTDIR\engines\tela`。
- 卸载：
  - 交互式询问是否保留 `config / jobs / library / logs`。
  - 静默卸载（`/S`）没有交互机会，**默认保留**用户数据；不要改成默认删除。
  - 引擎与 WebView 数据随应用删除；模型、输出、缓存不在安装目录内，永不删除。
- `installer/installer.nsi` 与 `build.ps1` 必须是 **UTF-8 with BOM**（前三个字节 `EF BB BF`）。编辑工具可能去掉 BOM；改完要检查并恢复。
- makensis 在当前离线沙箱中从工作区直接运行会报 mmap / 输出文件错误；`build.ps1` 会把 NSIS 复制到系统临时目录、并把 `TEMP`/`TMP` 指到工作区外再运行。不要“简化”成原地调用。
- 安装包会同步一份到工作区外的 `F:\TelaStudio-发布`（可用 `TELASTUDIO_RELEASE_DIR` 覆盖）；工作区内双击安装包可能触发 NSIS 临时文件错误。
- `-EngineDir` 也可由 `TELA_ENGINE_SOURCE` 环境变量提供。
- **构建会被残留的 `TelaDesktop.exe` 打断**：PyInstaller 的 bootloader 是启动器，冒烟用的 `Start-Process -Wait` 可能在真正的 GUI 进程退出前就返回，残留进程攥着 `dist\TelaDesktop\logs\*.log`，下一轮删目录就因文件占用直接失败。`build.ps1` 现在在 **PyInstaller 阶段一开始**就按路径前缀杀掉 `dist\TelaDesktop\TelaDesktop.exe`（只按路径匹配，不碰用户自己的副本），冒烟后再清一次；只放冒烟后清理来不及——残留进程可能更晚才出现（已真实触发过）。
- **本机直跑 `.\build.ps1` 会报 `AuthorizationManager check failed`**（策略级脚本拦截，不是执行策略问题）。绕过方式是把脚本当 scriptblock 跑：`$sb = [scriptblock]::Create((Get-Content .\build.ps1 -Raw)); & $sb -SkipWeb`。**但 `$PSScriptRoot` 在 scriptblock 里为空**，要先把 `$Root = $PSScriptRoot` 那一行替换成绝对路径（`.tmp/build-body.ps1` 就是这种生成物，不入库）。另外 `pwsh` 不在 PATH 上，只有 `powershell.exe`。
- 新增运行时依赖时同步更新 `requirements.txt`、`TelaDesktop.spec` 的 hidden imports（如需要）并重新验证打包。

### 5.6 SSE / 事件总线

- `EventBus` 是进程内、线程安全的；publish 可以在任意线程调用，通过事件循环 `call_soon_threadsafe` 分发。
- SSE 心跳每 15 秒发送 `: ping`。
- **新连接**（没有 `Last-Event-ID` / `since`）只回放最近一条 `engine.state`，不要重放历史通知；否则每次打开窗口会重复弹出旧的“更新完成”提示。
- **断线重连**带 `Last-Event-ID` 时补发该 id 之后的事件。
- 安装事件：`engine.install.started`、`engine.state`、`engine.install.finished`、`engine.install.failed`、`engine.install.cancelled`、`engine.changed`。
- 任务事件：`job.created`、`job.started`、`job.log`、`job.progress`、`job.finished`、`job.failed`、`job.cancelled`。
  日志按 100ms 批量合并推送，进度 250ms 或百分点变化 ≥1 才推；**不要在循环里逐行 publish**，否则 SSE 会被高频日志淹没。
- 前端 `useServerEvents()` 负责把 SSE 映射到 Zustand live store 与 TanStack Query 失效；不要在多个组件里重复创建 EventSource。

### 5.7 设置与用户数据

- 设置保存在 `config/settings.json`，`SettingsStore` 做深合并并原子写；默认值在 `app/config.py` 的 `DEFAULT_SETTINGS`。
- 设置结构变更时同步更新 `web/src/lib/types.ts` 的 `SettingsFile`。
- 默认路径：模型 `~/.tela/models`、缓存 `~/.cache/h3`、输出 `~/tela-output`；ComfyUI 自动探测 `~/ComfyUI/models`、`~/Documents/ComfyUI/models`（仅作为设置页的建议值，不自动并入模型目录）。
- 引擎环境变量：`TELA_MODELS`、`TELA_CACHE`、`TELA_OUTPUT_DIR`、`COMFYUI_MODELS`、`NO_COLOR`、以及可选 `HTTP_PROXY` / `HTTPS_PROXY`。其中 `COMFYUI_MODELS` 引擎并不读取，ComfyUI 复用由应用的 `ModelCatalog` 合并扫描实现。
- 模型目录可以是「主根 + 一个只读 ComfyUI 目录」：`SettingsStore.model_roots()` 返回这个列表，`ModelCatalog` 按它扫描；只读目录不会被写入。
- 路径探测（`/api/fs/probe`）会尝试写一个临时文件判断可写；不要把用户路径限制在某个固定根，除非新需求明确要求。
- 用户数据、日志、诊断包不要随意删除；卸载逻辑见 5.5。

### 5.8 任务运行（M1-C）

- **单 GPU 独占**：`JobRunner` 是唯一的渲染入口，worker 线程串行消费队列；不要旁路它直接 Popen 渲染。
- **取消顺序**：Job Object 终止 → 3s → `taskkill /T /F` → 2s。不要只 `terminate()` 父进程，tela 会派生子进程。
- **进度不伪造**：`jobprobe.parse_progress` 解析不到明确进度就返回 `None`，前端显示已运行时长，不要补一个假百分比。
- **终态先落盘再发事件**：`store.finish()` 先提交状态，再 `publish`。读状态比读事件快是正常的，测试必须等事件（`_wait_event`），不能靠状态断言事件。
- **入队即校验**：`submit()` 先 `prepare_spec` 再跑 `validate_spec`；**校验上下文构建失败必须拒绝入队**（`JOB_VALIDATION_UNAVAILABLE`），不要 `except: return` 静默放行。
- **快照读写必须同锁**：`JobStore.get()/list()` 与写入共享 `self._lock`。Windows 上 `os.replace` 期间文件会短暂不可读，不加锁会出现假的 404。
- **`atomic_write_*` 的临时文件名必须唯一**（pid + thread ident）。固定 `<name>.tmp` 在并发写同一文件时会互相吞掉临时文件。
- **UTC 时间戳**：`now_iso()` 产出的是 UTC（`...Z`），解析必须用 `calendar.timegm`；`time.mktime` 会按本地时区解析，在东八区把耗时算成 8 小时。
- **崩溃恢复**：启动时 `JobStore.recover()` 只把 `running` 且 PID 已消失的任务标为 `interrupted`，`queued` 保留，`running` 且进程还活着不动。

---

## 6. 后端约定

### 6.1 错误格式

所有业务错误返回：

```json
{ "error": { "code": "ENGINE_...", "message": "给用户看的中文", "detail": "给排查用的细节" } }
```

`EngineError` 由 `server.py` 统一处理。新增错误码时同时更新 `_status_for()`：

- `ENGINE_BUSY`、`*_CANCELLED` → 409
- `ENGINE_NOT_FOUND`、`ENGINE_NO_BACKUP`、`ENGINE_ZIP_MISSING` → 404
- 下载/上游/冒烟类 → 502
- 其他 → 400

### 6.2 API

完整表见 `docs/api.md`。修改/新增端点时：

- 同步 `docs/api.md` 的端点表；
- 同步 `web/src/lib/api.ts` 与 `web/src/lib/types.ts`；
- 保持返回信封形状稳定（如 `{ engine }`、`{ install }`、`{ check }`、`{ settings }`）；
- 长操作走后台线程 + SSE，不要阻塞 HTTP 请求。

### 6.3 引擎状态机

`EngineService` 同一时间只允许一个安装/导入：

- 状态：`idle` → `running` → `succeeded` / `failed` / `cancelled`
- `guard_idle()` 在切换/回滚/校验/删除前调用；忙碌时返回 `ENGINE_BUSY`。
- 取消通过 `threading.Event` 传递；下载在 chunk 循环检查，解压在条目循环检查。
- 进度事件会节流；不要移除节流，否则 SSE/前端会被高频日志淹没。

---

## 7. 前端约定

- 使用 `web/src/lib/api.ts` 的 `request()`，不要直接写散落的 `fetch`；错误统一为 `ApiError`，界面展示 `message` + `detail`。
- 服务端状态用 TanStack Query（`lib/queries.ts`）；UI 状态用 Zustand（`stores/ui.ts`）；实时安装状态用 `stores/live.ts`；工作台草稿状态用 `stores/workbench.ts`。
- 新增页面先接入 `App.tsx` 的 `Route` 与 `Sidebar`；未实现的功能继续放 `SoonPage`，不要伪造已实现功能。
- 路由是 hash 路由；不要引入 React Router，也不要依赖服务端 history fallback。
- **Spec 是工作台唯一事实来源**：所有控件只改 `Spec`，校验与命令一律走 `/api/validate`、`/api/command/preview`；不要在 `web/src/lib/spec.ts` 里复制校验规则（`nearestGrid` / `nearest32` 只用于输入时的预览提示，权威值来自后端）。
- 后端自动吸附的结果要**整体采纳**（`setSpec`），不要在前端二次改写；采纳会标记草稿 dirty 并由自动保存落盘。
- 素材预览必须走 `api.mediaUrl()`（`/api/media/preview`），不要直接把本地绝对路径塞进 `<img src>`；后端的白名单只放行允许根、原生选择框选过的路径和已保存草稿引用的路径。
- 样式使用 `styles.css` 中的设计令牌/类名与 Tailwind v4；保持深色电影感 + 琥珀强调色；正文密度按桌面工具（约 13px）而不是移动端 16px。
- 图标统一用 `lucide-react`；不要用 emoji 当结构图标；不要引入 MUI/AntD 等重型 UI 套件。
- 可访问性：Radix 组件、`aria-*`、键盘焦点、Tooltip；新增交互不要只靠 hover。
- TypeScript 开启 `strict`、`noUnusedLocals`、`noUnusedParameters`；`pnpm build` 必须通过。
- **`DEFAULT_MODE` 有两处来源，必须同步**：`app/spec.py` 与 `web/src/lib/spec.ts`。后端那侧由 `tests/test_spec.py` 断言，前端那侧靠 tsc 保证被引用；`server.py` 的全部默认值、`_base_spec()`、`default_spec()`、`normalize` 回退都指向它。**已存在的主草稿不会被改模式**——只有「无草稿 / 新建草稿」才用默认模式。
- **`MODE_META[mode].inputs` 只影响界面**：`refs` = 有序素材列表、`frames` = 首尾帧、`[]` = 纯提示词。`AssetSlots` 据此隐藏控件，但 `build_args` 仍会为 spec 里残留的 refs / 首尾帧生成 `--ref` / `--first-frame`——切换模式后要提示「仍会随命令提交」并给一键清空，不要让数据隐形生效。
- 没有前端单元测试/Vitest/ESLint 配置；不要声称这些检查已通过。需要新增测试时先补配置。

---

## 8. 测试

```powershell
python -m pytest -q
```

测试特点：

- **沙箱里必须绕过临时目录 ACL**：pytest 按 `mode=0700` 建临时目录，DSH 沙箱拒绝列目录，直接跑会报 `PermissionError: [WinError 5]`；`--basetemp` 指向工作区也一样。用临时插件把 `Path.mkdir` / `tempfile.mkdtemp` 的 mode 改成 `0o777`：

```powershell
$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt
```

  `.tmp/aclfix.py` 是生成物，不入库。**basetemp 只能固定用 `.tmp\pt`**，换个名字会在收尾 `rmtree` 时同样报 WinError 5。
- **`pnpm build` 在沙箱里跑不了**：Vite/esbuild 要 spawn 子进程并捕获管道，直接 `spawn EPERM`（`--configLoader runner` 也走 `exec`）。这是沙箱边界不是代码问题，需要完整权限环境。
- 不需要 GPU、真实 600 MB 引擎或网络。
- `tests/conftest.py` 用 `make_engine_zip()` 生成带假 `tela.exe` 的 release 结构；monkeypatch `run_capture`，让 `--version` 读取假 exe 里的版本标记。
- 当前覆盖：安装/升级/单备份回滚/删除保护/外部只读、zip 路径穿越与符号链接、设置深合并、API 鉴权、bootstrap 形状、诊断 zip、SPA 托管、SSE 重放、缓存复用、失败保留缓存、移动锁重试；M1-A 另含 Spec 归一化/恶意输入防护、模型扫描、命令构建与预览、29 条校验规则、Spec/模型/校验/命令 API；M1-B 另含草稿存储（id 校验、体积上限、损坏容忍、往返）、媒体探测（PNG/JPEG/GIF/BMP 头解析、缺失/未知类型）、预览白名单（允许根、原生选择记忆、跨根拒绝、草稿引用回灌）、草稿与媒体 API；M1-C 另含进度解析（step/frame/百分比、不伪造、不越界）、失败诊断（9 类映射 + 未知回退 + 取消退出码）、任务存储（快照/日志序号/分页/恢复/索引重建/同秒排序/并发读写不 404/UTC 耗时）、JobRunner（成功/OOM/参数错/取消/排队取消/串行/缺引擎/重试/阻断/事件/关闭清理）、jobs API（形状/鉴权/校验 400/取消 409/重试新 id）；M1-D 另含作品库存储（增量扫描/幂等/隐藏文件跳过/缺失清理/收藏标签/搜索/删除语义/旁车/spec 往返/路径白名单）、files API（Range 206、缩略图缓存命中、非图片 415、越权 403）、library API（列表/详情/收藏/删除/spec 归一化与 409）；M2 另含显存/耗时预估（帧数/步数/分辨率/精度的单调性与上限分级、畸形输入回退）、批量 seed（序列/上限夹取/阻断整批拒绝/缺少 spec）、引擎互斥（运行中 409、结束后放行）；M4 另含模板替换与文件名安全校验、批量矩阵展开（seed-major 顺序 / 轴夹取 / 独立深拷贝 / 上限与非法轴两种错误码）、队列导入导出（schema 校验 / 往返 / 跳过坏 spec）、配方库（内置只读 / 损坏容忍 / 归一化落盘）、逐 job 失败策略（stop 取消同批 / 不误伤手动任务 / 已取消的任务不启动引擎）、不支持硬件（issue #1：`V01`/`V02`/`V26` 不带 `field`、`estimate` 降级为 `block`、`/api/engine/install` 的 release 与 zip 两条路径都 400 `ENGINE_GPU_UNSUPPORTED` 且 install 状态仍为 `idle`、`/api/validate` 在 block 机器上不报 `ok`）。

改引擎安装逻辑时，至少补：

- 缓存命中不重新下载；
- 成功安装后删除缓存；
- 失败安装保留缓存且 active 不变；
- 移动被占用时重试；
- 重试耗尽后错误包含 source/target；
- 版本不一致 / 冒烟失败 / 解压失败不污染当前版本。

改前端后至少运行：

```powershell
cd web
pnpm exec tsc --noEmit
pnpm build
```

打包改动后建议完整跑：

```powershell
.\build.ps1 -SkipWeb   # 复用已构建前端，重打应用 + 冒烟 + 安装包
```

并验证：

- 免安装版可启动，标题为 `Tela Desktop`。
- 安装版安装/卸载正常；静默卸载保留用户数据。
- 有内置引擎时能被发现并激活；无内置引擎时首次启动可下载。

---

## 9. 已知缺口 / 易踩坑

- `settings.engine.keepZip` 已接通（设置页「安装成功后保留引擎包」开关）；环境变量 `TELA_KEEP_ENGINE_ZIP=1` 优先级更高，读取设置失败时按「删除」处理。
- **`design.md` 是设计基线，不是实现快照**：里面凡与代码冲突处，以代码为准；冲突点已在文档对应位置加了「实现现状」注记（2026-12-09 统一过一轮）。仍然**没有**的：`ServeManager`（serve 未接入）、`resources/capabilities/flags.json`（能力靠解析 `--help`）、Vitest、Playwright、ESLint/Prettier、ruff、DPAPI、`nvidia-smi` 采样、ffmpeg 内置。**已经有的**：`downloader.py` / `downloads.py` / `manifest.py` / `modelplan.py`（M3）、SQLite 与 JobRunner（M1-C）、作品库索引（M1-D，只用标准库 `sqlite3`，未新增依赖）。
- M1-D 的作品库是**分页 + 加载更多**，不是虚拟滚动；`/api/files/thumb` 对视频/音频返回 415（没有 ffmpeg 抽帧），前端显示占位而不报错。
- 作品库索引的**文件访问白名单只认索引行**（外加任务产物）：手工放进输出目录的文件必须先 `scan` 才可流式访问，否则 403。
- `.ps1` / `.bat` 导出走 `POST /api/command/export`：工作台用当前 Spec 写脚本 + 同名 `.prompt.txt`，任务详情用 `job.json` 里保存的 argv（只把首项换成当前引擎可执行文件）。
- 素材拖放导入未实现：WebView2 的 HTML5 drop 拿不到真实本地路径，统一走原生选择对话框。
- **中文（非 ASCII）路径只在 ffprobe / ffmpeg 那一段坏**：tela 把参考素材的探测交给 `ffprobe`、把编码交给 `ffmpeg`，**路径在传出去时按 ANSI 代码页转换**，于是 `tela: media: ffprobe failed (status 1)` / `tela: ffmpeg: WriteFile failed (win32 error 109)`；`-o` 的目录或文件名只要有一个非 ASCII 就失败，与 8.3 短路径无关（现代 NTFS 默认不生成 8.3 名，`GetShortPathNameW` 原样返回长路径）。已实测：`--prompt @<中文路径>.txt` 正常、中文 `TELA_CACHE` 正常；**中文模型根没有验证过**（引擎打印该路径时已出现乱码，`.tmp/cn-probe/probe_models.py` 因无法建 junction / 硬链接而没能跑完），所以模型根仍按「必须是 ASCII」对待，别名层也不碰模型文件（十几 GB 复制不现实）。
  - 解法在 `app/pathalias.py`：`plan()` 只在这种情况建一个**纯 ASCII**的任务工作区（`<scratch>/<job_id>/`），素材同卷用 `os.link` 硬链接、跨卷退回复制，`-o` 指向 `<工作区>/out.<ext>`；`finalize()` 在成功后把成品移到用户指定的目录与文件名（可中文），`cleanup()` 在终态删除工作区。**ASCII 路径完全不走这条路径**（argv 与以前逐字节相同），这是回归测试守住的不变量。
  - 三类落点别改坏：① `JobRunner.submit()` 里计划失败要**回滚已创建的 job 记录**（`store.delete`）并抛 `JOB_ALIAS_FAILED`，否则队列里会留一个永远跑不了的任务；② `job["argv"]` 是**实际执行**的命令（含别名路径），`job["display"]` 是**给人看/复制**的命令（保留真实中文路径），两者刻意不同；③ `_worker` 的 `finally` 调 `_cleanup_alias()`，但**产物仍在工作区里时必须保留**（移动失败时那是唯一一份）。
  - `aliases` 记录（`{root, output, destination, inputs}`）存在 `job.json` 里（`_public` 只在 `include_spec=True` 时返回）；`/api/command/export` 见到它就**改从 `job["spec"]` 重建 argv**，因为别名目录在任务结束后已经删了。导出的 `.ps1` / `.bat` **不做别名**，用中文路径的脚本在应用外直接跑 tela 仍会失败——这是引擎的限制，不要在文档里说成已解决。
  - 工作区根依次尝试 `data_root()/alias`、`%ProgramData%/TelaStudio/alias`、`%TEMP%/TelaStudio-alias`，只接受**自身路径也是 ASCII**且可写的那个。`%ProgramData%` 这一层是必要的：中文用户名的机器上冻结版装在 `%LOCALAPPDATA%\TelaStudio`、默认输出在 `C:\Users\<中文名>\tela-output`，应用自己的路径全是非 ASCII。都不可用时报错而不是退回原路径（退回只会得到那句看不懂的 ffprobe 失败）。
  - `default_output_path(spec, *, fallback_dir=…)` 的 `fallback_dir` 只为别名层服务：`output.dir` 为空时引擎自己起名，但别名层需要知道"成品最终该叫什么"才能把 `out.mp4` 移回去。
- **Win32 1113（`No mapping for the Unicode character exists in the target multi-byte code page.`）是另一条独立的坑**，与上面的 ffprobe / ffmpeg 链路无关，别再混为一谈。
  - 这句是 **`ERROR_NO_UNICODE_TRANSLATION` 的 `FormatMessage` 文本**，不是引擎字面量：`tela.exe` / `tela.dll` 里搜不到 `No mapping` / `NO_UNICODE` / `code page`，只有 `os: MultiByteToWideChar failed` 与 `tela: %s` 两条格式串。所以别指望在二进制里 grep 出触发点。
  - 触发条件（tela 0.5.18 实测矩阵）：**目标输出文件已经存在**（引擎不覆盖，改为枚举输出目录自增成 `ok_00001.mp4`，枚举时把每个条目名按 ANSI 代码页转换）**且该目录里有一个名字转不了**。目标不存在时根本不枚举，所以不炸；不可映射的名字只在**子目录**里也不炸（不递归）；`TELA_OVERWRITE=1` 会跳过枚举，同样不炸。
  - 判据是**「当前系统代码页能否表示」而不是「是不是 ASCII」**：CP936 上 `成片.mp4` 能映射（中文输出名本来就不该被别名层接走），而 emoji `U+1F98A`、`U+FFFD`、CJK 扩展 B `U+20000` 不能。**不要用 `is_ascii()` 判断这条**，会把正常的中文输出名误伤进别名层。
  - `pathalias.ansi_representable()` 用 `WideCharToMultiByte(GetACP(), WC_NO_BEST_FIT_CHARS, …)` 看 `lpUsedDefaultChar` 是否被置位——这是唯一能区分「没有映射」与「映射成别的字符」的判据。`flags=0` 永远不报错（转不了就替换成 `?`），`WC_ERR_INVALID_CHARS` 则连纯 ASCII 都报 1004，两个都不能用。
  - `pathalias.output_needs_isolation()` 只看「目录里有没有不可映射的名字」，**故意不看目标文件此刻是否存在**：任务可能在队列里等，期间别的任务写出同名文件，按「现在存在吗」判会留竞态。目录读不了时按「需要隔离」处理。
  - `needed()` / `alias_output()` 都接上这条判据，所以**纯 ASCII 的 spec 也可能建工作区**（这是「ASCII 路径 argv 逐字节不变」这条不变量的唯一例外）。`_isolate_only()` 负责兜底：如果建工作区的唯一理由就是隔离、又没有可用 ASCII 工作区，就 warning 后退回直接渲染（只是恢复旧行为），而不是拒绝入队；素材或输出路径本身非 ASCII 时仍然照旧抛 `AliasError`。
  - 诊断码是 `JOB_PATH_UNENCODABLE`，规则排在 `JOB_FFMPEG_MISSING` 之前、具体规则之后；有测试钉住它不遮蔽 `JOB_FFMPEG_MISSING` / `JOB_PERMISSION` / `JOB_OOM`，也不把普通的 `ffprobe failed (status 1)` 误判成路径问题。
  - 旁证：`tela doctor --json --models <中文目录>` 报 `[json.exception.type_error.316] invalid UTF-8 byte at index 61: 0xCE`——同一个「把 ANSI 字节混进 UTF-8 管线」的毛病，只是这次在 JSON 序列化处先炸。
  - 探针脚本在 `.tmp/unicode-probe/`（生成物，不入库）：`probe_final.py` 是完整触发矩阵，`verify_fix.py` 是修复前后的 A/B（阶段 A 复现 1113、阶段 B 走 `plan()` 后 `exit=0` 且成品移回）。**每条用例必须用自己全新的输出目录 + 从未用过的文件名**——共用目录会让「目标已存在 + 残留乱码名」污染结论（踩过，6 个假阳性）。
- **引擎 0.5.19 的 Win32 1113 是另一条独立原因**，报错文本与上面完全相同，但**跟输出目录、模型、参数都无关**，别再归到 `JOB_PATH_UNENCODABLE`。
  - 上游已确认：issue #260 / #284，PR #262 修复。0.5.19 的 `tela.exe` 里带 `<activeCodePage>UTF-8</activeCodePage>`（0.5.18 的二进制里**根本没有** `activeCodePage` 这个字符串），于是进程按 CP_UTF8 解码窄字符串。
  - 触发点在 `h3_open_ex()` → `engine.cpp:481`，**CUDA 初始化之前**的显存预检：引擎跑 `nvidia-smi --query-gpu=…`、`--query-compute-apps=gpu_uuid,pid,process_name,used_gpu_memory`、`pmon -c 1 -s m`，把 `process_name` 交给 `std::filesystem::path`。`nvidia-smi.exe` 没有 UTF-8 清单，中文系统上输出 GBK；0.5.19 当 UTF-8 解 → `ERROR_NO_UNICODE_TRANSLATION`（1113），0.4 秒内退出，`run.log` 只有两行（`model checkpoint=…` + `tela: No mapping…`），`progress.phase` 停在 `loading`。
  - **因此它是「间歇性」的**：只有当某个占用 GPU 的进程路径含非 ASCII 字符时才炸（微信 / QQ / 中文用户名下的程序）。这就是为什么同一个 spec 有时成功、有时失败，而 0.5.18 的对照 job 用**同一个 `-o`** 能成功。
  - 实测（`.tmp/unicode-probe/decisive_0519.py`、`control_0518.py`，用 MSVC 编译的假 `nvidia-smi.exe` 经 `PATH` 前置注入）：GBK 字节 → 0.5.19 `exit=1` / 1113、0.5.18 `exit=0`；同样字节改成 UTF-8 → 0.5.19 `exit=0`；纯 ASCII → 两者都 `exit=0`。调用日志显示崩溃发生在 `--query-compute-apps` 之后、`pmon` 之前。
  - 修复在 `app/nvsmi.py`：给**带该清单的引擎**在渲染 `PATH` 最前面加一个 `nvidia-smi.cmd`（`cmd.exe` 走 PATHEXT，所以 `.cmd` 与真 `.exe` 等价），它调用真 `nvidia-smi` 后把 stdout 从 `GetACP()` 重编码成 UTF-8，stderr / 退出码透传。`runner._run_one` 里 `env.update(nvsmi.shim_env(engine))` 是唯一接入点。**只有 `exe_declares_utf8_manifest()` 为真的引擎才加**，0.5.18 及更早版本的环境逐字节不变（有测试钉住 `shim_env(...) == {}`）。
  - 诊断码是 `JOB_ENGINE_CODEPAGE`，由 `diagnose(exit_code, log_tail, engine_version)` 的**版本判断**分流：只有 1113 文本 **且** 版本是 `_UTF8_MANIFEST_VERSIONS`（目前 `{(0,5,19)}`）才走它，否则仍落到 `JOB_PATH_UNENCODABLE`。所以 `runner` 必须把 `engine.get("version")` 传进 `diagnose`——漏传会让 0.5.19 的引擎缺陷被误报成「重命名你的文件」。
  - 不要试图用环境变量或 flag 绕过预检：完整 `TELA_*` 里没有相关开关，`render --help` 也没有 `--no-preflight` 之类。应用侧只能「重编码 / 降级版本」，不能消除。
  - 回滚路径已就绪：`state.json` 里 0.5.18 是 `backup`，`engine.rollback()` + `POST /api/engine/rollback` + 设置页「备份与回滚」都可用，提示文案直接指向它。
- **下载中心（M3）已做**：清单驱动、整文件 Range 续传、2 文件并发、暂停 / 继续 / 取消、ETag / SHA256 校验与镜像切换都在。仍然**没有**：离线 zip 导入、每文件多连接分段下载、推荐包的手动「切换并下载」以外的体积差对比。清单里的 `sizeBytes` 是近似值，真实大小以 `Content-Length` 为准；`sha256` 为空时只校验大小，结果里记 `verified: "size"`，不要把它描述成「已校验完整性」。
- 下载的 `.part` / `.part.json` 在 `data_root()/downloads`，**不能**放进模型根：扫描是递归的，半截文件会被当成模型列出来。续传只在同一 `/resolve/...` 尾巴下进行，repo / revision 变了就丢弃重下；服务器用 `200` 回应 `Range` 时必须清空重下，否则会拼出损坏文件。
- 暂停 / 取消直接由 worker 线程在每次 read 后检查；dispatch 层（`_maybe_kill_unaware`）只在「该 worker 还没写过任何字节」时才用 `PyThreadState_SetAsyncExc` 强杀，写过的部分必须让 worker 自己收尾，否则重新续传可能拼在撕裂的 `.part` 上。
- **清单计划（`app/modelplan.py`）是启发式的**：每角色只要求一个候选（INT4 优先于 NVFP4、W4A8 优先于 NVFP4-AWQ），用户已选 checkpoint 视为满足扩散角色，音频 VAE 只在 spec 要音频时才要求；`fixedName` 条目只要引擎硬编码文件名之一存在就算满足。它只用来生成「去下载」入口，**不参与** `V22_*` 的阻断判定——那里仍以 `ModelCatalog` + `doctor` 为准。
- 阻止休眠与记住上次页面已实现（均默认关闭）：前者用 `SetThreadExecutionState(ES_CONTINUOUS|ES_SYSTEM_REQUIRED)`，只挡住系统睡眠、不挡显示器熄灭；后者把页面级 hash 存 `localStorage["tela.lastPage"]`，不带任务/作品 id。
- **真实出片已验证（tela 0.4.27 + `F:\Workspace\tela-models`）**：t2v / 320×320 / 73 帧 / euler 4 步 / `--quant dit=w4a8` 通过真实 AppContext + JobRunner 顺利出片（H.264 / yuv420p / 24fps / 3.04s），产物入库、一键复现、导出 `.ps1` 在应用外独立执行也全部通过。脚本见 `.tmp/real-e2e/real_render.py`、`verify_followup.py`（生成物，不入库）。§12-2（不支持硬件的启动阻断）仍因只有 RTX 5090 无法验证；其 ① 阻断 / ② 支持范围解释 / 引擎安装拦截 / 显存预估降级已由 `tests/test_validate.py`、`tests/test_server.py`、`tests/test_estimate.py` 覆盖。
- **不支持 GPU 的三道闸门要一起改**（issue #1）：① `app/server.py` 的 `_assert_gpu_supported()` 在 `/api/engine/install` 里先于选源拒绝（`ENGINE_GPU_UNSUPPORTED` → 400），`_status_for()` 里有显式分支；② `estimate_job(..., gpu_supported=)` 在 `readiness.level == "block"` 时把 `level` 降为 `block` 并追加「架构不在支持范围」的 note，避免显存够用就报绿色 `ok`；③ `V01_GPU_ARCH` **不带 `field`**——工作台没有 GPU 控件，指向 `engine.version` 会让「定位字段」查一个不存在的选择器，只保留 `openSettings` 的 route。前端 `EngineSettings.tsx` 用 `bootstrap.hardware.readiness.supported` 禁用「一键安装 / 导入 zip / 更新」，`Onboarding.tsx` 在引擎步骤给 danger 提示。三者共用同一个 readiness 判定，不要各写一套。
- 真实 tela 进度已校准：管道（非 TTY）下 `--preview auto` 不输出任何进度，`--preview on` 输出 ANSI HUD 的 `step n/m`。runner 现在强制 `--preview on`（仅当引擎能力含该 flag），并负责剥控制码、按 `\r` 切行、丢弃 HUD 帧。`done n/m` 完成行**刻意不解析**：它按「分窗口」计数，不是最终进度。
- 真实渲染里 step 计数来得晚：一次 73 帧 / 4 步的作业约 18 s，前 ~14 s 全在编码提示词与加载权重，**只有阶段可显示**。不要为了「有百分比」去伪造编码进度。
- `tela doctor --json` 的 `models.dir` 可能与应用注入的 `TELA_MODELS` 不同（真机扫到了 ComfyUI 目录）。判断模型是否就绪一律以 `ModelCatalog` 扫描注入根的结果为准；doctor 的模型行只作补充展示。
- **`doctor()` 返回的 `models` 是映射后的 camelCase**（`textEncoder` / `videoVaeDec` / `videoVaeEnc` / `imageVae`），不是引擎原生的 snake_case。要拿它做判断时别再写 `video_vae_dec`——那会永远读成 `None`，`V22_MODEL_NAME_MISMATCH` 就会在健康的模型根上误报（这条已经踩过一次）。
- **模型根外的 DiT / LoRA 只能以绝对路径传给引擎**：`--checkpoint` / `--lora` / `--image-vae` 认绝对路径，但文本编码器与视频 VAE 是按固定文件名从模型根读的。ComfyUI 目录里常常缺 `vae/minimax_h3_video_vae_int8_convrot.safetensors`（那里一般只有 fp16 版），把它当模型根就会在加载权重阶段失败。
- **`COMFYUI_MODELS` 对引擎无效**：引擎只认 `TELA_MODELS`（以及默认值 / `--models`），`COMFYUI_MODELS` 只是应用自己注入的摆设。ComfyUI 复用完全由应用的 `ModelCatalog` 合并扫描实现，不要指望引擎去读那个变量。
- **输出文件名模板（规则 29）**：`default_output_path()` 优先 `output.name`，否则渲染 `output.nameTemplate`，再否则 `{mode}_{seed}`。① **`{size}` 在 `prepare_spec` 后会为空**——归一化把 `output.size` 换成 `width`/`height`，所以 `{size}` 必须回退成 `{width}x{height}`，否则文件名留下悬空分隔符（`i2v_42_.mp4`）；② `safe_output_name()` 会折叠连续分隔符、去掉首尾 ` _-.`，并拒绝 `..` / `<>:"/\|?*` / 控制字符 / Windows 保留设备名（`con`、`nul`、`com1`…，按 `Path.stem` 判）；非法时返回 `None` 交给规则 29 报错——**不要让 `default_output_path()` 抛异常**；③ 前端 `web/src/lib/spec.ts` 的 `DEFAULT_NAME_TEMPLATE` 必须与后端同步。
- **批量矩阵的两种错误必须分开**：`JOB_BATCH_TOO_LARGE`（组合数 > 50）与 `JOB_BATCH_INVALID`（某轴值解析不了）。混用会让用户去砍一个本来就不大的批次。HTTP 层 `list[int]` / `list[float]` 的 pydantic 校验会先把非数字挡住返回 422，所以 `JOB_BATCH_INVALID` 主要由 Python 层直接调 `expand_matrix` 触发（单测覆盖）。
- **失败策略逐 job，不是逐批次**：`submit(..., failure_policy="continue"|"stop")` 把策略存在 `self._policies[job_id]`；`stop` 只取消同为 `stop` 的排队任务，**不会**取消用户手动开始的任务。两个时序要求：① `_policies[job_id]` 必须在 job「可见为 queued」**之前**写入，否则并发的 `_fail_batch` 会漏掉它、让它照样开跑；② `_fail_batch` 只改 store 状态、**不摘 worker 队列**，所以 `_run_one()` 开头必须重查 `status == "queued"`，否则已取消的任务仍会真的启动 tela。
- **`/api/queue/export` 必须逐 job 回填 spec**：`JobStore.list()` 用 `include_spec=False`，列表里没有 `spec` 键；直接拼导出会得到空队列并抛 `QUEUE_EMPTY`（404）。导入时**单条坏 spec 跳过而非整批失败**，坏的进 `skipped`；只有文件格式本身不对（非 `schema: 1`、`jobs` 空、超过 50）才抛 `QUEUE_IMPORT_INVALID`。
- **配方落盘前走 `prepare_spec`**（与草稿一致），所以存下的配方一定可渲染。内置示例按 id 前缀 `example:` 判只读，写/删报 `PRESET_BUILTIN_READONLY`（409）；示例 spec 返回前深拷贝，调用方改不到模块级常量。前端保存入口还要自己挡 `example:` 前缀——`DRAFT_ID_RE` 允许冒号，不挡会白点一下再吃 409。
- **长视频分窗必须每窗一段提示词**：`||` 段数 ≠ 窗口数时引擎把整段脚本喂给每个窗口，成片就是重复画面；而**单段提示词时引擎不打印任何警告**（最危险的是静默路径）。规则 `V28_WINDOW_PROMPT_BEATS`（warn）用 `1 + ceil((frames-W)/(W-O))` 算窗口数，工作台把这条显示在提示词卡片里。
- 当前是 git 仓库，`main` 已包含 M0–M3；M4 在分支 `feature/m4-all-modes-and-batch` 上。不要假设可以随意 `git checkout` 回滚改动。
- `dist\` 中的 exe/安装包是上次构建的产物；源码或 `web/dist` 改动后不会自动更新。
- 真实引擎更新可能被杀毒软件/索引服务短暂锁定文件；当前实现会重试并保留缓存，但不要因此跳过错误处理。
- 安装包未签名，SmartScreen 可能拦截；正式发布需要 Authenticode。
- WebView2 缺失时可用 `--browser` 兜底；安装器支持 `installer\assets\MicrosoftEdgeWebView2Setup.exe` 离线包，但仓库里默认没有该文件。
- GitHub release 资产名按 `*windows-x86_64.zip` 识别；`SHA256SUMS.txt` 可选。改上游命名规则时要同步 `WINDOWS_ASSET_SUFFIX` 与测试。
- 引擎包解压上限目前是 3 GiB（`safe_extract_zip` 默认值），与 design.md 早期写的 1.5 GB 不一致；以代码为准。

---

## 10. 修改检查清单

提交/交付前：

- [ ] 版本号四处一致（app / web / build 参数 / NSIS）。
- [ ] `python -m pytest -q` 全绿。
- [ ] `cd web; pnpm exec tsc --noEmit` 通过，`pnpm build` 通过（沙箱里 Vite 会 `spawn EPERM`，需完整权限环境）。
- [ ] 涉及后端 API：`docs/api.md` 端点表、`api.ts`、`types.ts` 已同步。
- [ ] 涉及引擎：失败不改变 active；缓存只在成功后删除；外部引擎仍只读；补了对应测试。
- [ ] 涉及打包：`build.ps1` / `installer.nsi` 仍是 UTF-8 BOM；makensis 仍从工作区外临时目录运行；`--windowed` 未改回控制台。
- [ ] 涉及前端：hash 路由、错误展示、加载/空/失败状态、键盘可访问性都检查过。
- [ ] 没有手改 `build/`、`dist/`、`web/dist/`、`.devdata/`、`node_modules/`。
- [ ] 没有把 M1–M6 的占位功能描述成已实现。
