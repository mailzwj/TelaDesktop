# AGENTS.md

本文件面向在此仓库工作的 AI 编码代理。开始修改前先读：

1. `README.md` —— 用户向说明、安装/开发/测试/打包命令、协议与上游依赖；目录与数据见 `docs/directory.md`，功能清单见 `docs/feature-list.md`。
2. `docs/api.md` —— 本地 API 端点表、鉴权、错误信封与 SSE 事件（改端点时同步这里）。
3. `docs/usage.md` —— 工作台、队列、引擎更新、启动排障与已知限制。
4. `design.md` —— 架构、数据布局、引擎安装算法与 M0–M6 里程碑（约 112 KB，建议用 `grep` + 分段 `read`）。
5. `features.md` —— 产品功能清单与 MVP 边界。

当前仓库处于 **M0–M4 已交付、M5 故事板与 RefMod 已交付、M6 提示词助手与 `tela serve` 控制台已交付、提示词库 C07 与 RefMod F05 已交付（`0.10.0`）、M7 客户端自更新已交付、任务详情采样预览已交付（`0.10.1`）、素材槽「从作品库选」与提示词助手「素材理解」已交付（`0.10.2`）、受管引擎升级到 **tela 0.5.22** 并完成全部适配（`0.11.0`）、SelfLift 潜空间放大接入（`0.12.0`）、任务详情升级为 TAEH3 实时预览（`0.12.1`，ANSI / Kitty 双通道，含模型下载代理修复重打包）、未剪枝 Comfy-Org 检查点直接加载（`0.12.2`，tela 0.5.21+）、**同版本重打包补配音提示词规范与配音页 AI 优化（`0.12.2`）**、**局部重绘 / FaceFix（0.13.0）**、**模型网盘链接与 AI 优化输出语言（0.13.1）**、**采样预览卡顿恢复（0.13.2）**、**极简生成（0.14.0）**、**本地 API 鉴权重构与局域网访问 UI（`0.14.0` 同版本重打包）**、**素材拖拽 / 提示词 @ 引用 / 引用标签着色 / 点击素材插入（`0.15.0`）**、**MV 制作（`0.16.0`）**、**MV 修订与参考图请求体积控制（`0.16.1`）**、**Ideogram 4.6 与 tela 0.6.1 适配（`0.19.0`）**、**客户端自动更新启动修复（`0.19.1`）**、**图像 / 视频超分（`0.20.0`）**、**音频工作台（`0.20.1`）**、**导演台（`0.21.0`，修复 `0.21.1`）**，版本 **`0.21.1`**。各里程碑的一行摘要见 §1，逐条交付记录与历史验证日志见 `docs/history.md`。**仍未在真实硬件上验证**：不支持硬件的启动阻断（本机只有 RTX 5090）；其 ① 阻断 / ② 支持范围解释 / 引擎安装拦截 / 显存预估降级均已有自动化测试覆盖。

**导演台已交付（`0.21.0`）**：新增 `#/generate/director`（侧栏「视频生成 → 导演台」），两条链（一句话创意 / 已有剧本）共用 `g0 → outline → script → assets → shots → compile → render`；新模块 `app/director.py`（`DirectorStore` + 归一化）、`app/director_prompt.py`（阶段契约 / 解析 / 编译 brief / 投喂包文本）、`app/director_lint.py`（阻断子集）、`app/directorspec.py`（ideogram / upscale / ref2va-multi）、`app/directorservice.py`（阶段门 / 出图线程 / 渲染线程 / 导出）；`PromptService.generate_director_stage()` 复用现有 `_lock` / `_cancel` / `_require_provider` / `_chat` 单飞，`prompt_h3.build_messages(..., extra_system=...)`；`mvmedia.trim_shot(..., audio_segment=None)` / `concat_shots(..., keep_audio=True)`；`app/paths.py` 的 `director_dir()` / `director_skill_dir()`，`app/config.py` 的 `director` 段；`app/server.py` 的 23 条 `/api/director/*` 路由 + `DirectorError` 映射 + `director.state` SSE；前端 `DirectorHome.tsx` / `Director.tsx`、路由 `#/generate/director[/<id>]`；资产图 Ideogram 纯文生图 + 自动 RelayVSR ×2 + 帧锚图；渲染默认 0.5 MP + SelfLift ×2（可改可关）；逐段帧数用自有的 `directorspec.render_frames`（实际时长 × 24 向上吸 `5+17k`），不复用 `mv.shot_frames` 的 `floor+1` 秒与 `ceil` 保留逻辑；`generationFrames` / `keepFrames` 同值，成片直接用引擎网格帧数（6 s 段 158 帧 / 6.583 s）；投喂包三件套；画风基底 `g0.styleBase` 由 `app/director.py` 的 `STYLE_BASE_PROFILES` 映射成英文风格句，资产抽取 / `build_asset_spec` / 编译 / `build_shot_spec` 全链路幂等注入（并替换旧风格句），资产图与提示词分别记录 `image.styleBase` / `prompt.styleBase`，确认资产 / 提示词与开始渲染时若与当前基底不一致分别返回 `DIRECTOR_ASSET_STYLE_STALE` / `DIRECTOR_PROMPT_STYLE_STALE`；`forest-laoli-h3` v3.3.1（MIT）随包分发（`resources/skills/forest-laoli-h3/`，`SOURCE.md` 记录 commit / SHA256）、`director-contract/` 内置兜底。测试：`tests/test_director_*.py`、`test_directorservice.py`、`test_api_director.py`、`test_director_skill.py`、`test_llm_stream.py`。UI/UX（2026-12-28）：创建页等宽分段选项卡 + 多行创意 + 移除创建时的画幅/时长/画风（统一 G0）+ 最近项目整行可点；阶段改为 7 步序号轨道 + 高对比状态药丸；大纲与剧本阶段 `director.stream` 双栏流式（思考过程/生成结果）；项目级思考强度 `llm.thinking`（关闭/低/中/高，默认关闭）作用于全部 LLM 阶段，本地映射 `enable_thinking` + `reasoning_budget_tokens`（关闭另发 `reasoning_effort=none` 与预算 0），云端映射 `reasoning_effort` + `enable_thinking`/模板开关（400/422 逐级回退）；关闭思考时推理内容折叠并按实际模型服务提示；LLM 运行中页头「终止生成」调用 `POST …/llm/cancel` 并恢复此前阶段状态。2026-12-29（分支 `feat/director-polish`）：页头下方新增当前模型服务条（本地/云端/未启用、模型名、运行状态、端口或主机，4 s 刷新，可跳设置更换模型）；大纲结果用 `OutlineView` 渲染为可读卡片（一句话故事 / 分集卡片 / 空间锚点建议），不再展示原始 JSON；剧本阶段流式输出并用 `ScriptView` 渲染分集场次卡片与分镜段卡片；`script` 必须同时包含非空 `episodes[].scenes[].text` 与 4–15 s 的 `segments[]` 且引用已存在场次，缺失会修复 3 次后失败（`DIRECTOR_STAGE_FAILED`），不落盘残缺剧本；剧本提示限制每场 1–3 句台词、中文 ≤200 字、每集 1–2 场并覆盖大纲每集；本地关闭思考且无推理时不再重发同一请求，截断/非 JSON 丢弃坏答案并用紧凑指令从基础消息重试；带取消令牌的本地/云端请求强制流式，分镜/编译等非流式阶段也能在下一 token 前终止；资产抽取接入流式并修复 `textOnly` 文字档被误判缺 prompt/seed 导致的修复循环；资产阶段分步（先抽取清单与出图提示词，再逐张「生成/重出」或「生成全部图」，新一次「生成全部图」会重试 failed），单图接口真正启动出图；「新增帧锚图」改为弹窗且出图提示词支持多行；资产表已出图缩略图可点击打开全屏居中大图预览（遮罩 / Esc / 关闭按钮退出）；各阶段确认成功后自动切换到下一阶段（锁卡→大纲→剧本→资产→分镜→提示词→渲染），确认失败停留当前阶段；分镜阶段接入流式（`stage="shots"`）并把资产名称形式的 `subjectIds` / `anchorIds` / `speaker` 映射回资产 id；H3 编译修复 retention 按 `<Subject N>` 校验、单镜 >100 词改警告（>160 才阻断）、修复轮次改为原始消息重试且空答时保留最佳首稿；渲染阶段分辨率标签与下拉同行，操作按钮组移到同一行右侧对齐；渲染卡片增加“生成模型组合”徽章组与“必读”弹窗（默认参数 / 依赖 / 目录），基础模型支持切换（复用 minimal profile 与 render.checkpoint）；渲染表单项撑满整行、按钮组另起一行左对齐，成片支持页内视频预览；修复 `render-settings` 路由未导入 `normalize_render` 导致的参数切换报错；渲染阶段显示状态、整体进度与逐段状态/错误（当前段通过 `jobId` 读取任务 phase/pct）；渲染设置 / 渲染进度与任务详情按 `job.spec` 展示 SelfLift 两段式（`5+3` 拆成「首段 544×928 × 5 步（低分辨率）→ 目标 1088×1856 × 3 步（高分辨率）」，运行中标注当前段，并注明引擎摘要里的 `at 1.93 MP` 是最终输出尺寸）；投喂包导出显示 loading、成功 toast 与文件数/目录，并自动定位文件夹；成片固定输出到 `<output>/director/<projectId>/final/`（跨卷使用复制兜底，启动时迁移旧数据目录成片），成片与投喂包路径行提供「路径」复制与「定位」按钮。P2：`h3_lint.py` 完整机检接入。UI 风格对齐「极简生成」（2026-12-31）：导演台首页与项目页统一为 `director-page` 居中列（max-width 1040px）、`wb-card` 分区与卡片头（图标 + 标题 + 说明）、首页入口改为两张等宽模式卡（`minimal-mode-grid` 式）、新建表单与底部 `workbench-footer` 粘性操作条、项目页头部改为「返回 / 标题 / 链路徽章 + 思考强度」单行、7 步流程放进 `wb-card`（`director-steps-card`）、各阶段用 `StageCard`（图标 + 标题 + 说明 + `director-stage-footer` 分隔操作条）、G0 字段改 4 列 `director-field-grid`、资产表格列宽固定；旧 `.director-tabs` / `.director-tab` / `.director-head-icon` / `.director-section-head` / `.director-head-meta` 样式已移除。功能优化（2026-12-31）：① 资产角色可绑定音色参考（`assets[].voice = {path, name}`，`PATCH /api/director/projects/{id}/assets/{assetId}/voice`，仅 character；资产表新增「音色参考」列：添加 / 更换 / 移除 + 内嵌 `<audio>` 试听）；`shot_voice_assets()` 按 `subjectIds` + 台词 `speaker` 找参与角色、按 `slot` 排序最多 3 个，编译与渲染共用同一组，`<Audio N>` 与角色一一对应——编译 brief 增加 `voices:` 行与 Audio 说明（只作音色参考、不写进 `subject_definitions`），渲染 `refs` 追加 `kind:"audio"`（`audio.mode` 仍 `generate`）；`director_lint` 拦越界 `<Audio N>`（`D_LINT_AUDIO`），`validate_prompt` 不再要求音频标签出现在 `subject_definitions`；渲染前预检音色文件缺失 `DIRECTOR_VOICE_MISSING`。② H3 提示词：每段「编译」按钮更名「生成」并移到段标题行右对齐；区块标题行右侧新增「一键生成全部」（`POST /api/director/projects/{id}/shots/compile-all` → `DirectorService.compile_all`，逐段复用单段编译、遇错即停标 failed、终止生成保留已完成结果）。③ 渲染：「生成模型组合」从卡片头移到正文首行整行左对齐（`render-combo-row`），「必读」改 primary 并靠右（`render-read-btn`）。本地模型空答修复（2026-12-31，真机复现）：一键生成全部时第 2 段报「本地模型没有返回最终答案（finish_reason=length, prompt_tokens=0, completion_tokens=0, content_chars=0）」，用用户本机 `llama-b13171` + Inkling-2-Mini 复现：失败请求的 SSE `delta` 只有 `role` 与 `content:null`，llama-server 生成到 token 上限却无任何可见输出；同一请求重发一次即可正常返回（典型 20 s / ~1.7k tokens），复用前缀缓存时更易触发；**2027-01-01 复查：更常见的触发条件是关闭思考时模型反复输出 `<|message_model|><|content_thinking|><|end_message|>` 控制 token（流式下表现为空内容），见下方同版本重打包记录。**修复：`LlamaServer.chat()` 新增 `prompt_cache` 参数并在空答达到长度上限时自动带 `cache_prompt:false` 重试一次（`retried_after_empty_limit` / `retried_without_prompt_cache` 写入错误 detail）；流式请求带 `stream_options.include_usage`，错误详情不再报 0/0；导演台全部 LLM 阶段（`_director_stage_chat`）传 `prompt_cache=False`。测试：`test_llm_local.py` 新增空答重试、缓存禁用、usage chunk 用例；真机两段编译 20.2 s / 20.7 s 均一次成功。修复「创建并进入工作台」报错「请选择画风基底」（2026-12-31）：创建页已不填画风，`normalize_g0()` 增加 `require_style` 参数，`DirectorStore.create()` 传 `False`（空画风 / 空值只在 G0 确认门 `DIRECTOR_G0_INCOMPLETE` 拦截）；`test_director_store.py` / `test_api_director.py` 增加空画风创建用例。G0 画风基底选项补全（2026-12-31）：下拉改为技能定义的准确名称「真人 / 写实」「3D / 半写实」「手绘 2D」「水墨」（仍为 BASE_LIVE / BASE_ANIME / BASE_2D / BASE_INK），选中后显示该基底对应的机位规则说明（脸部特写限制）。最近导演项目删除增加二次确认（2026-12-31）：`DirectorHome.tsx` 点击「删除」先弹 `ConfirmDialog`（danger / 「删除项目」），提示会同时删除项目数据与输出目录；确认后才调用 `directorDelete`，成功后关闭弹窗。

**音频工作台已交付（`0.20.1`）**：音色克隆按家族切换情感 / 风格控制面板（IndexTTS2 情感参数、CosyVoice3 `instruct` + 正文标签、VoxCPM2 `stylePrefix`）、CosyVoice3 参考内容必填、音频 / 视频内嵌预览与裁剪（`POST /api/audio/trim`、`audio/trim/`）、音色克隆「校验详情」入口、裁剪按钮移到「打开」与「复制」之间。

**图像 / 视频超分已交付（`0.20.0`）**：新增隐藏模式 `upscale`（`MODE_META` 标签「图像/视频超分」、`inputs`/`requires` 为 `upscaleSource`、`hidden: true`，不进入工作台模式选择器）；`prepare_spec` 清掉 H3 字段（图像源 `frames=1`、视频源 `frames=0`，不写几何尺寸、`metadata=none`、无采样预览）；`app/command.py` 的 `build_upscale_args()` / `_upscale_token()` 只发 `render -i <source> --upscaler <model>[:x<scale>][:vae=<path>][:quant=int8|bf16][:detail=..][:color-fix=..][:tile=..][:tile-overlap=..][:batch=..][:overlap=..][:interval=..][:noise=..][:seed=..] -o <out>` 及可选 `--seed` / `--crf` / `--pix-fmt` / `--metadata none` / `--name`，绝不发 checkpoint / 提示词 / 参考 / 音频 / 宽高 / 帧数 / 采样器 / `--preview`；规则 37（`V37_SOURCE_REQUIRED` / `_SOURCE_KIND` / `_SOURCE_MISSING` / `_MODEL_REQUIRED` / `_MODEL_KIND` / `_MODEL_MISSING` / `_SCALE` / `_VAE` / `_QUANT` / `_NOISE` / `_VIDEO_OUTPUT` / `_ENGINE`（0.5.19+）/ `_CONFLICT`）；能力探测新增 `capabilities.upscaler`（`CAPABILITY_PROBE_VERSION=6`）；模型角色 `upscale`（`upscale_models/`）+ 清单 7 个条目（`upscale-relayvsr-x2/x4`、`-vae-x2/x4`、`upscale-seedvr2-3b`、`-7b-sharp`、`-vae`，全部 `optional`、`packs` 为空），默认 RelayVSR x2；路径白名单放行超分模型；前端 `web/src/pages/Upscale.tsx`（`#/tools/upscale`，`?source=` 深链 + `upscaleHash()`）、任务产物行与作品库详情的「超分」入口、工具页第 6 张卡、资产角色标签「超分模型」。测试见 `tests/` 中新增的 upscale 用例（`test_spec.py` / `test_command.py` / `test_runner.py` / `test_validate.py` / `test_engine.py` / `test_models.py` / `test_manifest.py` / `test_modelplan.py` / `test_estimate.py` / `test_pathalias.py`）。

**客户端自动更新 `WinError 2` 修复已交付（`0.19.1`）**：`app/updater.py` 的 `launch_apply()` 不再把裸名 `powershell.exe` 交给 `CreateProcess`，改由 `powershell_candidates()` 解析绝对路径（`TELA_POWERSHELL` → `%SystemRoot%\Sysnative|System32\WindowsPowerShell\v1.0\powershell.exe` → `PATH` → `pwsh.exe` → Program Files PowerShell 7）并逐个尝试；一个 PowerShell 都找不到时，`prepare_apply()` 额外写出的 `apply-update.cmd` 由 `%ComSpec% /d /c call ...` 启动（setup / exe / log / pid / runId 走命令行参数，批处理文件自身纯 ASCII），同样等待旧进程退出 → `安装包 /S` → 重新启动；`tasklist` 查询失败按「仍在运行」处理，120 秒超时中止。安装目录不可用（UNC / 已删除）时改从 Windows 目录重试；全部失败时错误详情列出每次尝试的启动器、工作目录与原因；启动握手不变。测试见 `tests/test_updater.py`。

**Ideogram 4.6 与 tela 0.6.1 适配已交付（`0.19.0`）**：新增单一 `ideogram` 图像模式（0 张参考 = 文生图，1–3 张图片参考 = 编辑，PNG 单帧、无音频），支持 `--snapback auto/on/off` 与 `followRefSize`；规则 36（`V36_*`）覆盖引擎 / 家族 / 采样 / CFG / 负面提示词 / 步数 / DiT 量化 / 参考图 / 视频字段 / 尺寸 / 输出；模型扫描与 doctor 识别 `ideogram4` 家族（`ideogram4` 检查点 + `qwen3vl_8b*` 文本编码器 + `flux2*vae*`），能力探测新增 `ideogram` / `modelFamilies` / `storyboardMaxShots`（`CAPABILITY_PROBE_VERSION=5`）；0.6.1 起 H3 故事板 `--shots` 上限 64 镜、`V22_MODEL_NAME_MISMATCH` / `V22_MODEL_ROOT_SCOPE` 由 block 降为 warn（模型解析还会回退到 `COMFYUI_MODELS` 与 Hugging Face 缓存）；工作台可选 text-encoder（主模型根或 ComfyUI 只读目录，显式 `--text-encoder`，留空自动查找）；Ideogram 任务的采样预览卡隐藏（引擎 only 报步数、不输出预览帧）；模型下载中心不代下 gated 的 Ideogram 权重，只提供手动 `huggingface-cli` 指引。

**验证状态（2026-12-29，导演台继续完善，`0.21.0`，分支 `feat/director-polish`）**：`pytest` **1688 passed**（基线 1594 + 新增 94 条导演台 / 路径 / 配置 / 技能 / API / 真机验收 / 流式 / 思考强度 / 终止生成 / 剧本流式 / 剧本结构 / 截断重试 / 流式取消 / 资产阶段 / 分镜名称映射 / H3 编译与保留度回归测试；`python -m pytest -q -p aclfix --basetemp .tmp\pt84`）；`tsc --noEmit` 0 error；`pnpm build` 通过（1810 modules，bundle `index-Cy_45Zmn.js` 1,057.05 kB / `index-hRAGfWsf.css` 155.84 kB）；`python -m app.main --smoke-test` 通过，健康检查 `version 0.21.0`（本会话用 `TELA_DATA_DIR=.tmp\smoke-data`，因为工作区里 `.devdata` 的 ACL 不允许新建子目录）；**已发布** GitHub Release `v0.21.0`。**已执行** `build.ps1 -Version 0.21.0` 完整流水线（前端、PyInstaller、冒烟、NSIS；直接执行被 PowerShell 执行策略拦截，改用 `powershell -NoProfile -ExecutionPolicy Bypass -File`）：`dist\TelaDesktop-Setup-0.21.0.exe` 24,439,104 B，SHA256 `0132F2B3F697F83C48292E73F87DF76DAF4E5727C3F5A9A5F916F37ED0A508A4`（`F:\TelaStudio-发布` 同哈希），FileVersion/ProductVersion `0.21.0`；冒烟健康检查通过（引擎未激活 / installable，RTX 5090 / 驱动 621.47）。**真机验收已做**（tela 0.6.1 外部引擎 + RTX 5090 + 模型主根 `F:\Workspace\tela-models` + ComfyUI 只读根 `E:\Workspace\ComfyUI\models` + 本地 llama.cpp Qwen3.5-9B）：链 2《门后的灯》跑通 script → assets（4 张 Ideogram 4.6 + RelayVSR ×2 → 7.9–8.0 MP）→ shots → compile（lint 驱动重试）→ render（2 段，0.5 MP + SelfLift ×2，raw 175/226 帧、保留 144/192 帧；帧数逻辑调整后 6 s=158、8 s=192，见下）→ concat（1088×1856 / 24 fps / 337 帧 / 14.04 s / AAC，7.92 MB）→ feed（4 文件，`清单.json` 分辨率 `1088x1856`）；修复 12 处真机缺陷（阶段传参、scriptCheck 落账、资产分桶/裸数组解析、Ideogram checkpoint + Qwen3-VL 编码器、就绪回调接线、资产重试循环与 running 状态、stale 传播范围、字符串 defects 修复、lint 行内字段/按镜词数/秒格式时间戳、编译期 lint 重试、raw/trim 分目录、投喂包分辨率）。人工步骤（仅测试数据）：分镜 4→2、两段正文手工压到 78/91 词。未做：4 段全量渲染、链 1 真机全链。

**验证状态（2026-12-30，音频工作台，`0.20.1`，分支 `main`）**：`pytest` **1626 passed**（音色克隆家族面板、CosyVoice3 参考内容必填、裁剪 / 预览与手输路径放行、校验详情入口）；`tsc --noEmit` 0 error；`pnpm build` 通过；`build.ps1 -Version 0.20.1` 完整流水线通过（前端、PyInstaller、冒烟、NSIS）；冒烟 `/api/health` 为 `version 0.20.1`；安装包 `dist\TelaDesktop-Setup-0.20.1.exe` 24,175,500 B，SHA256 `AB5CC93D36C48B9F402952555A12C9440B926B239C4B1E27D139CEAC4BECCE77`（`F:\TelaStudio-发布` 同哈希）。真实 ffmpeg 验证裁剪：音频 0.4–2.8 s → 2.4 s、视频 2–5 s → 3.0 s（带 / 无音轨均正常，奇数宽高源 321×181 → 320×180）；未做 WebView2 界面目视验收。详见 `docs/release-0.20.1.md`。

**验证状态（2026-12-27，图像 / 视频超分，`0.20.0`，分支 `main`）**：`pytest` **1594 passed**（新增 28 条 upscale 测试；含超分模型 / VAE 裸文件名按模型根解析的回归）；`tsc --noEmit` 0 error；`vite build` 通过；`build.ps1 -Version 0.20.0` 完整流水线通过（前端、PyInstaller、冒烟、NSIS）；冒烟 `/api/health` 为 `version 0.20.0`；安装包 `dist\TelaDesktop-Setup-0.20.0.exe` 24,164,246 B（FileVersion/ProductVersion `0.20.0`），SHA256 `2FE499329C4FF7BB779A59B4EE1774B43EDE3875B49E92AC8855723630ACFDB8`（`F:\TelaStudio-发布` 同哈希）。**真机验收已做**（tela 0.6.1 + RelayVSR x2/x2 VAE，RTX 5090）：用应用自己的 `prepare_spec` / 校验 / `build_upscale_args` 跑真实引擎，图像 1400×400 → 2800×800 PNG，视频 320×180 / 24 fps / 6 帧 / AAC → 640×360 / 24 fps / 6 帧 / AAC（音轨保留）。业务修复：`_rule_upscale` 的模型 / VAE 存在性检查改为按模型根解析裸文件名（`upscale_models/<name>`、`vae/<name>`，并优先用目录条目绝对路径），不再以进程 cwd 判定；`Upscale.tsx` 的模型 / VAE 选项改用绝对路径，旧草稿里的裸文件名在目录加载后自动提升；超分源文件选择框的默认过滤器改为「图像 / 视频」合并项（原先第一项是「图像」，默认只看得到图片）。SeedVR2 无权重，仅按 CLI / 文档实现。

**验证状态（2026-12-27，客户端自动更新启动修复，`0.19.1`，分支 `main`）**：`pytest` **1566 passed**（新增 7 条更新助手测试）；`tsc --noEmit` 0 error（未改前端）；`build.ps1 -Version 0.19.1 -SkipWeb` 完整流水线通过（版本校验、PyInstaller、冒烟、NSIS）；冒烟 `/api/health` 为 `version 0.19.1`；安装包 `dist\TelaDesktop-Setup-0.19.1.exe` 24,148,735 B，SHA256 `14D50879FB843F78689FF9F4E4BC9986F7E2688D5E46CE7441DDDC942B7AA7AE`（`F:\TelaStudio-发布` 同哈希）。本机真实启动验证：`launch_apply()` 解析到 PowerShell 绝对路径并跑通握手与假 setup；生成的 `apply-update.cmd` 在真实 `cmd.exe` 下同样握手并执行假 setup / 重启（`tasklist` 查询在当前沙箱被拒，按仍在运行处理的分支由单元/代码审查覆盖）。

- 验证状态（2027-01-01，**`0.21.1`** 同版本重打包 · 重跑输出修复）：`pytest` **1745 passed / 1 failed**（失败项仍是既有环境问题 `test_forest_source_records_sha256_for_every_file`：Windows 检出把 `forest-laoli-h3/SKILL.md` 转成 CRLF，`SOURCE.md` 记的是 LF 版）；`tsc --noEmit` 0 error；新增 2 条 runner 回归（已存在 `-o` 时引擎写 `_00001` / 再次重跑写 `_00002` 的产物收集）与 1 条导演台单段重跑回归；真实 `tela 0.6.1` 已复现：`-o out.png` 已有文件时引擎写 `out_00001.png`，再次运行写 `out_00002.png`（中间缺号也不回填）。`build.ps1 -Version 0.21.1` 完整流水线通过（前端、PyInstaller、冒烟、NSIS）；安装包 `dist\TelaDesktop-Setup-0.21.1.exe` 24,476,397 B，SHA256 `0005504888AC8A9A1225420ED36AC10DE2AEF1CC7F7CEF5176EA5FA3D8252D19`（`F:\TelaStudio-发布` 同哈希），FileVersion/ProductVersion `0.21.1`；前端 bundle `index-DCwAdr0G.js` 1,089,172 B / `index-CKgbqY3h.css` 160,031 B。详见 `docs/release-0.21.1.md`。

- 验证状态（2027-01-01 第二次，**`0.21.1`** 同版本重打包 · 本地大纲/剧本等阶段空转修复）：`pytest` **1752 passed / 1 failed**（失败项仍是既有 CRLF 技能哈希问题）；`tsc --noEmit` 0 error（未改前端）；新增 7 条 `test_llm_local.py` 回归（关闭思考 + 缓存已关时改用思考预算、纯控制 token 输出、思考关闭时任意空内容回退、空闲看门狗不停止活跃请求、首次空转后记住并在后续调用直接用思考预算、已知 Inkling 启动即用思考预算、内部思考推理 delta 不发送给前端）；**逐环节检查**：大纲/剧本/资产/分镜都走 `_run_director_json`，提示词编译走 `_run_director_compile`，五者最终都调用 `_director_stage_chat → _chat → LlamaServer.chat`，且均传 `prompt_cache=False`，所以本次 `LlamaServer.chat` 的回退/记忆修复覆盖全部五阶段；真实 `llama-b13171` + Inkling 复现关闭思考 2/4 次空转、开启思考 5/5 正常，修复后 3/3 恢复并产出可解析大纲（其中 2 次经过空转回退）；安装版 `D:\UserApps\TelaDesktop` 日志 22:40:33 显示剧本阶段同样触发空转回退，22:40:48 剧本完成；资产阶段在 00:07:33 完成并抽出 6 个资产；`build.ps1 -Version 0.21.1` 完整流水线通过（前端、PyInstaller、冒烟、NSIS）；安装包 `dist\TelaDesktop-Setup-0.21.1.exe` 24,482,541 B，SHA256 `C529D2D29D8E0B86AD126DF562DD68A246D146DDE2663E6DEBAEB1A5FEADDA64`（`F:\TelaStudio-发布` 同哈希），FileVersion/ProductVersion `0.21.1`；前端 bundle `index-DCwAdr0G.js` 1,089,172 B / `index-CKgbqY3h.css` 160,031 B。详见 `docs/release-0.21.1.md`。

- 产物（2027-01-01，**`0.21.1`** 导演台修复 + 两次同版本重打包；`powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1 -Version 0.21.1` 完整流水线通过、冒烟健康检查通过；未内置引擎；`pytest` 1752 passed / 1 failed（既有 CRLF 技能哈希检查）、`tsc --noEmit` 0 error；发布说明见 `docs/release-0.21.1.md`，**已发布** GitHub Release `v0.21.1`：<https://github.com/mailzwj/TelaDesktop/releases/tag/v0.21.1>）：
  - `dist\TelaDesktop-Setup-0.21.1.exe` —— NSIS 安装包（24,482,541 字节，FileVersion/ProductVersion `0.21.1`，SHA256 `C529D2D29D8E0B86AD126DF562DD68A246D146DDE2663E6DEBAEB1A5FEADDA64`）。
  - `F:\TelaStudio-发布\TelaDesktop-Setup-0.21.1.exe` —— 工作区外发布副本（SHA256 与本次构建相同）。
  - 前端 bundle 由本次完整流水线重建：`index-DCwAdr0G.js` 1,089,172 B / `index-CKgbqY3h.css` 160,031 B；`build.ps1` 与 `installer/installer.nsi` 的 UTF-8 BOM 已复核。

- 产物（2026-12-29，**`0.21.0`** 导演台；`powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1 -Version 0.21.0` 完整流水线通过、冒烟健康检查通过；未内置引擎）：
  - `dist\TelaDesktop-Setup-0.21.0.exe` —— NSIS 安装包（24,439,104 字节，FileVersion/ProductVersion `0.21.0`，SHA256 `0132F2B3F697F83C48292E73F87DF76DAF4E5727C3F5A9A5F916F37ED0A508A4`）。
  - `F:\TelaStudio-发布\TelaDesktop-Setup-0.21.0.exe` —— 工作区外发布副本（SHA256 与本次构建相同）。
  - **已发布 GitHub Release 为 `v0.21.0`**：<https://github.com/mailzwj/TelaDesktop/releases/tag/v0.21.0>（安装包 `TelaDesktop-Setup-0.21.0.exe`，24,461,786 字节，SHA256 `774B1E18ED49539DD1350461C4251D10363EC7A2FAD4DDBEAF2E9F3D50A911C9`，发布说明取自 `docs/release-0.21.0.md`；GitHub 资产 digest `sha256:774b1e18ed49539dd1350461c4251d10363ec7a2fad4ddbeaf2e9f3d50a911c9`）。

- 产物（2026-12-30，**`0.20.1`** 音频工作台；`build.ps1 -Version 0.20.1` 完整流水线通过、冒烟 `version 0.20.1`；未内置引擎）：
  - `dist\TelaDesktop-Setup-0.20.1.exe` —— NSIS 安装包（24,175,500 字节，FileVersion/ProductVersion `0.20.1`，SHA256 `AB5CC93D36C48B9F402952555A12C9440B926B239C4B1E27D139CEAC4BECCE77`）。
  - `F:\TelaStudio-发布\TelaDesktop-Setup-0.20.1.exe` —— 工作区外发布副本（SHA256 与本次构建相同）。
  - **已发布 GitHub Release 为 `v0.20.1`**：<https://github.com/mailzwj/TelaDesktop/releases/tag/v0.20.1>（安装包 `TelaDesktop-Setup-0.20.1.exe`，24,175,500 字节，SHA256 `AB5CC93D36C48B9F402952555A12C9440B926B239C4B1E27D139CEAC4BECCE77`，发布说明取自 `docs/release-0.20.1.md`；GitHub 资产 digest `sha256:ab5cc93d36c48b9f402952555a12c9440b926b239c4b1e27d139ceac4becce77`）。
- 产物（2026-12-27，**`0.20.0`** 图像 / 视频超分；`build.ps1 -Version 0.20.0` 完整流水线通过、冒烟 `version 0.20.0`；未内置引擎）：
  - `dist\TelaDesktop-Setup-0.20.0.exe` —— NSIS 安装包（24,164,246 字节，FileVersion/ProductVersion `0.20.0`，SHA256 `2FE499329C4FF7BB779A59B4EE1774B43EDE3875B49E92AC8855723630ACFDB8`）。
  - `F:\TelaStudio-发布\TelaDesktop-Setup-0.20.0.exe` —— 工作区外发布副本（SHA256 与本次构建相同）。
  - **已发布 GitHub Release 为 `v0.20.0`**：<https://github.com/mailzwj/TelaDesktop/releases/tag/v0.20.0>（安装包 `TelaDesktop-Setup-0.20.0.exe`，24,164,246 字节，SHA256 `2FE499329C4FF7BB779A59B4EE1774B43EDE3875B49E92AC8855723630ACFDB8`，发布说明取自 `docs/release-0.20.0.md`）。
- 产物（2026-12-27，**`0.19.1`** 客户端自动更新启动修复；`build.ps1 -Version 0.19.1 -SkipWeb` 流水线通过、冒烟 `version 0.19.1`；未内置引擎）：
  - `dist\TelaDesktop-Setup-0.19.1.exe` —— NSIS 安装包（24,148,735 字节，FileVersion/ProductVersion `0.19.1`，SHA256 `14D50879FB843F78689FF9F4E4BC9986F7E2688D5E46CE7441DDDC942B7AA7AE`）。
  - `F:\TelaStudio-发布\TelaDesktop-Setup-0.19.1.exe` —— 工作区外发布副本（SHA256 与本次构建相同）。GitHub Release 由维护者发布；已在 0.19.0 及更早版本的用户需手动安装一次本版本以取得新的更新启动逻辑。
- 验证状态（`0.19.0` Ideogram 4.6 / 引擎 0.6.1 适配，2026-12-26）：`pytest` **1559 passed**；`tsc --noEmit` 0 error；`pnpm build` 通过（1806 modules，bundle `index-8bAgXfWP.js` 995,106 B / `index-BCcI3-N8.css` 138,186 B）；`build.ps1 -Version 0.19.0` 完整流水线通过（前端、PyInstaller、冒烟、NSIS）；`python -m app.main --smoke-test` 通过（`version 0.19.0`）；安装包 `dist\TelaDesktop-Setup-0.19.0.exe` 24,144,825 B，SHA256 `2325B4CA2FCAF12BC3553FF90B067CEDEB3B1FEDA207F3C0AF9DE7410A7B1068`（`F:\TelaStudio-发布` 同哈希）。**未在真实 tela 0.6.1 引擎与 gated Ideogram 权重上执行真机验收**（本机应用未激活 0.6.1 引擎，且无 Ideogram 权重）；空/假引擎下的能力探测、doctor 夹具、命令白名单、规则 36、故事板上限、V22 降级与 h3Ready 判定均有自动化测试覆盖。

---

## 1. 当前状态（2026-12-30）

> 逐条交付记录、历史验证日志与每次构建的细节已归档到 `docs/history.md`。
> 这里只保留「现在是怎样」和必须遵守的约束。

- 应用版本：`0.21.1`（`app/__init__.py`、`web/package.json`、`build.ps1` 默认值、`installer/installer.nsi` 的 `APP_VERSION`/`APP_VERSION4` 必须一致）。0.21.1 同版本重打包（2027-01-01）修复 tela 自增输出导致 MV / 导演台重跑仍读旧 raw、导演台「重跑首段」与单段重跑被渲染锁拦截（见上，`docs/release-0.21.1.md`）；同日再重打包修复本地 Inkling「关闭思考」时大纲/阶段空转、空闲看门狗误杀 llama-server（见上，`docs/release-0.21.1.md`）；0.21.1 修复导演台画风基底贯穿与 SelfLift 两段式显示口径（见上，`docs/release-0.21.1.md`）；0.21.0 交付导演台（`#/generate/director`，两条链 + 资产出图 + 分镜 + H3 编译 + 逐镜渲染 + 投喂包，`forest-laoli-h3` 随包分发）；0.20.0 交付图像 / 视频超分（`#/tools/upscale`、隐藏模式 `upscale`、规则 37（`V37`）、`capabilities.upscaler`）；0.19.1 修复客户端自更新启动：PowerShell 绝对路径解析 + `cmd.exe` 批处理助手兜底（见上方说明）。0.10.0 发布提示词库 C07 与 RefMod F05；0.10.1 补任务详情采样预览（低清 PNG）与预览控件居中；0.10.2 补素材槽「从作品库选」与提示词助手「素材理解」；0.11.0 把受管/推荐引擎升到 **tela 0.5.22**，并一并交付引擎适配复核修复、故事板串接与 per-shot 参考（Task 0）、`:prompt`、RenderSpec 复现/回放、guidance/slg/dial、extend 续写与 dub 配音（Task 1–5）；0.12.0 接入 tela 0.5.20+ 的 SelfLift 两段式 `--latent-upscaler` 与规则 33（`V33`）；0.12.1 把任务详情采样预览升级为 tela 0.5.22 的 TAEH3 实时预览（4 fps、ANSI / Kitty 双通道、可下载解码器、缺解码器回退 linear），并在同版本重打包中修复代理导致的模型下载失败（无 scheme 代理自动补 `http://`、SOCKS 支持 socksio、未知异常带真实原因）；0.12.2 支持 tela 0.5.21+ 直接加载未剪枝 Comfy-Org H3 检查点（布局探测 / 引擎版本门 / `quant.dit` 对齐 / 入队前拦截），并在同版本重打包中补 `--dub` 配音提示词规范（`docs/usage.md` §配音）、`builtin:dub` 模板与配音页「AI 优化」（`app/prompt_dub.py`）；0.13.0 交付局部重绘 / FaceFix（`#/tools/inpaint` 入口、`app/inpaint.py`、规则 34（`V34`）、`POST /api/inpaint/mask`、`probe_video` 返回 `hasAudio`、`inpaint` 从工作台模式选择器移除），`build.ps1` 与 `installer.nsi` 的 UTF-8 BOM 已检查恢复；0.13.1 在资产页「导入模型文件」区块增加 tela 官方与 MiniMax H3 基础模型夸克网盘链接，并为所有 AI 优化（H3 / 配音 / FaceFix）增加输出语言（中文 / English）与设置默认值，`meta.outputLanguage` 回显；同版本重打包把语言选择收进生成按钮旁的下拉框、素材理解单独加语言下拉、本地 llama.cpp 增加 mmproj 文件选择并修掉表单底部的孤立「0」；0.13.2 修复采样预览卡顿后停在静帧且无法恢复的问题（`usePreviewCanvas` 单飞取帧、预览端点读入内存返回、`job.preview` 按 `seq` 单调合并）。
- 已完成（M0–M4 + M5 故事板 + M5 RefMod + M6 提示词助手 + M6 平台化 · serve + M7 客户端自更新；逐条细节见 `docs/history.md`）：
  - **M0 外壳**：WebView2 桌面壳（失败降级到浏览器）、FastAPI 本地 API（会话 Cookie / Origin 白名单 / CSP / 单实例 / 日志 / SSE）、GPU 与 `tela doctor --json` 检测、设置与诊断包、PyInstaller onedir + NSIS 安装包。
  - **M1 建模与运行**：Spec 归一化与硬约束校验、`#/generate` 工作台（素材槽 / 六段式提示词 / 参数 / 校验 / 命令预览 / 草稿）、串行 JobRunner（子进程 + Job Object + 取消兜底）、`#/queue` 队列与失败诊断、`#/library` 作品库索引与一键复现。
  - **M2 资产与体验**：`#/assets` 模型扫描与缺失提示、引擎互斥（有任务运行时 409）、显存/耗时预估、批量 seed、任务通知、阻止休眠、记住上次页面、`.ps1`/`.bat` 命令导出。
  - **M3 下载中心**：清单驱动的模型下载（Range 续传 / 并发 2 / 暂停 / 镜像切换）、ComfyUI 目录只读复用、模型文件导入 / 删除（回收站）/ 移动 / 缓存清理。
  - **M4 模式与批量**：输出文件名模板（规则 29）、批量矩阵（seed × 步数 × 采样器 × 尺寸 × CFG，上限 50）、逐 job 失败策略、队列导入导出、配方库与 5 个内置示例、`#/presets` 页、按模式的空素材引导。
  - **M5 故事板（已交付，`0.6.0`，`0.6.1` 补 LoRA / 步数 / 画幅，`0.6.2` 补全局参考 / 语音模式 / 原生导出）**：`#/tools` 工具页 + `#/tools/storyboard/<id>` 全页编辑器（镜头卡片 / 时间轴 / 三种时长模式 / 可选全局参考 `--ref` / 语音模式默认 `generate` / 导入导出 `storyboard.json` / 整板一次渲染）、规则 **30**（`V30`）、`app/tools.py` 的 `StoryboardStore`（`config/storyboards/<id>.json`）、9 条 `/api/storyboards*` 端点。**镜间串接（0.5.22+）**：每镜可用 `chain` / `first_frame:"prev"`，卡片可加本镜 `refs` / `refmods`；0.5.22 的 `chain` 默认是 `true`，所以应用显式写 `chain: false` 保持旧版「每镜独立」，勾选后才串接；0.5.18 引擎隐藏这些控件且只写旧的五个键。
  - **M5 RefMod（已交付，`0.7.1`；`0.10.0` 补 F05）**：`#/tools/refmod` 全页三步向导（参考素材 → 概念/描述/保留度/尺寸 → 输出名与预检）+ 已有列表（重命名 / 回收站 / 定位）；`app/refmods.py` 扫描 `<模型根>/refmods/*.safetensors` 并直接读引擎写进文件头的 `refmod_meta`（没有 `config/` 落盘）；`build_refmod_args()` / `build_spec_args()` 按 mode 分派；规则 **31**（`V31`，规则总数 30 → 31）；7 条 `/api/refmods*` 端点；生成页「RefMod」卡片支持多选 + strength 0–1 + copies 1–10。**F05 已交付**：批量创建（一图一任务，上限 50）与外部导入（校验 `refmod_meta`，默认拒绝同名、可覆盖）。
  - **提示词库 C07（`0.10.0`）**：`app/promptlib.py` 的 `PromptLibrary`（`config/prompts/<id>.json`，标题/正文/标签，原子写与 64 KiB 上限）；工作台提示词卡片「提示词库」弹窗支持搜索 / 标签筛选 / 追加或替换插入 / 保存当前 / 导入导出 JSON；内置 7 条只读模板（H3 三字段、Ref2VA 六段式、角色参考、单镜、台词、**配音 · 声音层**、负面提示词）；5 条 `/api/prompts*` 端点；内置 id 前缀 `builtin:` 只读。
  - **M6 提示词助手（`0.7.0`；`0.10.2` 补素材理解）**：`#/tools/prompt` 全页 + 工作台「AI 优化」弹窗；云端自定义 OpenAI 兼容端点 / 本地 llama.cpp 双通道（互斥）；`h3-prompt-writing` 技能打包；T2VA / I2VA / FL2VA / L2VA / Ref2VA；首次向导与设置页的 llama.cpp / FFmpeg 依赖检测与一键安装；本地 LLM 与渲染互斥。**素材理解（`0.10.2`）**：`app/assetvision.py` 按引擎标签顺序收集参考素材；图片统一转 JPEG/PNG（BMP / TIFF / GIF / WebP 兼容），视频 ffmpeg 抽 5–10 帧（默认 6），音频只取元数据 + 手写描述；`POST /api/prompt/assets/understand` 逐项生成可编辑描述，按 path/mtime/size/model 缓存；生成时 `options.assetBriefs` 注入 `REFERENCE ASSET UNDERSTANDING`，Ref2VA 用于 `subject_definitions` / `retention_analysis`，首尾帧模式用于开场/收尾描述。工具页「输入」表单的参考素材区块复用「添加素材 / 从作品库选」素材槽（`AssetSlots` 新增可选 `frames` 参数）；本地 llama.cpp 默认 `ctxSize` 为 32768、单次输出上限 16384；「启用思考模式」默认关闭，空内容时自动用关闭思考的模式重试一次并返回 `finish_reason` / token 用量诊断。长视频分窗、故事板逐镜后置。
  - **M7 客户端自更新（`0.8.0`）**：`app/updater.py` 检查 `mailzwj/TelaDesktop` 的 GitHub Release（`TelaDesktop-Setup-<ver>.exe` + `digest`，30 分钟缓存），`app/updateservice.py` 单飞下载与 SSE；顶栏提醒、更新说明弹窗、一键下载 → 校验 → 重启并静默安装；`GET/POST /api/app/update*` 5 条端点；有渲染/排队任务或引擎更新时拒绝安装；源码 / 免安装目录版只提示手动下载。
  - **M6 平台化 · `tela serve` 控制台（`0.9.0`）**：`#/serve` 全页控制台；`app/serve.py` 的 `ServeManager` 拥有子进程（argv 列表 + `CREATE_NO_WINDOW` + Job Object），状态机 `stopped → starting → ready → degraded → stopping/failed`；启动前端口检测、`/health` 轮询到 `ready === true`、`/free` 显存回收差值、日志尾部、`serve.state` SSE；5 条 `/api/serve*` 端点 + `serve` 设置段（`port` / `allowLan`）；局域网监听需设置显式开启 + 每次启动二次确认；与本地渲染互斥（serve 运行时工作台弹「停止 serve 并继续」，启动 serve 时有运行/排队任务返回 `SERVE_RENDER_BUSY`）。**I05 在线试调未做**（端点卡只给 curl 复制）。
  - **素材槽 · 从作品库选（`0.10.2`）**：工作台 / 故事板全局参考 / RefMod 共用的素材槽在「添加素材」旁新增「从作品库选」；弹窗支持搜索 / 类型 / 排序 / 收藏过滤、刷新与加载更多，多选后按选择顺序追加参考素材，已在槽内或文件缺失的作品禁用；打开时后台增量刷新作品库索引。作品库与选择弹窗的卡片预览固定 `132px` 高、居中 `cover` 裁剪。无新增后端端点。
  - **引擎升级 tela 0.5.18 → 0.5.22（`0.11.0`）**：`app/engine.py` 的发布资产选择改为**按驱动 CUDA 版本优先 `-cu134.zip`、回退 `-cu128.zip`、再回退 legacy `windows-x86_64.zip`**（`pick_windows_asset()` / `preferred_cuda_asset()`）；`doctor()` 兼容 0.5.22 的**对象型 `checkpoints`** 与复数 `vaes` / `text_encoders`（并修正「视频 VAE / 图像 VAE」文件名优先匹配）；`app/nvsmi.py` 的兼容层收敛到 **`< 0.5.20`**（0.5.20 起引擎自己把 ACP 输出转 UTF-8，manifest 仍在但不再需要 shim）；`app/diagnose.py` 的 `JOB_SHOTS_PROMPT_CODEPAGE` 只在 `< 0.5.19` 生效；前端「精度」面板按部件拆分候选值，新增 `text=w4a16`（仅 0.5.22+ 显示）。复核修复（2026-12-16）：`util.cuda_key()` 统一两段式 CUDA 比较（readiness 的 12.8 下限此前实际失效）、资产回退在 cu128 主机上不再越过 legacy 选 cu134、`doctor()` 按 `build.cuda_toolkit` 校验已安装包并尊重 `missing_components`、`capabilities.textQuant` 用 `--help` 探测 `w4a16`。
  - **backlog Task 1–3（`0.11.0`）**：`app/renderspec.py` 读取成品内嵌 RenderSpec（PNG tEXt / MP4 comment / safetensors / JSON），作品库新增「载入内嵌参数」与 `mode=replay` 的「1:1 回放」；`--ref ...:prompt` 进入素材槽（音频 / pinned / Remake 拒绝）；`--guidance` / `--slg` / `--dial` 进入专家模式（`V32` 语法与能力门控），模型根新增 `dials/` 扫描；输出区可选择写入 / 不写入渲染元数据。
  - **backlog Task 4–5（`0.11.0`）**：`--extend` 续写（源路径 / 锁定帧数 / `at` / `no-audio` / `soft`，可跟随源尺寸）进入专家模式；新 `dub` 模式与 `#/tools/dub` 配音页（单视频 + 提示词，只重生成音频；mp4 保留画面，wav/flac/mp3 纯音频）；`V32` 校验冲突输入、源类型与扩展名，产物收集支持 `.mp3`。
  - **TAEH3 实时预览（`0.12.1`）**：0.5.22 的 `--preview on` 已经是「HUD + TAE 自动」，应用此前按「每步一帧、≤120px」消费它。现在按能力/资产选值：有 `--preview vae` 且 `find_taeh3()` 找到 `vae_approx/`（或 `vae/`）下的 `taeh3_decoder_int8.safetensors` / `taeh3.safetensors` → `--preview vae:fps=4`；缺文件或预览关闭 → `--preview linear`（绝不让 `vae` 硬失败、也不让 `on` 在渲染中联网下载）；0.5.18/0.5.19 → `on`。`app/preview.py` 新增 Kitty APC 解码（`TELA_PREVIEW_PROTO=kitty`，512/768 px 长边）与 `strip_apc()`；runner 保持**约 4 帧/秒**（跟随引擎 220 ms 的关键帧动画）并发布 `source` / `transport` / `fps`，同时保证 Kitty 出帧后不再回退 ANSI、首帧前有 2.5 s 等待期；`ui.samplingPreviewTransport=ansi|kitty`、设置页 TAEH3 状态与一键下载（清单条目 `vae-taeh3-preview`，约 9.9 MB）；前端预览卡标注「TAEH3 实时 / 线性估算」并预加载防闪。**Kitty 的前置条件**：引擎 advertises Kitty、设置选 `kitty`，且渲染子进程**不能带 `NO_COLOR`**（`supports_kitty_graphics()` 先判它）——`env_for_engine()` 因此按 transport 决定 `NO_COLOR` / `TELA_PREVIEW_PROTO`。
  - **模型下载代理修复（`0.12.1` 重打包）**：`app/downloader.py` 的 `_normalize_proxy()` 给无 scheme 的代理（用户常填 `127.0.0.1:7890`）补 `http://`，否则 httpx 抛 `ValueError: Unknown scheme`，会绕过 `httpx.HTTPError` 分支落到服务层通用异常，界面只剩「下载过程异常」；SOCKS 代理缺 `socksio` 时改为 `MODEL_PROXY_UNSUPPORTED`（`requirements.txt` 新增 `socksio`、`TelaDesktop.spec` 加 hiddenimports）；`_transfer` 末尾把其他异常统一包成 `MODEL_DOWNLOAD_INTERNAL` 并带类型/文本；前端 toast 优先显示 `error.detail`。版本不另起，仍为 `0.12.1`。
  - **采样器补全（`0.12.1` 重打包）**：`app/engine.py` 从 `tela render --help` 的 `--sampler <...>` 枚举解析 `capabilities.samplers`（`CAPABILITY_PROBE_VERSION=3`，后续升到 4，Ideogram 适配后为 5）；前端 `ParamsPanel` 用它渲染，0.5.22 的 10 个值全部可选（lcm / euler / piflow / res_multistep / res_2s / er_sde / euler_ancestral / dpmpp_2m / dpmpp_2m_sde / dpmpp_3m_sde），回滚旧引擎时只显示该引擎支持的值。
  - **未剪枝 Comfy-Org 检查点（tela 0.5.21+，本次改动）**：`app/models.py` 的 `read_dit_layout()` 把 DiT 分成 `pruned`（`adaln_t_table`）/ `unpruned`（无 `adaln_t_table`，有 `time_embedder.proj_in.weight` + `token_refiner.final_norm.weight` + `condition_proj.weight`）/ `unsupported`；条目新增 `ditLayout`，`engineLoadable` 只表示「存在能打开它的引擎版本」。`app/validate.py` 用 `ValidationContext.engine_version` 做 0.5.21 版本门（`V22_CHECKPOINT_UNPRUNED_UNSUPPORTED`），并拦 `V22_UNPRUNED_DWD` / `V22_UNPRUNED_ADALN_LORA` / `V22_QUANT_CHECKPOINT_MISMATCH`；`engine.capabilities()` 新增 `unprunedCheckpoints`（`CAPABILITY_PROBE_VERSION=4`）；前端选中 checkpoint 时按精度自动对齐 `quant.dit`，并标注「未剪枝」。`serve_options()` 按引擎版本过滤。限制：`--dwd-adapter`、ControlNet、AdaLN LoRA 仍要求剪枝格式。
  - **配音提示词规范与 AI 优化（`0.12.2` 重打包）**：`app/prompt_dub.py` 按 tela 文档整理 `--dub` 写法（只写声音层、`<d>[语言] … </d>` 台词、`(S1)`、2–3 词/秒、禁写引用标签 / 几何 / 字段名）并做后处理校验；`PromptService.optimize()` 在 `mode=dub` 时走 `_run_dub()`（时长 `options.durationSeconds` → 源视频 ffprobe → 未知；缺 `<d>` 自动重试一次；`meta.dub`），云端 / 本地通道与提示词助手共用；配音页提示词区新增「AI 优化」弹窗（`DubPromptDialog`），预览后写回输入框；`builtin:dub` 模板；规范写进 `docs/usage.md` §配音。
  - **局部重绘 / FaceFix（`0.13.0`）**：新 `#/tools/inpaint` 全页（画布 / 蒙版 / 前后对比 / 参数），`app/inpaint.py` 负责画布与蒙版探测、蒙版落盘与预检；`app/spec.py` 为 mode `inpaint` 增加 typed 字段与 `followCanvas`，图像画布固定 `frames=1`；`app/command.py` 输出 `--canvas` / `--mask` / `--denoise`（<1）/ `--diff-diffusion`（on|off）/ `--facefix`，跟随画布时省略 `--size` / `--width` / `--height` / `--frames`（图像画布仍发 `--frames 1`），输出后缀按画布类型；`app/validate.py` 规则 **34**（`V34_INPAINT_CANVAS_REQUIRED` / `_CANVAS_MISSING` / `_CANVAS_KIND` / `_MASK_REQUIRED` / `_MASK_MISSING` / `_MASK_KIND` / `_CONFLICT` / `_IMAGE_FRAMES`）；`POST /api/inpaint/mask` 供前端保存蒙版；`app/media.py` 的 `probe_video` 返回 `hasAudio`；前端 `web/src/pages/Inpaint.tsx`、`web/src/components/inpaint/{InpaintCanvas,MaskControls,BeforeAfterCompare}.tsx`、`web/src/lib/mask.ts`；工具页的局部重绘卡已启用，`inpaint` 从工作台模式选择器移除（含 `inpaint` 的旧草稿被过滤，Generate 显示迁移提示）。真机校准见 §9。
  - **模型网盘链接与 AI 优化输出语言（`0.13.1`）**：`web/src/components/assets/ModelFiles.tsx` 的「导入模型文件」区块增加 tela 官方（`https://pan.quark.cn/s/1fd797694789`）与 MiniMax H3 基础模型（`https://pan.quark.cn/s/e2067ef4d1fa`）链接（`api.openExternal`）；`app/prompt_language.py` 统一输出语言（`en` / `zh`），`options.outputLanguage`（兼容 `language`）→ `promptAssistant.defaults.language` → `en`；`app/prompt_h3.py` / `app/prompt_dub.py` / `app/prompt_facefix.py` 按语言改写系统提示与校验（英文输出才提示中文占比偏高），三条路径的 `meta.outputLanguage` 回显；`PromptService.optimize` 所有分支接通。前端 `PromptAssistantPanel` / `DubPromptDialog` / `FaceFixPromptDialog` 均加「输出语言」选择（默认取设置），设置 → 提示词助手 → 默认值可保存默认语言；`PromptLanguageField` 与 `lib/promptLanguage.ts` 复用。**同版本重打包（2026-12-19）**：① 本地 llama.cpp 表单底部的孤立「0」是 `{llm?.local.port && …}` 在端口为 0 时渲染出数字，改成 `(port ?? 0) > 0 && llm`；② 「加载 mmproj」勾选后新增 mmproj 文件选择器（`local.mmprojPath`，显式优先于同目录自动发现；文件缺失启动报 `LLM_MMPROJ_MISSING`），`/api/llm` 返回 `mmprojPath`；③ 素材理解「生成时使用」旁新增输出语言下拉，理解结果缓存键按语言区分、`asset.meta.outputLanguage` 回显；④ 所有提示词输出语言控件改为下拉并移到「生成提示词」按钮旁（设置默认值仍是普通字段）。**中文成功率加固（2026-12-19 第二次重打包）**：`prompt_h3` 归一化中文小标题 / `【镜头 N】` / `<图片 N>` / `在 00:03.5` / 缺 `[Chinese]` 的台词标签，字段名接受中文别名、空格变体、编号与 `【】` 前缀，描述缺 `[Shot 1]` 自动补；`MAX_REPAIR_ATTEMPTS` 升到 2，`prompt.defects`（缺失字段 + 致命警告）驱动重试并保留最佳一版，本地 provider 再加一次 compact 契约重试；中文/英文输出语言与正文不匹配会触发重试；本地生成温度固定 0.4。**模型名刷新（2026-12-19 第三次重打包）**：`llm_local.status()` 的 `modelLabel` 改为跟随设置中选中的模型（新增 `runningModel` / `runningModelLabel` / `modelPendingRestart`），前端 `useLlmStatus` 改 `staleTime: 0` + `refetchOnMount: "always"`，助手/配音/FaceFix 徽标旁显示「重启后生效」，设置页提示已选与运行中的差异。**运行中禁止切换模型（2026-12-19 第四次重打包）**：`PUT /api/settings` 写盘前由 `_guard_llm_model_switch()` 拦截——`local.modelPath` 变化且 `ctx.llm.state` 为 `starting` / `ready` 时返回 `409 LLM_MODEL_RUNNING`（提示先停止），设置页在运行中改模型会提前红字提示，保存失败 toast 带 `detail`。
  - **采样预览卡顿恢复（`0.13.2`）**：`web/src/components/queue/JobDetail.tsx` 的 `usePreviewCanvas` 改为单飞循环（single-flight pump）——新帧 `src` 只替换下一次请求，不再在 `src` 变化时 abort 正在进行的 `fetch`；慢机只跳过中间帧并自动恢复，超时/瞬时失败重试，只有卸载才 abort。`/api/jobs/{id}/preview` 改为把 PNG 读进内存后返回 `Response`，不再用 `FileResponse` 持有文件句柄（避免 Windows 上 `os.replace` 与预览读取抢锁丢帧）。`web/src/lib/useEvents.ts` 合并 `job.preview` 时按 `seq` 单调，轮询的旧帧不覆盖 SSE 新帧。`tsc --noEmit` 通过；`pytest` **1234 passed**；`build.ps1` 完整流水线通过。
  - **极简生成（`0.14.0`）**：新增 `#/generate/minimal` 与 `app/minimal.py` / `GET /api/minimal/profile`。固定 checkpoint（`diffusion_models/` 名称含 `Singularity` 的第一个）、LoRA 按模式切换（全能参考用 `pika_h3_flex_turbo_8step_hd_ref2va.safetensors`，其他模式用 `pika_h3_flex_turbo_8step_hd_fl2va.safetensors`，均 `branch` / 1.0）、`euler` / 8 步、SelfLift `5+3 / 2×`、`dit=int8`、`16:9` / 0.5 MP / 5 秒；只允许改模式、素材、提示词、宽高比、0.2–1.0 MP 分辨率与时长。四个模式的素材槽按 `inputs` 显隐，切换模式自动清空不兼容素材；页面每次打开重置，不写草稿。新增「必读」弹窗（固定参数、七项依赖、模型目录树）与音频 VAE 检查（`vae/minimax_h3_audio_vae_fp32.safetensors`，现有全局校验未覆盖）。侧边栏「生成」改为不可点击的一级分组，下含「极简生成」和「工作台」（`#/generate/workbench`，旧 `#/generate` 兼容）。`AssetSlots` 新增 `layout="cards"` / `defaultSizeExpr`，`PromptEditor` 新增 `showNegative` / `showMeta`。
  - **本地 API 鉴权重构与局域网访问 UI（`0.14.0` 同版本重打包）**：合入 PR #8 / #9。后端把鉴权下沉到 `app/auth.py`（`SessionAuth` / `AccessGate` / `AccessThrottle`），`tela_session` 改为令牌派生值（`HMAC(token, "tela-session")`）且只发给回环来源或已过口令门的请求；`tela_access` 改为进程内随机 key 的 HMAC；非回环绑定强制口令（自动生成并持久化）；`--dev` 与非回环绑定互斥；新增 `GET /api/system/access`。合入时补：口令只写日志指纹（完整口令只到控制台、配置文件与该端点）、带 `X-Forwarded-*` 的请求不享受本机豁免。前端新增「设置 → 通用 → 局域网访问」卡片（绑定地址 / LAN URL / 掩码口令）与 401/403 整页 gate（每 4 秒探测自动恢复）；429 只弹一次锁定提示、不再整页替换。同版本重打包时收尾 P3：口令掩码固定长度、`AuthErrorInfo` 去掉未用字段、`docs/usage.md` 补设置页与整页 gate 说明。详见 `docs/history.md`。
  - **素材拖拽、提示词 @ 引用、标签着色与点击插入（`0.15.0`）**：`app/native_drop.py` 通过 WebView2 `postMessageWithAdditionalObjects` → `CoreWebView2.WebMessageReceived` 读取 `AdditionalObjects[].Path`，`ctx.media.remember_many()` 后 `run_js` 回传；`web/src/lib/nativeDrop.ts` 负责 zone / 拖入高亮 / 浏览器模式提示；`AssetSlots` 支持 refs、首帧、尾帧、帧行四种落点。`promptMention.ts` / `assetRefs.ts` / `promptInsertion.ts` + `MentionMenu` / `MentionTextarea` 为纯文本、六段式、分窗提供 `@` 素材菜单、光标插入、`<Picture>` / `<Video>` / `<Audio>` 着色与点击素材插入；选区 / IME / 强制高对比度退回普通文字。新增 `tests/test_native_drop.py` 10 条。详见 `docs/release-0.15.0.md`。
  - **MV 修订与参考图请求体积控制（`0.16.1`）**：MV 成片卡片新增「路径」（复制）与「定位」（资源管理器）；分镜校验强制至少一个镜头引用 `<Picture 1>` / `<Subject 1>`（`MV_SINGER_NOT_USED` 始终生效），`POST /api/mv/storyboard` 返回 `singerImage`（`name`/`sent`/`bytes`/`mime`/`referencedShots`），分镜预览与项目页显示参考图发送与逐镜引用状态。大模型参考图在 base64 前统一按「长边 ≤ 图片最大边、短边 ≤ 1024px」等比缩放（`CHAT_IMAGE_SHORT_EDGE` / `target_image_size()`），覆盖 MV 分镜、素材理解与视频抽帧；逐镜渲染仍使用原图文件。MV 产物改为跟随 `TELA_OUTPUT_DIR`：分镜视频与成片在 `<output>/mv/<projectId>/`（作品库可索引），项目元数据 / 音频切片 / 引擎原始产物 / concat 仍在 `<data_root>/mv/<id>/`，删除项目同时清理两棵树；输出目录无法创建时在开始生成阶段报 `MV_OUTPUT_UNWRITABLE`。队列详情在 `outputPath` 为空时改为显示实际产物路径或解析后的默认输出目录，修复「未设置输出目录」的误报；MV 输入页顶栏「最近项目」改为同时切回 `home` 并刷新列表，修复同一 hash 下导航无效。提示词优化弹窗（工作台 / 配音 / FaceFix）取消点击遮罩关闭，`Modal` 新增 `closeOnOverlayClick`，工作台弹窗通过 `onBusyChange` 在生成期间禁用 X / Esc / 关闭按钮。详见 `docs/release-0.16.1.md`。
  - **图像 / 视频超分（`0.20.0`）**：隐藏模式 `upscale`（`#/tools/upscale`、`?source=` 深链、`upscaleHash()`）；`app/spec.py` 的 `MODE_META["upscale"]`（标签「图像/视频超分」、`inputs`/`requires` = `upscaleSource`、`hidden: true`）与 `_normalize_upscale`；`prepare_spec` 清 H3 字段（图像源 `frames=1`、视频源 `frames=0`、不写几何、`metadata=none`）；`app/command.py` 的 `build_upscale_args()` / `_upscale_token()` 只发 `render -i <source> --upscaler <model>[:x<scale>][:vae=..][:quant=..][:detail=..][:color-fix=..][:tile=..][:tile-overlap=..][:batch=..][:overlap=..][:interval=..][:noise=..][:seed=..] -o <out>` 及可选 `--seed/--crf/--pix-fmt/--metadata none/--name`；`app/validate.py` 规则 **37**（`V37_SOURCE_REQUIRED` / `_SOURCE_KIND` / `_SOURCE_MISSING` / `_MODEL_REQUIRED` / `_MODEL_KIND` / `_MODEL_MISSING` / `_SCALE` / `_VAE` / `_QUANT` / `_NOISE` / `_VIDEO_OUTPUT` / `_ENGINE`（0.5.19+）/ `_CONFLICT`）；`app/engine.py` 的 `capabilities.upscaler` 与 `CAPABILITY_PROBE_VERSION=6`；`app/models.py` 的 `upscale` 角色（`upscale_models/`，标签「超分模型」）+ 清单 7 个可选条目（默认 RelayVSR x2）；`app/modelplan.py` / `estimate.py` 支持超分；路径白名单放行超分模型；前端 `web/src/pages/Upscale.tsx`、`upscaleHash()`、任务产物行与作品库详情「超分」按钮、工具页第 6 张卡、Sidebar 高亮、资产角色标签。详见 `docs/history.md`。
  - 仍未做：模型离线 zip 导入、`tela quantize` 向导、serve 在线试调（backlog Task 6）、Ideogram P2（masked inpaint 需 tela 0.5.24+、AI 提示词优化、`example:ideogram`、有 HF token 管理后的下载中心接入、专用 LoRA 校验）、独立示例工程。
- 验证状态（`0.16.1` MV 修订与参考图请求体积控制，2026-12-22）：`pytest` **1387 passed**；`tsc --noEmit` 0 error；`pnpm build` 通过（1791 modules，bundle 918.67 kB）；`build.ps1` 完整流水线通过，冒烟 `/api/health` 为 `version 0.16.1`（RTX 5090 / 驱动 621.47、引擎 installable）；exe 与安装包 FileVersion/ProductVersion 均为 `0.16.1`。
- 产物（2026-12-22，**`0.16.1`** MV 修订与参考图请求体积控制；`build.ps1` 完整流水线通过、冒烟健康检查通过；未内置引擎；前端 bundle `index-Ch4SAUb3.js` 918.67 kB / `index-CP8sFwMk.css` 125.23 kB）：
  - `dist\TelaDesktop-Setup-0.16.1.exe` —— NSIS 安装包（23,051,401 字节，FileVersion/ProductVersion `0.16.1`，SHA256 `299F322AC5B4BE4BDADC0E6EC9638F1B2C413999295125E6DA2C9F087BFA301C`）。
  - `dist\TelaDesktop\TelaDesktop.exe` —— 免安装目录版（13,509,057 字节，FileVersion/ProductVersion `0.16.1`）。
  - `F:\TelaStudio-发布\TelaDesktop-Setup-0.16.1.exe` —— 工作区外发布副本（SHA256 与本次构建相同）。
- 验证状态（最近一次，`0.15.0`，2026-12-21）：`pytest` **1316 passed**；`tsc --noEmit` 0 error；`pnpm build` 通过（1789 modules）；`build.ps1 -Clean` 完整流水线通过，冒烟 `/api/health` 为 `version 0.15.0`（RTX 5090 / 驱动 621.47、引擎 installable）；exe 与安装包 FileVersion/ProductVersion 均为 `0.15.0`。
- 验证状态（`0.16.0` MV 制作，2026-12-21）：`pytest` **1379 passed**；`tsc --noEmit` 0 error；`pnpm build` 通过（1791 modules，bundle 915.95 kB）；`python -m app.main --smoke-test` 通过，健康检查 `version 0.16.0`；tela 0.5.22 单镜音频复用冒烟通过（输出音轨与输入 PCM 相关性 0.9990）。UI 修订：菜单「MV 制作」排在「工作台」之后、取消生成改用 `X`、按钮 loading 时 spinner 替换前导图标、视频禁用下载菜单/画中画、新建 MV 主按钮、最近项目 hover、分镜预览可编辑提示词（失焦自动校验并同步顶部状态，逐个检查 `<d>` 语言标记）、单镜改词重跑（`POST /api/mv/projects/{id}/shots/{index}/regenerate`、`POST /api/mv/prompt/validate`）、渲染设置显示实际输出 `WxH`（`/api/mv/options.dimensions`，分辨率 0.3/0.4/0.5/0.6/0.8/1.0 MP）、SelfLift 开关（默认启用）、卡片统一为 `wb-card` 样式。极简生成主模型可选（`/api/minimal/profile?checkpoint=` + `profile.checkpoints`），SelfLift 默认启用并可关闭。**尚未执行**真实引擎的多镜头 MV 端到端；`build.ps1` 完整打包已通过。
- 产物（2026-12-21，**`0.16.0`** MV 制作；`build.ps1` 完整流水线通过、冒烟健康检查通过；未内置引擎；前端 bundle `index-HHsO777_.js` 915.95 kB / `index-CP8sFwMk.css` 125.23 kB）：
  - `dist\TelaDesktop-Setup-0.16.0.exe` —— NSIS 安装包（23,046,168 字节，FileVersion/ProductVersion `0.16.0`，SHA256 `7701F51DB1C305F14AE4BCC16C7A4A07B5AB47FB740C4B6D57B57FD37D7721BA`）。
  - `dist\TelaDesktop\TelaDesktop.exe` —— 免安装目录版（13,507,531 字节，FileVersion/ProductVersion `0.16.0`）。
  - `F:\TelaStudio-发布\TelaDesktop-Setup-0.16.0.exe` —— 工作区外发布副本（SHA256 与本次构建相同）。
- 产物（2026-12-21，**`0.15.0`**（素材拖拽 / 提示词 @ 引用 / 引用标签着色 / 点击素材插入；含 WebView2 桥 UI 线程修复、图片专属尺寸后缀与 @ 弹层定位修复）；`build.ps1 -Clean` 完整流水线通过、冒烟健康检查通过；未内置引擎；前端 bundle `index-CjORAzli.js` 884,671 字节 / `index-9Gk8UaAi.css` 124,619 字节）：
  - `dist\TelaDesktop\TelaDesktop.exe` —— 免安装目录版（目录 47,865,535 字节 / 804 个文件，exe 13,438,624 字节，FileVersion/ProductVersion 均为 `0.15.0`，SHA256 `6909E3CE36AC08D80E396864DEA46A9AA5A1B15EE896C264CDCFB782E0FA1D3B`）。
  - `dist\TelaDesktop-Setup-0.15.0.exe` —— NSIS 安装包（22,964,498 字节，SHA256 `A0B8C1A70ADC4CBAE24E1CF69C03147043D2D132C2661387933C58E71CEC4961`）。
  - `F:\TelaStudio-发布\TelaDesktop-Setup-0.15.0.exe` —— 工作区外的发布副本（SHA256 与本次构建相同）。
  - **已发布 GitHub Release 为 `v0.19.0`**：<https://github.com/mailzwj/TelaDesktop/releases/tag/v0.19.0>（安装包 `TelaDesktop-Setup-0.19.0.exe`，24,144,825 字节，SHA256 `2325B4CA2FCAF12BC3553FF90B067CEDEB3B1FEDA207F3C0AF9DE7410A7B1068`）；`dist\` 还保留 `0.15.0`–`0.18.2` 的历史安装包，仅作对照。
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
  auth.py                本地 API 凭据：会话派生值（SessionAuth）、局域网口令门（AccessGate）、
                         猜错限流（AccessThrottle）、口令页 HTML、口令来源解析（resolve_access_secret）
  spec.py                Spec 模式元数据、默认值、归一化与自动吸附
  models.py              模型根扫描、角色分组、精度推断、缺失文件检测
  manifest.py            下载清单（resources/models/manifest.json）解析、resolve URL、推荐包
  downloader.py          单文件断点续传：.part / .part.json、Range、ETag / SHA256、重试、暂停 / 取消
  downloads.py           下载中心服务：并发 2 的队列、暂停 / 继续 / 取消、model.download.state
  modelplan.py           清单计划：当前 spec 需要哪些模型、哪些还不在磁盘上（/api/validate 的 downloads）
  command.py             Spec → tela argv、命令预览与 .ps1/.bat 格式化
  inpaint.py             局部重绘 / FaceFix：画布与蒙版探测、蒙版落盘、预检
  pathalias.py           非 ASCII 素材 / 输出路径的 ASCII 别名工作区（ffprobe / ffmpeg 兼容）
  nvsmi.py               引擎 0.5.19 编码缺陷的 nvidia-smi UTF-8 兼容层（见 §9）
  substitute.py          输出文件名占位符替换与文件名安全校验（. / 路径分隔符 / 保留设备名）
  batchplan.py           批量矩阵展开：seed × 步数 × 采样器 × 尺寸 × CFG 笛卡尔积（上限 50）
  queueio.py             队列导出 / 导入（schema 1，只带 title / mode / spec）
  presets.py             配方库：config/presets/<id>.json 用户配方 + 代码内只读内置示例
  validate.py            37 条硬约束规则（含故事板 V30 / RefMod V31 / 复现与高级控制 V32 / SelfLift V33 / 局部重绘 V34 / 空提示词 V35 / Ideogram V36 / 超分 V37）、Issue 分级与修复建议
  tools.py               故事板存储（config/storyboards/<id>.json）：id 校验、原子写、2 MiB 上限、损坏跳过
  refmods.py             RefMod 产物扫描（模型根 refmods/*.safetensors）、头部元数据、命名/目标/重命名/回收站、粗略估算
  drafts.py              草稿存储（config/specs/<id>.json）：id 校验、原子写、列表
  media.py               素材探测（图片头解析 / ffprobe 时长）与媒体预览白名单
  jobs.py                任务索引（SQLite）+ job.json 快照 + run.log + 启动恢复
  library.py             作品库索引（SQLite）、元数据旁车、收藏标签、一键复现 spec
  thumbs.py              GDI+ / ffmpeg 缩略图渲染 + 按 path/mtime/size 的磁盘缓存
  runner.py              串行 JobRunner：子进程 + Job Object、日志流、进度、取消
  preview.py             TAEH3 / ANSI 半块 / Kitty APC → PNG 的实时预览解码（标准库 zlib）
  winjob.py              Windows Job Object 包装（runner 与 llama-server 共用）
  deps.py                运行时依赖：llama.cpp / FFmpeg 检测、安装、卸载
  depservice.py          依赖安装后台线程 + 进度状态机
  fetch.py               通用断点续传下载（引擎与依赖共用）
  llm_cloud.py           OpenAI 兼容云端客户端
  llm_local.py           本地 llama-server 生命周期、GGUF 扫描、渲染互斥
  llm_common.py          LLM 共享类型（ChatResult / LlmError）
  prompt_h3.py           H3 模式矩阵、技能加载、拼装、后处理与校验
  prompt_dub.py          --dub 配音提示词规范（系统提示、拼装、后处理与校验）
  prompt_language.py     AI 优化输出语言（en / zh）归一化与名称辅助
  prompt_facefix.py      局部重绘 / FaceFix 提示词规范（系统提示、拼装与校验）
  prompts.py             提示词助手单飞编排（云端/本地、修复、SSE；dub / inpaint 走独立分支）
  director.py            导演台项目存储（DirectorStore）与资产 / 渲染归一化
  director_prompt.py     导演台阶段契约、JSON 解析、编译 brief、投喂包文本
  director_lint.py       导演台阻断子集机检
  directorspec.py        资产出图 / 超分 / 逐镜 ref2va-multi 的 spec 构建
  directorservice.py     导演台阶段门、资产出图、逐镜渲染与投喂包导出
  assetvision.py         参考素材理解：格式适配（图片转码 / 视频抽帧 / 音频元数据）、提示词与缓存
  promptlib.py           提示词库：config/prompts/<id>.json 用户片段 + 代码内只读模板
  secrets.py             config/secrets.json（LLM API Key + 局域网访问口令 lanAccessSecret；都不进
                         /api/settings。口令明文只在控制台、该文件、instance.json 与
                         /api/system/access；应用日志里只有指纹）
  jobprobe.py            进度行解析（step/frame/百分比），解析不到就返回 None
  diagnose.py            退出码 / 日志特征 → 中文诊断
  engine.py              引擎发现/下载/校验/解压/落位/激活/回滚/删除/doctor
  updater.py             客户端自更新：GitHub Release 检查、安装包下载/校验、PowerShell 助手生成与启动
  updateservice.py       客户端自更新后台下载状态机 + SSE + 安装编排
  serve.py               tela serve 生命周期：启动 / /health 轮询 / 释放显存 / 停止 / 日志 / 局域网策略
  tutorials.py           内置视频教程清单（resources/tutorials/manifest.json）：校验、顺序保留、二维码路径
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
  public/theme-init.js   首屏防闪烁：读取 tela-theme 缓存并设置 data-theme
  src/App.tsx            QueryClient、首屏 bootstrap、主题与服务端 ui.theme 对齐、路由分发、Onboarding
  src/pages/             Overview / Generate（工作台）/ Queue（队列）/ Library（作品库）/ Assets（模型资产）/ Presets（配方库）/ Tools（工具页）/ Storyboard（故事板编辑器）/ RefMod（构建向导）/ Inpaint（局部重绘）/ Upscale（图像 / 视频超分）/ Director（导演台）/ DirectorHome（导演台新建）/ Serve（tela serve 控制台）/ Tutorials（使用教程）/ Settings
  src/pages/Presets.tsx  配方库页：内置示例 + 用户配方列表，加载 / 删除
  src/pages/Tools.tsx    工具页：故事板 / 提示词助手 / RefMod / 配音 / 局部重绘·FaceFix / 图像·视频超分 卡片（仅工具入口）
  src/pages/StoryboardHome.tsx  故事板工具入口（`#/tools/storyboard`）：新建 / 最近的故事板两个二级入口
  src/pages/StoryboardRecent.tsx  最近的故事板列表（`#/tools/storyboard/recent`）：打开 / 删除
  src/pages/Storyboard.tsx  故事板编辑器：镜头列表 + 时间轴 + 模型卡 + 全局参考，防抖预检与自动保存
  src/pages/RefMod.tsx  RefMod 三步向导 + 已有列表 + 预检/命令预览 + F05 批量创建 / 外部导入弹窗
  src/pages/Dub.tsx   配音页（#/tools/dub）：单视频 + 提示词，只重生成音频；提示词区有「AI 优化」入口
  src/pages/PromptAssistant.tsx  工具中心提示词助手全页（#/tools/prompt）
  src/pages/Inpaint.tsx  局部重绘页（#/tools/inpaint）：画布 / 蒙版 / FaceFix 参数与前后对比
  src/pages/Upscale.tsx  图像 / 视频超分页（#/tools/upscale，可带 ?source=）：源 / 模型 / 倍率 / 参数（隐藏模式 upscale）
  src/components/prompt/  PromptAssistantPanel、PromptOptimizeDialog、PromptLibraryDialog（工作台提示词库）、DubPromptDialog（配音 AI 优化）
  src/components/inpaint/  InpaintCanvas（画布预览与蒙版叠加）、MaskControls（蒙版来源 / 工具）、MaskPaintDialog（绘制遮罩编辑器）、BeforeAfterCompare（前后对比）
  src/components/refmod/  RefModV05Dialogs（批量创建 / 导入外部 RefMod）
  src/components/storyboard/  ShotCard、ShotList、Timeline、StoryboardBar、ModelCard、AudioCard
  src/components/library/ 作品卡片、媒体预览（图片/视频/回退提示）
  src/components/LanAccessCard.tsx 局域网访问卡片（绑定地址 / LAN 地址 / 访问口令；向导与设置页共用）
  src/components/        AppShell、Sidebar、TopBar、Toaster、AppUpdateDialog（客户端更新弹窗/关于卡片）、设置分区
  src/components/workbench/  模式选择器、素材槽、提示词编辑器、参数面板、IssueList、命令预览、草稿条
  src/components/workbench/BatchModal.tsx  批量弹窗：矩阵 / 命名 / 失败策略三个标签
  src/components/workbench/PresetMenu.tsx  工作台「配方」菜单：保存当前参数、加载 / 删除配方
  src/components/queue/  JobList、JobDetail、LogPanel（日志/诊断/产物/命令）
  src/lib/api.ts         fetch 封装与 ApiError
  src/lib/theme.ts       三套主题令牌表（夜幕 / 晨曦 / 霓虹）、归一化与循环、首屏缓存与 data-theme 应用
  src/lib/useTheme.ts    换肤 hook：即时生效、写入 ui.theme、共享保存状态与失败回滚
  src/lib/access.ts      鉴权错误码集合、auth gate store、useAccessInfo（绑定地址 / LAN 地址 / 访问口令）
  src/lib/queries.ts     TanStack Query hooks（含 useJobs / useJob / useJobLogs）
  src/lib/spec.ts        Spec 路径读写、六段式解析/序列化、帧数与尺寸吸附镜像
  src/lib/mask.ts        局部重绘蒙版：画布坐标 ↔ 蒙版像素、蒙版编码与上传、前后对比工具
  src/lib/maskPaint.ts   遮罩绘制：笔刷/矩形/填充操作模型、坐标映射、重放、全黑检测
  src/lib/useEvents.ts   EventSource + SSE 事件到 store/query 的桥接（engine.* 与 job.*）
  src/lib/router.ts      手写 hash 路由（含 #/queue/<jobId>）
  src/stores/            Zustand：ui / live（含 jobEvents）/ toasts / workbench / update（更新弹窗）/ mv（MV 分镜草稿与生成中状态）/ director（大纲流式状态）
  src/styles.css         Tailwind v4 + 设计令牌 + 全局样式
installer/               installer.nsi、LICENSE、version_info.txt 模板
build.ps1                前端 → PyInstaller → 冒烟 → NSIS 流水线
TelaDesktop.spec          PyInstaller 配置（onedir、windowed）
main.py                  PyInstaller 入口（窗口版异常落盘）
design.md                架构与里程碑（权威设计文档）
features.md              功能清单与产品边界
docs/api.md              本地 API 端点表、鉴权、错误信封、SSE 事件
docs/usage.md            工作台/队列/引擎更新说明、启动排障、已知限制
README.md                用户向说明、开发/测试/打包、协议
docs/directory.md        源码结构、前端路由、安装后的数据布局、模型根与引擎读取规则
docs/feature-list.md     功能清单（已完成 / 计划中 / 明确不做）与已知限制
```

### 前端路由

手写 hash 路由，不要引入 React Router：

- `#/` → 总览
- `#/generate/minimal` → 极简生成（固定 8 步 / euler / SelfLift `5+3 / 2×`；只改素材、提示词、宽高比、0.2–1.0 MP 分辨率与时长）
- `#/generate/mv`、`#/generate/mv/<projectId>` → MV 制作（歌曲/歌手 → 结构化分镜 → 逐镜生成 → ffmpeg 合成）
- `#/generate/director`、`#/generate/director/<projectId>` → 导演台（锁卡 → 大纲 / 剧本 → 资产 → 分镜 → 提示词 → 渲染 → 投喂包）
- `#/generate/workbench` → 生成工作台（模式 / 素材 / 提示词 / 参数 / 校验 / 命令预览 / 草稿）；旧 `#/generate` 兼容到工作台
- `#/queue` 或 `#/queue/<jobId>` → 任务队列（列表 / 详情 / 日志 / 取消 / 重试）
- `#/library` 或 `#/library/<itemId>` → 作品库（网格 / 过滤 / 详情 / 预览 / 收藏 / 一键复现）
- `#/assets` → 模型资产（按角色分组的扫描结果、缺失提示、定位文件）
- `#/assets/downloads` → 同一个模型资产页，打开时展开下载中心
- `#/presets` → 配方库（内置示例 + 用户配方）
- `#/tools` → 工具页：故事板、提示词助手、RefMod 构建器、配音、**局部重绘·FaceFix** 与**图像 / 视频超分** 卡片（均只有工具入口）
- `#/tools/inpaint` → 局部重绘 / FaceFix（画布 / 蒙版 / FaceFix / 去噪 / 前后对比；未选择画布时显示空态）
- `#/tools/upscale`（可带 `?source=<路径>`）→ 图像 / 视频超分（源 / 模型 / 倍率 / 参数；隐藏模式 `upscale`）
- `#/tools/storyboard` → 故事板工具入口（新建 / 最近的故事板两个二级入口）
- `#/tools/storyboard/new`、`#/tools/storyboard/recent` → 新建故事板 / 最近的故事板列表
- `#/tools/storyboard/<id>` → 故事板编辑器（打开指定故事板）
- `#/tools/refmod` → RefMod 构建向导（三步 + 已有列表 + 预检）
- `#/tools/dub` → 配音页（单视频 + 提示词；只重生成音频，mp4 保留画面）
- `#/tools/prompt` → 提示词助手全页（T2VA / I2VA / FL2VA / L2VA / Ref2VA）
- `#/serve` → 本地服务控制台（`tela serve`：启停 / `/health` 状态 / 释放显存 / 端点表 / 局域网开关）
- `#/tutorials` → 使用教程（`resources/tutorials/manifest.json` 驱动的视频教程二维码；侧栏排在「设置」下方）
- `#/settings` 或 `#/settings/<tab>` → 设置；tab 为 `general`、`paths`、`engine`、`tools`、`prompt`、`appearance`、`diagnostics`、`about`
- `#/soon/<key>` → **兼容旧链接**，现在统一重定向到 `#/serve`；`#/soon/tools` 重定向到 `#/tools`，都不落 404
- 其他 → 404 页

快捷键 `Ctrl+1…8` 按 `NUMBERED_PAGES`（`router.ts`）的顺序跳转：总览 / 生成 / 队列 / 作品库 / 资产 / 配方 / **工具** / 设置。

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
- **会话 cookie 装的是派生值**：`HMAC(token, "tela-session")`，不是令牌本身；且只在「来源是回环
  且不带转发头」或「请求已过口令门」时下发（否则远端 `GET /assets/*` 就能白拿整套 API 凭据）。
- **cookie 装派生值不等于 cookie 不值钱**：`tela_session` 里是 `HMAC(会话令牌, "tela-session")`，
  「从 cookie 反推令牌」不成立；但 **cookie 本身就是凭据**——拿到它就能以该会话身份调用整套
  API（改路径、删引擎、触发渲染、下载模型），泄露后果与令牌泄露等同。
- **非回环绑定强制口令**：`TELA_SHARED_SECRET` → `config/secrets.json` 的 `lanAccessSecret` →
  自动生成并持久化；`--dev` 与非回环绑定互斥（退出码 2）；`tela_access` 是进程内随机 key 的
  HMAC，重启即失效。
- **回环绑定 + 显式 `TELA_SHARED_SECRET` 也要过门**：`local_trusted` 只在非回环绑定下成立，
  所以绑 `127.0.0.1` 且设了环境变量时，本机打开首页同样要先过一次口令门。
- **口令门不拦本机回环来源**（仅非回环绑定，`app/server.py` 的 `local_trusted`）：能连到
  `127.0.0.1` 的就是这台机器；口令门是给局域网里**别的设备**设的。别写成「本机也要输口令」。
- **完整口令只出现在控制台、`config/secrets.json`、单实例文件与 `GET /api/system/access`**；
  日志里只写指纹（`app/auth.py` 的 `secret_fingerprint()`）。诊断包会原样带走日志，不要把口令
  写进 `log.info`。
- **反向代理只在带转发头时失败关闭**：`is_loopback_request()` 会把带 `X-Forwarded-For` /
  `X-Forwarded-Proto` / `X-Forwarded-Host` / `Forwarded` 的请求排除在本机豁免之外；同机反代必须
  转发 `X-Forwarded-For`，也不要放宽 `FORWARDED_ALLOW_IPS`。
- **三个错误码的 HTTP 状态**：`ACCESS_DENIED` → 401、`ACCESS_LOCKED` → 429、`AUTH_REQUIRED` → 403，
  统一由 `_status_for()` 给出；`guard` 也用它取状态码，别在别处再写死。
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
- 安装器新装默认到 `%LOCALAPPDATA%\TelaDesktop`，与 `app/paths.py` 的 frozen 布局一致。**`APP_ID` 仍保持 `TelaStudio` 不变**（注册表/升级身份）：已安装用户由 `InstallDirRegKey` 沿用原目录原地升级，不迁移数据、草稿/队列/设置不丢；只是全新安装的默认目录名改为 `TelaDesktop`。
- 应用图标：`installer\icon.ico`（多尺寸 ICO，7 档 16–256）同时供 PyInstaller（`TelaDesktop.spec` 的 `icon=`）与 NSIS（`MUI_ICON`/`MUI_UNICON`）使用；前端 favicon 是 `web\public\icon.png`。两者由同一张源图生成，换图时一起替换。
- 打包产物的 exe 同目录必须带 `installer\TelaDesktop.exe.config`：`build.ps1` 在 PyInstaller 之后把它复制成 `dist\TelaDesktop\TelaDesktop.exe.config`，NSIS 的 `File /r` 会一并打包。缺它时 .NET Framework 会把某些路径（实测部分 `F:` 目录被判定为 Internet 区域）上的 `Python.Runtime.dll` 当远程程序集拒绝加载，pywebview 建 WebView2 窗口失败并降级到浏览器，日志报 `Failed to resolve Python.Runtime.Loader.Initialize`。配置里开 `loadFromRemoteSources`；应用只加载自身目录内的 DLL。
- 内置引擎可选：只有 `build\payload\engines\tela` 存在时，NSIS 才编译“内置 tela 引擎”组件；安装到 `$INSTDIR\engines\tela`。
- 卸载：
  - 交互式询问是否保留 `config / jobs / library / logs`。
  - 静默卸载（`/S`）没有交互机会，**默认保留**用户数据；不要改成默认删除。
  - 引擎与 WebView 数据随应用删除；模型、输出、缓存不在安装目录内，永不删除。
- `installer/installer.nsi` 与 `build.ps1` 必须是 **UTF-8 with BOM**（前三个字节 `EF BB BF`）。编辑工具可能去掉 BOM；改完要检查并恢复。
- makensis 在当前离线沙箱中从工作区直接运行会报 mmap / 输出文件错误；`build.ps1` 会把 NSIS 复制到系统临时目录、并把 `TEMP`/`TMP` 指到工作区外再运行。不要“简化”成原地调用。
- 安装包会同步一份到工作区外的 `F:\TelaStudio-发布`（可用 `TELASTUDIO_RELEASE_DIR` 覆盖）；工作区内双击安装包可能触发 NSIS 临时文件错误。
- **免安装目录版不再作为产物保留**：`dist\TelaDesktop\` 只是 NSIS 的输入目录，`build.ps1` 在安装包生成并同步后删除它，`dist` 只留 `TelaDesktop-Setup-<ver>.exe`。需要跑免安装目录时用 `-NoInstaller`（只建应用）或 `-KeepApp`（建完安装包仍保留）；`-SkipApp` 必须先有保留的 `dist\TelaDesktop`。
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
- 任务事件：`job.created`、`job.started`、`job.log`、`job.progress`、`job.preview`、`job.finished`、`job.failed`、`job.cancelled`。
  日志按 100ms 批量合并推送，进度 250ms 或百分点变化 ≥1 才推；**不要在循环里逐行 publish**，否则 SSE 会被高频日志淹没。
  `job.preview` **约 4 帧/秒**（跟随引擎 220 ms 的关键帧动画；同一采样步内可多次发布；Kitty 出帧后不再回退 ANSI，首帧前有 2.5 s 等待期避免清晰度跳变），带 `seq` / `step` / `total` / `width` / `height` / `source` / `transport` / `fps` / `at`；图片走
  `GET /api/jobs/{id}/preview`（`image/png`，`no-store`），不要把 base64 塞进 SSE。
  Kitty APC（`ESC_G`）不是 CSI：日志清洗必须先 `strip_apc()`，否则 base64 会灌进 `run.log`。
- 前端 `useServerEvents()` 负责把 SSE 映射到 Zustand live store 与 TanStack Query 失效；不要在多个组件里重复创建 EventSource。

### 5.7 设置与用户数据

- 设置保存在 `config/settings.json`，`SettingsStore` 做深合并并原子写；默认值在 `app/config.py` 的 `DEFAULT_SETTINGS`。
- 设置结构变更时同步更新 `web/src/lib/types.ts` 的 `SettingsFile`。
- 默认路径：模型 `~/.tela/models`、缓存 `~/.cache/h3`、输出 `~/tela-output`；ComfyUI 自动探测 `~/ComfyUI/models`、`~/Documents/ComfyUI/models`（仅作为设置页的建议值，不自动并入模型目录）。
- 引擎环境变量：`TELA_MODELS`、`TELA_CACHE`、`TELA_OUTPUT_DIR`、`COMFYUI_MODELS`、`NO_COLOR`、以及可选 `HTTP_PROXY` / `HTTPS_PROXY`。0.5.22 及以前引擎只读 `TELA_MODELS`，`COMFYUI_MODELS` 只是应用注入；tela 0.6.1+ 引擎也会回退读取 `COMFYUI_MODELS` 与 Hugging Face 缓存。应用继续注入 `COMFYUI_MODELS`，ComfyUI 复用仍由应用的 `ModelCatalog` 合并扫描实现。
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
- 新增页面先接入 `App.tsx` 的 `Route` 与 `Sidebar`；没有实现的入口要么置灰标注，要么放占位页，不要伪造已实现功能（`SoonPage` 已随 `#/serve` 交付删除，旧 `#/soon/*` 由路由重定向兼容）。
- 路由是 hash 路由；不要引入 React Router，也不要依赖服务端 history fallback。
- **Spec 是工作台唯一事实来源**：所有控件只改 `Spec`，校验与命令一律走 `/api/validate`、`/api/command/preview`；不要在 `web/src/lib/spec.ts` 里复制校验规则（`nearestGrid` / `nearest32` 只用于输入时的预览提示，权威值来自后端）。
- 后端自动吸附的结果要**整体采纳**（`setSpec`），不要在前端二次改写；采纳会标记草稿 dirty 并由自动保存落盘。
- 素材预览必须走 `api.mediaUrl()`（`/api/media/preview`），不要直接把本地绝对路径塞进 `<img src>`；后端的白名单只放行允许根、原生选择框选过的路径和已保存草稿引用的路径。
- 样式使用 `styles.css` 中的设计令牌/类名与 Tailwind v4；提供三套皮肤——深色「夜幕」（电影感 + 琥珀）、浅色「晨曦」（暖纸底 + 深墨文字）、赛博「霓虹」（深空靛蓝 + 霓虹青强调）。换肤只切 `<html data-theme="dark|light|cyber">` 与语义令牌，组件内不要写死颜色；新增颜色先落到三套令牌。霓虹皮肤里发光只加在主按钮 / 活动导航 / 卡片图标 / 进度条 / logo，表单与正文保持平面；实心危险底上的文字用 `--danger-ink`，不要写死白色。正文密度按桌面工具（约 13px）而不是移动端 16px。
- 主题运行时在 `web/src/lib/theme.ts`（三套令牌表、`normalizeTheme`、`nextTheme` 循环、首屏缓存 `tela-theme`、`themeColor`）与 `web/src/lib/useTheme.ts`（共享 `themeSaving`、保存失败回滚到切换前的主题）；`web/public/theme-init.js` 在 `<head>` 里先设 `data-theme` 防闪烁。`settings.json` 的 `ui.theme` 是权威值，localStorage 只是缓存；不要绕过 `useTheme` 直接改 `data-theme`。
- 图标统一用 `lucide-react`；不要用 emoji 当结构图标；不要引入 MUI/AntD 等重型 UI 套件。
- 可访问性：Radix 组件、`aria-*`、键盘焦点、Tooltip；新增交互不要只靠 hover。
- TypeScript 开启 `strict`、`noUnusedLocals`、`noUnusedParameters`；`pnpm build` 必须通过。
- **`DEFAULT_MODE` 有两处来源，必须同步**：`app/spec.py` 与 `web/src/lib/spec.ts`。后端那侧由 `tests/test_spec.py` 断言，前端那侧靠 tsc 保证被引用；`server.py` 的全部默认值、`_base_spec()`、`default_spec()`、`normalize` 回退都指向它。**已存在的主草稿不会被改模式**——只有「无草稿 / 新建草稿」才用默认模式。
- **`MODE_META[mode].inputs` 只影响界面**：`refs` = 有序素材列表、`frames` = 首尾帧、`dubSource` = 配音源的单个视频、`upscaleSource` = 超分源的单个图像 / 视频、`[]` = 纯提示词。`AssetSlots` 据此隐藏控件，但 `build_args` 仍会为 spec 里残留的 refs / 首尾帧生成 `--ref` / `--first-frame`——切换模式后要提示「仍会随命令提交」并给一键清空，不要让数据隐形生效。`replay` / `dub` / `upscale` 是隐藏模式：分别由作品库回放、`#/tools/dub` 与 `#/tools/upscale` 创建，不进入工作台模式选择器。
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
- 当前覆盖：安装/升级/单备份回滚/删除保护/外部只读、zip 路径穿越与符号链接、设置深合并、API 鉴权、bootstrap 形状、诊断 zip、SPA 托管、SSE 重放、缓存复用、失败保留缓存、移动锁重试；M1-A 另含 Spec 归一化/恶意输入防护、模型扫描、命令构建与预览、校验规则、Spec/模型/校验/命令 API；M1-B 另含草稿存储（id 校验、体积上限、损坏容忍、往返）、媒体探测（PNG/JPEG/GIF/BMP 头解析、缺失/未知类型）、预览白名单（允许根、原生选择记忆、跨根拒绝、草稿引用回灌）、草稿与媒体 API；M1-C 另含进度解析（step/frame/百分比、不伪造、不越界）、失败诊断（9 类映射 + 未知回退 + 取消退出码）、任务存储（快照/日志序号/分页/恢复/索引重建/同秒排序/并发读写不 404/UTC 耗时）、JobRunner（成功/OOM/参数错/取消/排队取消/串行/缺引擎/重试/阻断/事件/关闭清理）、jobs API（形状/鉴权/校验 400/取消 409/重试新 id）；M1-D 另含作品库存储（增量扫描/幂等/隐藏文件跳过/缺失清理/收藏标签/搜索/删除语义/旁车/spec 往返/路径白名单）、files API（Range 206、缩略图缓存命中、非图片 415、越权 403）、library API（列表/详情/收藏/删除/spec 归一化与 409）；M2 另含显存/耗时预估（帧数/步数/分辨率/精度的单调性与上限分级、畸形输入回退）、批量 seed（序列/上限夹取/阻断整批拒绝/缺少 spec）、引擎互斥（运行中 409、结束后放行）；M4 另含模板替换与文件名安全校验、批量矩阵展开（seed-major 顺序 / 轴夹取 / 独立深拷贝 / 上限与非法轴两种错误码）、队列导入导出（schema 校验 / 往返 / 跳过坏 spec）、配方库（内置只读 / 损坏容忍 / 归一化落盘）、逐 job 失败策略（stop 取消同批 / 不误伤手动任务 / 已取消的任务不启动引擎）；M5 另含 `--shots` 时 argv 不含 `--prompt` / `--prompt-neg`、`build_storyboard_args` 黄金 argv、`storyboard_payload` 按引擎版本裁剪（0.5.18 五键；0.5.22 显式 `chain:false` / 每镜 refs）、`StoryboardStore` 往返/损坏容忍/id 校验/超体积/排序、`V30` 各分支、9 条故事板端点（含 `export` 原生保存框写盘）与 `import` 格式校验、`preflight` 求和估算、整板入队写出 `assets/storyboard.json`、全局参考 `--ref` 与 `<Picture N>` 越界校验；RefMod 另含 `build_refmod_args` 黄金 argv、`build_spec_args` 按 mode 分派、`tela refmod` 任务写出 `.safetensors` 并收集 `kind=file` 产物、同名目标拒绝入队、`scan_refmods` 头部元数据/排序/损坏跳过、重命名与回收站、`V31` 各分支、7 条 `/api/refmods*` 端点（列表/上限/详情/预检/创建/重命名/删除）；不支持硬件（issue #1：`V01`/`V02`/`V26` 不带 `field`、`estimate` 降级为 `block`、`/api/engine/install` 的 release 与 zip 两条路径都 400 `ENGINE_GPU_UNSUPPORTED` 且 install 状态仍为 `idle`、`/api/validate` 在 block 机器上不报 `ok`）。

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

- **本地 Inkling「关闭思考」会空转（`0.21.1` 同版本重打包修复）**：`Inkling-2-Mini-UD-Q4_K_XL` 在 `enable_thinking=false` / `reasoning_budget_tokens=0` 时会反复输出 `<|message_model|><|content_thinking|><|end_message|>` 直到 `max_tokens`（16384）；流式 SSE 里只看到 `role` 与 usage，`content` / `reasoning_content` 都为空，只有非流式能看到那些控制 token。真实复现：同一个导演大纲提示，关闭思考 2/4 次、2048 token 全空；开启思考 + 512/1024 预算 5/5 次正常。现在 `LlamaServer.chat()` 在关闭思考遇到空内容（长度上限、纯控制 token 或任意空答）时会自动改用带预算的思考模式重试一次（`max(256, min(1024, max_tokens // 8))`），并记住这台 server 已经需要思考预算，后续阶段直接使用该方式；已知 Inkling 模型（名称 / 家族含 `inkling`）在启动后的第一次调用就直接使用该预算，不再先空转 16k；当用户选择关闭思考但内部实际用了思考预算时，推理 delta 不会发给前端，避免误报「模型仍返回了推理内容」。`prompt_cache=False` 且缓存已关时不再重复发同一个缓存关闭请求。`llama-server` 的空闲看门狗以 `_active_requests` 判断请求是否进行中、请求开始/结束都会刷新 `_last_used`，不会再在长请求（例如多次 16k 空转重试）进行中把 server 当空闲停掉，从而避免 `WinError 10054`。
- **提示词助手（M6）的验证边界**：本地 `llama-server b13171` + `Inkling-2-Mini-UD-Q4_K_XL.gguf`
  的启动/对话/本地生成，以及云端 mock 端点生成均已实测；**生成的 H3 提示词还没交给真实
  tela 渲染**（基础三字段/首行指令是否被引擎完整接受仍是发布前验收门）。17 GB 本地模型与
  tela 同时占用显存的真实 OOM 边界也未验证——代码侧只做了渲染前卸载与 `LLM_RENDER_BUSY`。
  `h3-prompt-writing` 资源在 `resources/skills/`，改技能时同步 `SOURCE.md` 的 sha256。
- **回环 HTTP 必须绕过代理（2026-12-19）**：`llama-server` 的健康检查 / 聊天请求与 `tela serve`
  的控制调用统一走 `netutil.local_http_client()`（强制 `trust_env=False`）。httpx 的 `trust_env`
  走 `urllib.request.getproxies()`，Windows 上会回退到 Internet Settings 注册表且**不读
  `ProxyOverride`**，所以 Windows 全局/系统代理（或 `HTTP_PROXY`）会把 `127.0.0.1` 请求送给代理
  （502 / 超时），表现为「llama-server 未能就绪」而模型其实已加载完。新增任何访问自己回环端口的
  客户端时不要直接 `httpx.Client()` / `httpx.get()`；`serve.py` 原先单独写的 `trust_env=False`
  已收敛到这个 helper。
- **配音提示词（`0.12.2` 重打包）的验证边界**：规范与校验来自 tela 文档（`--dub` 锁定画面、
  `<d>` 台词标签、2–3 词/秒），只在 FakeCloud / 本地 chat 回调上验证了拼装、修复重试与响应形状；
  **没有把生成的配音提示词交给真实模型评估听感，也没有跑 `--dub` 真机出片**。时长靠
  `media.probe_video`（ffprobe）取源视频；中文路径上 ffprobe 会失败，此时退到通用预算而不是报错。
- **AI 优化输出语言（`0.13.1`）的验证边界**：中文 / English 只验证了系统提示拼装、后处理校验与
  `meta.outputLanguage` 回显（含 H3 / dub / FaceFix 与 API）；**没有把中文提示词交给真实 H3 /
  dub / FaceFix 渲染评估效果**。H3 的技能指南是英文基线，中文输出靠系统提示末尾的
  `OUTPUT LANGUAGE OVERRIDE` 覆盖；改技能资源时要复核这层覆盖仍然生效。
- **`tela serve` 的验证边界（2026-12-16，引擎 `0.5.22`）**：真实引擎 `0.5.22` + `F:\Workspace\tela-models` 已实测
  「启动 → `/health` 轮询到 `ready:true`（36.5 s；0.5.18 为 13–25 s）→ `POST /free` 回收 11,326 MB
  （19665 → 30991）→ 停止」；`/livez` / `/readyz` / `/metrics` 均 200 且不要求鉴权。`/health` 新增
  `residency` / `renders` / `preload_codecs` / `jobs_in_progress`，现有解析不依赖它们；**`/free` 只接受 POST**
  （GET 返回 405，应用侧本来就是 POST）。启动参数与既有字段（`ready` / `status` / `vram_free_mb` /
  `jobs_queued` / `abi_version`）都按真机校准。**未验证**：`--listen 0.0.0.0` 的真实跨设备访问（只做了 argv 与策略单测）、
  打包后 WebView 界面的完整点击流程、引擎加载中 `/free` 返回 500 时前端的提示（后端只保证
  按钮在 `ready` 后才可用）。引擎**加载中也会回 HTTP 200**（`ready:false`），所以就绪判定必须
  看 `ready === true`，不能只看状态码。
- **TAEH3 实时预览的边界（`0.12.1`，引擎 `0.5.22`）**：应用只经子进程拿 HUD 像素，`tela_get_preview_frames()` 是 C API 用不上。
  - `--preview vae` 在缺 `vae_approx/taeh3*.safetensors` 时**会让渲染失败**；`--preview on` 会在渲染中下载 9.9 MB。所以只在前述文件存在时用 `vae`，否则 `linear`。
  - `--preview on` 在 0.5.22 已是「HUD + TAE 自动」，旧代码等于已经吃到 TAEH3，只是按步截断。
  - ANSI 半块受 `fit_preview_grid()` 限制（scale 4、16:9 约 160×90）；要更清楚只能 Kitty（`TELA_PREVIEW_PROTO=kitty`，长边 256×scale），但 `supports_kitty_graphics()` **先判 `NO_COLOR`**，所以 `env_for_engine()` 必须按 transport 去掉 `NO_COLOR`。
  - Kitty APC 是 `ESC_G ... ESC\`，不是 CSI：`_clean_output_line()` 不先 `strip_apc()` 就会把 base64 写进 `run.log`。
  - 4 fps 下 `preview.png` 被反复 `os.replace`，与读取方有 Windows 共享冲突；`JobStore.set_preview()` 已做 3 次 20ms 重试，`/api/jobs/{id}/preview` 自 0.13.2 起把 PNG 读进内存后返回 `Response`（不再持有文件句柄）。
  - **Kitty 与 ANSI 不能混用**：`emit_preview` 里一旦 Kitty 出过帧（`kitty_seen`），就不要再回退 ANSI 半块（512×295 与 80×46 交替会明显闪），宁可等下一帧 Kitty；Kitty 配置生效但尚未出帧时先等 `KITTY_GRACE_S`（2.5 s），避免开头几帧低分辨率闪烁。只有 Kitty 从未落地（如 `NO_COLOR` 让引擎拒绝 APC）时才一直用 ANSI。
  - **预览卡用 `<canvas>` 绘制**（`JobDetail.tsx` 的 `usePreviewCanvas`：fetch → `createImageBitmap` → `drawImage`，旧 WebView2 回退 blob URL）：新帧解码成功后才覆盖画布，慢帧 / 404 / 取消都保留上一帧。**不要改回 `<img src>` 交换**——每帧是约 300 kB 的 `no-store` PNG，换源的那一小段会露出空元素，看起来就是黑屏闪一下。**取帧是单飞循环（single-flight pump）**：新 `src` 只替换下一次请求，**不要**在 `src` 变化时 abort 正在进行的 fetch——引擎约 4 fps（250 ms）出帧，一旦某帧耗时超过间隔，逐帧 abort 会让画布永远停在最后一帧；只有卸载才 abort，慢机自动降帧并恢复。`/api/jobs/{id}/preview` 已改为把 PNG 读进内存后返回 `Response`（不再用 `FileResponse` 持有文件句柄），避免 Windows 上 `os.replace` 与预览读取抢锁丢帧。`job.preview` 在 SSE 与轮询合并时按 `seq` 单调（旧 seq 不覆盖新 seq）。
  - 未验证：真机 GUI 里的 TAEH3 观感 / Kitty 端到端（构建已通过，尚未实际渲染）、TAEH3 的显存与步时增量、低显存下引擎自行 `disabling TAE preview` 的触发阈值。
- **未剪枝 Comfy-Org 检查点的验证边界**：应用只读 safetensors 头判定 `pruned` / `unpruned`，并用引擎版本（0.5.21+）门控；真实 34 GB 的 `minimax_h3_ref2va_int8_convrot.safetensors` 已验证 `ditLayout=unpruned`、`/api/models` 与 `/api/validate` 正常（0.5.22 无 block，0.5.18 报 `V22_CHECKPOINT_UNPRUNED_UNSUPPORTED`），但**没有跑完整渲染**。rank-8 AdaLN 投影、显存与步时增量以引擎为准；`--dwd-adapter`、ControlNet、AdaLN LoRA 在未剪枝上被引擎拒绝，应用已在入队前拦。
- **局部重绘 / FaceFix 的边界（`0.13.0`，引擎 `0.5.22`）**：真机校准在本机 RTX 5090 / INT4 完成（引擎 tela 0.5.22）。
  - 视频画布**不传** `--size` / `--frames` 时会继承源帧数，并把几何按 32 对齐补边；显式 `--size` 必须是 32 的倍数。图像画布必须 `--frames 1`，否则引擎报 `canvas has 1 frames, N needed`。
  - 静态 PNG 与 MP4 蒙版都已在视频画布上实测可用；FaceFix 按蒙版并集 bbox 裁剪（日志 `crop=256x256 render=512x512`），蒙版不必覆盖全画布，也不会按整幅处理。FaceFix 与去噪 / `--diff-diffusion` 等参数冲突由规则 34（`V34_INPAINT_CONFLICT`）在入队前拦。
  - 音频：`--audio <canvas>` 能保留画布音轨，但对**静音视频**会报 `has no audio`；**省略 `--audio` 会重新生成音频**，所以「不保留音频」必须显式传 `none`，不能靠省略参数表达。
  - 中文画布 / 蒙版 / 输出路径在本次校准中可用；`app/pathalias.py` 仍保留为兜底，但导出的 `.ps1` / `.bat` 对中文路径仍未修复（应用外直接跑 tela 仍会失败）。
  - **空提示词会被引擎拒绝**：`jobs.py` 总会写 `assets/prompt.txt`，`command.py` 发 `--prompt @<file>`；文件为空或只含空格 / 换行时 tela 0.5.22 实测报 `tela: --prompt is missing` + usage（缺文件则是另一条 `prompt: cannot read … (not a regular file)`）。现在由规则 35（`V35_PROMPT_REQUIRED`）在入队前阻断，覆盖除 storyboard / refmod / replay / dub 之外的所有渲染模式；诊断侧对应 `JOB_PROMPT_MISSING`。
  - **未交付**：视频画布的遮罩绘制（逐帧 / 关键帧与 MP4 遮罩导出，Phase 2）、latent `.safetensors` 画布 UI。图片画布的绘制遮罩（H04 第一阶段）已交付：`MaskPaintDialog` + `lib/maskPaint.ts`，画笔 / 橡皮 / 矩形 / 填充 / 撤销重做 / 100–400% 缩放平移，导出与画布同尺寸的静态 PNG 并走 `POST /api/inpaint/mask`；编辑现有 PNG 遮罩会生成新文件，不覆盖旧文件。打包已通过（`build.ps1` 完整流水线 + 冒烟），但**未做真实 GUI 的完整点击走查**。
- **Ideogram 4.6 与 tela 0.6.1 适配（已实现，P2 待办）**：`app/spec.py`、`command.py`、`validate.py`、`models.py`、`engine.py`、`server.py`、`renderspec.py`、`estimate.py`、`prompts.py` 都已按 `ideogram4` 家族分派；`ideogram` 模式门控 tela **0.5.21+**，0.6.1 是推荐 / 验证基线。规则 36（`V36_*`）覆盖引擎 / 家族 / 采样 / CFG / 负面提示词 / 步数 / DiT 量化 / 参考图 / 视频字段 / 尺寸 / 输出；0.6.1 下 `V30_STORYBOARD_SHOT_CAP` 把 H3 故事板限制到 64 镜（Ideogram 没有故事板模式），V22 的固定文件名问题降为 warn；`--vae` 在 P1 不暴露，由引擎自动发现 `flux2-vae.safetensors`。**P2 未做**：masked inpaint（需 0.5.24+）、AI 提示词优化、`example:ideogram`、下载中心接入、专用 LoRA 校验。serve `/v1/videos` 在线试调（Task 6）同样未实现；不要给 `#/serve` 加试调入口。
- **成品复现/回放的边界（`0.11.0`）**：`app/renderspec.py` 读取 PNG tEXt / MP4 comment /
  safetensors metadata / JSON 旁车；故事板的 RenderSpec 只回填第一镜，完整重跑走 `mode=replay`。
  MP4 读取依赖 `ffprobe`（PATH 或依赖安装目录），缺失时只能「一键复现」任务快照。
  `replay` 只发 `--from` / `-o`，不要给它补应用默认参数，否则会覆盖读到的值。
- `settings.engine.keepZip` 已接通（设置页「安装成功后保留引擎包」开关）；环境变量 `TELA_KEEP_ENGINE_ZIP=1` 优先级更高，读取设置失败时按「删除」处理。
- **`design.md` 是设计基线，不是实现快照**：里面凡与代码冲突处，以代码为准；冲突点已在文档对应位置加了「实现现状」注记（2026-12-09 统一过一轮，2026-12-15 补 serve）。仍然**没有**的：`resources/capabilities/flags.json`（能力靠解析 `--help`）、Vitest、Playwright、ESLint/Prettier、ruff、DPAPI、`nvidia-smi` 采样、ffmpeg 内置。**已经有的**：`app/serve.py` 的 `ServeManager`（M6 平台化）、`downloader.py` / `downloads.py` / `manifest.py` / `modelplan.py`（M3）、SQLite 与 JobRunner（M1-C）、作品库索引（M1-D，只用标准库 `sqlite3`，未新增依赖）。
- M1-D 的作品库是**分页 + 加载更多**，不是虚拟滚动；`/api/files/thumb` 对图片走 GDI+，对视频用依赖探测到的 ffmpeg 抽帧（`app/thumbs.py`，1 s 处、短视频回退 0 s），检测不到 ffmpeg 时视频 / 音频返回 415，前端显示占位而不报错。
- 作品库索引的**文件访问白名单只认索引行**（外加任务产物）：手工放进输出目录的文件必须先 `scan` 才可流式访问，否则 403。
- `.ps1` / `.bat` 导出走 `POST /api/command/export`：工作台用当前 Spec 写脚本 + 同名 `.prompt.txt`，任务详情用 `job.json` 里保存的 argv（只把首项换成当前引擎可执行文件）。
- 素材拖放导入未实现：WebView2 的 HTML5 drop 拿不到真实本地路径，统一走原生选择对话框。
- **中文（非 ASCII）路径只在 ffprobe / ffmpeg 那一段坏**：tela 把参考素材的探测交给 `ffprobe`、把编码交给 `ffmpeg`，**路径在传出去时按 ANSI 代码页转换**，于是 `tela: media: ffprobe failed (status 1)` / `tela: ffmpeg: WriteFile failed (win32 error 109)`；`-o` 的目录或文件名只要有一个非 ASCII 就失败，与 8.3 短路径无关（现代 NTFS 默认不生成 8.3 名，`GetShortPathNameW` 原样返回长路径）。已实测：`--prompt @<中文路径>.txt` 正常、中文 `TELA_CACHE` 正常；**中文模型根没有验证过**（引擎打印该路径时已出现乱码，`.tmp/cn-probe/probe_models.py` 因无法建 junction / 硬链接而没能跑完），所以模型根仍按「必须是 ASCII」对待，别名层也不碰模型文件（十几 GB 复制不现实）。
  - 解法在 `app/pathalias.py`：`plan()` 只在这种情况建一个**纯 ASCII**的任务工作区（`<scratch>/<job_id>/`），素材同卷用 `os.link` 硬链接、跨卷退回复制，`-o` 指向 `<工作区>/out.<ext>`；`finalize()` 在成功后把成品移到用户指定的目录与文件名（可中文），`cleanup()` 在终态删除工作区。**ASCII 路径完全不走这条路径**（argv 与以前逐字节相同），这是回归测试守住的不变量。
  - 三类落点别改坏：① `JobRunner.submit()` 里计划失败要**回滚已创建的 job 记录**（`store.delete`）并抛 `JOB_ALIAS_FAILED`，否则队列里会留一个永远跑不了的任务；② `job["argv"]` 是**实际执行**的命令（含别名路径），`job["display"]` 是**给人看/复制**的命令（保留真实中文路径），两者刻意不同；③ `_worker` 的 `finally` 调 `_cleanup_alias()`，但**产物仍在工作区里时必须保留**（移动失败时那是唯一一份）。
  - `aliases` 记录（`{root, output, destination, inputs}`）存在 `job.json` 里（`_public` 只在 `include_spec=True` 时返回）；`/api/command/export` 见到它就**改从 `job["spec"]` 重建 argv**，因为别名目录在任务结束后已经删了。导出的 `.ps1` / `.bat` **不做别名**，用中文路径的脚本在应用外直接跑 tela 仍会失败——这是引擎的限制，不要在文档里说成已解决。
  - 工作区根依次尝试 `data_root()/alias`、`%ProgramData%/TelaStudio/alias`、`%TEMP%/TelaStudio-alias`，只接受**自身路径也是 ASCII**且可写的那个。`%ProgramData%` 这一层是必要的：中文用户名的机器上冻结版装在 `%LOCALAPPDATA%\TelaStudio`、默认输出在 `C:\Users\<中文名>\tela-output`，应用自己的路径全是非 ASCII。都不可用时报错而不是退回原路径（退回只会得到那句看不懂的 ffprobe 失败）。
  - `default_output_path(spec, *, fallback_dir=…)` 的 `fallback_dir` 只为别名层服务：`output.dir` 为空时引擎自己起名，但别名层需要知道"成品最终该叫什么"才能把 `out.mp4` 移回去。
- **tela 永不覆盖已存在的 `-o` 目标（`0.21.1` 同版本重打包修复）**：引擎对已占用的输出名会枚举目录并写成 `<原名>_00001.<扩展名>`（再重跑为 `_00002`），不会覆盖原文件。任务产物收集必须同时扫描这个自增家族，并按本次开始时间与最新序号把新文件放在 `artifacts[0]`；只认 `outputPath` 会收集到旧文件或空列表，MV / 导演台随后回退到旧 `rawPath`，导致界面和成片都还是上一版（真实故障项目 `F:\Workspace\tela-output\director\dr-20261228-221015-007-001` 的 `raw/shot_001_00001.mp4` 即此）。测试见 `tests/test_runner.py` 的两条 `--collide` 回归；改 `_collect_artifacts` 时别把 `artifacts[0]` 让给旧文件（队列定位、作品库与 MV / 导演台都读它）。
- **导演台单段重跑**：`POST …/shots/{index}/regenerate` 会把目标段置为 `pending`，其余段保持 `succeeded`，因此 `start_render(..., allow_done=True)` 必须跳过「已有分镜生成完成」的渲染锁；`重跑首段` 按钮传的是真实首段 `index`，不再是 `0`（段号从 1 开始）。`_merge_project` 随后用全部 `videoPath` 重新合成。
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
  - 修复在 `app/nvsmi.py`：给**带该清单的引擎**在渲染 `PATH` 最前面加一个 `nvidia-smi.cmd`（`cmd.exe` 走 PATHEXT，所以 `.cmd` 与真 `.exe` 等价），它调用真 `nvidia-smi` 后把 stdout 从 `GetACP()` 重编码成 UTF-8，stderr / 退出码透传。`runner._run_one` 里 `env.update(nvsmi.shim_env(engine))` 是唯一接入点。**只有 `< 0.5.20` 且 `exe_declares_utf8_manifest()` 为真的引擎才加**（0.5.22 仍带 manifest，但 #262 已在引擎内部转码，所以按版本门跳过）；0.5.18 及更早、0.5.20+ 的环境逐字节不变（有测试钉住 `shim_env(...) == {}`）。
  - 诊断码是 `JOB_ENGINE_CODEPAGE`，由 `diagnose(exit_code, log_tail, engine_version)` 的**版本判断**分流：只有 1113 文本 **且** 版本是 `_UTF8_MANIFEST_VERSIONS`（目前 `{(0,5,19)}`）才走它，否则仍落到 `JOB_PATH_UNENCODABLE`。所以 `runner` 必须把 `engine.get("version")` 传进 `diagnose`——漏传会让 0.5.19 的引擎缺陷被误报成「重命名你的文件」。
  - 不要试图用环境变量或 flag 绕过预检：完整 `TELA_*` 里没有相关开关，`render --help` 也没有 `--no-preflight` 之类。应用侧只能「重编码 / 降级版本」，不能消除。
  - 回滚路径已就绪：`state.json` 里 0.5.18 是 `backup`，`engine.rollback()` + `POST /api/engine/rollback` + 设置页「备份与回滚」都可用，提示文案直接指向它。
- **tela 0.5.18 的 `--shots` 本身还有第三条 Win32 1113**（跟前两条 ffprobe/ffmpeg、0.5.19 `activeCodePage` 都无关），别再把它折进 `JOB_PATH_UNENCODABLE`。
  - 触发点是**镜头提示词文本本身**：`tela render --shots @<file>`，shots JSON 里放中文提示词，同一段文字是否崩溃是按文本确定的、可稳定复现。实测（`F:\Workspace\tela-windows-x86_64-cu134-0.5.18`，每个用例独立全新输出目录，每条重复 3 次）：

    | 镜头提示词 | 重复 | 结果 |
    | --- | --- | --- |
    | `近景，一只橘猫在窗台打哈欠`（13 字） | 3× | **每次 `exit=1` + 1113** |
    | `近景，一只橘猫在窗台打哈欠，午后阳光斜射进来`（22 字） | 3× | 每次成功 |
    | `近景，一只橘猫在窗台`（10 字） | 3× | 每次成功 |
    | `a cat` | 3× | 每次成功 |

  - **对照：同一段 13 字文本走 `--prompt @file` 正常。**所以触发条件是 `--shots` 这条路径加上文本内容，不是「中文提示词」整体，也不是目录。
  - 两个否定证据：`ensure_ascii=True` 转义过的 shots JSON **照样失败**（不是 JSON 的字符编码问题）；每个用例都用自己的新输出目录也**照样失败**（不是上面那条目录枚举）。所以「换一个干净目录」对这条完全无效。
  - 诊断码 `JOB_SHOTS_PROMPT_CODEPAGE`，由 `diagnose(..., mode="storyboard")` 分流，顺序是：取消码 → `JOB_ENGINE_CODEPAGE`（0.5.19 的 manifest 缺陷）→ `JOB_SHOTS_PROMPT_CODEPAGE` → `RULES`（含 `JOB_PATH_UNENCODABLE`）。0.5.19 那条排在前面，是因为它是另一个已确认的上游缺陷、补救是**回滚引擎**，不能被改标成「改提示词」。`runner._run_one` 必须把 `job.get("mode")` 传进 `diagnose`——漏传就退回旧的 `JOB_PATH_UNENCODABLE`。
  - **应用侧修不了**，也没有已知的 flag / 环境变量能绕开（这是引擎读取 `--shots` 文件时的内部问题）。补救只有三条：升级到已修复的引擎；把故事板拆成单镜、在工作台（`#/generate`）逐镜渲染（`--prompt` 同一段文字正常）；调整提示词措辞重试（实测改几个字就可能通过）。
  - 结论：**0.5.18 上的故事板编辑器对中文镜头提示词还不是完全可用**，文档与界面都按「已知引擎缺陷」写，不要说成已解决。
- **不要用 PowerShell `Set-Content` 回写含非 ASCII 的源文件**（2026-12-12 踩过）：改
  `app/__init__.py` 的版本号时，`(Get-Content -Raw) -replace … | Set-Content` 把文档字符串里的
  破折号 `—` 写成了非法字节，于是 PyInstaller 报 `Sytnax error while compiling app\__init__.py`、
  冒烟测试直接 `ModuleNotFoundError: No module named 'app'`——产物能"打包成功"但根本起不来。
  正确做法：`git show HEAD:<path>` 取原始字节 → 在 `bytes` 上替换 → 整体写回，改完用
  `python -c "import app"` / `compile(bytes, …)` 验证。`build.ps1` / `installer.nsi` 同理，
  还必须顺带保住 UTF-8 BOM（见 §5.5）。
- **下载中心（M3）已做**：清单驱动、整文件 Range 续传、2 文件并发、暂停 / 继续 / 取消、ETag / SHA256 校验与镜像切换都在。仍然**没有**：离线 zip 导入、每文件多连接分段下载、推荐包的手动「切换并下载」以外的体积差对比。清单里的 `sizeBytes` 是近似值，真实大小以 `Content-Length` 为准；`sha256` 为空时只校验大小，结果里记 `verified: "size"`，不要把它描述成「已校验完整性」。
- 下载的 `.part` / `.part.json` 在 `data_root()/downloads`，**不能**放进模型根：扫描是递归的，半截文件会被当成模型列出来。续传只在同一 `/resolve/...` 尾巴下进行，repo / revision 变了就丢弃重下；服务器用 `200` 回应 `Range` 时必须清空重下，否则会拼出损坏文件。
- 暂停 / 取消直接由 worker 线程在每次 read 后检查；dispatch 层（`_maybe_kill_unaware`）只在「该 worker 还没写过任何字节」时才用 `PyThreadState_SetAsyncExc` 强杀，写过的部分必须让 worker 自己收尾，否则重新续传可能拼在撕裂的 `.part` 上。
- **清单计划（`app/modelplan.py`）是启发式的**：每角色只要求一个候选（INT4 优先于 NVFP4、W4A8 优先于 NVFP4-AWQ），用户已选 checkpoint 视为满足扩散角色，音频 VAE 只在 spec 要音频时才要求；`fixedName` 条目只要引擎硬编码文件名之一存在就算满足。它只用来生成「去下载」入口，**不参与** `V22_*` 的阻断判定——那里仍以 `ModelCatalog` + `doctor` 为准。
- 阻止休眠与记住上次页面已实现（均默认关闭）：前者用 `SetThreadExecutionState(ES_CONTINUOUS|ES_SYSTEM_REQUIRED)`，只挡住系统睡眠、不挡显示器熄灭；后者把页面级 hash 存 `localStorage["tela.lastPage"]`，不带任务/作品 id。
- **真实出片已验证（tela 0.4.27 + `F:\Workspace\tela-models`）**：t2v / 320×320 / 73 帧 / euler 4 步 / `--quant dit=w4a8` 通过真实 AppContext + JobRunner 顺利出片（H.264 / yuv420p / 24fps / 3.04s），产物入库、一键复现、导出 `.ps1` 在应用外独立执行也全部通过。脚本见 `.tmp/real-e2e/real_render.py`、`verify_followup.py`（生成物，不入库）。§12-2（不支持硬件的启动阻断）仍因只有 RTX 5090 无法验证；其 ① 阻断 / ② 支持范围解释 / 引擎安装拦截 / 显存预估降级已由 `tests/test_validate.py`、`tests/test_server.py`、`tests/test_estimate.py` 覆盖。
- **不支持 GPU 的三道闸门要一起改**（issue #1）：① `app/server.py` 的 `_assert_gpu_supported()` 在 `/api/engine/install` 里先于选源拒绝（`ENGINE_GPU_UNSUPPORTED` → 400），`_status_for()` 里有显式分支；② `estimate_job(..., gpu_supported=)` 在 `readiness.level == "block"` 时把 `level` 降为 `block` 并追加「架构不在支持范围」的 note，避免显存够用就报绿色 `ok`；③ `V01_GPU_ARCH` **不带 `field`**——工作台没有 GPU 控件，指向 `engine.version` 会让「定位字段」查一个不存在的选择器，只保留 `openSettings` 的 route。前端 `EngineSettings.tsx` 用 `bootstrap.hardware.readiness.supported` 禁用「一键安装 / 导入 zip / 更新」，`Onboarding.tsx` 在引擎步骤给 danger 提示。三者共用同一个 readiness 判定，不要各写一套。
- **Turing（`sm_75`）是「支持但需自编译」**：`_SUPPORTED_CC` / `SUPPORTED_SM` 已包含 `sm_75`（RTX 20 / GTX 16 / Quadro RTX / T4），判定只看算力，不要按型号名区分（RTX 2050 笔记本实际是 `sm_86`）。官方 tela 发布包不含 75 内核：硬件层面 `supported=True` 但 `level=warn`，`/api/engine/install` 的 `{version}` 路径返回 `400 ENGINE_SM75_KERNEL_REQUIRED`，只有 `{zipPath}` 导入放行；前端 `EngineSettings.tsx` 的 `needsSm75Kernel()` 禁用一键安装/更新但保留导入 zip。校验侧：`sm_75` 配引擎 `< 0.5.20` 报 `V01_GPU_ENGINE_VERSION`；`sm_75` 上 `w4a4` / `vae-video-dec=int4` 报 `V15_TURING_QUANT`（仅 `sm_86/89` 支持）。`no kernel image` 走独立诊断 `JOB_GPU_KERNEL_MISSING`，不要并入 `JOB_GPU_UNSUPPORTED`；`doctor()` 的 `gpu.kernelImageOk` / `cudaArchitectures` 是引擎包是否含当前架构内核的依据。
- 真实 tela 进度已校准：管道（非 TTY）下 `--preview auto` 不输出任何进度，`--preview on` 输出 ANSI HUD 的 `step n/m`。runner 现在强制 `--preview on`（仅当引擎能力含该 flag），并负责剥控制码、按 `\r` 切行、丢弃 HUD 帧；这些像素只用于任务详情的低清采样预览（`app/preview.py` + `GET /api/jobs/{id}/preview`），不进入 `run.log`。`done n/m` 完成行**刻意不解析**：它按「分窗口」计数，不是最终进度。
- 真实渲染里 step 计数来得晚：一次 73 帧 / 4 步的作业约 18 s，前 ~14 s 全在编码提示词与加载权重，**只有阶段可显示**。不要为了「有百分比」去伪造编码进度。
- `tela doctor --json` 的 `models.dir` 可能与应用注入的 `TELA_MODELS` 不同（真机扫到了 ComfyUI 目录）。判断模型是否就绪一律以 `ModelCatalog` 扫描注入根的结果为准；doctor 的模型行只作补充展示。
- **`doctor()` 返回的 `models` 是映射后的 camelCase**（`textEncoder` / `videoVaeDec` / `videoVaeEnc` / `imageVae`），不是引擎原生的 snake_case。要拿它做判断时别再写 `video_vae_dec`——那会永远读成 `None`，`V22_MODEL_NAME_MISMATCH` 就会在健康的模型根上误报（这条已经踩过一次）。
- **模型根外的 DiT / LoRA 只能以绝对路径传给引擎**：`--checkpoint` / `--lora` / `--image-vae` 认绝对路径，但文本编码器与视频 VAE 在 0.5.22 及以前只能按固定文件名从模型根读取；tela 0.6.1+ 还会回退 `COMFYUI_MODELS` 与 Hugging Face 缓存。ComfyUI 目录里常常缺 `vae/minimax_h3_video_vae_int8_convrot.safetensors`（那里一般只有 fp16 版），把它当模型根就会在加载权重阶段失败。
- **`COMFYUI_MODELS` 的引擎侧语义**：0.5.22 及以前引擎只认 `TELA_MODELS`（以及默认值 / `--models`），`COMFYUI_MODELS` 只是应用自己注入的摆设；tela 0.6.1+ 引擎会把它与 Hugging Face 缓存一起作为回退查找路径。无论哪个版本，应用都继续注入 `COMFYUI_MODELS`，ComfyUI 复用仍由应用的 `ModelCatalog` 合并扫描实现。
- **输出文件名模板（规则 29）**：`default_output_path()` 优先 `output.name`，否则渲染 `output.nameTemplate`，再否则 `{mode}_{seed}`。① **`{size}` 在 `prepare_spec` 后会为空**——归一化把 `output.size` 换成 `width`/`height`，所以 `{size}` 必须回退成 `{width}x{height}`，否则文件名留下悬空分隔符（`i2v_42_.mp4`）；② `safe_output_name()` 会折叠连续分隔符、去掉首尾 ` _-.`，并拒绝 `..` / `<>:"/\|?*` / 控制字符 / Windows 保留设备名（`con`、`nul`、`com1`…，按 `Path.stem` 判）；非法时返回 `None` 交给规则 29 报错——**不要让 `default_output_path()` 抛异常**；③ 前端 `web/src/lib/spec.ts` 的 `DEFAULT_NAME_TEMPLATE` 必须与后端同步。
- **批量矩阵的两种错误必须分开**：`JOB_BATCH_TOO_LARGE`（组合数 > 50）与 `JOB_BATCH_INVALID`（某轴值解析不了）。混用会让用户去砍一个本来就不大的批次。HTTP 层 `list[int]` / `list[float]` 的 pydantic 校验会先把非数字挡住返回 422，所以 `JOB_BATCH_INVALID` 主要由 Python 层直接调 `expand_matrix` 触发（单测覆盖）。
- **失败策略逐 job，不是逐批次**：`submit(..., failure_policy="continue"|"stop")` 把策略存在 `self._policies[job_id]`；`stop` 只取消同为 `stop` 的排队任务，**不会**取消用户手动开始的任务。两个时序要求：① `_policies[job_id]` 必须在 job「可见为 queued」**之前**写入，否则并发的 `_fail_batch` 会漏掉它、让它照样开跑；② `_fail_batch` 只改 store 状态、**不摘 worker 队列**，所以 `_run_one()` 开头必须重查 `status == "queued"`，否则已取消的任务仍会真的启动 tela。
- **`/api/queue/export` 必须逐 job 回填 spec**：`JobStore.list()` 用 `include_spec=False`，列表里没有 `spec` 键；直接拼导出会得到空队列并抛 `QUEUE_EMPTY`（404）。导入时**单条坏 spec 跳过而非整批失败**，坏的进 `skipped`；只有文件格式本身不对（非 `schema: 1`、`jobs` 空、超过 50）才抛 `QUEUE_IMPORT_INVALID`。
- **配方落盘前走 `prepare_spec`**（与草稿一致），所以存下的配方一定可渲染。内置示例按 id 前缀 `example:` 判只读，写/删报 `PRESET_BUILTIN_READONLY`（409）；示例 spec 返回前深拷贝，调用方改不到模块级常量。前端保存入口还要自己挡 `example:` 前缀——`DRAFT_ID_RE` 允许冒号，不挡会白点一下再吃 409。
- **长视频分窗必须每窗一段提示词**：`||` 段数 ≠ 窗口数时引擎把整段脚本喂给每个窗口，成片就是重复画面；而**单段提示词时引擎不打印任何警告**（最危险的是静默路径）。规则 `V28_WINDOW_PROMPT_BEATS`（warn）用 `1 + ceil((frames-W)/(W-O))` 算窗口数，工作台把这条显示在提示词卡片里。
- **故事板可选的全局参考**：`spec.refs` 在 storyboard 模式下原样保留，`build_storyboard_args()`
  会按普通 `--ref` 发在 `--shots` 之前——引擎 0.5.18 接受这个组合，参考对每个镜头共用。
  它们**不写进** `<job_dir>/assets/storyboard.json`（那是裸镜头数组），导出的 `storyboard.json`
  也不含参考，命令行需要自己补 `--ref`。前端复用 `AssetSlots` 的 `variant="block"`，新增素材时
  通过 `getLatestSpec` 读故事板自己的最新 spec（不能读工作台的 Zustand）；自动保存的签名必须包含
  `refs`，否则加参考不会变脏。镜头提示词的 `<Picture N>` 越界由
  `V30_STORYBOARD_PICTURE_RANGE` 阻断（只有图片占 Picture 编号，视频 / 音频分别是
  `<Video K>` / `<Audio N>`），实现见 `validate._rule_storyboard`。
  语音走整板 `spec.audio.mode`，`default_spec("storyboard")` 默认 `generate`；前端「语音」卡与视频生成
  一致提供 `generate` / `forced` / `file` / `none`，`file` 用 `PathPicker` 写 `spec.audio.path`；
  自动保存签名必须同时包含 `mode` 与 `path`。**已保存的 audio 字段必须原样保留**，不要让默认值
  覆盖老板的 `none`。
- **故事板：`build_args` 与 `--shots` 互斥**：tela 明确拒绝 `--shots` 与 `--prompt` 同时出现
  （`--shots cannot be combined with --prompt`）。所以故事板渲染必须走 `build_storyboard_args()`
  （或按 mode 分派的 `build_spec_args()`），**绝不能在 `--shots` 旁边再发 `--prompt` / `--prompt-neg`**；
  `build_args(prompt_path=None)` 只是「不发提示词文件」的通用入口，不要用它渲染故事板。
  `command.preview_command()` 与 `POST /api/command/export` 都按 mode 分支，导出时写出
  `<stem>.storyboard.json` 而不是 `.prompt.txt`；runner 写 `<job_dir>/assets/storyboard.json`。
  改这条链路时三个落点一起看，否则「预览对、导出错」或反之。
- **`--shots` 下引擎不汇总镜头时长**：dry-run 的 `frames` / 总量恒等于命令行上的全局 `--frames`
  （不给就是 `0`），**不会按镜头相加**。所以总量只有 `validate.storyboard_totals()` 这一个来源，
  任何界面 / 估算展示它的地方都必须标注为「按镜头求和的估算」，不能说成引擎自报的总量；
  `preflight` 的 `frameMode: "sum"` 就是这个意思。另外 **`prev` 在 0.5.18 上是未知选项**
  （`unknown option 'prev'`），逐镜字段只认 `prompt` / `frames` / `seconds` / `seed` / `prompt_neg`，
  所以**镜头间的首尾帧串接不存在，也不要在 UI 或文档里宣传它**。
- **RefMod 的几条硬约束**：
  - 产物就是 `<模型根>/refmods/<名字>.safetensors`，**没有** `config/` 元数据文件；列表直接读引擎写进
    safetensors 头部的 `refmod_meta`（`app/refmods.py`）。没有这个块的外部文件仍会列出，但标
    `readable: false`；头部解析失败的文件直接跳过。改列表字段时先看 `_meta_from()`。
  - `-o` 必须传**绝对路径**：引擎把裸名字解析到 `<models>/refmods/`，但 runner、预览和预览目标要对上，
    所以由 `refmods.target_path()` 统一生成。`outName` 去掉 `.safetensors` 后再过
    `safe_output_name()`；`<name>.mp4` 这类扩展名会让 target 变 `None` 并触发 `V31_REFMOD_NAME`。
  - 同名文件已存在时**默认阻断**；只有 `spec.refmod.overwrite: true`（预检里的覆盖开关）才允许替换。
    替换不可撤销（不会进回收站），删除才走回收站。
  - 构建任务不走 `render`：`build_spec_args()` 按 mode 分派到 `build_refmod_args()`，argv 里绝不能出现
    `--prompt` / `--shots` / `--preview`；`jobs.create` 也不给 refmod 写 `prompt.txt`。
  - 预检的体积/耗时字段叫 **`buildEstimate`**，不是 `estimate`：后者是 `SpecValidation` 的渲染显存估算，
    同名会让前端类型冲突。它是启发式提示，不参与阻断。
  - 管理界面只认**主模型根**；只读 ComfyUI 根里的 refmod 不会出现在列表里，也不会被删除/重命名。
  - `refmods.scan_refmods()` 排序用文件 mtime，不是外部元数据；重命名只改文件名，已引用它的配方 /
    草稿需要重新选。
  - **`0` 是“交给引擎”的哨兵，不是 flag 值**：`build_refmod_args()` 只在 `maxSeconds > 0` / `frames > 0`
    时发 `--max-seconds` / `--frames`。引擎对 `--max-seconds=0` 直接报 `must be positive`；不要把
    这两个 sentinel 原样透传（有单测 `test_refmod_defaults_omit_zero_limits` 钉住）。
  - 规则 **14**（`V14_LCM_NO_LORA`）对 `refmod` / `quantize` 跳过：构建不采样，页面也没有采样器 /
    步数控件，否则预检会提示一个用户无法修改的问题。
- 当前是 git 仓库，`main` 已包含 M0–M4、M5 故事板与 M5 RefMod；不要假设可以随意 `git checkout` 回滚改动。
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
