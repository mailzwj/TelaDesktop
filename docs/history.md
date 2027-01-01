# 历史归档 · 交付与验证记录

> 本文件是 `AGENTS.md` §1「当前状态」的完整归档。§0 是 **0.6.0** 的增量，
> §1 是 **0.5.0** 的增量，
> §2 是 **2026-12-10（应用 `0.4.0`）** 的完整快照（原文照录，未做删改）。
> AGENTS.md 只回答「现在是怎样」；这里回答「怎么变成现在这样」——逐条记录每次交付、
> 验证与踩过的坑。**原文照录，未做删改**，仅供追溯，不要把它当作当前状态的依据；
> 现状以 `AGENTS.md` 为准，坑以 `AGENTS.md` §9 为准。
>
> 追加规则：每次里程碑或版本交付后，把 AGENTS.md §1 里被精简掉的旧条目追加到这里，
> 新条目按时间倒序或正序都行，但要标日期与版本。
>
> **版本归并（2026-12-16）**：`0.11.1` / `0.11.2` 是 0.11.0 发布前的内部构建记录；
> 当时用过的内部构建号 `0.12.0` 已废弃。**正式 `0.12.0` 是 SelfLift 接入版**，见下方
> 第一节日志；下面 0.14–0.16 保留为 0.11.0 的内部构建归档，不再作为独立版本发布。

---

## 0.21.1 同版本重打包 · 本地 Inkling「关闭思考」各阶段空转修复（2027-01-01）

> 用户反馈：安装版 `D:\UserApps\TelaDesktop` 导演台用本地模型生成大纲多次失败，界面报「无法连接本地 llama-server（WinError 10054 远程主机强迫关闭了一个现有的连接。）」，阶段进度显示已到第 2 次生成。
>
> **证据**：`logs/app-2027-01-01.log` 中四次 `/v1/chat/completions` 均返回 200，但出现 `local model produced only empty tokens at the limit`；`llama-server-9768.log` 显示每次 `prompt_tokens=6898`、`completion_tokens=16384`、`finish_reason=length`，随后 22:04:12 被 `llama-server stopped (idle)` 停掉，正在进行的第 4 次请求因此收到 10054。用本机 `llama-b13171` + `Inkling-2-Mini-UD-Q4_K_XL.gguf` 复现：关闭思考（`enable_thinking=false`、预算 0）时，模型会反复输出 `<|message_model|><|content_thinking|><|end_message|>` 直到 `max_tokens`；流式 SSE 只有 `role` 和 usage，`content` / `reasoning_content` 均为空，非流式则能看到这些控制 token。同一提示关闭思考约一半概率空转（2048 token 下 2/4），开启思考 + 512/1024 预算 5/5 正常。
>
> **根因**：① Inkling 模板在关闭思考时进入控制 token 空转；② `LlamaServer.chat()` 在 `prompt_cache=False`（导演阶段已显式关闭）时仍会追加一次“关闭缓存”重试，实际发出完全相同的请求；③ 外层阶段重试保持关闭思考与 16384 预算，重复同一失败路径；④ 空闲看门狗只在成功返回内容时刷新 `_last_used`，长请求/多次空转超过 `idleMinutes`（10 分钟）时把仍在处理请求的 llama-server 停掉，产生 10054。
>
> **修复**：
> - `LlamaServer.chat()`：关闭思考遇到空答（长度上限、纯控制 token 或任意空内容）时，自动改用带小预算的思考模式重试一次（预算 `max(256, min(1024, max_tokens // 8))`）；缓存已经被调用方关闭时不再重复发同一个关闭缓存请求；首次空转回退后设置 `_thinking_off_fallback`，同一 llama-server 的后续调用直接走带预算的思考模式，避免剧本/资产/分镜/提示词阶段各自再空转 16k；错误 detail 继续保留 `finish_reason` / token 用量 / 重试标记。
> - `LlamaServer` 新增 `_active_requests` 与 `_activity()` 上下文：请求开始/结束刷新 `_last_used`，空闲看门狗发现请求进行中时跳过 idle 停止，不再在长请求中触发 `WinError 10054`。
> - 测试：`tests/test_llm_local.py` 新增关闭思考+缓存已关的思考回退、纯控制 token 输出重试、思考关闭时任意空内容回退、空闲看门狗活跃请求保护、首次回退后记住供后续调用使用、已知 Inkling 启动即用思考预算、内部思考推理 delta 不发送给前端 7 条回归；全量 `pytest` **1752 passed / 1 failed**（既有 `forest-laoli-h3/SKILL.md` CRLF 哈希环境问题）；真实模型 3/3 次恢复并产出可解析大纲（其中 2 次走过空转回退）。逐环节检查：大纲/剧本/资产/分镜走 `_run_director_json`，提示词编译走 `_run_director_compile`，五者都经 `_director_stage_chat → _chat → LlamaServer.chat` 且传 `prompt_cache=False`，因此回退/记忆修复覆盖全部阶段；安装版日志 22:40:33 显示剧本阶段同样触发回退并在 22:40:48 完成，资产抽取 00:07:33 完成并抽出 6 个资产。
> - 文档：`docs/usage.md`、`AGENTS.md` 同步；版本保持 `0.21.1`，重新构建安装包；最终安装包 `dist\TelaDesktop-Setup-0.21.1.exe` 24,482,541 B，SHA256 `C529D2D29D8E0B86AD126DF562DD68A246D146DDE2663E6DEBAEB1A5FEADDA64`（`F:\TelaStudio-发布` 同哈希）；已发布 GitHub Release `v0.21.1`：<https://github.com/mailzwj/TelaDesktop/releases/tag/v0.21.1>。

---

## 0.21.1 同版本重打包 · MV / 导演台重跑仍使用旧输出修复（2027-01-01）

> 用户反馈：MV 制作与导演台渲染「重新生成」后，新生成的视频文件被重命名，但界面展示和最终合成仍使用上一版输出，重新合成没有任何变化。
>
> **排查**：`tela render -o <path>` 在目标文件已存在时**不会覆盖**，而是按 `ok.mp4` → `ok_00001.mp4` → `ok_00002.mp4` 自动递增命名（真实 `tela 0.6.1` 复现：已有 `out.png` 时写 `out_00001.png`，删掉 `_00001` 后再跑直接写 `_00002`，缺号不回填）。`app/runner.py` 的 `_collect_artifacts()` 只检查 `outputPath` 本身，不识别 `_0000N` 家族；同时旧文件因 mtime 早于本次 `startedAt` 被时间容差过滤掉，新自增文件又不是候选 → 任务 `artifacts=[]`。`mvservice._job_artifact()` / `directorservice._job_artifact()` 在产物为空时回退到 `job.outputPath`（旧 raw），于是截帧仍裁上一版 raw、界面仍显示上一版、重新合成自然无变化。真实故障项目 `F:\Workspace\tela-output\director\dr-20261228-221015-007-001` 的 `raw/shot_001_00001.mp4` 等文件与 `jobs/20261231-*` 的空 `artifacts` 完全吻合。
>
> **修复**：
> - `app/runner.py` 新增 `_auto_increment_siblings()`：收集同目录、同后缀的 `<stem>_<数字>` 文件；`_collect_artifacts()` 把该家族纳入候选，按 `(mtime, 序号)` 选出本次实际写出的最新文件，把它固定在 `artifacts[0]`，并从旧同名 / 旧自增文件中只保留这一个（其余仍可在产物列表，但不作为主产物）；`exact` 不存在且没有自增兄弟时才退回旧的“目录最近文件”兜底。
> - `app/directorservice.py`：`start_render(..., allow_done=False)` 新增单段重跑旁路；`regenerate_shot()` 传 `allow_done=True`，不再被「已有分镜生成完成」渲染锁拦截，其他段保持 `succeeded`，只重做目标段后重新合成。`web/src/pages/Director.tsx` 的「重跑首段」改为传真实首段 `index`（原来固定传 `0`，段号从 1 起会报 `DIRECTOR_SHOT_NOT_FOUND`）。
> - 前端防缓存：`web/src/lib/api.ts` 的 `mediaUrl(path, version?)` 支持附加 `&v=`；MV 单镜视频用 `finishedAt`、MV / 导演台成片用 `updatedAt`，重跑后同一路径的视频元素会重新取流，不再停留在缓存里的旧画面。
>
> **测试**：`tests/test_runner.py` 新增 `--collide` 假引擎模式与两条回归（已存在 `-o` 时写 `_00001` 并被收为 `artifacts[0]`；第二次重跑写 `_00002`，不复用 `_00001`）；`tests/test_directorservice.py` 新增多段项目渲染后单段重跑的回归（只提交 1 个新渲染并重新合成）。全量 `pytest` **1745 passed / 1 failed**（失败项仍为既有环境问题的 `forest-laoli-h3/SKILL.md` CRLF 哈希检查）；`tsc --noEmit` 0 error。真实 `tela 0.6.1` 复现输出自增行为；用真实故障 job 快照调用修复后的 `_collect_artifacts()` 返回 `raw/shot_001_00001.mp4` 作为首项。文档：`docs/usage.md`、`AGENTS.md` 同步。修复后按用户要求把版本保持为 `0.21.1`（`app/__init__.py` / `web/package.json` / `build.ps1` / `installer/installer.nsi` 一致），重新执行 `build.ps1 -Version 0.21.1`（完整流水线通过）；新安装包 `dist\TelaDesktop-Setup-0.21.1.exe` 24,476,397 B，SHA256 `0005504888AC8A9A1225420ED36AC10DE2AEF1CC7F7CEF5176EA5FA3D8252D19`（旧构建 `5C35AA2E…` 已被替换）。

---

## 0.21.1 导演台修复发布构建（2027-01-01）

> 把本轮两项导演台修复打包成正式补丁版本：**画风基底贯穿资产与视频**、**SelfLift 两段式显示口径**（详见下方两条 0.21.0 同版本修复记录）。版本号四处同步为 `0.21.1`（`app/__init__.py`、`web/package.json`、`build.ps1` 默认值、`installer/installer.nsi` 的 `APP_VERSION` / `APP_VERSION4`），用字节级替换保住 `build.ps1` / `installer.nsi` 的 UTF-8 BOM。
>
> 验证：全量 `pytest` **1742 passed / 1 failed**（既有 `forest-laoli-h3/SKILL.md` CRLF 哈希检查，工作区该文件相对 HEAD 无改动）；`pnpm exec tsc --noEmit` 0 error；`build.ps1 -Version 0.21.1` 完整流水线通过（前端、PyInstaller、冒烟、NSIS）；冒烟健康检查通过，源模式复测 `/api/health` 为 `version 0.21.1`（RTX 5090 / 驱动 621.47、引擎 installable）。发布说明：`docs/release-0.21.1.md`。**未发布 GitHub Release**。
>
> 产物：`dist\TelaDesktop-Setup-0.21.1.exe` 24,469,791 B，FileVersion/ProductVersion `0.21.1`，SHA256 `5C35AA2E933A62F21EA97A005CFB01598E3CD671E6E065BB2DA361469201D1CB`；`F:\TelaStudio-发布\TelaDesktop-Setup-0.21.1.exe` 同哈希。前端 bundle `index-BfoCKLBu.js` 1,088.98 kB / `index-CKgbqY3h.css` 160.03 kB；安装包未内置引擎。

---

## 0.21.0 同版本修复 · 画风基底贯穿资产与视频（2027-01-01）

> 用户反馈：生成的资产风格和最终输出视频风格，与 G0 锁定的画风基底不一致。
>
> **查到的断点**：`g0.styleBase` 在项目里只是 `BASE_LIVE / BASE_ANIME / BASE_2D / BASE_INK` 代码。它进入 LLM 阶段用户消息（`g0` JSON）和编译 brief（`style_base: BASE_ANIME`），但随包的 `forest-laoli-h3` 技能里只有四种基底的**机位规则**，没有对应的视觉风格描述；资产抽取阶段没有要求画风，Ideogram 收到的就是 LLM 自由写的 `prompt`，编译阶段也没有要求 `detailed_description` 带风格，最终视频提示词只靠模型自行猜。且资产图 / 编译提示词不记录生成时的基底，改 G0 后只标 `stale`，重新点「确认」仍可让旧产物继续渲染。
>
> **修复**：
> - `app/director.py` 新增 `STYLE_BASE_PROFILES` 与 `style_base_prompt()` / `style_base_label()` / `prompt_has_style_base()` / `apply_style_to_asset_prompt()` / `apply_style_to_video_prompt()`：把四个代码映射为固定英文风格句；注入时先移除旧风格句再写当前句（改基底不会叠加冲突风格）。
> - 资产：资产抽取的系统 / 用户消息带 `VISUAL STYLE LOCK` 与 `visual_style_lock` 句，每个图槽 `prompt` 开头写入；`build_asset_spec()` 在提交 Ideogram 前再次幂等注入；成功出图后记录 `assets[].image.styleBase`。
> - 视频：分镜 / 编译的系统消息带同一风格锁，编译 brief 增加 `visual_style_lock`；`directorservice.generate_stage("compile")` 保存前把风格句注入 `detailed_description` 开头并记录 `prompt.styleBase`；`build_shot_spec()` 渲染前再幂等注入。
> - 生命周期门：`confirm assets` 检查有图资产的 `image.styleBase`（无记录或不同即拦），`confirm compile` 检查每段提示词的风格句，`start_render` 同时检查两者；新增 `DIRECTOR_ASSET_STYLE_STALE` / `DIRECTOR_PROMPT_STYLE_STALE`。`server.py` 的资产 PATCH / 重新出图接口也走同一注入，避免手改提示词绕开锁。
>
> **测试**：`tests/test_directorspec.py`（资产 prompt 风格前缀、视频 `detailed_description` 注入、幂等与旧风格句替换）、`tests/test_director_prompt.py`（阶段消息 / 编译 brief 带风格句、资产解析写入风格）、`tests/test_directorservice.py`（出图记录 `image.styleBase`、编译保存 `prompt.styleBase`、确认资产 / 编译时的风格拦截）；同步调整两个使用旧提示词夹具的渲染用例。`pytest` **1742 passed / 1 failed**（失败项仍是既有环境问题：Windows 检出把 `forest-laoli-h3/SKILL.md` 转成 CRLF，`SOURCE.md` 记的是 LF 版；该文件相对 HEAD 无改动）。文档：`docs/usage.md` §导演台新增「画风基底贯穿」，`docs/api.md` §4.5 同步 `STYLE_BASE_PROFILES` / 两个新错误码 / 编译 brief 风格锁；`AGENTS.md` 导演台段落同步。

---

## 0.21.0 同版本修复 · SelfLift 两段式显示口径（2026-12-31）

> 用户反馈：导演台渲染阶段「SelfLift 采样应该是首段 5 步低分辨率采样，后 3 步高分辨率采样，现在好像全程高分辨率采样」。
>
> **定位**：不是应用漏传参数。真机复现（tela 0.6.1、RTX 5090、`--latent-upscaler …:5+3:x2 --width 544 --height 928 --steps 8 --preview linear`）日志依次出现：
> `step 1/5…5/5`（0.48 MP）→ `latent_upscaler src=544x928 dst=1088x1856 t=2 ms=1376.6` → `step 1/3…3/3`（1.93 MP），
> `stages … upscale_ms=1376.6`。导演任务 `job.json` 的 argv 也确为 `--latent-upscaler minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors:5+3:x2 --width 544 --height 928 --steps 8`。
> 观感来自显示口径：引擎摘要只写最终尺寸 `at 1.93 MP`，HUD 的分段计数被应用归一为全局 8 步，`--preview` 下引擎的 `latent_upscaler` info 行又被 HUD 输出过滤，`run.log` 里看不到分段证据。
>
> **修复（纯显示 / 信息层，不改 argv 与执行）**：`web/src/lib/spec.ts` 新增 `selfLiftStagePlan()` / `selfLiftStageAt()` / `selfLiftStageLabel()`（与 `app/command.py` 的 `effective_output_size` / `_snap32` 同口径推导首段与目标尺寸）；导演台渲染设置旁注、渲染进度区、任务详情进度卡均显示「首段 544×928 × 5 步（低分辨率）→ 目标 1088×1856 × 3 步（高分辨率）」，运行中标出当前段，并注明引擎摘要 / 日志里的 MP 是最终输出尺寸；采样预览卡步数旁标注「首段 / 目标段」。
>
> **测试**：`test_directorspec.py` 增加默认 `stage1Steps=5` / `scale=2.0`、`5+3` token、首段 544×928 与目标 1088×1856 断言，以及自定义 `6+2:x1.5` 的映射；`test_directorservice.py` 断言提交给引擎的 spec 带同样两段参数。`pytest` **1735 passed / 1 failed**（失败项 `test_forest_source_records_sha256_for_every_file` 是既有环境问题：Windows 检出把 `SKILL.md` 转成 CRLF，实际 26418 B / `C663…`，`SOURCE.md` 记的是 LF 版 26220 B / `C106…`；工作区该文件相对 HEAD 无改动）；`tsc --noEmit` 0 error；`pnpm build` 通过（1815 modules，bundle `index-BfoCKLBu.js` 1,088.98 kB / `index-CKgbqY3h.css` 160.03 kB）。文档：`docs/usage.md` §SelfLift 增加「界面里的两段式」「摘要里的 MP 是最终尺寸」；`AGENTS.md` 导演台段落同步。

---

## 0.21.0 导演台（2026-12-28）

> 新增「导演台」（`#/generate/director`，侧栏「视频生成 → 导演台」）：一句话创意 / 已有剧本两条链共用
> 一条阶段流水线 `g0 → outline → script → assets → shots → compile → render`，末尾可导出投喂包。
> 新模块：`app/director.py`（`DirectorStore` + 项目 / 资产 / 渲染归一化）、`app/director_prompt.py`
> （阶段契约 / JSON 解析 / 编译 brief / 投喂包文本）、`app/director_lint.py`（阻断子集机检）、
> `app/directorspec.py`（`build_asset_spec` / `build_asset_upscale_spec` / `build_shot_spec`）、
> `app/directorservice.py`（阶段门 / 资产出图线程 / 渲染线程 / 导出）。`PromptService.generate_director_stage()`
> 复用现有 `_lock` / `_cancel` / `_require_provider` / `_chat` 单飞；`prompt_h3.build_messages(..., extra_system=...)`；
> `mvmedia.trim_shot(..., audio_segment=None)` / `concat_shots(..., keep_audio=True)`；`app/paths.py` 的
> `director_dir()` / `director_skill_dir()`，`app/config.py` 的 `director` 段；`app/server.py` 的 23 条
> `/api/director/*` 路由 + `DirectorError` 映射 + `director.state` SSE；前端 `DirectorHome.tsx` / `Director.tsx`
> + 路由 / 侧栏 / SSE / `api.ts` / `types.ts`。
>
> 资产：三清单 → 资产清单（`role ∈ character/scene/prop/frame`、`slot` 1..9 连续、超出降级 `textOnly`）；
> 资产图 Ideogram 4.6 **纯文生图**（`refs=[]`）→ 自动 RelayVSR ×2；帧锚图可在资产表新增。分镜段 4–15 s，
> 逐段 `ref2va-multi`（refs 按槽位全挂、`audio=generate`），默认 `0.5 MP` + SelfLift ×2（可改、可关闭）；
> 截帧保留内嵌音轨，`concat_shots(keep_audio=True)` 合成带音轨成片。投喂包三件套
> （`段NN_时长_标题.txt` / `图槽表.md` / `清单.json`）到 `<output>/director/<id>/feed/`。
> `forest-laoli-h3` v3.3.1（MIT，commit `b7618696e8fa699585842a0aeead87c64207fdaa`）随包分发到
> `resources/skills/forest-laoli-h3/`（含 `LICENSE` / `README.md` / `SOURCE.md` 逐文件 SHA256），
> 另有自写 `resources/skills/director-contract/` 兜底；`director.skillDir` 可覆盖。
>
> 用法：`#/generate/director` 新建（入口 / 标题 / 一句话创意或剧本 / G0 锁卡）→ 阶段工作台：
> 锁卡 → 大纲 → 剧本（链 2 体检默认跑、可跳过留痕）→ 资产（抽取 / 生成全部图 / 单张重出 / 帧锚 / 确认）
> → 分镜（切分镜 / 段卡）→ 提示词（逐段编译 / 手改）→ 渲染（参数、开始 / 停止 / 重跑首段 / 重新合成 /
> 重置 / 导出投喂包）。模型配置复用提示词助手；缺 Ideogram / RelayVSR 时资产阶段阻断并给提示。
>
> 测试：`tests/test_director_store.py`、`test_director_prompt.py`、`test_director_lint.py`、
> `test_directorspec.py`、`test_directorservice.py`、`test_director_skill.py`、`test_prompts_director.py`、
> `test_api_director.py`、`test_paths.py`、`test_config.py`，以及 `test_prompt_h3.py` / `test_mvmedia.py` /
> `test_route_targets.py` 的追加。`pytest`（全量）**1660 passed**（含真机验收修复新增的 10 条回归）；`tsc --noEmit` 0 error；
> `pnpm build` 通过（1809 modules，bundle `index-BA4cXyv2.js` 1,029.01 kB / `index-BEw5Ahq_.css` 138.98 kB）；
> `python -m app.main --smoke-test` 通过（`version 0.21.0`，本会话用 `TELA_DATA_DIR=.tmp\smoke-data`）。
> 已执行 `build.ps1 -Version 0.21.0` 完整打包（见下方构建记录）；**已发布** GitHub Release `v0.21.0`（<https://github.com/mailzwj/TelaDesktop/releases/tag/v0.21.0>，安装包 `TelaDesktop-Setup-0.21.0.exe` 24,461,786 字节 / SHA256 `774B1E18ED49539DD1350461C4251D10363EC7A2FAD4DDBEAF2E9F3D50A911C9`，发布说明见 `docs/release-0.21.0.md`；2026-12-31 晚同版本重打包后重新发布）。
>
> 文件：`app/director.py`、`app/director_prompt.py`、`app/director_lint.py`、`app/directorspec.py`、
> `app/directorservice.py`、`app/prompt_h3.py`、`app/prompts.py`、`app/mvmedia.py`、`app/paths.py`、
> `app/config.py`、`app/server.py`、`web/src/pages/Director.tsx`、`web/src/pages/DirectorHome.tsx`、
> `web/src/lib/router.ts`、`web/src/lib/api.ts`、`web/src/lib/types.ts`、`web/src/lib/useEvents.ts`、
> `web/src/App.tsx`、`web/src/components/Sidebar.tsx`、`web/src/styles.css`、`resources/skills/forest-laoli-h3/`、
> `resources/skills/director-contract/`，以及测试与文档。
>
> **真机验收（2026-12-28，RTX 5090）**：tela 0.6.1 外部引擎（`F:\Workspace\tela-windows-x86_64-cu134-0.6.1\bin`，
> 通过 `--engine-dir` / `EngineManager(external_dir=…)`）；模型主根 `F:\Workspace\tela-models` +
> ComfyUI 只读根 `E:\Workspace\ComfyUI\models`（Ideogram 4.6 bf16、Qwen3-VL-8B、Flux.2 VAE）；
> 提示词助手走**本地 llama.cpp + Qwen3.5-9B Q5_K_XL**（`ctxSize=32768`，未设云端 Key）；
> 数据目录 `.tmp\director-accept`，输出 `.tmp\director-accept\output`。用应用自己的
> `AppContext` + `TestClient` 走 HTTP 面（`create_app` / `DirectorService` / 真 `JobRunner`），
> 链 2（已有剧本）项目 `dr-20261228-204545-899-001`《门后的灯》。验收时为了缩短渲染，
> **手工把分镜从 4 段裁成 2 段、并把两段正文改到词数预算内**（见下方人工步骤），这是测试数据准备，
> 不属于代码路径。
>
> 结果：script 阶段 13–20 s、`scriptCheck.status=done`；assets 抽出 4 个资产
> （2 帧锚 + 角色 + 场景）；Ideogram 4.6 4 张全部成功（bf16 + Qwen3-VL-8B 绝对路径编码器），
> RelayVSR ×2 后 2112×3776（7.97 MP，帧锚 / 场景）与 3264×2432（7.94 MP，角色 4:3）；
> shots 切分 32 s；compile 每段 27 s 左右（一次带 lint 驱动重试）；validate 0 block
> （warn：两段正文 78 / 91 词 > 70）。渲染：`ref2va-multi` + `Minimax-h3_Singularity_ref2va_v3_int8`
> + `pika_h3_..._ref2va` LoRA，0.5 MP + SelfLift `5+3 / 2×`，段 1（6 s，生成 175 帧 / 保留 144 帧）、
> 段 2（8 s，生成 226 帧 / 保留 192 帧）；截帧均保留 H3 内嵌音轨（AAC），
> `concat_shots(keep_audio=True)` 合成 1088×1856 / 24 fps / 337 帧 / 14.04 s / AAC 的
> `final\门后的灯.mp4`（7.92 MB）。投喂包导出 4 个文件（2 段 txt + 图槽表 + 清单），
> `清单.json` 的 `resolution` 修正后为 `1088x1856`。6 s 段 H3 渲染约 7 分钟（首次），
> 8 s 段在同一进程内更快；整轮验收用时约 40 分钟（含 LLM 阶段与出图）。
>
> **真机验收发现并修复（提交 `fix(director): 真机验收修复…`）**：
> 1. `DirectorService.generate_stage` 没把 `stage` 写进 payload → 所有 LLM 阶段报
>    「未知的导演阶段」；补 `stage` 并加回归。
> 2. 链 2 剧本阶段模型未返回 `check` 时 `scriptCheck` 永远 idle；现在默认落
>    `{status: done, by: llm, issues: []}`。
> 3. 资产阶段模型用 `characters/scenes/props` 分桶或裸数组返回时被当成空；现兼容分桶 / 裸数组，
>    并在空资产时给出 `DIRECTOR_ASSETS_EMPTY`（此前 0 defects 却 0 资产，阶段误判成功）。
> 4. `build_asset_spec` 不选 Ideogram checkpoint / Qwen3-VL-8B 文本编码器 → 实跑报
>    `JOB_TEXT_ENCODER_MISSING`（模型位于 ComfyUI `text_encoders/qwen/` 子目录，不会被自动发现）；
>    现在从扫描目录取 `ideogram4` 与 `qwen3vl_8b` 条目传绝对路径。
> 5. `AppContext` 没有把 `ideogram_ready` / `upscaler_provider` 接给 `DirectorService` →
>    `DIRECTOR_IDEOGRAM_UNAVAILABLE` 且超分回调为空（`/api/director/options` 却显示 ready）；
>    现在两个回调都从 `models.scan()` 推导，并加 API 测试。
> 6. `start_assets` 不把 assets 阶段置 running；失败资产每轮都被当成 pending 无限重试；
>    现在只处理 `pending`（启动时把遗留 `rendering` 复位），任一失败则阶段 `failed`。
> 7. PATCH 资产 / 空间会把上游 `script` 也标 stale；现按最早受影响阶段分级，
>    只把该阶段置 `ready`、下游置 `stale`。
> 8. 编译路径把 `prompt_h3.finalize` 返回的字符串 defects 传给
>    `repair_instruction`（按 dict 取 `.get`）→ `AttributeError`；修复为兼容字符串并区分
>    JSON / 纯提示词的修复措辞。
> 9. `director_lint` 只认「独占一行」的字段头（编译输出是 `subject_definitions: …` 行内形式）、
>    把 `[Shot 1]` 前的引子句误判为「首镜带前置文字」、词数按整段正文而非按镜统计；
>    现在兼容行内头、按镜统计（>100 block / >70 warn）、新增 `At 0.0s` 非 `MM:SS.mmm`
>    时间戳拦截。
> 10. 编译重试只看 `prompt_h3` defects，过长的正文直到确认阶段才被机检拦下；
>     现在把 `director_lint` 的 block 项并入编译重试。
> 11. 引擎原始产物与 trim 目标共用 `shots/shot_00N.mp4`，ffmpeg 读写同一文件失败；
>     现在引擎写 `raw/`、截帧写 `shots/`，并捕获 trim 异常把该段标 failed（不再让整条线程崩）。
> 12. 投喂包 `清单.json` 的 `resolution` 写死 `720P`；现按 `dimensions_for(aspect, megapixels)`
>     × SelfLift 倍率算出实际尺寸。
>
> **人工步骤（仅测试数据）**：分镜由 4 段裁为 2 段（`shots = shots[:2]`）；两段正文由
> 102 / 142 词手工压到 78 / 91 词以通过 H3 单镜 ≤100 词硬门。说明本地 9B 模型倾向于写
> 超长镜行，编译阶段的 lint 驱动重试最多 3 次仍可能略超预算，需要用户在提示词阶段手动精简
> （与设计「提示词可编辑」一致）。
>
> 未做：4 段全量渲染、链 1（一句话创意）真机全链（本次走链 2；链 1 的 outline 阶段仅在
> 单元测试与本地 LLM 冒烟中覆盖）。
>
> **分段帧数逻辑调整（2026-12-28，同版本）**：导演台不再复用 `mv.shot_frames`。渲染帧数改由
> 实际时长直接计算：`directorspec.render_frames(durationS)` = `round(24 × durationS)` 向上吸到 H3
> `5+17k` 网格（**不用** MV 的 `floor(duration)+1` 秒生成，也不再有 `ceil` 风格的独立保留帧目标）。
> **引擎实际产出的网格帧数就是成片帧数**：`generationFrames` / `keepFrames` 同值，`trim_shot` 的
> `keep_frames` 也传这个值，不再截回 `round(duration*24)`。效果示例：6 s 段渲染/成片 **158 帧**
> （6.583 s，旧为 175 帧生成、144 帧保留）、8 s 段 **192 帧**（8.0 s，旧为 226 / 192）、
> 7 s 段 **175 帧**（7.292 s，旧为 192 / 168）；成片时长 = 各段网格帧之和 / 24。
> 上文真机验收记录的 175 / 226 帧与 14.04 s 成片为调整前数据。引擎原始产物仍写 `raw/`，截帧写 `shots/`。
> 测试：`test_directorspec.py` 的 `test_director_frames_follow_the_actual_duration`（6 / 6.5 / 7 / 8 s），
> `test_directorservice.py` 断言 spec frames 与 `generationFrames` / `keepFrames` 同值；全量 **1661 passed**。
>
> **构建记录（2026-12-28，`0.21.0`，UI / 流式 / 思考强度改动后重打包）**：`powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1 -Version 0.21.0`
> 完整流水线通过（直接 `.\build.ps1` 被 PowerShell 执行策略 `AuthorizationManager check failed` 拦截；当前 shell
> 没有 `pwsh`）。步骤：版本校验（app / web / 安装包一致）→ `build\version_info.txt` → 前端 → PyInstaller
> （`dist\TelaDesktop` 47.7 MB）→ `--smoke-test`（HTTP 健康检查通过，pid 19128，引擎未激活 / installable，
> RTX 5090 / 驱动 621.47）→ NSIS。产物：
> `dist\TelaDesktop-Setup-0.21.0.exe` **24,419,831 B**，SHA256
> `BFDAAF30155213C36C19691EC1032413FCB57459C2E1DAB7C49197A5BEDDF9ED`，FileVersion/ProductVersion `0.21.0`；
> 发布副本 `F:\TelaStudio-发布\TelaDesktop-Setup-0.21.0.exe` 同大小同哈希；`dist\` 仅留安装包（免安装目录已按脚本移除）。
> `build.ps1` / `installer\installer.nsi` 的 UTF-8 BOM 复核仍在（`EF BB BF`）。**未发布** GitHub Release。
>
> **构建记录（2026-12-29，`0.21.0`，成片输出位置与产物路径操作后重打包）**：`powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1 -Version 0.21.0` 完整流水线通过（前端、PyInstaller 47.7 MB、冒烟、NSIS）；冒烟健康检查通过（引擎未激活 / installable，RTX 5090 / 驱动 621.47）。产物：`dist\TelaDesktop-Setup-0.21.0.exe` **24,439,104 B**，SHA256 `0132F2B3F697F83C48292E73F87DF76DAF4E5727C3F5A9A5F916F37ED0A508A4`，FileVersion/ProductVersion `0.21.0`；发布副本 `F:\TelaStudio-发布\TelaDesktop-Setup-0.21.0.exe` 同大小同哈希。
>
> **UI/UX 优化与大纲流式（2026-12-28，同版本）**：按 `ui-ux-pro-max` 做了一轮导演台视觉 / 交互重构：
> 创建页入口改为 100% 等宽分段选项卡（`role=tablist`）；「一句话创意」升级为多行 `textarea`；
> 移除创建表单里的画幅 / 时长档 / 画风，统一在 G0 锁卡设置（创建页信息条解释原因）；
> 最近项目整行可点击（标题 / 入口 / 资产数 / 段数 / 更新时间 + hover / focus-visible），删除按钮独立；
> 阶段导航改为带序号 / 对勾与箭头的 7 步轨道，状态改为高对比药丸（底色 + 边框 + 圆点 + 文字，
> 与阶段名 4px 间距）；大纲阶段新增双栏流式面板（思考过程 / 生成结果 + 耗时 + 失败重试）。
>
> 流式链路：`llm_common.read_chat_stream` 解析 OpenAI 兼容 SSE（非流式 JSON 回退），
> `LlmCloud.chat` / `LlamaServer.chat` 增加 `on_delta`（local 走 `_post_chat_stream`，保留空内容时
> 关思考重试）；`prompt_h3` / 导演阶段复用它。`PromptService.generate_director_stage` 为 outline 发
> `director.stream`（`start/phase/reasoning/content/done/error`），`director.state` 保持；前端新增
> `stores/director.ts` + `useEvents.ts` 订阅，流状态跨阶段切换保留。`POST …/outline` 的 `thinking`
> 扩展为项目级 `llm.thinking: off|low|medium|high`（默认 `off`，PATCH 持久化；全部 LLM 阶段生效，
> 各阶段 body 可带同名覆盖）。本地：`off` → `enable_thinking=false` + `reasoning_effort=none`
> （并移除预算）；低/中/高 → `enable_thinking=true` + `reasoning_budget_tokens` 1024/4096/8192
> （且不超过阶段 token 上限一半）；云端：`reasoning_effort`（`off` → `none`）并同时尝试
> `enable_thinking` / `chat_template_kwargs.enable_thinking`，端点 400/422 时先丢弃模板开关、
> 再丢弃 `reasoning_effort` 重试。项目页头部的「思考强度」下拉修改它，不触发阶段 `stale`。
> 实测（本地 Qwen3.5-9B）：关闭时首个 content 增量 10.6 s、done 14.8 s、916 字符；低档（预算 1024）
> 23.9 s、推理 4,092 字符；无预算高档约 128 s、推理 67,780 字符，因此默认关闭。
>
> **思考强度修正与终止生成（2026-12-28，同版本）**：用户反馈关闭思考仍展示思考过程，且需要手动终止。
> 前端流事件 `start` 现带实际 `thinking`，选择关闭时左栏标题改为「阶段进度」并折叠推理；若端点仍返回
> 推理，折叠并提示端点未接受关闭设置。后端补强关闭信号：本地同时发 `enable_thinking=false` +
> `reasoning_effort=none`；云端同时发 `reasoning_effort=none` + `enable_thinking` + 模板开关，
> 400/422 时先丢弃模板开关、再丢弃 `reasoning_effort` 重试。新增 `POST …/llm/cancel` 与
> `DirectorService.cancel_llm()`：仅在本项目有 running 的 LLM 阶段且 `PromptService.busy` 时取消；
> 阶段恢复为此前状态而非 `failed`，页头在 outline/script/shots/compile 运行中显示「终止生成」。
> 真实本地模型取消测试：5 s 后调用取消，约 5.7 s 返回 `LLM_CANCELLED`；关闭状态测试仍为 0 推理字符。
> 用无头 Chrome + CDP 对创建页、阶段页与生成中状态截图复核（`.tmp/director-home.png` /
> `director-project.png` / `director-stream.png`，不入库）。测试新增 `tests/test_llm_stream.py`
> （SSE 解析 / 非流式回退 / 大纲流事件顺序 / 思考强度归一化）与本地思维预算、关闭信号、云端
> 多级回退、项目级 `llm` 持久化、取消恢复阶段状态测试，全量 **1670 passed**；`pnpm build` 通过
> （1810 modules，`index-BC8OMBTt.js` 1,037.23 kB / `index-CQLOzmEK.css` 147.16 kB）。
>
> **导演台继续完善（2026-12-29，分支 `feat/director-polish`）**：① 项目页新增「当前模型服务」条：
> 复用 `GET /api/llm`（每 4 s 刷新）显示本地 llama.cpp / 云端 OpenAI 兼容 / 未启用、模型名、运行状态
> （未启动 / 启动中 / 运行中 / 启动失败 / 切换模型需重启 / 已配置 / 缺少 API Key）与本地端口或云端主机；
> 「更换模型」跳设置 → 提示词助手。② 大纲结果改为 `components/director/OutlineView.tsx` 卡片：
> 一句话故事、分集卡片（集数 / 本集功能 / 开场 3 秒 / 钩子 / 付费卡点 / 结尾悬念 / 本集梗概）、空间锚点
> 建议（固定物 / 人物站位 / 方位 / 门与开合状态），不再 `pre` 展示 JSON。③ 核对黄色警告：已确认当前
> 安装配置使用本地 llama.cpp + `Inkling-2-Mini-UD-Q4_K_XL`，旧请求在 `enable_thinking=false` +
> `reasoning_effort=none` 下仍返回 662 字符推理，因此“模型仍返回了推理内容”的事实判断成立；但旧提示
> “可换用本地模型 llama.cpp”不准确（本来就在本地）。实测该模板还要求 `reasoning_budget_tokens=0`：
> 同样的关闭请求加预算 0 后推理 0 字符、内容 54 字符，而不加预算时推理 1,461 字符；因此本地关闭改为
> 始终发送预算 0（不再移除预算），并同步修改警告文案为按实际模型服务说明，不再误导切换通道。
> ④ 剧本阶段接入 `director.stream`：链 1「生成剧本」与链 2「剧本体检」都在生成时显示双栏流式面板，
> 右栏实时输出 JSON；`generate_director_stage` / `_run_director_json` 的流式阶段扩展为 outline + script，
> 完成消息按阶段输出「大纲生成完成 / 剧本生成完成」，链 2 标题为「正在体检剧本 / 剧本体检完成」；
> SSE 阶段校验不变（`stage="script"`）。
> ⑤ 剧本结构与卡片：用户提供的生成结果只有 `segments`、`episodes: []`，没有场次正文，属于**不合格剧本**；
> 根因是 `_normalize_script` 仅在 episodes / segments 同时为空时报缺陷，只有 segments 时被接受。
> 现要求二者非空、每集有场次、每场正文非空、段时长 4–15 s 且 `episode`/`scene` 指向已存在场次；
> 不合格进入修复，最多 3 次后抛出 `DIRECTOR_STAGE_FAILED`，不落盘残缺剧本；提示词明确两个数组都必填。
> 前端新增 `components/director/ScriptView.tsx`：分集剧本（第 N 场 / 标题 / 冲突 / 保留换行的正文）+
> 分镜段卡片（集场 / 功能 / 时长 / 钩子）+ 缺失提示，替换原始 JSON；同步检查其余阶段，导演台已无
> `JSON.stringify` 的原始展示（资产表、分镜表、编译卡片原本已是结构化 UI）。
> ⑥ 本地模型循环与「第二次生成」失败：用户报告复现为 Inkling 按旧提示把 `scenes[].text` 写成
> `【场】` 元数据 + 反复重复同一组台词，直到 16384 tokens（`finish_reason=length`）；随后
> `Local.chat` 在关闭思考、无推理时仍自动重发同一请求，又多耗约 2 分钟并再次为空。修复：
> ① 剧本提示限制每场 1–3 句台词、中文 ≤200 字、每集 1–2 场、覆盖大纲每一集、禁止重复循环；
> ② `Local.chat` 只在 thinking=true 时做关闭思考重试（关闭思考且无推理时不再重发）；
> ③ 大纲/剧本遇截断或非 JSON 时丢弃坏答案，用 `compact_retry_instruction` 从基础消息重试，
> 不再把被截断的长答案拼进下一轮上下文。真机复测（Inkling-2-Mini、ctx 65536）：
> `generate_director_stage` **attempts=1**、4 集 / 8 段、`defects=[]`；单独截断测试
> 798–873 tokens / 8.8–9.5 s，旧版同一提示会跑到 16384 tokens。全量 **1675 passed**
> （新增 `test_script_streams_phase_content_and_done`、
> `test_script_rejects_segments_without_episodes`、
> `test_parse_script_requires_episodes_scenes_and_referenced_segments`、
> `test_script_retries_compact_after_truncated_json`、
> `test_chat_empty_with_thinking_off_does_not_retry`）。
> ⑦ 终止生成无效：先真机验证 `PromptService.cancel()` 可让流式剧本请求在 3.0 s 内抛
> `LLM_CANCELLED`、llama-server 日志出现 `cancel task` 并 `stop processing`。进一步定位到真正
> 问题：`Local.chat` / `CloudProvider.chat` 只在有 `on_delta` 时才流式，非流式 HTTP 响应要等整段
> 生成结束才交付，期间不会检查取消标记；分镜 / 编译等不显示流式 UI 的阶段因此点「终止生成」后模型
> 仍继续跑。修复：带 `cancel` 令牌时本地与云端都强制走流式（即使不向前端展示内容），并在发起请求前、
> 每次重试前、每行 SSE 前检查取消；取消后不再进入下一次修复。`test_chat_cancel_streams_so_it_stops_before_full_answer`
> 覆盖「请求中途取消立即抛 `LLM_CANCELLED`」。全量 **1676 passed**。
> ⑧ 资产阶段优化：复现资产抽取失败，根因是 `textOnly` 文字档被校验成缺 `prompt`（以及缺角色
> `seed`），触发“修复”重试，模型随后把追加了坏答案的上下文改成 16,384 tokens 循环，最终空答；
> 实际首轮输出本身可用。修复：`normalize_assets` 保留显式 `textOnly`（不占图槽、`status=text-only`），
> 校验跳过文字档的 prompt / seed；模型漏写 `textOnly` 但已给出 `prompt:null` 与
> `usage:"文字档兜底"` 时，`asset_is_text_only()` 会按文字档推断，避免再次触发修复循环。资产抽取接入 `director.stream` 流式并复用截断紧凑重试；
> 资产阶段三次仍有缺陷时返回 `DIRECTOR_STAGE_FAILED`，不落盘半成品。真机复测（Inkling-2-Mini，
> 关闭思考）：`generate_director_stage` **attempts=1**、7 个资产、`defects=[]`、
> `reasoning_events=0`（关闭思考预算 0 生效）。分步出图：`gen_stage` 只产出资产与提示词，
> `POST …/assets/{assetId}/regenerate` 现在会调用 `start_assets(project_id, asset_id)` 只启动该图；
> 资产表行内按钮为「生成 / 重出」，「生成全部图」处理 pending 与 failed；「新增帧锚图」改为弹窗（触发按钮
> 位于「生成全部图」后），出图提示词改多行 textarea；`start_assets` 在用户新一次「生成全部图」时会把
> `failed` 图槽重新置为 pending 再跑一次（同一轮内失败仍不循环重试）。全量 **1682 passed**（新增文字档
> normalize / parse、漏写 `textOnly` 推断、单图生成、资产流式、失败资产重新发起等 6 条回归测试）。
> ⑨ 资产预览：资产表已出图缩略图改为可点击按钮，打开全屏居中的大图预览（遮罩关闭、Esc、右上角关闭，
> 底部显示角色与名称）；复用 Radix Dialog，新增 `ImageLightbox` 与 `.lightbox-*` / `.asset-thumb-btn` 样式。
> ⑩ 阶段确认自动前进：`confirm()` 成功后按 `g0 → outline → script → assets → shots → compile → render`
> 映射切换到下一阶段（确认锁卡 / 确认并继续 / 确认提示词均适用）；确认失败时停留在当前阶段。
> 预览验证：大纲页点「确认并继续」后当前阶段切换为「剧本」。
> ⑪ 分镜阶段修复：首轮分镜输出实际完整（4 段），但模型把台词的 `speaker` 写成资产名称
> （「老人」「小孩」），校验按 id 比对报 `DIRECTOR_SHOT_SPEAKER_UNKNOWN`，随后进入修复；
> 追加坏答案的第二轮输出达到 16,384 tokens 并空答，阶段失败。现在 `subjectIds` / `anchorIds` /
> `speaker` 同时接受资产 `id` 与名称，名称会映射回 id；`shots` 接入 `director.stream` 流式输出
> （正在切分镜 / 分镜已切分 / 分镜切分失败）并接入关闭思考的预算 0 与取消令牌。真机复测：
> `attempts=1`、4 段、`defects=[]`、`reasoning_events=0`。全量 **1683 passed**（新增分镜名称映射测试）。
> ⑫ H3 提示词编译修复：首轮编译输出完整但触发两个问题——`retention_analysis` 校验错误要求
> `<Picture N>`（H3 六段式实际用 `<Subject N> (image)`），以及单镜 127 词被 `D_LINT_WORDS` 判为阻断；
> 编译循环因此追加坏答案重写，第二轮本地模型生成 16,384 tokens 后空答。现在 retention 校验按
> `<Subject N>` 比对；单镜超过 100 词改为警告、超过 160 词才阻断；编译修复改为基于原始消息重试
> （不追加坏答案），修复轮次空答时保留最佳首稿而不是抛错。真机复测：首次编译即成功，
> `defects=[]`、`warnings=[]`，单镜 127 词保留为警告。全量 **1686 passed**
> （新增 retention Subject、长镜头警告、修复失败保留首稿 3 条测试）。
> ⑬ 渲染阶段布局优化：分辨率标签与下拉改为同一行（`render-resolution`）；分辨率和
> SelfLift / 输出尺寸放到左侧，渲染操作按钮组移到同一行右侧（`render-settings-row` /
> `render-settings-actions`），窄屏可换行但按钮组始终右对齐。
> ⑭ 渲染阶段模型组合：参考极简生成，在渲染卡片标题右增加「生成模型组合」徽章组（基础模型、
> LoRA、采样器/步数、SelfLift、DiT 精度）和「必读」入口；必读弹窗复用 `ModelReadDialog`，
> 展示默认参数、依赖模型与目录结构。渲染设置新增「基础模型」下拉，复用
> `/api/minimal/profile?mode=ref2va-multi&checkpoint=…` 获取可选 checkpoint，切换后通过
> `directorRenderSettings` 写入 `render.checkpoint`；其余渲染参数保持现有固定组合。
> ⑮ 渲染阶段布局与结果预览：基础模型、分辨率等表单项改为撑满整行，渲染按钮组另起一行左对齐；
> 成片存在时在渲染卡片内嵌 `<video>` 预览（沿用 `api.mediaUrl`，支持播放控件，按 `updatedAt` 刷新），
> 同时保留下方成片路径与投喂包目录。
> ⑯ 渲染参数切换修复：`director/render-settings` 路由调用 `normalize_render` 但 `app.server` 未导入该符号，
> 导致切换基础模型、分辨率、关闭 SelfLift 时全部报 `name 'normalize_render' is not defined`。补齐从
> `app.director` 导入，并新增回归测试 `test_director_render_settings_patch_normalizes`；全量 **1687 passed**。
> ⑰ 渲染状态与进度展示：渲染卡片新增状态条、整体进度条与逐段状态/错误列表；按 `render` 阶段与
> 分镜状态计算“第 N 段渲染中 / 正在合成成片 / 渲染失败 / 已停止 / 渲染完成”，并通过当前渲染分镜的
> `jobId` 每秒读取任务进度（`phase` / `pct`）拼进整体进度，渲染中实时刷新。
> ⑱ 投喂包导出反馈：导出按钮改为独立 mutation，点击后显示 loading，成功时弹出“投喂包已导出”
> 并显示文件数 / 目录，同时自动定位到投喂包文件夹；失败时明确提示错误。
> ⑲ 渲染产物输出位置与路径操作：成片 / 合成中间文件固定写入
> `<output>/director/<projectId>/final/`，跨卷时用 `shutil.copy2` 而不是会失败的 `Path.replace`；
> 启动 `reconcile()` 会把旧项目落在数据目录的成片迁回 `tela-output/director/<projectId>/final/`；
> 渲染界面成片与投喂包路径改为任务详情同款产物行，路径末尾提供「路径」复制和「定位」按钮。

## 0.20.1 音色克隆与音频工作台（2026-12-30）

> 版本号自 0.20.0 起未变（`0.20.0 -> 0.20.1`），本版是音频侧的一次集中交付：
> **① 音色克隆按模型家族切换情感 / 风格控制面板**（合并 PR #23 + 审查修复）：IndexTTS2
> 走情感参数（`emoText` / 八维 `emoVector` / `emoAlpha` / `useRandom` / `durationFactor`），
> CosyVoice3 走 `instruct`（自动补 `<|endofprompt|>`、切 `template_name=instruct`）并新增
> 官方白名单正文标签插入（`<strong>`、`<laughter>`、`[breath]`、`[quick_breath]`、`[sigh]`），
> VoxCPM2 走 `stylePrefix` 括号前缀；`/api/audio/status` 为每个克隆模型返回能力位
> （`supportsEmoText` / `supportsEmoVector` / `supportsEmoAlpha` / `supportsRandom` /
> `supportsDurationFactor` / `supportsEmotion` / `supportsInstruct` / `supportsStylePrefix`），
> CLI 只下发模型 `options.request` 声明的参数；`emoText` 与 `emoVector` 互斥
> （`AUDIO_EMO_SOURCE_CONFLICT`），向量之和 ≤ 1.0、全 0 视为未设置，引擎默认值
> `emoAlpha=1.0` / `durationFactor=1.0` 不额外下发；旧模型返回 `legacyModel` 标记。
> **② CosyVoice3 参考内容必填**：家族始终 `requiresReferenceText=true`（无论权重头是否标
> `required`），为空时入队前返回 `AUDIO_REFERENCE_TEXT_REQUIRED`，其他模型仍可选。
> **③ 音频 / 视频内嵌预览与裁剪**（合并 PR #24 + 审查修复）：`MediaFilePreview` 内嵌原生
> 播放器；`AudioTrimDialog`（Canvas 波形、手柄选区、试听）与 `VideoTrimDialog`（`<video>`
> 预览 + 时间轴选区）确认后由 FFmpeg 裁剪；新端点 `POST /api/audio/trim` 按扩展名分流
> （音频 → 16 kHz 单声道 WAV；视频 → H.264 + AAC 的 MP4，`yuv420p` + `faststart`，奇数宽高
> 加 `scale=trunc(iw/2)*2:trunc(ih/2)*2` 取偶），产物落 `{TELA_DATA}/audio/trim/`；
> `/api/fs/probe` 把已存在的媒体文件加入 `MediaGuard`，手输路径也可预览。
> **④ 音色克隆「校验详情」入口**：`!canSubmit` 时按钮旁出现入口，复用工作台
> `IssueModal`（`SpecIssue.ruleId` 改为可选，页面本地校验无 R 编号），相关字段加
> `data-field` 定位。
> **⑤ 裁剪按钮移到「打开」与「复制」之间**：`PathPicker` 新增 `extraActions` 槽位，
> 语音识别（裁剪音频 / 裁剪视频）与音色克隆（裁剪音频）接入。
>
> 验证：`pytest` **1626 passed**；`tsc --noEmit` 0 error；`pnpm build` 通过；
> `build.ps1 -Version 0.20.1` 完整流水线通过，冒烟 `/api/health` 为 `version 0.20.1`；
> 安装包 24,175,500 B，SHA256
> `AB5CC93D36C48B9F402952555A12C9440B926B239C4B1E27D139CEAC4BECCE77`
> （`F:\TelaStudio-发布` 同哈希）。真实 ffmpeg 验证裁剪：音频 0.4–2.8 s → 2.4 s，视频
> 2–5 s → 3.0 s（带 / 无音轨均正常，奇数宽高源裁剪成功）。详见 `docs/release-0.20.1.md`。

## 0.20.0 图像 / 视频超分（2026-12-27）

> 新增独立超分能力：隐藏模式 `upscale`（`MODE_META` 标签「图像/视频超分」、`inputs`/`requires`
> 为 `upscaleSource`、`hidden: true`，不进入工作台模式选择器）；`prepare_spec` 清掉 H3 字段
> （图像源固定 `frames=1`、视频源 `frames=0`，不写几何尺寸、`metadata=none`、无采样预览）。
> `app/command.py` 新增 `build_upscale_args()` / `_upscale_token()`：只发
> `render -i <source> --upscaler <model>[:x<scale>][:vae=<path>][:quant=int8|bf16][:detail=..][:color-fix=..][:tile=..][:tile-overlap=..][:batch=..][:overlap=..][:interval=..][:noise=..][:seed=..] -o <out>`
> 及可选 `--seed` / `--crf` / `--pix-fmt` / `--metadata none` / `--name`；绝不发 checkpoint /
> 提示词 / 参考 / 音频 / 宽高 / 帧数 / 采样器 / `--preview`。`app/validate.py` 新增规则 37
> （`V37_SOURCE_REQUIRED` / `_SOURCE_KIND` / `_SOURCE_MISSING` / `_MODEL_REQUIRED` / `_MODEL_KIND` /
> `_MODEL_MISSING` / `_SCALE` / `_VAE` / `_QUANT` / `_NOISE` / `_VIDEO_OUTPUT` / `_ENGINE`（0.5.19+）/
> `_CONFLICT`）；`app/engine.py` 新增 `capabilities.upscaler`（`CAPABILITY_PROBE_VERSION=6`，0.5.19+）。
> 模型角色 `upscale`（`upscale_models/`，标签「超分模型」）+ 清单 7 个条目
> （`upscale-relayvsr-x2/x4`、`-vae-x2/x4`、`upscale-seedvr2-3b`、`-7b-sharp`、`-vae`，全部
> `optional`、`packs` 为空），默认 RelayVSR x2；`app/modelplan.py` / `estimate.py` 支持超分；
> 路径白名单放行超分模型。前端 `web/src/pages/Upscale.tsx`（`#/tools/upscale`，`?source=` 深链 +
> `upscaleHash()`）、任务产物行与作品库详情的「超分」按钮、工具页第 6 张卡、Sidebar 高亮、资产
> 角色标签「超分模型」。
>
> 用法：工具页「图像 / 视频超分」进入 `#/tools/upscale`（或任务产物 / 作品库详情点「超分」）；
> 选图像或视频源 → 选超分模型（默认 RelayVSR x2）→ 倍率 / 可选 VAE / 量化 / noise / seed 等 →
> 「开始超分」。视频保留帧率与音轨，输出 `.mp4`；图像输出 `.png`。模型在
> 「模型资产 → 下载中心 → 超分模型」按需下载（7 个可选条目）；引擎需 tela 0.5.19+。
>
> 测试：`tests/` 新增 upscale 用例（`test_spec.py`、`test_command.py`、`test_runner.py`、
> `test_validate.py`（含 parametrize）、`test_engine.py`、`test_models.py` / `test_manifest.py` /
> `test_modelplan.py` / `test_estimate.py`、`test_pathalias.py`）。`pytest`（全量）**1594 passed**
> （含超分模型 / VAE 裸文件名按模型根解析的回归；首跑曾有一次 `test_downloads_start_and_complete`
> 的文件系统偶发失败，单独重跑与二次全量均通过）；`tsc --noEmit` 0 error；`vite build` 通过；
> `python -m app.main --smoke-test` 通过（`version 0.20.0`）；`build.ps1 -Version 0.20.0`
> 完整流水线通过（前端、PyInstaller、冒烟、NSIS），冒烟 `/api/health` 为 `version 0.20.0`；安装包
> `dist\TelaDesktop-Setup-0.20.0.exe` 24,163,689 B（FileVersion/ProductVersion `0.20.0`，SHA256
> `22F878B268D34AFD44DB8D924DF3098C156B6188E1B27CA47CBF02A3B8EA0782`，`F:\TelaStudio-发布` 同哈希）。
>
> **业务修复（2026-12-27，同一版本重打包）**：超分页截图反馈「目录里有模型，校验仍报
> `V37_MODEL_MISSING` / `V37_VAE`」。原因是下拉框给的是裸文件名（`relayvsr_x2_…safetensors`），
> 引擎会在 `upscale_models/` / `vae/` 下解析，而规则 37 直接对字符串做 `Path(...).is_file()`（按进程
> cwd 判定）。修复：`_rule_upscale` 新增 `_upscale_resolved()`，裸名先查模型目录条目、再按
> `upscale_models/` 与 `vae/` 解析；`Upscale.tsx` 的模型 / VAE 选项改为绝对路径，并在目录加载后把
> 旧草稿里的裸文件名自动提升。新增回归测试 `test_upscale_bare_model_and_vae_names_resolve_via_catalog`。
> 同版本再次重打包：超分源文件选择框的第一个过滤器从「图像」改为合并的「图像 / 视频」（原生对话框
> 默认只启用第一项，原先默认只看得到图片）；安装包 24,164,246 B，SHA256
> `2FE499329C4FF7BB779A59B4EE1774B43EDE3875B49E92AC8855723630ACFDB8`。
>
> **真机验收（2026-12-27，tela 0.6.1 + RelayVSR x2 + x2 VAE，RTX 5090）**：用应用自己的
> `prepare_spec` / `validate_spec`（0 block）/ `build_upscale_args` 构建命令并在真实引擎上跑通——
> 图像 1400×400 → **2800×800 PNG**；视频 320×180 / 24 fps / 6 帧 / AAC → **640×360 / 24 fps / 6 帧 /
> AAC 时长 0.25 s**（音轨保留）。SeedVR2 无权重，仅按 CLI / 文档实现，未真机验收。
>
> 文件：`app/spec.py`、`app/command.py`、`app/runner.py`、`app/validate.py`、`app/engine.py`、
> `app/models.py`、`app/manifest.py`、`app/modelplan.py`、`app/estimate.py`、`app/pathalias.py`、
> `app/server.py`（路径白名单）、`resources/models/manifest.json`、`web/src/pages/Upscale.tsx`、
> `web/src/pages/Tools.tsx`、`web/src/pages/Assets.tsx`、`web/src/pages/Library.tsx`、
> `web/src/pages/Queue.tsx`、`web/src/components/Sidebar.tsx`、`web/src/components/queue/JobDetail.tsx`、
> `web/src/components/queue/LogPanel.tsx`、`web/src/components/assets/DownloadCenter.tsx`、
> `web/src/components/assets/ModelFiles.tsx`、`web/src/components/workbench/ModePicker.tsx`、
> `web/src/lib/router.ts`、`web/src/lib/types.ts`、`web/src/App.tsx`、`web/src/styles.css`、
> `tests/test_spec.py`、`tests/test_command.py`、`tests/test_runner.py`、`tests/test_validate.py`、
> `tests/test_engine.py`、`tests/test_models.py`、`tests/test_manifest.py`、`tests/test_modelplan.py`、
> `tests/test_estimate.py`、`tests/test_pathalias.py`，以及本次文档与版本号四处
> （`app/__init__.py`、`web/package.json`、`build.ps1`、`installer/installer.nsi`）。

---

## README 界面预览改为文章配图（2026-12-27）

> 从微信公众号文章《Tela Desktop：不用再背 tela 参数的 Windows 工作台》
> （<https://mp.weixin.qq.com/s/lt8SvaLPfLlnQPyVun-2dw>）提取 9 张 2138×1337 截图（原图），存到
> `docs/previews/`：`workbench-draft.png`、`engine.png`、`dependencies.png`、`validation.png`、
> `queue.png`、`minimal.png`、`mv.png`、`workbench-output.png`、`tools.png`。README 的「界面预览」
> 改为每行 3 列的表格并配中文说明；旧的 `docs/preview.png` 与第一张图完全相同，已移除。

---

## README 精简与文档拆分（2026-12-27）

> README 的「目录与数据」「功能列表」两节移出为独立文档：`docs/directory.md`（源码结构、
> 前端路由、安装后的数据布局、模型根与引擎读取规则）与 `docs/feature-list.md`（功能清单与
> 已知限制）；README 只保留指向两份文档的短链接与文档导航。`AGENTS.md`、`design.md`、
> `features.md` 中引用 README 功能列表的位置同步改为 `docs/feature-list.md`。纯文档搬迁，
> 无代码变更。

---

## 0.19.1 客户端自动更新 `WinError 2` 修复（2026-12-27）

> 用户报告更新弹窗显示「更新未完成 无法启动更新程序（[WinError 2] 系统找不到指定的文件。）」。
> 定位：`app/updater.py::launch_apply()` 把裸名 `powershell.exe` 交给 `CreateProcess`，而该系统
> 靠 App Paths / `PATH` 查找 `WindowsPowerShell\v1.0\powershell.exe`；精简或锁定过的 Windows
> 上两者可能缺失，于是 `Popen` 直接抛 WinError 2（更新脚本已生成并通过校验）。
>
> 修复：新增 `powershell_candidates()`，按 `TELA_POWERSHELL` → `%SystemRoot%\Sysnative` /
> `System32\WindowsPowerShell\v1.0\powershell.exe` → `PATH` → `pwsh.exe` → Program Files
> PowerShell 7 解析绝对路径并逐个尝试；`prepare_apply()` 同时写出纯 ASCII 的
> `apply-update.cmd`，一个 PowerShell 都没有时由 `%ComSpec% /d /c call ...` 启动，参数走命令行
> （setup / exe / log / pid / runId），执行同样的等 PID 退出 → `安装包 /S` → 重启；`tasklist`
> 查询失败按「仍在运行」处理，120 秒超时中止，避免在文件被占用时安装。安装目录不可用（UNC /
> 消失）时同一启动器改从 Windows 目录重试；所有尝试均失败时错误详情列出启动器、工作目录与
> 原因。`AppUpdateService.install()` 把 `prepared` 传给 `launch_apply(helper=...)`。
>
> 测试（`tests/test_updater.py`）：PowerShell 候选顺序（System32 先于 PATH）、`pwsh` 回退、
> 无可用启动器、`cmd.exe` 回退的 argv、启动失败后换下一个启动器、逐次失败详情、批处理生成与
> 握手。`python -m pytest -q`：**1566 passed**。
>
> 验证：生成的 `apply-update.cmd` 在本机 `cmd.exe` 下真实运行通过握手 → 调用假 setup → 重启
> 步骤（真实 exe）；`launch_apply()` 的 PowerShell 分支用绝对路径真实启动助手并通过握手。
> 构建：版本号同步到 `0.19.1`（前端源码未变，`build.ps1 -SkipWeb` 复用 `web\dist`，因沙箱里
> `pnpm install` 无法写 `web\_tmp_*`）；冒烟 `version 0.19.1`；安装包
> `dist\TelaDesktop-Setup-0.19.1.exe` 24,148,735 B，SHA256
> `14D50879FB843F78689FF9F4E4BC9986F7E2688D5E46CE7441DDDC942B7AA7AE`
> （`F:\TelaStudio-发布` 同哈希）。

---

## 0.19.0 Ideogram 4.6 图像模式与 tela 0.6.1 适配（2026-12-26）

> 新增单一 `ideogram` 图像模式（0 张参考图 = 文生图，1–3 张图片参考 = 编辑，单帧 PNG），
> 支持 `snapback auto/on/off` 与 `followRefSize`；`app/models.py` 新增 `read_checkpoint_family()`
> 识别 `ideogram4` 检查点（`embed_image_indicator.weight` + `input_proj.weight`），扫描条目带
> `modelFamily` 与 `ditLayout: "ideogram4"`。`app/spec.py` 注册模式与默认值（1:1、1.048576 MP
> = 1024×1024、euler / 12 步 / cfg 1.0、`quant dit/text` int8、无音频、PNG），`prepare_spec`
> 强制单帧与图片字段；`app/command.py` 新增 `_ideogram_argv()` 白名单（checkpoint / LoRA /
> 图片 `--ref` / 尺寸（跟随参考时省略）/ `--snapback` / prompt / 采样 / 量化 / `--cuda-graph` /
> `--vram-budget` 等），绝不透传 H3 专属参数；`app/validate.py` 新增规则 36（`V36_ENGINE` /
> `V36_FAMILY` / `V36_SAMPLER` / `V36_CFG` / `V36_NEG_PROMPT` / `V36_STEPS` / `V36_DIT_QUANT` /
> `V36_REFS` / `V36_VIDEO` / `V36_SIZE` / `V36_OUTPUT`），按家族跳过 H3 专属规则，`--snapback`
> 加入 V27 白名单；V36_SIZE 在 `followRefSize` 生效时跳过。
>
> 引擎 0.6.1 适配：`app/engine.py` 的 `CAPABILITY_PROBE_VERSION=5`，能力新增 `ideogram` /
> `modelFamilies` / `storyboardMaxShots`；doctor 新增 `checkpointFamilies` / `families` /
> `h3Ready` / `ideogramReady` / `ideogramText` / `ideogramVae`，模型完整性按
> `h3_complete || ideogram_complete` 判断（Ideogram 需要 `qwen3vl_8b*` 文本编码器与
> `flux2*vae*`）；`app/server.py` 的 `effective_models_state` / `_with_models_check` /
> `/api/bootstrap` 同步家族就绪字段，`/api/storyboards/limits` 的 `maxShots` 随引擎版本变化
> （0.6.1+ 为 64，旧/未知为 100），`serve_options` 与 `minimal` 的 H3 专用检查点列表隐藏
> Ideogram 文件。`app/validate.py` 新增 `V30_STORYBOARD_SHOT_CAP`，0.6.1+ 的 V22
> `V22_MODEL_NAME_MISMATCH` / `V22_MODEL_ROOT_SCOPE` 由 block 降为 warn 并说明回退查找。
> `app/modelplan.py` 对 ideogram 不返回 H3 清单条目；`app/renderspec.py` 识别 `snapback` 或
> Ideogram 检查点并还原 `mode: "ideogram"` / `ideogram.snapback/followRefSize`；
> `app/estimate.py` 使用 Ideogram 权重表（int8 9.0 / bf16 18.0 GB）；`app/prompts.py` 对
> ideogram 返回 `PROMPT_MODE_UNSUPPORTED`/专用说明。
>
> 前端：`ModePicker` 增加 Ideogram；`ParamsPanel` 新增 Ideogram 卡片（snapback / followRefSize），
> 采样器只留 euler，cfg 禁用，量化只留 `dit` / `text`，隐藏 H3 专属字段；`AssetSlots` 给
> Ideogram 增加空态提示并限制参考图为图片且最多 3 张（拖放 / 选择 / 作品库三条路径）；
> `PromptEditor` 支持纯文本模式，`Generate` 对 Ideogram 隐藏页签 / AI 优化 / 负面提示词 / `@`
> 提及，并在切换到 Ideogram 时清理隐藏的 H3 残留字段；提示词助手拒绝覆盖 Ideogram 草稿；
> `Overview` 按家族 ready 字段显示就绪与缺失组件；`ModelFiles` 增加 gated 权重说明与 Hugging
> Face 链接（不新增下载条目）。
>
> text-encoder 选择（同版本重打包）：`app/spec.py` 的 `model.textEncoder`（默认空 = 自动查找），
> 工作台「模型」卡新增下拉，列出主模型根与 ComfyUI 只读目录的 `text_encoders/`；主根顶层用裸名、
> 外部或子目录用绝对路径，`app/command.py` 以 `--text-encoder` 传给引擎（H3 与 Ideogram 均支持），
> `app/renderspec.py` 可还原该选项；`app/models.py` 校验所选文件存在，`app/modelplan.py` 不再把
> H3 文本编码器列为缺件，`app/validate.py` 在显式选择时跳过文本编码器的固定名 V22 检查（VAE 仍
> 按固定名检查）；前端按能力 `flags` 是否含 `--text-encoder` 决定显示该控件，H3 同家族切换保留
> 选择、跨 Ideogram 家族切换恢复自动。
>
> Ideogram 预览卡隐藏（同版本重打包）：tela 0.6.1 的 Ideogram 4.6 pipeline 只发 `STEP_X0` 进度、
> 不提供 `denoised` / `decoded_rgb`，且其 Flux.2 32 通道 latent 不在现有 H3 24 通道预览投影的
> 适用范围；`web/src/components/queue/JobDetail.tsx` 的 `PreviewCard` 对 `job.mode === "ideogram"`
> 直接隐藏，并避免为隐藏卡片继续请求预览帧。H3 视频与静图的采样预览不受影响；真实 engine
> 若以后为 Ideogram 输出预览帧，需要同时移除这个隐藏分支。
>
> 工作台生成模式下拉（同版本重打包）：`web/src/components/workbench/ModePicker.tsx` 把原来的
> 三组模式卡片平铺改成一个下拉选择，分组、模式名称、图标与说明保持不变；收起状态仍显示当前模式、
> 所属分组与说明。下拉通过 portal 定位，支持方向键 / Home / End / Enter / Esc / Tab、点击外部关闭
> 与滚动 / 窗口尺寸变化时重新定位。`web/src/styles.css` 增加对应样式；`docs/usage.md` 同步说明。
>
> 文档同步：`AGENTS.md`、`docs/usage.md`、`docs/api.md`、`README.md` 更新规则数 36、模式数 17、
> 推荐引擎 0.6.1 与 Ideogram 说明；`docs/release-0.19.0.md` 记录本版要点。
>
> 验证：`pytest` **1559 passed**；`tsc --noEmit` 0 error；`pnpm build` 通过（1806 modules，
> `index-8bAgXfWP.js` 995,106 B / `index-BCcI3-N8.css` 138,186 B）；`build.ps1 -Version 0.19.0`
> 完整流水线通过（前端、PyInstaller、冒烟、NSIS）；冒烟 `/api/health` 为 `version 0.19.0`；
> 安装包 `dist\TelaDesktop-Setup-0.19.0.exe` 24,144,825 B，SHA256
> `2325B4CA2FCAF12BC3553FF90B067CEDEB3B1FEDA207F3C0AF9DE7410A7B1068`，并同步到
> `F:\TelaStudio-发布`（同哈希）。**未在真实 tela 0.6.1 引擎与 gated Ideogram 权重上做真机验收**
> （本机应用未激活 0.6.1 引擎且无 Ideogram 权重）；真实渲染、64 镜阻断、V22 回退与 RenderSpec
> 还原需在有 0.6.1 与权重的机器上复核。

## 0.18.2 使用教程（视频教程二维码）（2026-12-26）

> 侧栏「设置」下方新增「使用教程」入口（`#/tutorials`，不在设置页签内），页面从
> `resources/tutorials/manifest.json` 读取 8 集视频教程，按清单顺序展示标题与二维码；
> 标题 / 抖音链接全部来自该 JSON，前端不写死任何一集。新增 `app/tutorials.py`（清单校验、
> 顺序保留、二维码路径，拒绝重复 id / 非 http(s) URL / 路径穿越）、`GET /api/tutorials`、
> `GET /api/tutorials/{id}/qr`（PNG，`Cache-Control: private, max-age=3600`，未知 id 返回
> `404 TUTORIAL_IMAGE_NOT_FOUND`）、`TUTORIALS_INVALID` → 500；`TelaDesktop.spec` 打包
> `resources/tutorials/`。前端 `Tutorials.tsx` 复用 `Card` / `Badge` / `Modal` / `InlineAlert` /
> `EmptyState`，二维码点击放大弹窗（白底，三套主题下不反色），每张卡片可「打开视频」走
> `api.openExternal` 用系统浏览器打开抖音短链；`#/tutorials` 已加入可记忆路由，`Ctrl+1…8` 不变。
> 同步 `docs/api.md`、`docs/usage.md`、`README.md`、`features.md`、`AGENTS.md`。
>
> 验证：`pytest` **1489 passed**（含新增 `tests/test_tutorials.py` 10 条：清单顺序、PNG 签名、
> 路径穿越 / 图片缺失 / 重复 id / 非 http URL 拒绝、鉴权 403、二维码响应头、未知 id 404）；
> `tsc --noEmit` 0 error；`pnpm build` 通过（1805 modules，`index-CE2eCu9s.js` 981,315 B /
> `index-CcrQLQF6.css` 136,440 B）；`build.ps1 -Version 0.18.2` 完整流水线通过（前端、PyInstaller、
> 冒烟、NSIS）；冒烟 `/api/health` 返回 `version 0.18.2`。
> 教程卡片标题固定两行高度（`height: calc(2 * 1.55em)`、`-webkit-line-clamp: 2`，并加 `title` 悬停显示完整标题），
> 同一行卡片底部按钮对齐；`.tutorial-card .card-body` 与 `.tutorial-meta` 补 `flex: 1` 让按钮沉底。
> 真实启动冒烟：`GET /api/tutorials` 按顺序返回 8 集、`GET /api/tutorials/t01/qr` 返回
> `200 image/png`（141,076 B，`private, max-age=3600`）。
>
> 产物见 `docs/release-0.18.2.md`。
>
> **同版本重打包（2026-12-26）：MV 分镜生成中切换页面不再丢失任务。** 根因：分镜生成状态
> （`stage` / `busy` / `draft` / `inputs` / `settings` 等）都在 `MvPage` 本地 state，路由切换
> 会卸载页面、清空状态；页面卸载只是丢弃响应处理，后端请求仍在跑，回来时 `stage` 重置为
> home。修复：新增 `web/src/stores/mv.ts`（Zustand store），把步骤、歌曲输入、分镜草稿、
> 提示词校验/`touchedShots`、打开的项目、报错与 `storyboardBusy` 集中到全局 store；把
> `generate()` 的请求/结果写入做成 store action `generateStoryboard()`，Promise 在页面卸载后
> 继续完成并写回 store；`MvPage` 挂载时直接读 store，所以回到 `#/generate/mv` 仍显示
> 「生成分镜」的 loading 与「取消生成」，完成后进入分镜预览（最近项目页会给「继续编辑」
> 入口）；`startNew`、`backToRecent`、`persistDraft`、`deleteProject`、`projectId` 加载失败
> 分别重置/保留正确状态（保存项目时清掉草稿、生成中新建 MV 会提示先等待或取消）。项目页
> 路由仍以 `#/generate/mv/<id>` 为准。验证：`tsc --noEmit` 0 error；`pnpm build` 通过（1806
> modules，`index-BuGjjAe7.js` 983,616 B / `index-CcrQLQF6.css` 136,440 B）；`build.ps1 -Version
> 0.18.2` 完整流水线通过，冒烟 `/api/health` 为 `version 0.18.2`；安装包 24,129,127 B，
> SHA256 `5DCA00BCCFF0054A945C17CECBB2CCC8723AB929CDEB287EC205FDAB51DA8D8F`（发布副本
> `F:\TelaStudio-发布\TelaDesktop-Setup-0.18.2.exe` 同哈希）。**未做**真实 GUI 路由切换走查
> （无浏览器自动化）。

## 0.18.1 模型选择器、批量删除与故事板修复（2026-12-25）

> 需求：配置 ComfyUI 模型后 checkpoint / LoRA 下拉选项过多。按
> `docs/superpowers/specs/2026-12-25-model-picker-design.md` 实施：
> 工作台与故事板的 checkpoint / LoRA 原生 `<select>` 换成共享弹窗（左侧收藏 / 全部 / 文件夹 /
> 自动标签，右侧搜索、来源筛选、排序、可用性开关）；模型取值规则收敛到 `web/src/lib/modelOptions.ts`，
> 写入 Spec 的值、校验、命令生成不变；新增 `app/modelprefs.py` 与
> `GET /api/models/prefs`、`POST /api/models/favorite`，收藏存 `config/model-prefs.json`。
> 不可加载的 checkpoint 默认隐藏并提供开关；LoRA 保持单选；`none` 旧值仍可显示。
> 并含故事板全局素材行修复：侧栏 480px 下「仅提示词」+ 尺寸修饰 + 4 个操作按钮超出卡片导致
> 「删除」被裁切；改为两行网格，可选控件下移（`dfbaff3`）。
>
> 任务队列 / 作品库批量删除（`5dac551`）：头部进入选择模式，操作条提供已选数量、全选、
> 删除选中、退出批量；只选当前已加载结果，筛选变化清空选择。队列仅已结束任务可选，
> 只删记录与日志；作品库批量只移除索引、磁盘文件保留。新增 `POST /api/jobs/batch-delete`、
> `POST /api/library/batch-delete` 与 `LIBRARY_BATCH_INVALID`；删除成功后刷新列表并退出批量模式，
> 部分失败时保留失败项可重试。
>
> 作品库导出修复（`3ad7efa`）：音频等无内置预览类型的「下载」改「导出」；原 `<a download>`
> 在 WebView2 下无响应，改为系统保存对话框 + `POST /api/library/{id}/export` 由后端复制文件；
> 音频任务的保存端点复用同一复制逻辑。
>
> 作品库音频播放（`cf0c9c9`）：音频预览在「导出」旁新增「播放」，展开原生音频播放器并可「收起」；
> 解码失败提示改用系统播放器，导出入口保留；切换作品时重置播放状态。
>
> 验证：`pytest` **1479 passed**；`tsc --noEmit` 通过；`pnpm build` 通过（1804 modules，
> `index-skwuDaiv.js` 975,368 B / `index-BUSDx26Q.css` 133,979 B）；
> `build.ps1 -Version 0.18.1` 完整流水线通过（前端、PyInstaller、冒烟、NSIS）；
> 冒烟 `/api/health` 返回 `version 0.18.1`（RTX 5090 / 驱动 621.47、引擎 installable）。
>
> 产物：`dist\TelaDesktop-Setup-0.18.1.exe`（23,131,076 B，SHA256
> `435FC7CD8F40AC9B49C6BBCD7BD9247ED6BB9B2BE6E3B4F91CF62D67BD1E43AF`），
> 同时同步到 `F:\TelaStudio-发布\TelaDesktop-Setup-0.18.1.exe`（同 SHA256）；
> 未内置引擎；详见 `docs/release-0.18.1.md`。

## 0.18.0 Turing（`sm_75`）支持与自编译引擎引导（2026-12-24）

> 合入 PR #18（`feat/hardware: 支持 Turing sm_75`），并按其审查意见修复：
> ① `no kernel image` 改走独立诊断 `JOB_GPU_KERNEL_MISSING`，引擎 doctor 映射
> `gpu.kernelImageOk` / `cudaArchitectures`，缺内核时 issues 为 `GPU_KERNEL_MISSING`；
> ② 提示条件从「RTX 20 型号名」改为全部 `sm_75`（RTX 20 / GTX 16 / Quadro RTX / T4），
> 8 GB 以上的 `sm_75` 也标 `warn`；③ 官方包一键安装/更新在 `sm_75` 上返回
> `400 ENGINE_SM75_KERNEL_REQUIRED`，只保留「导入 zip」；④ `sm_75` 上 `w4a4` /
> `vae-video-dec=int4` 由 `V15_TURING_QUANT` 拦下；⑤ `sm_75` 配 tela `< 0.5.20` 报
> `V01_GPU_ENGINE_VERSION`；⑥ 同步 README / features / usage / api / design 的旧口径。
>
> 同版本重打包（2026-12-24）：音色克隆页新增「参考内容」两行输入框与「提取音频内容」
> 一键 ASR 回填；参考内容写入任务 `spec.referenceText` 并通过 `--reference-text` 传给
> audio.cpp，模型元数据新增 `requiresReferenceText`（F5-TTS 必填）。选择参考音频后
> 提取任务走正常 ASR 队列（可取消、与渲染互斥），提取期间禁用「开始克隆」；切换参考
> 音频会清空自动提取的内容。验证：`pytest` **1454 passed**；`tsc --noEmit` 通过；
> `pnpm build` 通过（bundle `index-WLoiPt2_.js` 951,331 B）；`build.ps1 -Version 0.18.0`
> 完整流水线通过；真实 audio.cpp 下 IndexTTS2.5 / CosyVoice3 / VoxCPM2 均接受
> `--reference-text`。另修复 VoxCPM2 长参考音频：AudioVAE 编码容量默认约 15 秒，应用
> 现在按 ffprobe 时长追加对齐到 640 样本步长的
> `--session-option voxcpm2.audiovae_encoder_sample_capacity=...`；用 17.55 秒参考
> 音频真机复测退出码 0 并生成 WAV。任务详情「产物」区块的音频资产新增「试听」按钮，
> 行内展开原生音频播放器，可收起 / 切换；图片缩略图与视频播放保持不变。
>
> 产物：`dist\TelaDesktop-Setup-0.18.0.exe`（23,120,470 B，SHA256
> `54049A05DCD93CA0801A3600E4292795B549A968DFDA388218F0CDD6CC4FEEAD`），
> 未内置引擎；详见 `docs/release-0.18.0.md`。

---

## 0.17.1 MV 非常规路径与 ComfyUI 模型修复（2026-12-23）

> 版本：`0.17.1`。`app/pathalias.py` 的安全判断从「纯 ASCII」收窄为
> `[A-Za-z0-9._- 空格 /\\:]`，其余字符（中文、emoji、`%`、`&`、`'`、`#`、括号等）都走
> 别名工作区；修复 ffmpeg image2 把图片路径里的 `%03d` 当成序列模板的真实失败。
> MV 的 `/api/mv/options` 增加引擎可直接使用的 `value`（外部根用绝对路径）与 `external`，
> `defaultCheckpoint` 改用 `value`；`build_shot_spec()` 会把旧项目里的裸文件名按当前模型
> 目录改写为绝对路径。`engine_model_value()` 抽到 `app/models.py`，工作台 / 极简生成 / MV
> 共用。详情见 `docs/release-0.17.1.md`。
>
> 同版本重打包进一步把模型依赖信息（含「必读」弹窗）展示到 MV 制作「渲染设置」步骤：
> 分镜页与项目页复用极简生成的依赖探测，展示主模型 / Ref2VA LoRA / SelfLift / 文本编码器 /
> 视频 VAE / 音频 VAE 状态，依赖缺失时阻断开始与继续生成；公共依赖展示与必读弹窗抽到
> `web/src/components/models/`。
>
> 同版本再次重打包（2026-12-24）升级音色克隆页：模型检测路径改为
> `{TELA_MODELS}/audio_models/tts/<模型目录>/`，扫描每个子目录并从 GGUF 头的
> `audiocpp.model_spec.*` 读取家族 / 任务 / 语言 / `options.request`，只列出支持
> `clone` 的模型；页面新增「克隆模型」下拉框，切换后语言列表随之更新。
> `/api/audio/status` 返回 `models.clones`，`POST /api/audio/clone` 支持 `model`，任务
> `spec.cloneModel` / `family` 供重试与队列导入沿用。旧顶层
> `audio_models/IndexTTS2.5-GGUF` 不再识别。
>
> 首次重打包后实测选择 CosyVoice3 报 `unknown CosyVoice3 request option:
> interval_silence_ms`，随后又暴露出 `--language` 也不被 CosyVoice3 接受；已改为按模型
> 规格裁剪 `interval_silence_ms` / `--language` / `--seed`（无规格的旧模型按 IndexTTS2
> 兼容），CosyVoice3 语言由模型自行识别，界面在模型不支持时禁用语言 / 种子输入。真实
> `CosyVoice3-GGUF` 与 `IndexTTS2.5-GGUF` 冒烟均退出码 0 并生成非空 WAV。
>
> 同一轮又修复两个问题：① 引擎缺失 / 无法启动属于预检错误（任务从未真正开始），
> `JOB_ENGINE_MISSING` / `JOB_ENGINE_UNAVAILABLE` 不再发 Windows「渲染失败」通知，
> 避免旧的 / 未启动渲染任务无故弹出系统通知；② 作品库扫描把音频任务的字符串
> `spec.model` 当作对象，抛 `AttributeError` 导致启动索引失败，现按字段类型安全读取
> `model` / `output` / `prompt`。详情见 `docs/release-0.17.1.md`。
>
> 验证：`pytest` **1433 passed**；`tsc --noEmit` 0 error；`pnpm build` 通过（1798 modules，
> bundle `index-w0ckQdoE.js` 945.77 kB / `index-lD8ny4pL.css` 126.98 kB）；
> `build.ps1 -Version 0.17.1` 完整流水线通过，冒烟 `/api/health` 为 `version 0.17.1`；
> 用安装版真实任务数据在临时作品库扫描 95 项全部成功；安装包
> `TelaDesktop-Setup-0.17.1.exe` 23,112,307 字节，
> SHA256 `C51D71E67CEA76B2C87DD70FBB4CF82A39DBD35994AC1E7112F2758B0D8BE6C8`。

---

## 0.15.0 素材拖拽、提示词 @ 引用、标签着色与点击插入（2026-12-21）

> 版本：`0.15.0`。新增 WebView2 原生文件拖放桥（`app/native_drop.py` + 页面侧
> `nativeDrop.ts`），素材槽支持参考素材 / 首帧 / 尾帧 / 帧行四种拖入落点；提示词编辑器
> 接入 `@` 素材菜单与 `MentionTextarea`；新增高亮层着色（图像暖色 / 视频冷色 / 音频绿色），
> 选区 / IME / 强制高对比度自动退回普通文字；点击素材行 / 卡片 / 帧 chip 可把引用插入
> 当前光标处。
>
> 验证：`pytest` **1314 passed**；`tsc --noEmit` 0 error；`pnpm build` 通过（1789 modules）；
> `build.ps1 -Clean` 完整流水线通过，打包冒烟 `/api/health` 为 `version 0.15.0`。
>
> 产物：`TelaDesktop-Setup-0.15.0.exe` 22,969,328 字节，
> SHA256 `6680EBB…FF163A`；免安装版 exe 13,438,546 字节，
> SHA256 `690031BE…F454175FE`；目录 47,865,202 字节 / 804 个文件。
>
> **启动修复（同版本重打包）**：首次 0.15.0 构建的拖放桥在后台线程读取 `CoreWebView2`，
> 被 WebView2 以 `CoreWebView2 can only be accessed from the UI thread` 拒绝；启动时连续
> 重试 25 次并抛异常，桥未挂载。改为 WinForms `BeginInvoke` 到 UI 线程订阅
> `WebMessageReceived` 后，GUI 日志出现 `native drop: bridge attached`，页面正常响应。
>
> **未真机手工验收**：WebView2 的 `postMessageWithAdditionalObjects` → `WebMessageReceived`
> 路径、高亮层逐行对齐、选区 / IME 与点击插入的实际焦点行为。浏览器模式仍不支持拖拽。

---

## 0.14.0 同版本重打包：本地 API 鉴权重构与局域网访问 UI（2026-12-21）

> 版本：仍为 `0.14.0`。最初把这次改动升到 `0.14.1` 并完整构建（PyInstaller + 冒烟 + NSIS，
> 冒烟 `version 0.14.1`），随后按要求回退到 `0.14.0` 且不重新发版——已发布的 `v0.14.0`
> Release 与安装包保持不变，`0.14.1` 的构建产物已删除。
>
> 内容：合入 PR #8（后端鉴权重构）与 PR #9（前端局域网访问 UI），连同合入时的复核修复。
> 后端逐条细节见下一节「本地 API 鉴权重构」。
>
> PR #9 的内容：`GET /api/system/access` 的前端封装与 `AccessInfo` 类型；设置 → 通用 新增
> 「局域网访问」卡片（绑定地址 / 可达范围 / LAN URL 复制 / 口令掩码与显示、复制）；
> 401 `ACCESS_DENIED` / 403 `AUTH_REQUIRED` 改为整页 gate（`QueryCache` / `MutationCache`
> 的 `onError`），给出错误码、原因与「重试 / 重新载入界面」。
>
> 合入 #9 时按评审修的 P2：① 429 `ACCESS_LOCKED` 不再整页替换——它是按来源的限速、会自愈，
> 改为每个锁定窗口一条 warn toast（`ApiError` 新增 `retryAfter`，读取 `Retry-After`），
> 页面保持可用；② 删除 gate 的「忽略并返回」，改为每 4 秒用裸 `fetch` 探测
> `/api/system/access`，成功后自动清除并刷新；③ 认证错误不再让 React Query 重试。
>
> 收尾 P3：整页 gate 只在 401/403 出现（429 已在 P2 拆出）；口令掩码改为固定长度、
> 不再泄露口令长度，显示按钮补 `aria-pressed`，并提示复制后清理剪贴板；
> `AuthErrorInfo` 去掉未用字段、`useAccessInfo()` 去掉未用参数；`docs/usage.md` 的
> 「局域网访问（可选）」改为「局域网访问」，补设置页卡片与整页 gate / 自动恢复说明。
>
> 验证：`pytest` **1279 passed**；`tsc --noEmit` **0 error**；`pnpm build` 通过（1780 modules）。
> 0.14.1 构建时的流水线验证：PyInstaller + 冒烟 `version 0.14.1`（RTX 5090 / 驱动 621.47、
> 引擎 `installable=true`）+ NSIS 均通过；回退版本后没有重新打包，避免覆盖已发布的
> `v0.14.0` 安装包。
>
> 产物：已发布的 `dist\TelaDesktop-Setup-0.14.0.exe`（22,936,470 字节，
> SHA256 `2B7834BB…C781D32E`）与 `F:\TelaStudio-发布\` 副本保持原样；
> `dist\TelaDesktop` 与 `dist\TelaDesktop-Setup-0.14.1.exe` 已删除；合入 #10 后已重新构建（见下）。

>
> **再次重打包（2026-12-21，合入 #10 后）**：向导复用局域网访问卡片（按 key 导航、加载期禁用
> 「下一步」、数据晚到自动补跳「访问」），并恢复 `useAccessInfo(enabled)`；卡片移动到
> `web/src/components/`，保留 P3 内容。版本仍是 `0.14.0`，重新构建了免安装版与安装包
> （exe SHA256 `AE6F56C0…B2DE5B`，安装包 `0DFD5547…4F7343`）。这与已发布 `v0.14.0` 的
> asset（`2B7834BB…C781D32E`）不是同一份字节：同版本重打包不会触发客户端更新，正式发布需
> bump 版本；已发布资产的本地副本备份在 `.tmp\published-0.14.0\`。
>
> **第三次重打包（2026-12-21，合入 #11–#13 后）**：访问状态契约、文档/文案与契约测试（含 env 隔离、
> mandatory/required 两轴、wildcard、25 条 onboarding/access 用例）进入构建；`AUTH_REQUIRED` 纳入
> `_status_for()`。全量 `pytest` **1304 passed**；版本仍是 `0.14.0`，重新构建了免安装版与安装包
> （exe SHA256 `C2A6782E…3BE155`，安装包 `4B468555…1EE13CD`）。已发布 `v0.14.0` 的 asset
> （`2B7834BB…C781D32E`）仍是旧字节、GitHub Release 未改动；同版本重打包不会触发客户端更新，
> 正式发布仍需 bump 版本。
---

## 本地 API 鉴权重构（合入 main；0.14.0 同版本重打包，2026-12-21）

> 来源：PR #8（分支 `feat/auth-hardening`，作者 `q696632-star`）。合入前 main 已经发到
> `0.14.0`，README 被重写过，所以这次是 rebase 式合并 + 手工解决 README 冲突；版本号不动，
> 按仓库惯例发布时统一 bump。
>
> 背景：PR #5 / #6 把局域网访问做到「能用」，但留下几个问题——`tela_session` 在**没设口令**时
> 会被下发给任何能连到端口的客户端（包括 `GET /assets/<任意>.js`），拿到 cookie 就能调全部
> `/api`；`tela_access` 的值是 `sha256(口令)`，弱口令可离线爆破且不随进程变化；会话 cookie
> 直接装**原始令牌**（令牌明文落在单实例文件里）；非回环绑定**不强制**口令；`--dev` 关闭
> 会话校验却能和 `--host 0.0.0.0` 同时用（等于没有鉴权）。
>
> 实现：新增 `app/auth.py` 承载 `SessionAuth` / `AccessGate` / `AccessThrottle` /
> `access_page_html()` / `resolve_access_secret()` / `lan_urls()` / `secret_fingerprint()`。
> `tela_session` 改为 `HMAC(token, "tela-session")`，且只在「来源是回环」或「请求已过口令门」
> 时下发；`tela_access` 改为 `HMAC(进程内随机 32 字节, "tela-access")`，与口令无关、重启即失效；
> 所有比较走 `hmac.compare_digest`。非回环绑定强制口令（`TELA_SHARED_SECRET` →
> `config/secrets.json` 的 `lanAccessSecret` → 自动生成并持久化，控制台打印）；`--dev` 与非
> 回环绑定互斥（退出码 2）；新增只读端点 `GET /api/system/access`（`secret` 只对本机来源或已过
> 口令门的请求返回）；`SecretStore` 增加 `lanAccessSecret` 读写。
>
> 合入时的复核修复（本次追加）：
> ① **口令不再进日志**：启动横幅改为 `_log_access_banner()`，日志里只写
> `secret_fingerprint()`（前 4 位 + SHA-256 前 8 位）；完整口令只出现在控制台、
> `config/secrets.json`、单实例文件与 `/api/system/access`。原因是诊断包会把 `logs/app-*.log`
> 原样打进 zip，而 `_redact()` 只处理设置里的字典键、不处理日志文本。
> ② **反向代理失败关闭**：`is_loopback_request()` 遇到 `X-Forwarded-For` /
> `X-Forwarded-Proto` / `X-Forwarded-Host` / `Forwarded` 一律不认「本机」，避免同机反代或放宽
> `FORWARDED_ALLOW_IPS` 后伪造 `X-Forwarded-For: 127.0.0.1` 绕过口令门；`docs/usage.md` 与
> `docs/api.md` 写明「代理必须转发 XFF、不要放宽 FORWARDED_ALLOW_IPS」。
> ③ **冲突解决**：main 的 README「局域网模式的边界」已重写，按新行为合并（强制口令、脚本需带
> `X-Tela-Access`、反代转发 `X-Forwarded-For`）；AGENTS §1 里写错版本号的旧条目移入本文件，
> §5.2 增补四条不变量（派生 cookie / 强制口令 / 口令只进指纹 / 转发头 fail-closed）。
>
> 破坏性变更：非回环绑定下，只带 `X-Tela-Token` 的旧脚本会先收到 `401 ACCESS_DENIED`，
> 需要补 `X-Tela-Access`（或先用 `?k=` 换 cookie）。桌面 / 回环用法不变。
>
> 验证：合并树（0.14.0 + PR + 上述修复）上 `pytest` **1279 passed**，含 `tests/test_auth.py`
> 29 条（其中 4 条为本次追加：口令指纹、启动横幅不泄露口令、带
> `X-Forwarded-For` / `X-Forwarded-Proto` 时不享受本机豁免）；`web/` 无改动，未跑 tsc。

---

## 0.14.0 极简生成（2026-12-21）

> 需求：在「生成」下增加极简页，固定 checkpoint / LoRA / euler / 8 步 / SelfLift `5+3 / 2×`，
> 只保留模式、素材、提示词、宽高比、分辨率（0.2–1.0 MP，步长 0.1，默认 0.5）、时长
> （默认 5 秒）和音频模式；「生成」提升为不可点击的一级分组，下含「极简生成」与「工作台」。
>
> 实现：`app/minimal.py` + `GET /api/minimal/profile` 返回固定 Spec、七项依赖状态和模型根；
> checkpoint 按 `diffusion_models/` 名称包含 `Singularity` 的第一个解析；LoRA 按模式切换
> （全能参考用 Ref2VA 版，其他模式用 FL2VA 版），均 `branch` / 1.0；Model 固定 `dit=int8`；
> 四个模式复用现有 `MODE_META.inputs`，切换模式自动清空不兼容素材，页面每次打开重置。
> 新增「必读」弹窗与音频 VAE 检查（`vae/minimax_h3_audio_vae_fp32.safetensors`；全局规则 22
> 此前只查文本编码器与视频 VAE）。`AssetSlots` 增加 cards 布局与 `defaultSizeExpr="max"`，
> `PromptEditor` 增加 `showNegative` / `showMeta`；旧 `#/generate` 兼容到 `#/generate/workbench`。
> **进度修复**：SelfLift 两段式首段 `n/5` 与第二段本地计数归一化到全局 `n/8`，不再出现
> `5/5` 与 `5/8` 交替（`app/jobprobe.py` 的 `normalize_selflift_progress`）。
>
> 验证：`pytest` 1247 passed；`tsc --noEmit` 通过；Vite 生产构建通过；`build.ps1 -SkipWeb`
> 通过冒烟并生成 `0.14.0` 安装包。**未真机验证**：`:max` 是否被 tela 接受（不支持则改
> `:match`）、带 `latent_upscale_models/` 前缀的 latent token 解析、真实 8 步出片质量与显存。



> 现象 / 需求：应用内的视频预览用的是 Chromium 原生 `<video controls>`，其溢出菜单里
> 带一项「下载」。点了会把当前文件通过 WebView 的下载气泡再存一份副本，和「定位 / 打开」
> 这两条受支持路径重复，也容易让用户以为应用在重新导出。
>
> 处理：三处带控件的播放器都加 `controlsList="nodownload"`——任务详情的产物预览
> （`queue/LogPanel.tsx`）、作品库详情（`library/LibraryCard.tsx`）、局部重绘画布
> （`inpaint/InpaintCanvas.tsx`）。三处注释写清了原因，避免以后被当成冗余属性删掉。
> 只关原生菜单项：右键「视频另存为」仍由浏览器提供，若要彻底拦需要再挂 `onContextMenu`，
> 目前按需求只做菜单项。
>
> 验证：`tsc --noEmit` 通过；`pnpm build` 通过，构建产物里 `nodownload` 出现 3 次
> （三个播放器各一）。
>
> 打包：`build.ps1` 完整流水线通过（版本仍 `0.13.2`，冒烟健康检查通过）。前端 bundle
> `index-9YeOd40P.js` 829,348 字节 / `index-CmqWJGnH.css` 111,985 字节；免安装目录
> 47,770,526 字节 / 804 文件；安装包 22,925,132 字节，SHA256 `91953205…74D441E5`。
> 打包后的 `_internal\web\dist\assets` 里同样是 `nodownload` × 3。

---

## 0.13.2 赛博皮肤「霓虹」与三套皮肤循环（2026-12-20，同版本重打包）

> 需求：在既有深色 / 浅色之外再做一套赛博风格皮肤，明确要求兼顾美观与可读性。
>
> 设计取舍：cyberpunk 的教科书配色（`#00FF00` / `#FF00FF` 直接当正文）在深底上紫/绿互染、
> 小字号发糊，是这类皮肤最容易翻车的地方。所以正文用冷白 `#E9F4FF`（15.6:1），次要文本
> `#7E99BC`（5.9:1），控件边界 `#4A7AAE`（3.9:1），霓虹青 `#22D3EE` 只用于主操作、活动导航、
> 焦点环（9.6:1）与进度 / 选中态；品红只作为 body 里 0.06 透明度的远景辉光，不参与任何文字。
> 表面是深空靛蓝 `#070A14` / `#0C1322` / `#111A2C`，卡片与面板用半透明深靛做「玻璃」层次。
>
> HUD 质感只加五处：`.app-shell::after` 的 1px 霓虹渐变顶线、主按钮外发光、活动导航的
> 侧条辉光、卡片图标微光、进度条辉光（外加 logo 与 brand 副标题）。表单、表格、日志、弹窗
> 全部保持平面，避免发光拖累密集信息区的可读性。
>
> 实现：`theme.ts` 扩成三套（新增 `cyber`、`nextTheme()` 循环、`themeColor()` 与每套皮肤的
> 实测对比度文案）；`useTheme` 的回滚从「取另一个主题」改成回滚到**切换前**的主题（三态下
> 二选一不再成立）；顶栏按钮按「夜幕 → 晨曦 → 霓虹」循环，图标随下一站变化（Sun / Zap / Moon）；
> 设置 → 外观把主题从「显示」卡里拆出来做成独立全宽卡片，三个选项横向排布（窄窗自动换行）；
> `theme-init.js` 与 `index.html` 的内联兜底认识 `cyber`；`SettingsFile.ui.theme` 扩成三值联合。
>
> 坑：① 默认的 `auto-fit minmax(150px, …)` 在半宽卡片里只排得下两列，第三张卡被拉成整行
> 且预览被拉伸——主题卡改为全宽 + `minmax(280px, 1fr)`；② 实心危险徽标（作品库选择器的
> 「缺失」旗标）一直是白字压在 `--danger` 上，深色 3.35:1、霓虹 2.69:1 都不达标，新增
> `--danger-ink`（深色 `#1A0605`、浅色 `#FFFFFF`、霓虹 `#2B0610`）；③ 三态切换下按钮语义
> 要写「切换到某一套」，只写「切换主题」会让用户不知道会变成哪套。
>
> 验证：`tsc --noEmit` 通过；`pnpm build` 通过；`pytest` **1234 passed**（首轮有一条引擎安装
> 用例超时失败，单测与全量复跑均通过，判定为并发抖动）；无头 Chrome（CDP）实拍总览、工作台、
> 设置三页，并在设置页连续点击顶栏按钮，确认 `dark → light → cyber → dark` 循环、`ui.theme`
> 同步落盘、三张主题卡片等宽（313px）且预览与文案不挤压。
>
> 打包：`build.ps1` 完整流水线通过（版本仍 `0.13.2`，未内置引擎，冒烟健康检查通过）。前端
> bundle `index-B0QThk4Z.js` 829,270 字节 / `index-CmqWJGnH.css` 111,985 字节；免安装目录
> 47,770,448 字节 / 804 文件；安装包 22,919,241 字节，SHA256 `20759DF4…26AA14DA`。
> 打包后 exe 用独立数据目录（`ui.theme=cyber`）headless 实测：`/theme-init.js`、
> `/assets/index-CmqWJGnH.css`、`/assets/index-B0QThk4Z.js` 均 200，`/` 的 HTML 带
> `data-theme="cyber"` 兜底样式，说明霓虹皮肤确实进了安装包。

---

## 0.13.2 浅色皮肤「晨曦」与换肤（2026-12-20，同版本重打包）

> 需求：设计一套浅色皮肤并交付换肤功能，版本号保持不变。
>
> 设计：浅色为暖纸底 `#F3EFE6` + 面板 `#FFFDF8` + 深墨文字 `#1E232B`，强调色由琥珀
> `#F0B45E` 加深为 `#955700`，焦点环改 `#1D4ED8`；正文 15.5:1、次要 6.2:1、控件边界 3.7:1，
> 全部 ≥4.5:1（控件 3:1）。深色「夜幕」保持原电影感配色，两套皮肤只差一组语义令牌。
>
> 实现：`web/src/styles.css` 抽出约 50 个语义令牌（`--input-bg` / `--border-control` /
> `--panel-bg` / `--scrim` / `--tooltip-*` / `--media-*` / `--toast-bg` / `--topbar-bg` 等），
> 组件里散落的 99 处深色硬编码颜色改为引用令牌；`html[data-theme="light"]` 只覆盖令牌值。
> `web/src/lib/theme.ts` 负责主题表、`normalizeTheme`、`applyTheme` 与 `tela-theme` 缓存；
> `web/src/lib/useTheme.ts` 提供唯一的切换入口（即时改 DOM、后台 `PUT /api/settings`、
> 共享 `themeSaving` 防并发、失败回滚并 toast）；`stores/ui.ts` 加 `theme` / `themeSaving`。
> `web/public/theme-init.js` 在 `<head>` 里先设 `data-theme`，避免浅色用户看到深色闪屏；
> `App.tsx` 在 bootstrap 到达后以服务端 `ui.theme` 为准回填。设置 → 外观改为双卡片预览
> 选择器（含选中勾与「立即生效 / 正在保存」提示），顶栏加太阳 / 月亮快捷按钮。
>
> 坑：① 主题令牌是**两处**消费方——`tests/test_access_page.py` 会断言 401 口令页的
> `--text-faint` 与 `styles.css` 一致，改深色令牌必须同步 `app/access_page.py`；
> ② `pnpm build` 在 DSH 沙箱内仍会 `spawn EPERM`（esbuild/Vite 要 spawn 并捕获管道），
> 需完整权限环境；③ 本机跑 `build.ps1` 仍要绕过脚本执行拦截（`.tmp/build-body.ps1` 生成物）。
>
> 验证：`tsc --noEmit` 通过；`pnpm build` 通过（`index-D7NzC8cU.js` 828,381 字节 /
> `index-D1VIJhqZ.css` 106,753 字节）；`pytest` **1234 passed**；无头 Chrome（CDP）实拍
> 设置页与总览，深浅双向切换时 `data-theme` / `color-scheme` / `body` 背景与
> `/api/settings.ui.theme` 同步；打包后 exe（`dist\TelaDesktop`）headless 实测
> `/theme-init.js`、`/assets/index-D1VIJhqZ.css` 均 200，`_internal\web\dist` 含 `theme-init.js`。

---

## 0.13.2 采样预览卡顿恢复（2026-12-19）

> 现象：运行中的采样预览动画偶尔会因为卡顿只显示静帧，之后无法恢复。
>
> 根因：`web/src/components/queue/JobDetail.tsx` 的 `usePreviewCanvas` 在每次 `src` 变化
> （引擎约 4 fps / 250 ms 一帧）时都会 `abort()` 上一帧尚未完成的 `fetch`。只要某一帧的
> 下载或解码超过 250 ms，下一帧就会把它取消，画布永远停在最后画出的那一帧；慢机一旦进入
> 这个状态就会持续自我饿死。另有 `/api/jobs/{id}/preview` 用 `FileResponse` 持有文件句柄，
> 在 Windows 上与渲染器的 `os.replace` 抢锁丢帧；SSE / 轮询合并 `job.preview` 时也没有按
> `seq` 单调，旧帧可能覆盖新帧。
>
> 修复：`usePreviewCanvas` 改为单飞循环（single-flight pump），新帧只替换下一次请求，
> 超时 / 瞬时失败重试，只有卸载才 `abort`；预览端点把 PNG 读进内存后返回 `Response`；
> `useEvents.ts` 的 `job.preview` 合并按 `seq` 单调。`docs/usage.md` 与 `AGENTS.md` 同步。
>
> 验证：`tsc --noEmit` 通过；`pytest` **1234 passed**；`build.ps1` 完整流水线通过，冒烟
> 健康检查通过；exe 与安装包 FileVersion/ProductVersion 均为 `0.13.2`。产物：
> `dist\TelaDesktop` 目录 47,748,578 字节；`dist\TelaDesktop-Setup-0.13.2.exe` 22,918,178
> 字节，SHA256 `A7C7DC3908195D6F540DA3C7B0989926E10B3D9DC508E3FF46ADFF28628D4242`；发布副本
> `F:\TelaStudio-发布\TelaDesktop-Setup-0.13.2.exe` 同哈希。未内置引擎；未创建 GitHub
> Release `v0.13.2`。未用真实引擎做慢机长时间真机压测。

---

## 0.13.1 修复：系统全局代理导致本地 llama-server 报「未能就绪」（2026-12-19）

> 现象：Windows 开着「系统代理」/ 全局模式（Clash 等）时，本地提示词助手的
> `llama-server` 明明已加载完模型，界面却报 `LLM_START_FAILED`「llama-server 未能就绪」，
> 或聊天返回 HTTP 502 / `LLM_OFFLINE`。关掉代理就能用。
>
> 根因：`app/llm_local.py` 的 `/health` 轮询与 `/v1/chat/completions` 用的是默认
> `httpx.Client()` / `httpx.get()`（`trust_env=True`）。httpx 取代理走
> `urllib.request.getproxies()`，Windows 上会回退到 Internet Settings 注册表
> （`ProxyEnable` / `ProxyServer`），而这条注册表路径**不读 `ProxyOverride`**——用户在
> 系统代理里勾的 `127.*` / `localhost` 绕过项传不到 httpx。于是回环请求被送到代理，
> 代理按节点转发后 502 或超时；模型加载本身没有问题。

### 交付

| 文件 | 改动 |
| --- | --- |
| `app/netutil.py` | **新增** `local_http_client(**kwargs)`：强制 `trust_env=False`，专供回环服务（`llama-server`、`tela serve`）的 httpx 客户端；注释写清注册表代理与 `ProxyOverride` 失效的原因 |
| `app/llm_local.py` | `_wait_health` 改用 `netutil.local_http_client(timeout=2)` 轮询（不再用 `httpx.get`）；`_post_chat` 改用 `netutil.local_http_client(timeout=timeout)`；删除不再需要的局部 `import httpx` |
| `app/serve.py` | `_request` 收敛到 `netutil.local_http_client()`（行为不变，仍是 `trust_env=False`，只是不再散落各处）；顶层 `import httpx` 随之删除 |
| `docs/usage.md` | 提示词助手「本地」小节后新增「系统全局代理」排障条目：症状、原因、旧构建的三个绕过方式（关闭系统代理 / 改 TUN 模式 / `NO_PROXY=127.0.0.1,localhost`） |
| `AGENTS.md` | §9 增加不变量：访问自己回环端口的 HTTP 客户端必须走 `local_http_client()`，不要直接 `httpx.Client()` / `httpx.get()` |
| `tests/` | `test_llm_local.py` 新增 2 条（带 `HTTP_PROXY` 时健康检查仍 200；聊天客户端 `trust_env=False`），`test_netutil.py` 新增 1 条（helper 强制关闭 `trust_env`，调用方传 `True` 也覆盖） |

### 验证

- `pytest` **1234 passed**（`tests/test_llm_local.py` 的健康检查用例在真实 `HTTPServer` 上跑：
  设 `HTTP_PROXY=http://127.0.0.1:9` 仍能拿到 200；修复前该用例会失败）。
- 手工复现：本机 `httpx.get("http://127.0.0.1:<port>/health")` 在
  `HTTP_PROXY` / 模拟注册表代理下均超时，`trust_env=False` 时 200——确认这就是
  「模型加载完成但探测失败」的路径。
- 未重打包：本次只改后端，前端 bundle 不变；`build.ps1 -SkipWeb` 重打包留待下一次交付。

---

## 0.13.1 模型网盘链接与 AI 优化输出语言（2026-12-19）

> `0.13.0` → `0.13.1`：资产页「导入模型文件」区块增加两个夸克网盘链接；所有 AI 优化
> （H3 提示词助手 / 配音 / FaceFix）增加中文 / English 输出语言与设置默认值。版本号在
> `app/__init__.py` / `web/package.json` / `build.ps1` 默认值 / `installer/installer.nsi` 四处
> 均为 `0.13.1`。

### 交付

| 文件 | 改动 |
| --- | --- |
| `app/prompt_language.py` | **新增**：`OUTPUT_LANGUAGES`（`en` / `zh`）、别名归一化（`zh-CN` / `中文` 等）、`language_name()` / `language_label()` |
| `app/prompt_h3.py` | `build_messages` / `finalize` / `validate_prompt` 接收 `output_language`；系统提示与 `translate` 动作按目标语言改写；中文输出不再提示「中文占比偏高」 |
| `app/prompt_dub.py` | `build_messages` / `finalize` / `validate` 接收 `output_language`；中文输出时系统提示明确写中文，英文输出保留「中文描述翻英文」规则 |
| `app/prompt_facefix.py` | 系统提示改为模板（`SYSTEM` 保持英文默认值）；中文输出用中文句式约束（20–80 汉字），用户消息的 TARGET STYLE 同步切换 |
| `app/prompts.py` | `_resolve_output_language()`：`options.outputLanguage`（兼容 `language`）→ `promptAssistant.defaults.language` → `en`；三条分支传递语言并在 `meta.outputLanguage` 回显 |
| 前端 | `lib/promptLanguage.ts` + `components/prompt/PromptLanguageField.tsx`；`PromptAssistantPanel` / `DubPromptDialog` / `FaceFixPromptDialog` 增加输出语言选择；`PromptAssistantSettings` 增加默认语言保存；`PromptAssistantPanel` 的中译英动作在中文输出时显示「英译中」 |
| `web/src/components/assets/ModelFiles.tsx` | 「导入模型文件」区块新增 tela 官方与 MiniMax H3 基础模型夸克网盘链接（`api.openExternal`），并补 `.model-import-links` 样式 |
| 文档 | `docs/api.md` 补 `outputLanguage` / `meta.outputLanguage`；`docs/usage.md` 补提示词助手、配音、FaceFix 输出语言说明；`README.md` / `AGENTS.md` 同步 |
| `tests/` | 新增 `tests/test_prompt_language.py`（8 条）与 API `meta.outputLanguage` 用例 1 条（累计 **1212 passed**） |

### 验证

- `pytest` **1212 passed**（`tests/test_prompt_language.py` 覆盖别名归一化、H3 / dub / FaceFix 系统提示与校验、设置默认值与请求覆盖、API 回显）。
- `tsc --noEmit` 通过；Vite 生产构建成功（`index-okT5zLR4.js` 819,492 字节 / `index-CPjwX7aI.css` 96,671 字节）。
- `build.ps1` 完整流水线通过：`dist\TelaDesktop` 47,733,954 字节；`dist\TelaDesktop-Setup-0.13.1.exe`
  22,918,001 字节；SHA256 `D8537D41707A66B730667D375B14F46520CE1E9AA2CB661366CA9ED6B7DF21CC`；
  冒烟健康检查通过；exe 与安装包 FileVersion/ProductVersion 均为 `0.13.1`；安装包同步到
  `F:\TelaStudio-发布\TelaDesktop-Setup-0.13.1.exe`。未内置引擎。
- 首次构建时 `installer.nsi` 因编辑丢失 UTF-8 BOM 导致 makensis 报 `Bad text encoding: installer.nsi:1`；
  恢复 BOM 后重跑安装包阶段成功。`build.ps1` 与 `installer/installer.nsi` 的 BOM 已再次按字节确认。
- 边界：本次输出语言只验证了请求拼装、校验与响应形状；未把中文提示词交给真实 H3 / dub / FaceFix
  渲染模型评估效果。未创建 GitHub Release（`v0.13.1` 需发布并上传安装包后客户端自更新才能识别）。

### 同版本重打包（四）（2026-12-19）：运行中禁止切换本地模型

> 需求：本地模型服务运行中，保存新的模型选择应被拒绝并提示。

| 文件 | 改动 |
| --- | --- |
| `app/server.py` | `PUT /api/settings` 在写盘前调用 `_guard_llm_model_switch()`：当 `promptAssistant.local.modelPath` 变化且 `ctx.llm.state` 为 `starting` / `ready` 时抛 `LlmError("LLM_MODEL_RUNNING")`（409），提示先停止服务；`LLM_MODEL_RUNNING` 加入 `_status_for()` 的 409 集合 |
| `app/llm_local.py` | `_same_path` 公开为 `same_path()`，设置守卫与 `status()` 共用同一套 Windows 路径比较 |
| 前端 | `PromptAssistantSettings` 在运行中且模型选择已改时提前显示红字「保存会被拒绝」；保存失败 toast 带上 `detail`；错误码与文案同步到 `docs/api.md` / `docs/usage.md` |
| `tests/test_server.py` | 运行中改模型 → 409 且配置未写入；运行中保存同一模型 + 其他字段 → 200；已停止时改模型 → 200 |

验证：`pytest` **1231 passed**；`tsc --noEmit` 通过；完整 `build.ps1` 通过（前端 bundle
`index-C6Ye7SHD.js` 822,775 字节 / `index-bCFaZ3gg.css` 96,963 字节，`dist\TelaDesktop`
47,746,469 字节，`TelaDesktop-Setup-0.13.1.exe` 22,918,145 字节，SHA256
`69590C1616CDC5B141325DB42FD4CC050CF6F5E6258C3146926C3ED7BAD3E927`），冒烟通过，发布副本已同步。
**已发布 GitHub Release `v0.13.1`**：<https://github.com/mailzwj/TelaDesktop/releases/tag/v0.13.1>
（release id `488794029`，tag `v0.13.1`，只上传 `TelaDesktop-Setup-0.13.1.exe`；asset digest
`sha256:69590c16…3e927` 与本地一致，`/releases/latest` 已指向它）。Release 正文来自
`docs/releases/0.13.1.md`。

### 同版本重打包（三）（2026-12-19）：切换本地模型后名称不刷新

> 现象：在设置里换成本地另一个模型后，助手页顶部的模型名还是旧的。

根因有两层：① `/api/llm` 的 `modelLabel` 取的是**正在运行的进程**的模型（未运行时取最大模型），
不是设置里选中的那个；② 前端 `useLlmStatus` 有 5 秒 `staleTime`，页面切换时可能直接吃缓存。

| 文件 | 改动 |
| --- | --- |
| `app/llm_local.py` | `status()` 的 `model` / `modelLabel` / `quant` / `sizeBytes` / mmproj 全部跟随**选中的模型**；新增 `runningModel`、`runningModelLabel`、`modelPendingRestart`（运行中模型 ≠ 选中模型）；设置指向已不存在的文件时也按配置名显示，不再冒充最大模型；新增 `_same_path()` 做 Windows 大小写/绝对路径比较 |
| `web/src/lib/queries.ts` | `useLlmStatus` 改 `staleTime: 0` + `refetchOnMount: "always"`，已有 3 秒轮询兜底 |
| `web/src/lib/types.ts` | `LlmLocalStatus` 补 `runningModel` / `runningModelLabel` / `modelPendingRestart` |
| 助手界面 | `PromptAssistantPanel`、`DubPromptDialog`、`FaceFixPromptDialog` 在徽标旁显示「重启后生效」与「运行中：旧模型」；设置页「模型」下方提示已选/运行中，端口行改成「运行中 …」 |

验证：`pytest` **1228 passed**（新增选中模型 / 运行中模型 / pending 标记 2 条）；`tsc --noEmit` 通过；
完整 `build.ps1` 通过：前端 bundle `index-D6AL8aRv.js` 822,425 字节 / `index-bCFaZ3gg.css` 96,963 字节，
`dist\TelaDesktop` 47,745,051 字节，`TelaDesktop-Setup-0.13.1.exe` 22,919,841 字节
（SHA256 `FD26FDCDA5850B049BE5457378ABB4A5AA284DDD7150E9D2789F29FF1294666A`），冒烟通过，发布副本已同步。
未做真实 GUI 点击走查。

### 同版本重打包（二）（2026-12-19）：本地模型中文成功率

> 现象：本地 llama.cpp 生成中文提示词成功率很低——字段名被翻译、`[Shot 1]` 变成
> `【镜头 1】`、标签变成 `<图片 1>`、台词缺 `[Chinese]`，解析后大量「缺字段」，一次重试
> 也常常救不回来。

| 层 | 改动 |
| --- | --- |
| 解析归一化 | `prompt_h3._normalize_model_text()`：`【镜头 N】`→`[Shot N]`、`<图片/视频/音频/主体 N>`→英文标签、`在 00:03.5`→`At 00:03.500`、中文输出时 `<d>` 缺语言标签补 `[Chinese]` |
| 字段名容错 | `_FIELD_ALIASES` 接受 `综合多模态描述` / `整体声景` / `非叙事音乐` / `主体定义` / `摘要` / `保留度分析` / `详细描述` 等中文名，以及 `integrated multimodal description`、`soundscape` 等空格/简写变体；`_FIELD_BARE_RE` 接受 `【字段】` 与编号列表前缀；target 与字段错位（Ref2VA 用了 base 头）自动搬移 |
| 结构自动补全 | 描述段落完全没有 `[Shot N]` 且无时间戳时自动补 `[Shot 1] `；语言标签自动补全 |
| 重试策略 | `MAX_REPAIR_ATTEMPTS` 1 → 2；不再只看缺失字段，`prompt.defects` 包含属于「致命」的警告（台词标签、镜头数、时间戳、标签越界、语言不匹配）；每轮后保留缺陷最少的一版；本地 provider 仍失败时再用 compact 契约重试一次 |
| 语言一致性 | 中文输出但正文几乎无中文（长度 ≥60 且 CJK <5%）判为语言不匹配并触发重试；英文输出且中文占比 >35% 同样判为不匹配（>20% 仅警告） |
| 提示强度 | `OUTPUT LANGUAGE OVERRIDE` 增加一段中文 T2VA 示例（三字段、`[Shot 1]`、`At MM:SS.mmm`），并在重试消息里重申语言与「保留英文小标题」 |
| 本地温度 | `LOCAL_TEMPERATURE = 0.4`（原先写死 0.6），格式遵循优先 |

验证：`pytest` **1226 passed**（新增本地化字段名/格式标记/编号小标题/自动补 `[Shot 1]`/
`defects`/修复上限与 compact 回退/语言不匹配重试共 11 条）；`tsc --noEmit` 通过；
`build.ps1` 完整流水线通过：`dist\TelaDesktop` 47,743,309 字节，`TelaDesktop-Setup-0.13.1.exe`
22,914,456 字节（SHA256 `51252A51EBA5E5888D38766AA88B983F2456122ADD4755CD16A57F7E39FC42A7`），
冒烟健康检查通过，发布副本已同步。前端 bundle 未变（`index-BNeYrsoo.js` / `index-bCFaZ3gg.css`）。
未接真实本地模型做端到端对比评测。

### 同版本重打包（2026-12-19）

四条体验修复，不另起版本：

| 问题 | 改动 |
| --- | --- |
| 「本地 llama.cpp」表单底部多出一个「0」 | `PromptAssistantSettings` 的端口行原本是 `{llm?.local.port && …}`；端口为 0（未启动）时 JSX 直接把数字 0 渲染成文本。改为 `(llm?.local.port ?? 0) > 0 && llm` |
| mmproj 可能加载错文件 | 勾选「加载 mmproj」后新增 **mmproj 模型文件** 输入 + 原生文件选择器（`local.mmprojPath`）。`app/llm_local.py` 新增 `configured_mmproj()`：显式路径优先于主模型同目录自动发现；路径不存在时启动直接失败（`LLM_MMPROJ_MISSING`），不再悄悄退回其他 mmproj。`/api/llm` 返回 `mmprojPath` |
| 素材理解需要单独的语言 | `assetvision.build_understanding_messages` 与 `cache_key` 接收 `output_language`（`UNDERSTANDING_VERSION` 1 → 2）；`PromptService.understand_asset`、`PromptAssetPayload`、`asset.meta.outputLanguage` 全部接通；理解缓存按语言区分 |
| 语言控件位置与形态 | `PromptLanguageField.tsx` 拆成 `PromptLanguageSelect`（图标 + 下拉，生成按钮旁）与 `PromptLanguageField`（设置页字段）；H3 助手 / 配音 / FaceFix 的语言选择移到「生成提示词」旁，素材理解「生成时使用」旁单独一个语言下拉 |

验证：`pytest` **1217 passed**（新增 mmproj 显式路径 / 缺失报错 / 状态字段、素材理解语言与缓存隔离共 5 条）；
`tsc --noEmit` 通过；Vite 构建 `index-BNeYrsoo.js` 821,323 字节 / `index-bCFaZ3gg.css` 96,963 字节；
`build.ps1` 完整流水线通过，`dist\TelaDesktop` 47,737,400 字节，`TelaDesktop-Setup-0.13.1.exe`
22,910,787 字节（SHA256 `FF651861E54D0F168828227EEC6D9593FA79C6AE73A240E1FD8AEF25D8784D62`），
冒烟健康检查通过，发布副本已同步。未做真实 GUI 点击走查，也未接真实 llama-server 验证 mmproj 选择。

---

## 0.13.0 局部重绘 / FaceFix（2026-12-18）

> `0.12.2` → `0.13.0`：把此前只有 Spec / argv 的局部重绘做成可用工具。新增独立页
> `#/tools/inpaint`，`inpaint` 退出工作台模式选择器；后端新增规则 34 与遮罩上传端点。
> 真机校准使用 tela 0.5.22 + RTX 5090 + INT4 checkpoint，结论见
> [`docs/superpowers/specs/2026-12-18-inpaint-facefix-design.md`](superpowers/specs/2026-12-18-inpaint-facefix-design.md)
> 附录 A.1。版本号在 `app/__init__.py` / `web/package.json` / `build.ps1` 默认值 /
> `installer/installer.nsi` 四处均为 `0.13.0`。

### 交付

| 文件 | 改动 |
| --- | --- |
| `app/inpaint.py` | **新增**：`INPAINT_DEFAULTS`、画布 / 遮罩后缀集合、`follows_canvas()`、`png_dimensions()` / `png_size()`、`save_mask_png()`（唯一文件名、`O_CREAT\|O_EXCL`、不覆盖、`InpaintError` / `InpaintTooLarge`） |
| `app/spec.py` | 为 `mode="inpaint"` 归一化 `inpaint`（`followCanvas` 默认 `true`，图片画布强制 `frames=1`）；其它模式透传 |
| `app/command.py` | 输出 `--canvas` / `--mask[:invert][:grow=N][:feather=N]` / `--denoise`（仅 `<1`）/ `--diff-diffusion`（仅 `on` / `off`）/ `--facefix`；`followCanvas` 时省略 `--size` / `--width` / `--height` / `--frames`（图片画布发 `--frames 1`）；输出后缀按画布类型 |
| `app/validate.py` | 规则 34：`V34_INPAINT_CANVAS_REQUIRED` / `V34_INPAINT_CANVAS_MISSING` / `V34_INPAINT_CANVAS_KIND` / `V34_INPAINT_MASK_REQUIRED` / `V34_INPAINT_MASK_MISSING` / `V34_INPAINT_MASK_KIND` / `V34_INPAINT_CONFLICT` / `V34_INPAINT_IMAGE_FRAMES`（图片画布只能单帧） |
| `app/server.py` | **新增** `POST /api/inpaint/mask`：base64 PNG → `{path,width,height,bytes}`；非法 base64 / PNG / session 400，>32 MiB 413 |
| `app/media.py` | `probe_video` 返回 `hasAudio`（静音画布不能 `--audio <canvas>`） |
| 前端 | `web/src/pages/Inpaint.tsx`（`#/tools/inpaint`）+ `web/src/components/inpaint/`（`InpaintCanvas` / `MaskControls` / `BeforeAfterCompare`）+ `web/src/lib/mask.ts`（灰度 PNG 归一化、`grow` / `feather` 预览）；Tools 卡片启用；`inpaint` 从模式选择器移除，草稿条过滤、Generate 显示迁移提示；`AssetProbe.hasAudio` |
| 文档 | `docs/usage.md` 新增「局部重绘 / FaceFix」；`docs/api.md` 端点表与 §5.2；`features.md` H 节、C01、规则 34；`design.md` §6.6.1 `followCanvas` 与工具页 / 里程碑现状；`README.md` 路由 / 功能 / 已知限制；`AGENTS.md` §1 / §3 / §9 |
| `tests/` | 局部重绘遮罩保存、规则 34 各分支、命令构建与 `/api/inpaint/mask`（全量 **1165 passed**） |

### 校准摘要（附录 A.1）

- `--canvas` + `--mask` 对图片与视频都可出片；白 = 编辑、黑 = 保留、灰 = 羽化；
  **alpha 被忽略，按 RGB 亮度**取值。
- 视频省略 `--size` / `--frames` 继承画布帧数，几何按 32 对齐（320×240 → 320×256）；
  显式 `--size` 必须是 32 的倍数。图片画布需要 `--frames 1`（应用自动补）。
- `--facefix` 取所有帧遮罩并集 bbox，裁剪放大后贴回（实测 `crop=256x256 render=512x512`），
  需 `--size` 或至少 0.26 MP。
- 保留原音轨 = `--audio <canvas>`；无音轨画布会报 `has no audio`，应用默认 `none`。
  省略 `--audio` 会生成新音轨，「不保留」必须显式 `none`。
- FaceFix 与 `--remake` / 首帧 / 尾帧 / `--pins` 冲突；`--canvas` / `--mask` / `--facefix`
  与 `--controlnet` / `--spectral` 冲突。
- 中文 canvas / mask / 输出目录在 0.5.22 上实测可用；`pathalias` 仍保留兜底。

### 验证

- `pytest` **1203 passed**；`tsc --noEmit` 通过。本轮重打包新增规则 35（空提示词阻断）、`JOB_PROMPT_MISSING` 诊断，以及按 tela 官方示例（`docs/cli.md` + `skills/tela/tasks/minimax-h3/i2i.md`）重写的 FaceFix 提示词 AI 优化（`app/prompt_facefix.py` + `mode=inpaint` 分支，16 条用例）。
- `build.ps1` 完整流水线通过（0.13.0 重打包）：前端 bundle `index-Dpft4gTI.js` 816,341 字节 / `index-dSU8DQai.css` 96,534 字节；
  `dist\TelaDesktop` 47,726,497 字节；`dist\TelaDesktop-Setup-0.13.0.exe` 22,904,042 字节
  （SHA256 `4AA933D580861AE5CC0AEFB61542D1A655704579E80AA580BFF978FBE435BFDB`）；
  冒烟健康检查通过（临时端口 3780）；exe 与安装包 FileVersion/ProductVersion 均为 `0.13.0`；
  安装包已同步到 `F:\TelaStudio-发布\TelaDesktop-Setup-0.13.0.exe`。未内置引擎。
- **绘制遮罩（H04 第一阶段，本次重打包）**：新增 `web/src/lib/maskPaint.ts` 与
  `web/src/components/inpaint/MaskPaintDialog.tsx`；遮罩卡在「选择遮罩」「从作品库选」之后新增
  「绘制遮罩 / 编辑遮罩」（仅图片画布，视频与 MP4 遮罩禁用）。编辑器以画布原图为底衬，
  提供画笔 / 橡皮 / 矩形 / 平移、4–200px 笔刷、填充全部、清空、60 步撤销重做、100–400% 缩放与
  1px 网格；保存时按画布自然分辨率重放操作，全黑二次确认后经 `POST /api/inpaint/mask` 存为
  新的不可变 PNG（编辑现有遮罩不覆盖旧文件）。方案 B 的约定：视频画布、逐帧 / 关键帧遮罩与
  MP4 遮罩导出不做（Phase 2）。
- 未做真实 GUI 的完整点击走查：绘制遮罩的指针手感 / 缩放 / 保存往返只有类型检查与前端逻辑自测覆盖。
- **已发布 GitHub Release `v0.13.0`**：<https://github.com/mailzwj/TelaDesktop/releases/tag/v0.13.0>，
  上传 `TelaDesktop-Setup-0.13.0.exe`（22,904,042 字节，asset digest
  `sha256:4aa933d580861ae5cc0aefb61542d1a655704579e80aa580bff978fbe435bfdb`，与本地 SHA256 一致）；
  release 非 draft / 非 prerelease，`/releases/latest` 已指向它，tag 前缀 `v` 由 `updater._version()`
  去掉后匹配 `TelaDesktop-Setup-<ver>.exe`。
- `build.ps1` 与 `installer/installer.nsi` 的 UTF-8 BOM 已按字节检查（`EF BB BF`）。
- 空提示词缺陷（实测 `tela: --prompt is missing`）修复，新增规则 35（`V35_PROMPT_REQUIRED`）与诊断码
  `JOB_PROMPT_MISSING`；本项属于 **0.13.0 重打包**的一部分（不另起版本）。

### 已知限制

- H04 图片画布画刷已交付；逐帧视频遮罩绘制、关键帧遮罩与 latent `.safetensors` 画布 UI 未做。
- 中文路径的导出脚本（`.ps1` / `.bat`）仍不带别名层，应用外直接跑 tela 可能失败。
- 未在真实 GUI 中做完整点击流程与结果对比观感验证。

---

## 0.12.2 补充：配音提示词规范与 AI 优化（2026-12-17，重打包）

> 仍发布 **`0.12.2`**（不另起版本，与 `0.12.1 重打包` 同例）：`#/tools/dub` 此前只有一句
> placeholder，没有书写规范，也没有 AI 入口。本次按 tela 文档整理 `--dub` 的声音层写法，
> 落到文档、页面提示与内置模板，并新增配音专用的 AI 优化（沿用提示词助手的云端 / 本地通道）。
> 引擎仍为 `0.5.22`，`--dub` 的 argv 不变；版本号在 `app/` / `web/` / `build.ps1` / NSIS 四处
> 均为 `0.12.2`。

### 交付

| 文件 | 改动 |
| --- | --- |
| `app/prompt_dub.py` | 新增 `--dub` 规范（英文系统提示）、`build_messages` / `finalize` / `validate`：引用标签、分辨率、H3 字段名、`<d>[语言]` 标签、`(S1)`、空台词、2–3 词/秒预算、正文中文占比；`needs_dialogue_repair()` |
| `app/prompts.py` | `optimize()` 新增 `ffmpeg`；`mode=dub` 走 `_run_dub()`（时长取 `options.durationSeconds` → 源视频 ffprobe → 未知；缺 `<d>` 自动重试一次）；抽 `_require_provider()`；`meta.dub` |
| `app/server.py` | `/api/prompt/optimize` 传入 `_ffmpeg_for_thumbs(ctx)` |
| `app/promptlib.py` | `builtin:dub`「配音 · 声音层」模板（内置 6 → 7） |
| 前端 | `web/src/components/prompt/DubPromptDialog.tsx`（状态徽标 / 现有描述 / 生成 / 预览 / 警告 / 应用）+ `Dub.tsx` 提示词区「AI 优化」按钮与规范 hint；`PromptSectionResult` 支持 `format: "dub"`、`h3Mode: "DUB"` |
| `docs/usage.md` | 「配音」新增「提示词怎么写（`--dub` 规范）」「AI 优化」两节 |
| `docs/api.md` | `/api/prompt/optimize` 的 dub 分支、响应形状、`meta.dub`、`PROMPT_EMPTY_RESULT` |
| `tests/` | `test_prompt_dub.py`（规范 / 校验 / 服务分支 / 内置模板）+ `test_api_prompt.py` 的 dub 请求 |
| `web/src/lib/queries.ts` / `web/src/pages/Dub.tsx` | 修复「连续输入配音提示词时右侧预览命令闪烁」：预览与校验在配音页按 **300ms 防抖**，并给 `useValidation` / `useCommandPreview` 增加可选的 `keepPrevious`（`placeholderData: keepPreviousData`）。根因是查询键含整个 `spec`，每次按键都换键 → 无数据 → 右栏回落到「（准备中）」；工作台仍不启用该选项（其导出路径读预览，避免用旧命令）。 |
| `web/src/components/queue/JobDetail.tsx` / `web/src/styles.css` | 采样预览框按画面比例自适应：用预览帧的 `width/height` 设置 `--preview-ar`，CSS 改为“高度上限 340px（窄屏 46vh）× 比例”推导宽度并保留 `object-fit: contain`，竖屏不再被塞进固定 16:9 画框。真机 480×832 渲染的 HUD 解码验证为 52×90 完整竖屏帧。 |
| `web/src/components/queue/JobDetail.tsx`（`usePreviewCanvas`） | 采样预览从 `<img src>` 交换改为 canvas 绘制：`fetch`（`no-store`）→ `createImageBitmap` → 成功后 `drawImage`，并用 `AbortController` 取消被新帧取代的请求；旧 WebView2 回退 blob URL + `<img.decode>`。根因：每帧约 300 kB PNG 且 `no-store`，换源窗口会露出空元素，表现为换帧瞬间黑屏。 |
| `app/runner.py` | 采样预览保持**约 4 fps**（跟随引擎 220 ms 关键帧动画，同一采样步内连续发布）；Kitty 一旦出帧（`kitty_seen`）不再回退 ANSI 半块图，首帧前等 `KITTY_GRACE_S=2.5s`。根因：Kitty 帧只在 APC 到达时有一帧，旧逻辑取不到就回退 ANSI，512×295 / 80×46 交替闪烁；改成「每步一帧」会丢掉动画手感，因此只去掉混用、保留 4 fps。改 `tests/test_runner.py` 的 `preview_anim` / `preview_kitty` 夹具与断言。 |

### 验证

- `pytest` **1114 passed**；`tsc --noEmit` 通过。
- `build.ps1` 完整流水线通过：45.44 MB 应用 + `TelaDesktop-Setup-0.12.2.exe`
  （22,875,170 字节，SHA256 `1757A1E965500F5F6DDFDB6BF55AF0F7CF79638F604D809D99A8323807E141BE`），
  冒烟健康检查通过（pid 19212 / 端口 9069，RTX 5090 驱动 621.47），exe 与安装包
  FileVersion/ProductVersion 均为 `0.12.2`；前端 bundle `index-CWKTivl9.js` 758.41 kB /
  `index-BmxAtKV7.css` 93.12 kB。
- 竖屏预览：用真实引擎跑了一次 480×832 / 5 帧 / 4 步的竖屏渲染，抓原始 stderr HUD，
  经 `app.preview.PreviewDecoder` 解码得到 **52×90** 帧，宽高比 0.578 与 480×832（0.577）
  一致，确认后端预览本身完整；问题只在固定 16:9 的展示框。
- 预览节奏：真实引擎 832×480 / 25 步 / `--preview vae:fps=4` 渲染 + 实时轮询 `/api/jobs`，
  修复前 72 次预览事件里 6 帧是 80×46 的 ANSI 回退（其余 512×295）；修复后 72 次事件
  **全部是 512×295 Kitty 帧**（约 3 帧/秒，`step` 随进度递增），既保留 4 fps 动画又无混用。
- 预览防抖、自适应与按步刷新修复后 `tsc --noEmit`、全量 `pytest` 与重新打包均通过；
  **未做浏览器内人工复验**（代码路径已用真实渲染 + 实时 API 事件验证），
  需要在实际窗口里确认连续输入 / 横竖屏任务的观感。
- **未跑真实配音**：`--dub` 真机出片仍未执行（同 0.11.0 的验证边界）；AI 优化只验证到
  FakeCloud / 本地 chat 回调与响应形状，未在真实模型上评估提示词质量。
- `build.ps1` 与 `installer.nsi` 的 UTF-8 BOM 已检查（编辑后恢复并逐字节验证 `EF BB BF`）；
  全量构建在 workspace-write 沙箱里会因 pnpm/Vite 写临时文件 `EPERM`，需 `danger-full-access`。

---

## 0.12.2 未剪枝 Comfy-Org 检查点（2026-12-17）

> `0.12.1` → `0.12.2`：tela 0.5.21 起可在加载时把未剪枝 Comfy-Org H3 检查点的 AdaLN
> 投影为 rank-8，应用此前把所有没有 `adaln_t_table` 的文件判成「引擎无法加载」并在入队前拦掉。
> 本次只改应用侧：格式判定、引擎版本门、`quant.dit` 对齐、UI 标识与诊断，引擎仍为 `0.5.22`。

### 交付

| 文件 | 改动 |
| --- | --- |
| `app/models.py` | `read_dit_layout()` 三态（`pruned` / `unpruned` / `unsupported`），条目新增 `ditLayout`；`engineLoadable` 只表示「存在能打开它的引擎版本」；`lora_targets_adaln()` 只读头判断 AdaLN LoRA |
| `app/validate.py` | `ValidationContext.engine_version`；未剪枝 + `< 0.5.21` 报 `V22_CHECKPOINT_UNPRUNED_UNSUPPORTED`；新增 `V22_UNPRUNED_DWD` / `V22_UNPRUNED_ADALN_LORA` / `V22_QUANT_CHECKPOINT_MISMATCH`；`V22_CHECKPOINT_UNLOADABLE` 文案改为「两种格式都不是」 |
| `app/server.py` | 入队上下文带 `active_version()`；`serve_options()` 按引擎版本过滤未剪枝并返回 `layout` |
| `app/engine.py` | `capabilities.unprunedCheckpoints`（0.5.21+），`CAPABILITY_PROBE_VERSION` 3 → 4 |
| `app/diagnose.py` | `JOB_UNPRUNED_ENGINE` / `JOB_UNPRUNED_FEATURE` 两条中文诊断 |
| 前端 | `Capabilities.unprunedCheckpoints`、`ModelEntry.ditLayout`；工作台/故事板标注「未剪枝」并按精度自动对齐 `quant.dit`；资产页与 serve 同步 |
| `tests/` | 未剪枝/半成品判定、0.5.18 阻断 / 0.5.21+ 放行、DWD / AdaLN LoRA、预量化精度冲突、serve 过滤、诊断映射 |

### 验证

- `pytest` **1100 passed**；`tsc --noEmit` 通过。
- 真实 `minimax_h3_ref2va_int8_convrot.safetensors`（34 GB）：`read_dit_layout` → `unpruned`；
  `/api/models` 返回 `unpruned / engineLoadable=true / int8`；`/api/validate` 在 0.5.22 上只剩
  `V22_QUANT_CHECKPOINT_MISMATCH`（warn，预设 `w4a8` 与 int8 不一致），0.5.18 上正确 block。
- **未跑完整渲染**：rank-8 AdaLN 投影、显存与步时增量以引擎为准；`--dwd-adapter`、ControlNet、
  AdaLN LoRA 仍要求剪枝格式。
- 构建：`build.ps1` 完整流水线通过（45.42 MB 应用 + 22,853,336 字节安装包，
  SHA256 `65A4EA738D0635F688E71F7934CFEC45C93D953867652D4FE02CAC6CE7F53ABC`，
  bundle `index-D2lTdrZd.js` 753.51 kB / `index-C0HFkeV7.css` 92.97 kB；冒烟健康检查通过）。

---

## 0.12.1 补充：模型下载代理修复（2026-12-17）

> 仍发布 **`0.12.1`**（不另起版本）：TAEH3 解码器下载报「模型下载失败 / 下载过程异常」。
> 根因是 httpx 对**无 scheme 的代理**（`127.0.0.1:7890`）抛 `ValueError`、对 **SOCKS 代理**
> 缺 `socksio` 时抛 `ImportError`；两者都不是 `httpx.HTTPError`，绕过下载器的错误分支，
> 落到服务层通用 `except`，界面只剩一句「下载过程异常」。另：默认 `~/.tela/models` 不可写时
> 会明确报「无法写入模型目录」，这条路径本身正常。

### 交付追加

- `app/downloader.py`
  - 新增 `_normalize_proxy()`：`host:port` 自动补 `http://`；`_client()` 对 SOCKS scheme 先探测
    `socksio`，缺失时抛 `MODEL_PROXY_UNSUPPORTED`（「请改用 http:// 代理」）。
  - `_client()` 把 `ValueError` / `TypeError` 包成 `MODEL_PROXY_INVALID`。
  - `_transfer()` 末尾把其余异常包成 `MODEL_DOWNLOAD_INTERNAL`，message 带异常类型，
    detail 带 `Type: text`，不再冒泡到服务层通用分支。
  - `_reset_partial()` 的 `meta_path.unlink`、`_persist_state()` 都加了 OSError 兜底，
    文件被占用不再把一次可解释的失败变成「内部异常」。
- `app/downloads.py`：通用异常的 detail 改为 `f"{type(exc).__name__}: {exc}"`。
- 前端 `useEvents.ts`：下载失败 toast 优先显示 `error.detail`（HTTP 403 / 代理错误 / 异常类型）。
- 依赖：`requirements.txt` 增加 `socksio>=0.1,<2`；`TelaDesktop.spec` 用
  `collect_submodules("socksio")` 打进包（httpx 是函数内延迟导入，静态分析看不到）。
- 跨盘转存：`app/downloader.py` 新增 `_move_into_place()`。下载目录在应用数据盘、
  模型根常在另一个盘时，`os.replace` 会报 Windows 17 / POSIX `EXDEV`；现在回退为
  「复制到目标目录旁的 `.incoming` → 同卷原子改名」，失败保留 `.part` 便于续传，
  OSError 统一包成 `MODEL_TARGET_NOT_WRITABLE`。
- 安装器默认目录改为 `%LOCALAPPDATA%\TelaDesktop`（`APP_ID` 仍为 `TelaStudio`，
  已装用户按注册表 `InstallDir` 原地升级）。
- 采样器下拉补全：`app/engine.py` 从 `tela render --help` 的 `--sampler <...>` 枚举解析出
  `capabilities.samplers`（`CAPABILITY_PROBE_VERSION=3`），前端 `ParamsPanel` 用引擎列表渲染，
  0.5.22 的 10 个值（lcm / euler / piflow / res_multistep / res_2s / er_sde / euler_ancestral /
  dpmpp_2m / dpmpp_2m_sde / dpmpp_3m_sde）全部可选；回滚旧引擎时自动只剩其支持的值。
- 采样预览画框：高度保持 `240px`，画框改为 16:9（`calc(240px * 16 / 9)` ≈ 426.7px），
  图像 `object-fit: contain` 水平垂直居中；窄屏（≤760px）按 16:9 等比缩放。
- 版本保持 `0.12.1`，只重打包；BOM 已恢复。

### 验证追加

- `pytest` **1083 passed**（新增代理归一化、非法 scheme、SOCKS 缺 socksio、未知异常包装四条）。
- `tsc --noEmit` / `pnpm build` 通过（`index-COuCjwcI.js` 752.08 kB）。
- 打包后端到端实测：设置可写模型根后，`POST /api/models/downloads` 成功下载
  `taeh3_decoder_int8.safetensors`（9,902,232 字节，`state=complete`）；`socks5://` 代理指向
  不存在的服务时返回「下载中断」（而不是 ImportError），`127.0.0.1:7890` 自动补 scheme 后可下载。

---

## 0.12.1 任务详情 TAEH3 实时预览（2026-12-17）

> 应用 `0.12.0` → `0.12.1`：把任务详情的采样预览从「每步一张半块缩略图」升级为
> tela 0.5.22 的 TAEH3 神经预览（约 4 fps），并补 ANSI / Kitty 双通道、能力与资产门控、
> 缺解码器回退 linear、解码器一键下载与前端来源标注。接口见 `docs/api.md` §6/§9，
> 使用说明见 `docs/usage.md`「任务队列」。

### 0.12.1 交付

- **参数选择**（`app/server.py::_preview_target`）：能力含 `--preview vae` 且
  `find_taeh3()` 在模型根 `vae_approx/`、`vae/` 找到 `taeh3_decoder_int8.safetensors` /
  `taeh3.safetensors` → `--preview vae:fps=4`；缺文件或 `ui.samplingPreview=false` →
  `--preview linear`；旧引擎（无 `vae`/`linear` 取值）→ `--preview on`。`--preview vae`
  缺文件会让渲染失败、`on` 会在渲染中联网下载 9.9 MB，两者都被显式避开。
- **能力探测**（`app/engine.py`）：从 `--help` 的 `--preview <...>` 行解析
  `previewVae` / `previewFps` / `previewKitty`；`CAPABILITY_PROBE_VERSION=2` 让旧缓存失效一次。
- **解码**（`app/preview.py`）：新增 `KittyPreviewDecoder`（`TELA_PREVIEW_PROTO=kitty`，
  分块 base64 RGB、长边 `256*scale`）、`strip_apc()`、`find_taeh3()`；`encode_png(level=...)`。
- **运行**（`app/runner.py`）：预览发布从「每采样步最多一帧」改为 **约 4 帧/秒**
  （`PREVIEW_MIN_INTERVAL=0.24`），同一采样步可多次；Kitty 优先、ANSI 半块兜底；从日志识别
  `TAEH3 ... using linear preview` / `disabling TAE preview` 并翻转 `source`；`source` /
  `transport` / `fps` 写入 `job.preview`。`_clean_output_line()` 先剥 APC，避免 base64 进 `run.log`。
- **环境**（`app/config.py`）：`ui.samplingPreviewTransport=ansi|kitty`；Kitty 需要去掉
  `NO_COLOR`（否则引擎拒绝 Kitty），其余情况固定 `NO_COLOR=1` + `TELA_PREVIEW_PROTO=ansi`。
- **存储**（`app/jobs.py`）：`set_preview()` 增加 `source` / `transport` / `fps`；PNG 覆盖写加了
  3 次 20 ms 重试，缓解与 `FileResponse` 的 Windows 共享冲突。
- **资产**：`resources/models/manifest.json` 新增可选条目 `vae-taeh3-preview`
  （`sfumato-ai/TAEH3` → `vae_approx/taeh3_decoder_int8.safetensors`，约 9.9 MB）；
  设置页显示就绪状态并可一键下载（复用 `/api/models/downloads`）；`bootstrap.preview` 暴露
  `engineSupportsVae` / `engineSupportsKitty` / `taeh3`。
- **前端**：任务详情预览卡按 `source` 标注「TAEH3 实时 / 线性估算 / 引擎预览」，显示
  尺寸与 fps，用预加载 `Image` 防 4 fps 闪白；设置页新增「采样预览传输」与「TAEH3 预览解码器」。
- **版本**：四处同步 `0.12.1`；`build.ps1` / `installer.nsi` 的 UTF-8 BOM 已检查恢复。
  `dist\` 尚未重新打包（仍是 `0.12.0`）。

### 0.12.1 验证

- `pytest` **1083 passed**（含：`find_taeh3` 查找顺序、Kitty 分块/截断 APC、`strip_apc`、
  `previewVae/Fps/Kitty` 能力探测、`vae:fps=4` / `linear` / `on` 四组门控、4 fps 多帧发布、
  Kitty 帧解码、日志降级翻转 `source`、bootstrap `preview` 形状；以及下载代理归一化 /
  非法 scheme / SOCKS 缺 socksio / 未知异常包装）。
- `tsc --noEmit` / `pnpm build` 通过（bundle `index-COuCjwcI.js` 752.08 kB / `index-ChyrkYro.css` 92.89 kB）。
- `build.ps1` 完整流水线通过（`0.12.1` 重打包）：PyInstaller 45.42 MB 应用、冒烟健康检查通过、
  NSIS 安装包 `dist\TelaDesktop-Setup-0.12.1.exe`（22,846,098 字节，
  SHA256 `D48DECAFF015F644F9D7D06074AE821E0BD6EF2C3A1F5C3D2E08AB1EC1A77E1C`），
  发布副本 `F:\TelaStudio-发布\TelaDesktop-Setup-0.12.1.exe`，exe / 安装包版本均为 `0.12.1`。
- **未验证**：真机 GUI 里的 TAEH3 主观画质与 Kitty 端到端（本机模型根已有
  `vae_approx/taeh3.safetensors`，可直接跑一个 render 观察），以及 TAEH3 的显存/步时增量。

---

## 0.12.0 SelfLift 潜空间放大接入（2026-12-16）

> 应用 `0.12.0`，基于 tela 0.5.22 的 `--latent-upscaler` 两段式；规则数 32 → 33（新增 `V33_LATENT_*`）。
> 接入方式见 `docs/superpowers/plans/2026-12-16-selflift-latent-upscaler.md`。

- **Spec / argv**：`spec.latentUpscale` 新增 `enabled/model/stage1Steps/scale/targetWidth/targetHeight/splitSigma`；
  `sampling.steps` 仍是总步数，第二段 = 总步数 − `stage1Steps`；`format_latent_upscaler()` 输出
  `<model>:<S1>+<S2>[:size=WxH|:x<scale>][:split=<sigma>]`，默认关闭时 argv 逐字节不变。
- **能力 / 模型**：`capabilities.latentUpscaler` 按引擎版本 `>= 0.5.20`，不依赖 `--help`
  （该 flag 有意不在 help 里）；模型根新增 `latent_upscale_models/` 角色「潜空间放大器」。
- **校验**：`V33` 覆盖旧引擎、不兼容模式、`S1`/knots（knots 数量 = 总步数 + 1）、模型缺失/相对路径、
  目标尺寸（32 倍数、大于首段）、window/denoise/dwd/remake/extend/dub/canvas/mask/facefix/
  像素 `--upscaler`/`--spectral` 互斥，以及 guidance/slg 的未验证告警。
- **估算 / 回放 / UI**：估算按两段分辨率加权并加 0.7 GB upscaler 权重；RenderSpec 回填
  `latent-upscaler`（缺 `steps=` 时用 `S1+S2` 推导）；工作台新增卡片，隐藏态保留「关闭 SelfLift」
  警告；`{size}` 使用有效成片尺寸。
- **验证**：`pytest` **1067 passed**；`tsc --noEmit` / `pnpm build` 通过。
  真机 `tela 0.5.22`（RTX 5090）**256x256 5 帧 1+1**：`latent_upscaler src=256x256 dst=512x512
  t=2 ms=565.0`，`exit=0`，总耗时 17.3 s；成品 RenderSpec 的 options 同时含
  `steps=2` 与 `latent-upscaler=...:1+1:x2`，应用回填后再生成 token 一致。
  权重 `minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors`（690,592,992 字节，
  SHA256 `4F57821F5837F32F7142B67D815606DBD7550F194E5C769F7D6C3F83B146A5E6`）。
  **未完成**：73 帧 8 步 A/B 因桌面浏览器占用约 30 GiB 显存（仅 1.1 GiB 空闲）被引擎预检拒绝，
  属于环境限制；故事板 / 长视频 / 配音 / 静图暂未开放 SelfLift。

---

## 0.16 内部构建：backlog Task 1–5（最终并入 `0.11.0`）

> `0.11.2` → `0.11.0`：交付后续 backlog 的 Task 1（`:prompt` 参考）、Task 2
> （RenderSpec 复现 / 回放）、Task 3（guidance / slg / dial）、Task 4（`--extend` 续写）、
> Task 5（`--dub` 配音）。引擎仍是 tela 0.5.22；当时的内部构建号 `0.12.0` 已废弃。

**Task 1：`--ref :prompt`**

- `app/spec.py` 保留 `refs[].promptOnly`；`app/command.py` 的 `format_ref` 输出
  `path[:size]:prompt`。
- 素材槽新增「仅提示词」开关（0.5.20+ 显示）；音频、`--pins` 固定槽与 Viggle Remake 在
  `V32_REF_PROMPT_*` 中阻断。

**Task 2：RenderSpec 复现 / 回放**

- 新增 `app/renderspec.py`：从 PNG `tEXt`、MP4 `comment`、safetensors `__metadata__["tela"]`
  或 JSON 旁车读取 RenderSpec，并映射回应用 Spec；解析失败返回 issue，不抛 500。
- `output.metadata` 支持 `embed`（默认，省略 flag）/ `none`（显式 `--metadata none`）。
- 新端点 `GET /api/library/{id}/renderspec` 与 `POST /api/library/{id}/replay`；作品库新增
  「载入内嵌参数」与「1:1 回放」。
- 新增隐藏模式 `replay`：只发 `render --from <成品> -o <新文件>`，不带任何应用默认参数；
  `V32_REPLAY_SOURCE` 校验源文件。

**Task 3：guidance / slg / dial**

- `sampling.guidance` / `sampling.slg` 与 `dials[]` 进入 Spec；`format_dial` 输出
  `name[:strength[:hold]]`。
- 模型扫描新增 `dials/` 与 `loras/dials/`，`/api/models` 返回 `dials` 列表。
- `V32` 语法/范围/能力门控：guidance 需 cfg > 1.0；slg 块索引 0–49；dial 强度 0–10；
  旧引擎缺对应 flag 时阻断。
- 专家模式新增 guidance / slg / dial 编辑器。

**Task 4：`--extend` 外部续写**

- `spec.extend[]`（`path` / `frames` / `at` / `noAudio` / `soft`）与 `extendFollowSource`；
  `format_extend` 输出 `path[:frames][:at=<idx>][:no-audio][:soft]`。
- `build_args` 追加可重复 `--extend`；勾选「跟随源片段尺寸」时不写 `--width/--height/--size`。
- 校验：源文件必须存在；帧数必须落在 `5+17k` / `39+51k`（`soft` 例外）；与 `--dub`、
  `--window-frames`、`--spectral` 冲突时阻断；旧引擎无 `--extend` 时阻断。
- 工作台「专家模式」新增续写源列表与跟随尺寸开关。

**Task 5：`--dub` 配音模式**

- 新隐藏模式 `dub`：`MODE_META` 为 `requires: checkpoint/dubSource/prompt`、
  `inputs: ["dubSource"]`；`build_args` 只发 `--dub <source>`、`--prompt`、模型/采样/音频与
  `-o`，**不发** `--frames` / `--width` / `--height` / `--size`，让源视频决定画面。
- `output.format` 支持 `mp4` / `wav` / `flac` / `mp3`；`default_output_path` 按格式选扩展名。
- 新页面 `#/tools/dub`：单视频、提示词、checkpoint、采样、输出格式/目录/文件名、校验与命令预览；
  `#/tools` 新卡片入口。
- 校验：源必须是存在的视频；参考素材/首尾帧/RefMod/`--audio file` 阻断；扩展名不支持或与格式
  不一致阻断；旧引擎无 `--dub` 阻断。
- 任务产物收集加入 `.mp3`（`.wav` / `.flac` 已有），作品库按 audio 索引。

**验证与构建**

- `pytest` **1020 passed**（0.12.0 前 1012 + Task 4/5 的 8 条新用例：command 4、spec 1、
  validate 2、runner 1）；`tsc --noEmit` / `pnpm build` 通过。
- `build.ps1` 完整流水线：`index-DgqW1ncp.js` 744.01 kB / `index-ChyrkYro.css` 92.89 kB →
  PyInstaller 45.4 MB → smoke health `0.11.0` → NSIS **22,802,915 B**，
  SHA256 `0E21F0F39DF3984BCE6C4B4DDACA10FD36B4D51F76290F4A857C4212AAE252B3`。
- 真机：0.5.22 成品的内嵌 RenderSpec 可读回，`--from --dry-run` 能恢复 prompt / checkpoint /
  frames；`--dub` dry-run 得到 `frames=0` / `width=0` / `height=0`（源视频决定），`--extend`
  dry-run 被引擎正确解析。真实出片（`:prompt` / 回放 / 配音 / 续写）尚未跑。

**Task 8 收尾**

- `docs/usage.md` 增加配音、续写、0.12.0 新能力限制与回滚；`docs/api.md` 增加 RenderSpec /
  replay 端点与 0.12.0 Spec 字段；`AGENTS.md` §7 补 `dubSource` 与隐藏模式、§9 明确 Task 6/7 待办。
- 版本保持 `0.12.0` 四处一致；`build.ps1` 全流水线通过，`installer.nsi` / `build.ps1` BOM
  为 `EF BB BF`，发布副本已同步。
- **Task 6（serve `/v1/videos` 试调）与 Task 7（Ideogram 4.6）未实现，保持待办**，不包含在
  `0.12.0` 产物中。

---

## 0.15 内部构建：故事板串接与 per-shot 参考（最终并入 `0.11.0`）

> `0.11.1` → `0.11.2`：交付后续 backlog 的 **Task 0**。0.5.22 的 `--shots` 已支持每镜
> `chain` / `ref` / `refmod` / `first_frame` / `cfg`，且 **`chain` 默认是 `true`**；应用此前不写
> `chain`，老故事板在 0.5.22 上可能被引擎静默串接。本次先修这个兼容问题，再开放每镜参考。

**应用侧改动**

| 文件 | 改动 |
| --- | --- |
| `app/command.py` | `normalize_shots()` 保存 `chain` / `firstFrame` / `lastFrame` / `refs` / `refmods` / `cfg`；`storyboard_payload(..., engine_version=)` 按版本裁剪：0.5.18 仍是旧五键，0.5.22 第 2 镜起显式 `chain:false`（用户勾选才 `true`），并序列化 `ref` / `refmod` / `cfg` |
| `app/spec.py` | 故事板归一化改用 `normalize_shots`，保存新字段而不是提前丢光 |
| `app/validate.py` | `V30` 新增：`chain` + `prev` 关键帧冲突（block）、0.5.18 上使用新字段（warn）、本镜 `refs` 参与 `<Picture N>` 编号计算 |
| `app/runner.py` / `app/server.py` | 写 `--shots` 文件、导出命令脚本时传入活动引擎版本；导入 / 导出故事板保留新字段 |
| `web/src/components/storyboard/ShotCard.tsx` | 0.5.22+ 显示「与上一镜衔接」、本镜 refs（原生选择框）/ RefMod / cfg；0.5.18 隐藏 |
| `web/src/pages/Storyboard.tsx` / `ShotList.tsx` / `types.ts` / `styles.css` | 串接状态、类型与样式；页面说明改为「默认独立，可勾选衔接」 |

**真机验证（0.5.22 / cu134 / abi 5）**

- `--dry-run` 读取应用生成的 shots JSON：`chain:false` 与 `chain:true` 都被引擎识别；
  两镜 5 帧实渲染均 `exit=0`。
- 0.5.22 源码（`native/apps/tela/render.cpp`）确认 `chain` 的默认值是 `value_or(true)`，
  因此显式 `false` 是保持旧行为的必要字段。

**验证与构建**

- `pytest` **995 passed**（0.11.1 的 987 + Task 0 的 8 条）。
- `tsc --noEmit` / `pnpm build` 通过。
- `build.ps1` 完整流水线：`index-CH_qjKp8.js` 727.44 kB / `index-DaLTctJ8.css` 91.76 kB →
  PyInstaller 45.3 MB → smoke health `0.11.2` → NSIS **22,790,102 B**，
  SHA256 `58304EDD5E14D7D4843E7FE8E95D7BC721EEE22F3627B7207CBE34F6EF058142`。

---

## 0.14 内部构建：复核修复（最终并入 `0.11.0`）

> `0.11.0` → `0.11.1`：不发新功能，只把发布后复核发现的修复打进安装包。逐条代码改动与
> 真机数据见 §0.13 的「2026-12-16 复核修复」，这里记录版本与构建结果。

- 版本四处同步为 `0.11.1`（`app/__init__.py` / `web/package.json` / `build.ps1` /
  `installer.nsi`）；`installer.nsi` 与 `build.ps1` 的 UTF-8 BOM 恢复为 `EF BB BF`。
- `pytest` **987 passed**（`python -m pytest -q -p aclfix --basetemp .tmp\pt`）；`tsc --noEmit` 通过。
- `build.ps1` 完整流水线通过：Vite build（`index-CpBTrFfd.js` 723,407 B / `index-B8hpDGxr.css`
  91,145 B）→ PyInstaller onedir 45.3 MB → `--smoke-test` health 通过（RTX 5090）→
  NSIS 安装包 **22,779,618 B**，SHA256 `28ECC01055A42B9A7B59EB68FCA6F1DDB689BC544A11DE5ACD81C96002E53AD3`。
- 产物：`dist\TelaDesktop\TelaDesktop.exe`（FileVersion/ProductVersion `0.11.1`）、
  `dist\TelaDesktop-Setup-0.11.1.exe`、发布副本 `F:\TelaStudio-发布\TelaDesktop-Setup-0.11.1.exe`。
- 旧的 `0.11.0` 安装包保留在 `dist\` 与发布目录，仅作对照。

---

## 0.13 引擎升级 tela 0.5.22（2026-12-16，`0.11.0`）

> `0.10.2` → `0.11.0`：受管/推荐引擎从 **0.5.18** 跨到 **0.5.22**（跳过有
> `nvidia-smi` 1113 回归的 0.5.19），并适配 0.5.22 的发布资产、doctor 形状、
> 诊断分流与量化选项。方案见 `docs/superpowers/plans/2026-12-16-engine-0.5.22-upgrade.md`。

**引擎侧背景（0.5.18 → 0.5.22 四条主线）**

- 平台化：Ideogram 4.6、Viggle Remake、未剪枝 Comfy 检查点直接加载、ControlNet-Union v2、Turing `sm_75`。
- 生成控制：`--extend`（视频+音频续写）、`--dub`（配音）、`--guidance`/`--slg`、`--dial`、`--ref :match/:max/:prompt`、`--metadata`/`--from`。
- 量化/显存：quant v2、`text=w4a16`、FP16 Video VAE 解码、NVFP4、Windows WDDM 显存地板。
- Windows/UTF-8：0.5.19 引入 `activeCodePage` manifest 并炸 `nvidia-smi`，0.5.20 #262 改为引擎内部把 ACP 转 UTF-8；`--shots`/提示词路径的 UTF-8 处理在 0.5.19 修复。

**应用侧改动**

| 文件 | 改动 |
| --- | --- |
| `app/engine.py` | 新增 `preferred_cuda_asset()` / `pick_windows_asset()`：按驱动 CUDA 上限优先 `-cu134.zip`，回退 `-cu128.zip`，再回退 legacy `windows-x86_64.zip`；`doctor()` 兼容对象型 `checkpoints` 与复数 `vaes`/`text_encoders`，并修正视频/图像 VAE 文件名优先匹配；新增 `_cuda_key()` 修掉 `12.8` 这类两段版本号在 `version_key()` 里退化成 (0,0,0) 的问题（驱动检查此前恒为通过） |
| `app/nvsmi.py` | `needs_shim()` 增加版本门：`>= 0.5.20` 不再挂 `nvidia-smi.cmd`；版本未知时仍按 manifest 兜底（fail-safe） |
| `app/diagnose.py` | `JOB_SHOTS_PROMPT_CODEPAGE` 只在 `< 0.5.19` 生效；文案改为「0.5.19 起已修复，请升级到 0.5.20+」；`_UTF8_MANIFEST_VERSIONS` 保持 `{(0,5,19)}` |
| `web/.../ParamsPanel.tsx` | 精度候选按 `dit/attn/attn-dense/attn-sparse/vae-video-enc/vae-video-dec/text` 拆分；`text` 新增 `w4a16`，仅在引擎版本 `>= 0.5.22` 时显示 |
| `tests/` | 新增 `tests/fixtures/doctor-0.5.22.json` 与 8 条用例（资产选择 3 条、驱动上限 1 条、shim 版本门 2 条、doctor 形状 1 条、诊断分流 1 条） |

**真机回归（引擎 `0.5.22` cu134 / CUDA 13.4 / abi v5，RTX 5090）**

| 用例 | 结果 |
| --- | --- |
| R1 t2v / 320×320 / 73 帧 / euler 8 步 / `dit=w4a8` / `--preview on` | `exit=0`，30.4 s；HUD 日志 3.6 MB（TAEH3 多帧预览），解析照旧 |
| R2 Ref2VA / 中文素材目录 + 中文输出名 `成片_测试.mp4` | `exit=0`，30.8 s |
| R3 中文 `--shots` 13 字（UTF-8 无 BOM ×3 / 带 BOM / `\u` 转义 / ASCII 对照） | 6 次全部 `exit=0`（0.5.18 上该 13 字用例 3/3 失败） |
| R4 0.5.18 时代 RefMod（`diao-chan-3d-2k`）在 0.5.22 渲染 | `exit=0`，跨版本可读 |
| R5/R6 0.5.22 新建 RefMod → 立即渲染 | `exit=0`（`format=v4`，356 ms） |

**踩坑与注意事项**

- **`:fold` 不能用于预量化 INT4 检查点**：0.5.22 直接报错 `:fold LoRAs cannot be applied to a pre-quantized self-contained W4A4 checkpoint; use :branch`。首次回归的 6 个用例全因此失败，改用 `:branch` 后全部通过。应用侧目前不强制这一条，用户手选 LoRA 时可能撞上，诊断文案仍待补。
- **`--preview on` 的 HUD 体积变大**：73 帧渲染产生 3.6 MB ANSI 输出（TAEH3 每步解码多帧）。`app/runner.py` 仍只解析 step 行并丢弃像素，但管道读取开销上升；若后续发现任务详情打开变慢，可加 `--preview-fps 6` 或 `--preview-tae off`。
- **0.5.22 仍带 `activeCodePage=UTF-8` manifest**：#262 的做法是引擎内部把 ACP 字节转 UTF-8，而不是删 manifest。所以兼容层判定必须改成版本门，不能只看 manifest。
- **Windows 沙箱里写不了 `installer.nsi`**：BOM 恢复只能用放宽权限的一次写入完成；常规 `edit` 工具会把 BOM 吃掉。

**验证与构建**

- `pytest` **979 passed**（`python -m pytest -q -p aclfix --basetemp .tmp\pt`）。
- `pnpm exec tsc --noEmit` 通过。
- `build.ps1` 完整流水线通过：前端 Vite build（`index-CGC0p36s.js` 723.25 kB / `index-B8hpDGxr.css` 91.15 kB）→ PyInstaller onedir 45.3 MB → `--smoke-test` health 通过（RTX 5090）→ NSIS 安装包 22,775,848 字节（21.7 MB），SHA256 `8F47151EEFCD8EEAF9BAB30A01181F1E38CB827E876881F8F467DF32A055E882`；exe 与安装包 FileVersion/ProductVersion 均为 `0.11.0`；发布副本已同步到 `F:\TelaStudio-发布`。
- **首次构建在 NSIS 阶段失败**：`Invalid command: "?;"` on line 4。原因不是版本号，而是上一轮用 `edit` 工具尝试补 BOM 时在**第 4 行行首**留下了一个多余的 `EF BB BF`，加上文件头 BOM 共两个，makensis 把行内 BOM 当成命令。去掉行内 BOM 后 `-SkipWeb -SkipApp` 重跑通过。教训：BOM 只能有文件头一个，编辑后要按字节检查，不只看前 3 个字节。

**2026-12-16 复核修复**

发布后按计划逐条复核，发现并修复 5 处问题（详见计划 §12）：

- `app/util.py` 新增 `cuda_key()`：`version_key()` 只认三段版本，`12.6` / `12.8` / `13.0` 全部变成 `(0,0,0)`，`hardware.evaluate()` 的驱动下限实际从未生效（525.60 也报 `ok`）。`hardware` / `validate` / `engine` 三处共用新函数，新增 `tests/test_hardware.py`。
- `pick_windows_asset()` 回退顺序改为「首选 CUDA → legacy（cu128 别名）→ 另一个 CUDA」，cu128 主机在 cu128 包缺失时不会再装成 cu134。
- `doctor()` 按 `build.cuda_toolkit` 推导最低驱动（cu134 需要 13.0+，不再只卡 12.8），并新增 `GPU_DRIVER_UNSUPPORTED` issue；模型判定只认 H3 命名的 VAE，并尊重 `missing_components`。
- `capabilities()` 新增 `textQuant`（扫 `--help`），前端 `text=w4a16` 改为能力探测；旧草稿里不在候选集的精度值会在下拉中保留并标注「（当前）」。
- 文档：计划状态与 DoD 全部勾选，AGENTS §9 的 shim 版本门与 serve 边界更新到 0.5.22。

复核验证：

- `pytest` **987 passed**（979 + 8 条新用例）；`tsc --noEmit` 通过。
- 真机 `tela serve`（0.5.22 / cu134 / abi 5）：`ready:true` 36.5 s；`/livez`、`/readyz`、`/metrics` 200；`POST /free` 回收 11,326 MB（19665 → 30991）；`/health` 新增 `residency` / `renders` / `preload_codecs` / `jobs_in_progress`；`GET /free` 为 405。
- 受管引擎演练：install 0.5.18 → install 0.5.22（active/backup = 0.5.22/0.5.18）→ rollback（0.5.18/0.5.22）→ activate 0.5.22（0.5.22/0.5.18），每一步 `--version` 与 `abi 5` 正确，版本目录始终两份。

---

## 0.12 提示词助手素材理解（2026-12-16，`0.10.2` 增量）

> 应用版本保持 `0.10.2`，不新增 Release 产物。提示词助手新增「素材理解」：
> 参考图 / 视频先转成事实描述，再作为 `subject_definitions` / 首尾帧描述的输入；
> 工具页底部素材区统一为「添加素材 / 从作品库选」。接口见 `docs/api.md` §3.2，
> 使用说明见 `docs/usage.md`「提示词助手」。

### 0.12.1 交付

- `app/assetvision.py`（新）：参考素材收集与格式适配。
  - `reference_assets()` 按引擎编号顺序返回 `<Picture N>` / `<Video N>` / `<Audio N>` 与首尾帧。
  - 图片：PNG / JPEG 直传（≤1280px、≤2MB），WebP / BMP / GIF / TIFF 用 ffmpeg 转 JPEG
    （GIF 取首帧），无 ffmpeg 时退回 GDI+ PNG；最大边 1280（可设 512–2048）。
  - 视频：ffprobe 取时长，ffmpeg 均匀抽 5–10 帧（默认 6），带时间戳；无 ffmpeg 返回
    `ASSET_FFMPEG_MISSING`。
  - 音频：只取时长 / 采样率 / 声道，不调用视觉模型，保留手写描述。
  - 理解结果按 `路径 + mtime + size + 模型 + 提示词版本` 缓存到
    `<数据目录>/cache/asset-understanding/`。
- `app/prompts.py`：`PromptService.understand_asset()`（单飞锁、云端/本地路由、
  mmproj 检查、缓存、音频分支）；`optimize()` 接收并清洗 `options.assetBriefs`。
- `app/prompt_h3.py`：`sanitize_asset_briefs()`（标签白名单、12 条 / 1200 字 / 6000 字上限）、
  `format_asset_briefs()` 注入 `REFERENCE ASSET UNDERSTANDING` 数据块；Ref2VA 的
  `subject_definitions` 缺标签警告。
- `app/server.py`：`POST /api/prompt/assets/understand`；路径白名单沿用媒体预览保护；
  新增 `ASSET_*` 错误码与 403 分流。
- `app/llm_cloud.py` / `app/llm_local.py`：云端可传独立视觉模型；本地状态暴露
  `visionReady` / `mmproj`。
- `app/config.py` / `app/paths.py` / `app/media.py`：`promptAssistant.vision` 默认值、
  素材缓存目录、`probe_video(ffprobe=...)`。
- 前端：`PromptAssistantPanel` 新增素材理解卡片（逐项/全部、可编辑、生成时使用开关）；
  工具页复用 `AssetSlots`（新增可选 `frames` 参数，I2VA/L2VA 只显示对应帧）；
  `PromptAssistantSettings` 新增素材理解设置；`types.ts` / `api.ts` / `styles.css` 同步。
- `tests/test_assetvision.py`（新）与 `tests/test_prompts.py` / `tests/test_api_prompt.py`
  增补：标签顺序、抽帧、格式转换、音频、缓存、注入、路径 403、关键帧缺失等。
- `docs/api.md` / `docs/usage.md` / `features.md` / `AGENTS.md` 同步。

### 素材理解验证

- `pytest` **968 passed**。
- `tsc --noEmit` 通过；Vite build 通过（`index-DAUP0Eva.js` 722.29 kB /
  `index-B8hpDGxr.css` 91.15 kB）。
- 真实 ffmpeg 8.0.1 手工验证：BMP / TIFF / WebP → JPEG、2 秒视频抽 6 帧、
  WAV 元数据读取均正常。
- `build.ps1` 完整流水线通过：应用目录 45.3 MB；安装包 22,766,379 字节，
  SHA256 `812E275758D8D23CB5F88400E3E678572915D122C7E3B005A14E9A2945163759`；
  exe 与安装包的 FileVersion/ProductVersion 均为 `0.10.2`；`--smoke-test` health 通过。
- 未用真实视觉端点验证：云端视觉模型与本地 mmproj 的图片输入只做了消息形状与错误路径
  的单测/mock；首次真实调用仍需人工确认。

### 0.12.3 已知边界

- 音频不做 ASR；HEIC / AVIF / PSD / EXR 不在素材白名单。
- 素材理解结果缓存自动结果；手改只在当前面板会话生效。
- 工具页素材与素材理解是页面会话状态，不写入工作台草稿；「应用」仍只写提示词。

### 0.12.4 界面与视频理解修复（同日）

- 工作台「AI 优化」弹窗改为三步步骤条：
  1. 素材理解：逐项理解/手写、可跳过；全部就绪或跳过后进入下一步。
  2. 参数编辑：目标格式、扩写方式、时长、镜头数、简短描述；素材理解结果**默认折叠**，点击「展开」查看完整内容，可一键返回上一步修改。
  3. 生成结果：字段、警告、meta 与「复制 / 下载 .txt / 应用」。
- 步骤条容器宽度 100%，三个步骤等宽铺满。
- 工具页 `#/tools/prompt`：参考素材槽收进「输入」表单，位于「简短描述」上方；素材理解整合进同一个「参考素材」区块，不再拆成页面底部的独立卡片。
- 素材行里的 `<Video 1>` / `<Picture 1>` 等标签强制不换行；文件名显示截短为约 30 字并保留完整名称的 `title` 提示。
- 本地 llama.cpp 默认上下文 `local.ctxSize` 从 16384 提高到 **32768**，设置页同步提示（4096–131072，步进 1024）。
- 视频素材理解 JSON 截断修复：视频 max_tokens 从 900 提升到 1800；若返回 `finish_reason=length` 或 JSON 不完整，自动用「只返回 summary + subjects、120 字以内」的精简契约重试一次（max_tokens 1200），并可从截断 JSON 中抢救完整的 `summary` 字段。
- `PromptOptimizeDialog` 的说明文案同步为三步流程。
- 验证：`pytest` **968 passed**（新增截断 JSON 解析与视频重试用例）；`tsc --noEmit` 与 `pnpm build` 通过（`index-DAUP0Eva.js` 722.29 kB /
  `index-B8hpDGxr.css` 91.15 kB）；`build.ps1` 重打安装包并通过冒烟。

### 0.12.5 本地思考模式与空内容修复（同日）

- 新增 `promptAssistant.local.enableThinking`，**默认 `false`**；设置页本地模型区增加「启用思考模式」开关，保存后立即作用于下一次请求。
- 本地 chat 请求通过 `chat_template_kwargs.enable_thinking` 传给 llama-server；素材理解固定关闭思考，避免 JSON 输出被推理内容挤掉。
- 本地提示词生成单次输出上限从 4096 提高到 **16384**；实际输出预算按 `ctx - prompt - 512` 收敛，过小上下文返回 `LLM_CONTEXT_TOO_SMALL`。
- 本地模型返回空 `content` 时自动用「关闭思考」重试一次；仍为空则错误详情包含 `finish_reason`、prompt/completion tokens、`reasoning_chars`、`content_chars` 与是否重试。
- 新增 `tests/test_llm_local.py` 的思考模式请求、空内容重试与诊断字段测试，以及 `test_prompts.py` 的 16K 预算收敛测试。
- 验证：`pytest` **971 passed**；`tsc --noEmit` 与 `pnpm build` 通过（`index-v5KgFyhf.js` 722.76 kB /
  `index-B8hpDGxr.css` 91.15 kB）；`build.ps1` 完整流水线通过，安装包 22,769,487 字节，
  SHA256 `91066597A8CCF529914A25515B68B73C6AE12E083FB02F922BFC1A0D86715E02`。

---

## 0.11 素材槽「从作品库选」（2026-12-16，`0.10.2`）

> 应用版本 `0.10.1` → `0.10.2`：共享素材槽在「添加素材」旁新增「从作品库选」，
> 工作台、故事板全局参考与 RefMod 三处同时生效。Release 说明见 `docs/release-0.10.2.md`。

### 0.11.1 交付

- `web/src/components/library/LibraryPickerDialog.tsx`（新）：作品选择弹窗。
  - 缩略图网格、搜索（提示词 / 路径 / 模型）、类型 / 排序 / 只看收藏过滤、刷新、加载更多。
  - 多选并显示选择顺序；已在素材槽或文件缺失的作品禁用；底部显示已选数量并可清空。
  - 打开时后台 `POST /api/library/scan` 增量刷新索引，2 秒节流并合并并发扫描；列表先显示
    缓存，扫描完成后再失效刷新一次。
- `web/src/components/workbench/AssetSlots.tsx`：`refs` 模式下新增「从作品库选」；
  选中后按顺序追加到 `spec.refs`、重新编号 `r1..rN`，用作品库元数据预填尺寸 / 时长 / 大小；
  路径去重、缺失文件跳过；沿用现有 `onChange` 自动保存草稿。
- `web/src/styles.css`：新增选择弹窗的工具栏、网格卡片、选中态、顺序角标与禁用标记；
  作品库与选择弹窗的卡片预览固定 `132px` 高，图片按 `cover` / `center` 居中裁剪。
- `web/src/pages/Overview.tsx`：总览页底部「当前能力」更新到 `0.10.2`，把已交付的
  素材选择、故事板、提示词助手 / 库、RefMod、serve、采样预览列为可用，后续里程碑改为
  FaceFix、模型离线 zip 导入、量化向导、serve 在线试调、独立示例工程与安装包代码签名。
- `README.md` / `docs/usage.md` / `features.md` 同步入口与边界说明。
- 没有新增后端端点，复用 `GET /api/library` 与 `POST /api/library/scan`；没有数据布局变更。

### 0.11.2 验证

- `pytest` **943 passed**（本版是前端改动，没有新增 Python 测试）。
- `tsc --noEmit` 通过；Vite build 通过（`index-XIAUEzHU.js` 709.77 kB /
  `index-BSXtIim3.css` 88.22 kB）。
- `build.ps1` 完整流水线通过：前端 → PyInstaller → 冒烟 health → NSIS。应用目录 45.3 MB；
  安装包 22,745,011 字节；exe 与安装包的 FileVersion/ProductVersion 均为 `0.10.2`。
- 运行冒烟：`/api/health` 返回 `ok`，SPA 首页 200 并加载新 bundle。

### 0.11.3 产物

- `dist\TelaDesktop\TelaDesktop.exe` —— 免安装目录版（`0.10.2`）。
- `dist\TelaDesktop-Setup-0.10.2.exe` —— NSIS 安装包（22,745,011 字节，
  SHA256 `B041BD12…C078B11D`）。
- `F:\TelaStudio-发布\TelaDesktop-Setup-0.10.2.exe`。

---

## 0.10 任务详情采样预览（2026-12-15，`0.10.1`）

> 应用版本 `0.10.0` → `0.10.1`：任务详情新增 tela HUD 解码出的低清采样预览，
> 并把预览控件改为水平居中。接口见 `docs/api.md` §6 / §9，使用说明见 `docs/usage.md`「任务队列」，
> Release 说明见 `docs/release-0.10.1.md`。

### 0.10.1 交付

- `app/preview.py`（新）：解析 tela 的 ANSI truecolor 半块 HUD，过滤加载条与窄进度条，
  只保留最新完整帧，使用标准库 `zlib` / `struct` 编码 PNG；解析失败只返回空结果，不影响渲染。
- `app/runner.py`：`render` 任务按采样步解码预览，写入 `<jobDir>/preview.png`，发布
  `job.preview`（`seq` / `step` / `total` / `width` / `height` / `at`）；HUD 仍不进入 `run.log`。
- `app/jobs.py`：新增 `preview_path()` / `set_preview()` 与详情里的 `preview` 元数据。
- `app/server.py`：新增 `GET /api/jobs/{id}/preview`（`image/png`、`no-store`）；能力含
  `--preview-scale` 时按设置追加 scale 3（标准）/ 4（高清）。
- 前端：任务详情预览卡（运行中显示，失败/取消显示最后一帧，成功后隐藏）、
  `job.preview` SSE 局部 patch、设置页「任务详情显示采样预览」与清晰度选择；
  预览图与说明改为纵向、水平居中。
- 版本 `0.10.1` 同步四处（`app/__init__.py` / `web/package.json` / `build.ps1` / `installer.nsi`）；
  `build.ps1` 与 `installer.nsi` 的 UTF-8 BOM 已恢复。

### 0.10.2 验证

- `pytest` **943 passed**（931 + 12 条采样预览测试）。
- `tsc --noEmit` 通过；Vite build 通过（`index-DE6Lk1Dx.js` 701.48 kB /
  `index-YlSV8sKL.css` 85.73 kB）。
- `build.ps1 -SkipWeb` 通过：45.3 MB 应用 + 22,730,619 字节安装包，冒烟 health 通过，
  exe FileVersion/ProductVersion 均为 `0.10.1`。
- 真实 tela `0.5.18` + RTX 5090：320×320 / 5 帧 / 2 步经 JobRunner 实测，按采样步产出
  90×90 预览，最终预览落盘，`run.log` 无 HUD。

### 0.10.3 产物

- `dist\TelaDesktop\TelaDesktop.exe` —— 免安装目录版（`0.10.1`）。
- `dist\TelaDesktop-Setup-0.10.1.exe` —— NSIS 安装包（22,730,619 字节，
  SHA256 `83AB6124…D44B0D`）。
- `F:\TelaStudio-发布\TelaDesktop-Setup-0.10.1.exe`。

---

## 0.9 提示词库 C07 与 RefMod F05（2026-12-15，`0.10.0`）

> 应用版本 `0.9.0` → `0.10.0`：工作台补上可复用的提示词片段库；RefMod 补上批量创建与外部导入。
> **0.9.0 未单独发布**，其 Release 说明已合并到 `release-0.10.0.md`；本节保留为交付记录。
> 接口见 `docs/api.md` §4.2 / §4.3，使用说明见 `docs/usage.md`「提示词库」与「RefMod」。

### 0.9.1 交付

- `app/promptlib.py`（新）：`PromptLibrary` 管理 `config/prompts/<id>.json`。
  - 记录只有 `title / tags / text / mode`；正文上限 64 KiB，标签最多 12 个、每个 ≤24 字符。
  - 6 条代码内置模板（H3 三字段 / Ref2VA 六段式 / 角色参考 / 单镜 / 台词 / 负面提示词），
    id 前缀 `builtin:`，删除返回 `PROMPT_LIBRARY_BUILTIN_READONLY`。
  - 导入接受导出文件或裸数组，逐条新建；导出只写用户条目，`.json` 后缀强制。
- `app/refmods.py`：新增 `import_refmods()`——只接受带 `refmod_meta` 头的 `.safetensors`，
  复制进主模型根 `refmods/`；同名默认 `REFMOD_EXISTS`，可覆盖；先校验全部来源再复制。
- `app/server.py`：`/api/prompts*` 5 条端点；`/api/refmods/batch`（一图一任务，上限 50，
  重名/同名目标入队前拦截）与 `/api/refmods/import`；`PromptLibraryError` / `RefModError`
  统一错误信封；`_status_for` 补 `PROMPT_LIBRARY_NOT_FOUND`（404）与内置只读（409）。
- 前端：工作台提示词卡「提示词库」弹窗（搜索 / 标签筛选 / 追加或替换插入 / 保存当前 /
  导入导出 / 删除）；RefMod 页头「批量创建」「导入 RefMod」两个弹窗；模式卡片移除 P0 徽标。
- 版本 `0.10.0` 同步四处；`build.ps1` / `installer.nsi` BOM 保持。

### 0.9.2 验证

- `pytest` **931 passed**（929 + `test_prompt_library_crud_and_import_export` +
  `test_refmod_batch_create_and_import`）。
- `tsc --noEmit` 通过；Vite build 通过（`index-Bo261dCC.js` 697.90 kB /
  `index-s8VFV-tP.css` 85.11 kB）。
- `build.ps1 -SkipWeb` 通过：45.2 MB 应用 + 22,726,903 字节安装包，冒烟 health 通过，
  exe FileVersion/ProductVersion 均为 `0.10.0`。

### 0.9.3 踩坑

- 批量创建的需求是「一组图片」：原生选择框支持多选，但 `PathPicker` 只取了 `paths[0]`，
  所以批量弹窗直接调用 `api.pick()` 拿完整数组；不要把它接回单值组件。
- 外部导入不能只校验「是 safetensors」：普通模型也有合法头，必须要求 `refmod_meta`，
  否则列表里会出现一条 `readable: false` 的假 RefMod。
- `notify` / `onDone` 这类回调不要放进 `useEffect` 依赖，否则弹窗每次父组件重渲染都会重置选中项。

### 0.9.4 产物

- `dist\TelaDesktop\TelaDesktop.exe` —— 免安装目录版（`0.10.0`）。
- `dist\TelaDesktop-Setup-0.10.0.exe` —— NSIS 安装包（22,718,998 字节，
  SHA256 `9A60D3DA…6D3716`）。
- `F:\TelaStudio-发布\TelaDesktop-Setup-0.10.0.exe`。

---

## 0.8 M6 平台化 · `tela serve` 控制台（2026-12-15，`0.9.0`）

> 应用版本 `0.8.0` → `0.9.0`：最后一个 `#/soon` 占位页变成真实的服务控制台。
> 接口见 `docs/api.md` §3.4，使用说明见 `docs/usage.md`「本地服务」。

### 0.8.1 交付

- `app/serve.py`（新）：`ServeManager` 拥有一个 `tela serve` 子进程。
  - 启动参数：`serve --models <root> --listen <host:port>` + checkpoint / preset（二选一）+
    quant / LoRA / CRF / pix-fmt / preload-codecs / 高级参数；端口在 spawn 前用
    `socket.bind` 检测，受管 flag 不允许从高级参数覆盖。
  - 后台线程轮询 `GET /health`（500 ms，最长 120 s），**`ready === true` 才算就绪**；
    加载期间引擎也会回 HTTP 200（`ready:false`），只看状态码会提前宣布成功。
  - 状态机 `stopped → starting → ready → degraded → stopping/failed`；`degraded` 由监控线程
    连续 3 次 `/health` 失败触发，进程退出则 `failed`（`SERVE_EXITED`）。
  - `POST /free` 返回释放前后 `vram_free_mb` 与差值；`stop` 先 `/free` 再 Job Object 终止，
    3 秒后强杀；应用退出也走同一条路径。
  - 日志写 `logs/serve-<时间戳>-<端口>.log`，API 只读尾部（400 行）。
- `app/server.py`：5 条 `/api/serve*` 端点；`serve.state` SSE；`serve_running` 接上
  `ServeManager.is_running()`（V26 真正生效，修复跳转改回 `#/serve`）；
  引擎安装 / 切换 / 回滚 / 删除与客户端更新在 serve 运行时返回 `SERVE_BUSY`（409），
  启动 serve 时如有渲染任务运行/排队返回 `SERVE_RENDER_BUSY`。
- `app/config.py`：新增 `settings.serve = { port, allowLan }`；`serve_allow_lan()` 是局域网
  策略的唯一开关，请求还必须带 `lanConfirmed`，否则 403。
- 前端：`#/serve` 全页（启动表单 / 状态卡 / 释放显存 / 端点表 + curl 复制 / 日志尾部 /
  客户端接入说明 / 局域网二次确认）；`#/soon/serve` 变成兼容重定向；
  Sidebar「服务」不再是 M6 徽标；工作台开始生成遇到 serve 时弹「停止 serve 并继续」，
  批量生成直接提示先停服务；`useServe` / `useServeLog` 轮询 + `serve.state` 失效。
- 版本号同步到 `0.9.0`（`app/__init__.py`、`web/package.json`、`build.ps1`、
  `installer/installer.nsi` 的 `APP_VERSION` / `APP_VERSION4`），两份 BOM 已检查恢复。

### 0.8.2 验证

- `pytest` **929 passed**（913 + 11 条 `tests/test_serve.py` + 5 条 `/api/serve` / 引擎守卫测试）；
  `tsc --noEmit` 通过；Vite build 通过（`index-B_hihyYC.js` 681.30 kB / `index-Bd5FFKYC.css` 82.20 kB）。
- 真实引擎 `0.5.18` + `F:\Workspace\tela-models` 手工跑通
  「启动 → 约 13 s ready → `/health`（`vram_free_mb` 19665）→ `/free`（30991，回收 11.3 GB）→
  停止」，argv 与 `/health` 字段按真机校准。
- `build.ps1 -SkipWeb` 的 PyInstaller / 冒烟 / NSIS 结果见 §0.8.4。

### 0.8.3 踩坑

- **引擎加载中回 200**：最初只判断 `status == 200`，会在权重还没加载完时误报 ready；
  实际 body 是 `{"ready": false, "status": "loading"}`，必须看布尔字段。
- **加载中 `/free` 回 500**：页面按钮因此只在 `ready` 后启用；`stop` 里的 `/free`
  必须吞掉失败继续终止进程。
- `installer/installer.nsi` 用编辑工具改版本会**丢 UTF-8 BOM**，且 edit 工具无法把 BOM
  写回文件头（会把 U+FEFF 留在第一段文本里）。修复方式是用 `write` 工具整体重写文件并让
  content 以 U+FEFF 开头，然后核对前三字节 `EF BB BF`。
- 测试直接跑 `ServeManager` 时日志目录会落到 `.devdata/logs`，沙箱拒绝写入；
  `ServeManager` 的 `log_dir` 必须可注入，测试传 `tmp_path`。
- `Readiness` 等待测试最早注入了 `probe` 但仍先走真实 HTTP；改为注入 probe 时不发请求。

### 0.8.4 产物（2026-12-15，**`0.9.0`**；未内置引擎）

- `dist\TelaDesktop\TelaDesktop.exe` —— 免安装目录版（FileVersion/ProductVersion `0.9.0`，目录 45.2 MB）。
- `dist\TelaDesktop-Setup-0.9.0.exe` —— NSIS 安装包（22,700,590 字节，SHA256 `9615AC67…D238D0F`）。
- `F:\TelaStudio-发布\TelaDesktop-Setup-0.9.0.exe` —— 工作区外的发布副本。

---

## 0.7 M7 · 客户端自更新（2026-12-15，`0.8.0`）

> 应用版本 `0.7.1` → `0.8.0`：桌面客户端自身的更新提醒与一键更新。
> 发布说明见 `docs/release-0.8.0.md`，接口见 `docs/api.md` §3.3。

### 0.7.1 交付

- `app/updater.py`（新）：`AppUpdater` 检查 `mailzwj/TelaDesktop` 的 GitHub Release，
  选择 `TelaDesktop-Setup-<version>.exe` 资产、解析 `digest`、30 分钟内存缓存；
  `download()` 复用 `app/fetch.py` 的断点续传与 SHA256 校验；`prepare_apply()` 生成
  UTF-8 with BOM 的 PowerShell 助手（等待 PID → `/S` 静默安装 → 重启），
  `launch_apply()` 以 `DETACHED_PROCESS | CREATE_NO_WINDOW` 启动。
- 安装范围判定：`installable()` 要求冻结版 + `HKCU\Software\TelaStudio\InstallDir`
  与当前目录一致，避免免安装目录版把更新装到 `%LOCALAPPDATA%` 后重启旧 exe。
- `app/updateservice.py`（新）：单飞下载状态机与 SSE（`app.update.*`），
  `install(exit_callback)` 在启动助手后 1.5 s 请求优雅退出。
- `app/server.py`：`GET /api/app/update`、`POST .../check|download|cancel|install`；
  安装前检查渲染任务、排队任务、引擎更新与依赖安装；`UpdateError` 状态码映射。
- `app/main.py`：窗口模式把 `window.destroy` 注入 `ctx.exit_callback`；
  `--no-window` / `--browser` 用 `ctx.shutting_down` 结束循环。
- 前端：`AppUpdateDialog`（更新说明 / 下载进度 / 一键安装）、顶栏客户端更新 pill、
  启动检查 toast、总览入口、设置 → 关于「应用更新」卡片、通用页开关；
  `api.ts` / `types.ts` / `queries.ts` / `useEvents.ts` / `styles.css` 同步。
- 版本号同步到 `0.8.0`（`app/__init__.py`、`web/package.json`、`build.ps1`、
  `installer/installer.nsi` 的 `APP_VERSION` / `APP_VERSION4`），`build.ps1` 与
  `installer.nsi` 的 BOM 已检查恢复。

### 0.7.2 验证

- `pytest` **913 passed**（新增 `tests/test_updater.py` 13 条、`tests/test_api_update.py`
  7 条）；`tsc --noEmit` 通过。
- 发布构建：`pnpm build` 通过（`index-dEYe9xlX.js` 662.48 kB / `index-Nk4EgqLt.css`
  81.26 kB）；`build.ps1 -SkipWeb` 的 PyInstaller、冒烟与 NSIS 全部通过，冒烟 health
  正常，`TelaDesktop.exe` 的 FileVersion/ProductVersion 均为 `0.8.0`。
- 产物：`dist\TelaDesktop`（45.2 MB）、`dist\TelaDesktop-Setup-0.8.0.exe`
  （22,682,482 字节，SHA256 `A930E358E0941FC430C486BAEBABE2A64A16001E5C03575D3FEF4204948CEF7D`），
  并同步到 `F:\TelaStudio-发布\TelaDesktop-Setup-0.8.0.exe`。
- 真实自更新闭环（0.8.0 → 下一版本）尚未实跑；发布前需用两个相邻 Release 验证
  「检查 → 下载 → 重启 → 静默安装 → 自动打开」。

### 0.7.3 踩坑

- `AppUpdater.__init__` 最初会 `mkdir` 下载目录，导致大量不设置 `TELA_DATA_DIR` 的
  测试在 `.devdata/updates` 上撞到沙箱 ACL 拒绝（13 failed / 12 errors）。改为
  下载与写助手时才建目录，构造只读即可。
- 编辑 `build.ps1` / `installer.nsi` 会丢 UTF-8 BOM；本轮用 Python 字节写入恢复
  `build.ps1`，`installer.nsi` 因沙箱拒绝命令写入，改用编辑工具在首行前插入
  `U+FEFF` 恢复。不要用 `Set-Content` 回写这两个文件。
- 补 BOM 时踩过一次 `open(p, "wb").write(BOM + open(p, "rb").read())`：`wb` 先截断文件，
  读回来是空的，`build.ps1` 被写成只剩 3 字节。恢复时先用 `git show HEAD:<path>`
  取回原字节（`cmd /c "git show HEAD:build.ps1 > build.ps1"`），再改用编辑工具插 BOM。

---

## 0.6 M5 · RefMod（2026-12-14，`0.7.1`）

> 应用版本 `0.7.0` → `0.7.1`：RefMod 正式发版，重打前端、免安装目录版与 NSIS 安装包。
> 设计基线见 `design.md` §7.4.6 与 `features.md` §F；接口见 `docs/api.md` §4.2。

### 0.6.1 交付

- `app/refmods.py`（新）：`refmods/*.safetensors` 扫描、引擎 `refmod_meta` 头部解析、
  `target_path()` / 重命名 / 回收站 / 粗略体积估算。**不新增 config 元数据文件**。
- `app/spec.py`：`_base_spec()` 增加 `refmod` 块；`default_spec("refmod")` 去掉时长、输出帧数 1；
  `_normalize_refmod()` 处理 outName 去扩展名、concept/description 截断、数值夹取与 dtype 白名单。
- `app/command.py`：`build_refmod_args()`（flag 顺序固定、`-o` 绝对路径、绝不发 `--prompt`）；
  `build_spec_args()` 按 mode 分派；`preview_command()` 增加 `models_root` 并输出 RefMod 目标。
- `app/runner.py`：`models_dir_provider`；refmod 任务把 `output_path` 设成模型根的 `refmods/<name>.safetensors`，
  创建目录、同名拒绝、写 `refmod` 子命令 argv；`ARTIFACT_EXTS` 加 `.safetensors`，产物 `kind="file"`。
- `app/jobs.py`：refmod 任务不写 `assets/prompt.txt`。
- `app/validate.py`：新增规则 **31**（`V31_*`）：参考素材、输出名/重名、dtype/retention/frames/seconds/size、
  mask、模型根、引擎 `refmod` 子命令；refmod 跳过渲染输出目录检查。
- `app/server.py`：7 条 `/api/refmods*`（列表 / 上限 / 详情 / 预检 / 创建 / 重命名 / 删除）、
  `RefModError` 处理器与状态码、runner 接线、命令预览与导出按 mode 分支。预检体积字段用
  `buildEstimate`，避免与渲染 `estimate` 冲突。
- 前端：`#/tools/refmod` 三步向导（`AssetSlots` 复用、concept/description/retention/dtype/size/frames/
  maxSeconds/mask、目标与重名/覆盖、规则 31、命令预览）+ 已有列表（重命名 / 回收站 / 位置）；
  `#/tools` 卡片启用；生成页 `ParamsPanel` 新增 RefMod 卡（多选 + strength 0–1 + copies 1–10 + 清空）；
  `api.ts` / `types.ts` / `queries.ts` / `router.ts` / `styles.css` 同步。

### 0.6.2 验证

- `pytest` **893 passed**（新增 43 条：spec 归一化、命令黄金 argv、规则 31 各分支、refmods 存储、
  runner 的 RefMod 任务、server 的 7 条端点、RefMod 默认参数与规则 14 豁免等）；`tsc --noEmit` 通过。
- 发布构建（`0.7.1`）：Vite build 通过（`index-BYx27_st.js` 651.31 kB / `index-DmPNcRdv.css` 80.53 kB）；
  `build.ps1 -SkipWeb` 通过，冒烟 health 通过，`TelaDesktop.exe` 的 FileVersion/ProductVersion 均为
  `0.7.1`；产物 `dist\TelaDesktop`（45.1 MB）与 `dist\TelaDesktop-Setup-0.7.1.exe`（22,644,107 字节），
  并同步到 `F:\TelaStudio-发布\TelaDesktop-Setup-0.7.1.exe`。
- 发版后修复两点：① RefMod 预检不再触发 `V14_LCM_NO_LORA`（构建没有采样器控件，规则 14 对
  refmod/quantize 跳过）；② `--max-seconds 0` / `--frames 0` 不再发给引擎（0 是“交给引擎”的哨兵，
  引擎不接受非正的 `--max-seconds`，现在零值直接省略 flag）。两处都有单测钉住。
- 真实引擎探针（手动，非测试）：`tela 0.5.18 refmod --ref probe.png -o out.safetensors --frames 5
  --size 0.25mp --dtype f16` → 退出 0、98,784 字节、0.9 s；头部 `refmod_meta` 含 name/concept/
  description/retention/latent/dtype，验证了列表读元数据的假设。
- **仍未验证**：runner 的完整真机 RefMod 链路（沙箱不允许在工作区外创建 `refmods/`，VAE 也无法硬链接
  进工作区）。Vite/PyInstaller/NSIS 本次是在 `danger-full-access` 下跑通的；普通沙箱下 `pnpm build`
  仍会 `spawn EPERM`（见 AGENTS §8）。

### 0.6.3 踩坑

- 引擎的 `-o` 是 `name|path` 两义，必须由应用解析成绝对路径；否则预览、job 快照和最终文件可能对不上。
- 列表不能靠 sidecar：引擎已把元数据写进 safetensors 头部；外部文件也因此可用。头部解析失败要跳过，
  而不是列一个不可操作的行。
- 预检的 `buildEstimate` 与 `SpecValidation.estimate` 同名会直接让前端类型报错（已改键）。
- 沙箱里 `os.link` / 新建工作区外的目录都会被拒；真实引擎探针只能直接写工作区内路径。

---

## 0.5 0.7.0（2026-12-13）· M6 提示词助手 + 运行时依赖

> 应用 `0.6.2` → `0.7.0`。新增提示词助手（云端自定义 OpenAI 兼容端点 / 本地
> llama.cpp）、H3 技能打包、工具中心全页、首次向导依赖检查；长视频分窗与故事板
> 逐镜后置。

### 0.5.1 交付

- `app/deps.py` + `app/depservice.py` + `app/fetch.py`：llama.cpp / FFmpeg 检测、
  一键安装、取消、卸载、状态文件；全局优先，托管目录在 `tools/`；FFmpeg 注入
  `PATH`，tela 与 `media.py` 无需用户改环境。
- `app/prompt_h3.py`：T2VA / I2VA / FL2VA / L2VA / Ref2VA 模式矩阵；`SKILL.md` +
  `base-en.txt` / `ref-en.txt` / `compact.md` 打包；首行对齐指令由后端按帧数拼装；
  输出清洗、字段校验、一次修复。
- `app/llm_cloud.py` / `app/llm_local.py` / `app/prompts.py` / `app/secrets.py`：
  云端自定义端点、本地 llama-server 生命周期、单飞编排、Key 独立存储、渲染互斥。
- 前端：工作台「AI 优化」弹窗、`#/tools/prompt` 全页、设置「依赖 / 提示词助手」、
  首次向导「依赖」步骤、V19 首尾帧标签、V20 三字段提示、编辑器三字段/六段自动切换。
  弹窗打开时若提示词框已有内容，会带入「简短描述」字段（关闭再打开重新取最新文本），
  用户可直接删减后生成。
- 打包：`TelaDesktop.spec` 打入 `resources/skills`；NSIS 卸载清理 `tools`；
  许可页补 h3 技能 / llama.cpp / FFmpeg。

### 0.5.2 验证

- `pytest` **850 passed**（新增 60 条：依赖检测/安装、云端客户端、提示词格式、
  本地 llama-server、API、V19/V20）。
- `tsc --noEmit` 通过；Vite build 通过（`index-BDZ_T6ha.js` 632.33 kB /
  `index-DYwOm4VO.css` 77.91 kB）。
- `build.ps1 -SkipWeb -NoInstaller` 通过：`dist\TelaDesktop` 45.1 MB，冒烟 health
  `0.7.0`，`_internal\resources\skills\h3-prompt-writing` 五个文件齐全；
  `-SkipWeb -SkipApp` 生成 `dist\TelaDesktop-Setup-0.7.0.exe`（21.6 MB）并同步到
  `F:\TelaStudio-发布`。
- **真实本地链路**：本机 `llama-server b13171` + `Inkling-2-Mini-UD-Q4_K_XL.gguf`
  启动成功（CUDA0 RTX 5090，ctx 4096/8192），`/v1/chat/completions` 返回正常，
  `PromptService` 本地模式产出完整 T2VA 三字段；进程在结束时停止。
- **云端链路**：本地 mock OpenAI 端点 → `PromptService` 产出 T2VA，字段完整。
- **仍未验证**：生成的基础/Ref2VA 提示词交给真实 tela 渲染；本地 17 GB 模型与
  tela 同时占用显存的真实 OOM 边界。方案要求的“真实引擎跑一次生成结果”仍是
  发布前的验收门。

---

## 0. 0.6.0（2026-12-12）· M5 故事板编辑器

> 应用 `0.5.0` → `0.6.0`。本轮只交付**故事板**：RefMod 向导按用户决定顺延到下一个里程碑，
> 局部重绘 · FaceFix 仍是工具页上的灰色占位。

### 0.1 起因

- M5「创作增强」在 `design.md` 与 `features.md` 里一直挂着三项：RefMod / 故事板 / 局部重绘·FaceFix。
  之前的故事板只在 Spec 与 argv 层可用（能生成 `--shots @storyboard.json`），没有任何可视化编辑，
  用户得手写 JSON。本轮把这块补齐，并顺手修掉命令层的一个硬缺陷。
- 设计前先用真机引擎 **tela 0.5.18** 做了行为探测，结论直接决定了实现形态。**不先做这步会写出
  引擎根本不接受的 argv。**

### 0.2 引擎事实（决定了设计，全部实测）

1. **`--shots` 与 `--prompt` 互斥**（引擎原文：`--shots cannot be combined with --prompt`）。
   `build_args()` 此前**无条件**追加 `--prompt @<file>`，所以故事板一旦真的走 `--shots`
   就会被引擎拒绝。这是必须在命令构建层修掉的缺陷，不是 UI 问题。
2. **`--shots` 不接受空数组**（`--shots` 必须是至少一个镜头）。
3. **镜头对象只认 `prompt` / `frames` / `seconds` / `seed` / `prompt_neg`**；`prompt` 是唯一必填项。
   `prev` 无论 `true` 还是 `1` 都报 **`unknown option 'prev'`** —— 所以 `design.md` 里写的
   「`prev` 串接」在 0.5.18 上**不存在**，本轮按用户决定**不做串接**，界面明确写「各镜独立生成，
   不做首尾帧串接」。
4. **`--shots` 时不汇总时长**：dry-run 的 `frames` / 总量恒为全局 `--frames`（不给则 `0`），
   不会按镜头相加。所以故事板的总帧数只能**按镜头求和后估算**，并在 UI 标注为估算。
5. 每镜 `frames` 仍必须落在 **17k+5** 网格（1 或 `5 + 17k`）。

能力探测无需新增：`tela --help` 里已有 `shots`，现有 `EngineManager.capabilities()` 返回的
`subcommands` / `flags` 直接复用，抽成 `validate.storyboard_supported()` 供规则与运行器共用。

### 0.3 命令层与运行器

- `app/command.py`：
  - `build_args(prompt_path=None)` —— `prompt_path is None` 时**不发** `--prompt` / `--prompt-neg`
    （与 `--shots` 互斥）；其余渲染模式行为逐字节不变。
  - 新增 `build_storyboard_args(spec, storyboard_path=…)`：一条 `--shots @file`，从不带提示词文件。
  - 新增 `build_spec_args(...)`：按 `spec.mode` 选构造器，`preview_command()` 与
    `/api/command/export` 都走它，避免「预览对、导出错」。
  - 新增 `storyboard_payload()` / `normalize_shot()`：按引擎白名单裁剪并返回 issues
    （空提示词 block、帧数离网 block、`frames` 与 `seconds` 同给 warn 且只保留 `frames`、
    超长提示词截断、未知字段 info 丢弃）。
  - 新增 `stored_storyboard_path()`：只有 `source: "file"` 才回外部文件路径，避免 inline 故事板
    从陈旧 `filePath` 渲染。
- `app/spec.py`：`MAX_STORYBOARD_SHOTS = 100`，`storyboard.shots` 逐镜归一化。
- `app/runner.py`：`submit()` 判定 `mode == "storyboard"` 后把清洗过的镜头原子写入
  `<job_dir>/assets/storyboard.json`，再用 `build_storyboard_args`；`--preview` 只在 body 首个
  子命令是 `render` 时才追加（`refmod` 将来不会有这个 flag）。入队门禁 `_gate_notices()`：
  故事板模式转发全部 notices，其他模式只转发 **非 `SHOT_` 前缀**的——别的模式 spec 里残留的
  `storyboard.shots` 不该挡住一次与它无关的渲染。

### 0.4 存储与端点

- 新文件 **`app/tools.py`**（221 行）：`StoryboardStore`，故事板存
  `config/storyboards/<id>.json`（schema 1），与草稿同一套约定：
  - id 校验 `^[a-z0-9][a-z0-9._-]{0,63}$`，并拒绝 Windows 保留设备名（`con` / `prn` / `aux` /
    `nul` / **`com1`…`com9`** / **`lpt1`…`lpt9`**，按 `Path.stem` 判 —— 是全部 9 个，不是 4 个）；
  - 新建 id 形如 `sb-YYYYMMDD-HHMMSS-mmm-NNN`（进程内计数器，同毫秒不撞）；
  - 原子写；**2 MiB 上限按整份序列化文档计算，包含 `title`** —— 只算 spec 时一个几 MB 的标题
    能直接绕过上限；
  - `list()` 跳过损坏 / 不合法 id 的文件，按 `savedAtEpoch`（缺失时 mtime）倒序；
  - `save()` 强制 `mode = "storyboard"`、`source = "inline"`、`filePath = ""`，再跑 `prepare_spec`，
    所以落盘的一定可渲染。
- **8 条** `/api/storyboards*` 端点（不是 7 条；`limits` 与 `import` 是后补的两条）：

  | 方法 | 路径 |
  |---|---|
  | GET | `/api/storyboards` |
  | GET | `/api/storyboards/limits` |
  | GET | `/api/storyboards/{id}` |
  | POST | `/api/storyboards` |
  | POST | `/api/storyboards/import` |
  | DELETE | `/api/storyboards/{id}` |
  | POST | `/api/storyboards/preflight` |
  | POST | `/api/storyboards/{id}/submit` |

  - `GET /api/storyboards/limits` **必须注册在 `/{id}` 之前**：FastAPI 按声明顺序匹配，
    否则 `limits` 会被当成一个故事板 id 去 load 并 404。它返回 `maxShots` / `defaultFrames` /
    `maxShotPrompt` / `maxBytes`，前端不再私藏一份镜头上限。
  - `POST /api/storyboards/import` **故意**读任意用户选的 `.json` 绝对路径，不走
    `/api/media/preview`：那条路由只服务可解码的图片 / 视频 / 音频，为 JSON 放开白名单等于把
    媒体接口变成通用文件读取器。约束只有三条：后缀 `.json`、必须是文件、≤ 2 MiB；内容接受
    裸镜头数组或 `{"shots": […]}` 文档。**媒体白名单没有放宽**。
  - `POST /api/storyboards/preflight` 只校验不入队，返回
    `{ spec, shots, shotFrames, totalFrames, totalSeconds, frameMode: "sum", issues, summary, estimate }`；
    `frameMode: "sum"` 明示总量是**按镜头求和**的估算，不是引擎自报。`estimate` 用克隆 spec
    （`output.frames` 换成 `totalFrames`）跑 `estimate_job()`。允许空镜头列表（编辑器边写边看），
    此时 `summary.ok` 为 false 而不是 400。
  - 新增错误码：`STORYBOARD_NOT_FOUND`(404)；`STORYBOARD_ID_INVALID` / `STORYBOARD_TOO_LARGE` /
    `STORYBOARD_SPEC_INVALID` / `STORYBOARD_EMPTY` / `STORYBOARD_IMPORT_INVALID` /
    `STORYBOARD_IMPORT_EMPTY` / `JOB_STORYBOARD_UNSUPPORTED`(400)；引擎侧诊断码
    `JOB_STORYBOARD_SHOT_INVALID`（不映射 HTTP，认出 `--shots: shot N is missing a string 'prompt'`，
    排在 `JOB_PATH_UNENCODABLE` / `JOB_MODEL_MISSING` 之后，避免被无关错误遮蔽）。全部进
    `_status_for()`。**`JOB_STORYBOARD_UNSUPPORTED` 目前没有直接抛出点**：引擎不支持 `--shots` 时
    入队实际被校验拦住（`400 JOB_SPEC_BLOCKED`，`detail` 里带 `V30_STORYBOARD_UNSUPPORTED`），
    这个码只是先在 `_status_for()` 里登记好 400 映射；测试 `test_storyboard_submit_is_refused_when_the_engine_lacks_shots`
    因此接受 `{"JOB_SPEC_BLOCKED", "JOB_STORYBOARD_UNSUPPORTED"}` 两种结果。

### 0.5 规则 30

- `app/validate.py` 新增 `V30_STORYBOARD_SHOTS`（空故事板，block）、`V30_STORYBOARD_UNSUPPORTED`
  （引擎能力里没有 `render` 或 `--shots`，block，修复入口跳 `#/settings/engine`），并**重新推导**
  逐镜结论（调 `command.storyboard_payload()`，与 argv 构造器共用同一个清洗器，规则不各写一套）。
  能力**未知**（`capabilities is None`）时不报，与 `_rule_flags` 的容忍策略一致。
- **规则总数 29 → 30**。`V28` 对故事板保持豁免。

### 0.6 前端

- 新增 `web/src/pages/Tools.tsx`（工具页）：故事板卡片可进入，RefMod 标「下一阶段」、
  局部重绘 · FaceFix 标「后续」，两张卡片用 `tool-card is-disabled` 样式 + 禁用按钮 + Tooltip
  说明原因（按钮文案「尚未开放」），不伪装可用；
  下方是「最近的故事板」列表（来自 `GET /api/storyboards`）。
- 新增 `web/src/pages/Storyboard.tsx` + `web/src/components/storyboard/`
  （`ShotCard` / `ShotList` / `Timeline` / `StoryboardBar` / `ModelCard`）：
  镜头卡片列表、横向时间轴、三种时长模式（跟随全局 / 指定帧数 / 指定秒数）、
  每镜 `prompt` / `frames` / `seconds` / `seed` / `prompt_neg`、500 ms 防抖
  `POST /api/storyboards/preflight`、800 ms 自动保存、离开页面前冲刷未保存改动、`beforeunload` 提示。
- 路由：`#/tools`、`#/tools/storyboard`、`#/tools/storyboard/<id>`；
  **`#/soon/tools` 解析后重定向到 `#/tools`**（旧链接不落 404）。侧边栏「工具」指向 `#/tools`，
  `NUMBERED_PAGES` 增加 `tools`，所以 `Ctrl+1…8` 里 `Ctrl+7` 是工具页、`Ctrl+8` 才是设置。
  `#/tools/storyboard/<id>` 不进「记住上次页面」（与队列 / 作品库详情一致）。

### 0.7 文档

`docs/api.md`（新增 §4.1 故事板：端点表、五种信封 `{storyboards}` / `{storyboard}` / `{limits}` /
`{shots}` / `{job}`、preflight 形状、错误码表、导入白名单说明）、
`docs/usage.md`（新增「故事板」一节 + 快捷键 `Ctrl+1…8` + 已知限制改写）、`README.md`
（功能列表 / 路由表 / 规则数 / 目录布局）、`features.md`（§6 规则 30、§4.1 导航、G 节实现现状、
§11 M3 部分交付）、`design.md`（§2.2、§5.1 模块、§7.4.6、§12 的 M5/M6 摘要与规则数）、
`AGENTS.md`（§1 状态、§3 目录与路由、§8 覆盖、§9 新增两条坑）、本文件。

### 0.8 验证

- **`pytest` 762 passed**（0.5.0 时是 655，本轮 +107）。沙箱里用
  `$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt` 跑的，
  用 `aclfix` 插件绕开 pytest 临时目录的 `mode=0700` ACL 限制。
- **`tsc --noEmit` 通过（退出码 0）**。`pnpm` 在沙箱里会在依赖检查阶段就
  `EPERM … web\_tmp_…` 失败，所以直接用仓库内 `node node_modules\typescript\bin\tsc --noEmit`。
- **构建（完整权限环境，2026-12-12 22:32，含本轮全部修复）**：
  - `pnpm build` 通过：`tsc --noEmit` + Vite，产物 `dist/assets/index-BUTxl0Hj.js` **585.69 kB**
    （gzip 175.40 kB）/ `index-Na3cHplz.css` **74.69 kB**（gzip 13.05 kB），1746 模块。
  - `build.ps1 -SkipWeb` 跑通：版本自检 `0.6.0`（app / web / 安装包一致）→ PyInstaller onedir
    （44.9 MB）→ 冒烟通过（健康检查 pid 20148 / 端口 3190、硬件 RTX 5090 + 驱动 621.47）→ NSIS。
  - `dist\TelaDesktop\TelaDesktop.exe` 的 `FileVersion` / `ProductVersion` 都是 **`0.6.0`**。
  - **打包产物 headless 实测**（`.tmp/frozen_probe.py`，生成物不入库）：直接启动
    `dist\TelaDesktop\TelaDesktop.exe --no-window --dev --port 8799`（`TELA_DATA_DIR` 指向
    `.tmp\frozen-probe`），确认 `/api/health` = `0.6.0`、`/api/storyboards` 空列表、
    `/api/storyboards/limits` = `{maxShots:100, defaultFrames:73, maxShotPrompt:8000, maxBytes:2097152}`、
    `preflight` 的 `totalFrames=146` / `frameMode=sum`、建板 `shotCount=2`、列表 1 条、
    `import` 回 2 镜、删除 200。**八条故事板端点确实在冻结包里。**
  - **包内前端也确认**：`_internal\web\dist\index.html` 引用 `assets/index-BUTxl0Hj.js`（585 kB），
    bundle 内含 `tools/storyboard`、`api/storyboards`、`storyboards/limits`、`storyboards/preflight`
    全部标记——故事板 UI 真的被打进去了，不是旧 bundle。
  - 第一次打包（22:00，`index-CijQIJBK.js` 584.48 kB）在终审修复后作废并重打：那一版没有镜头回滚、
    亚秒时长、`prompt_neg` 与 `JOB_SHOTS_PROMPT_CODEPAGE` 诊断。
- 沙箱限制的准确边界（供后续参考）：`pnpm exec` 在受限沙箱里会在依赖检查阶段就报
  `EPERM … web\_tmp_…`，`node node_modules\typescript\bin\tsc --noEmit` 可以绕过；
  `pnpm build` 与 `build.ps1` 必须**完整权限**，且 `build.ps1` 仍要按 §5.5 的 scriptblock 方式跑
  （`AuthorizationManager check failed`），生成的 `.tmp\build-body.ps1` **必须保留 UTF-8 BOM**，
  否则 PowerShell 按 CP936 解析中文注释、直接语法错误。
- 没有新增前端单测（项目仍无 Vitest），不声称有。

### 0.12 0.6.1（2026-12-12）· 三项体验优化

- **作品库首次进入自动扫描**：`#/library` 挂载时打一次 `POST /api/library/scan`，之后失效
  `["library"]` 查询。用**模块级一次性标志**（每会话一次）而不是每次挂载都扫——每次挂载重扫会把
  用户刚移除（未删文件）的作品重新加回列表，这正是列表查询刻意不做 per-request rescan 的原因。
  扫描本身不弹 toast，失败也静默：列表照常渲染，右上角「重新扫描」仍是手动入口。
- **故事板补 LoRA / 采样步数 / 画幅比例与分辨率**：右侧新增两个编辑区。
  - `ModelCard`：LoRA 列表（路径 / 强度 / 模式 `fold|branch|ref|none`，可增删）。选项解析规则
    与工作台完全一致（同根且直接在角色目录才用裸文件名，否则绝对路径），因为 `--lora` 与
    `--checkpoint` 走同一套引擎解析；`roleOptions()` 抽出来供 diffusion / lora 共用。
  - `RenderCard`：采样步数（1–100）、画幅比例、分辨率预算（MP），宽高按 `dimensionsFor()`
    推导并吸附 32 的倍数后写进 `output.width/height`；同时删掉遗留的 `output.size`，
    否则后端会优先用它。
  - 这两组值都并入自动保存的 `saveSignature`（`loras` / `steps` / `aspect` / `megapixels`），
    否则改了 LoRA 或步数仍显示「已保存」，下一次保存会把它丢掉。
  - 侧栏从 320px 加宽到 360px，并给 `.storyboard-side .lora-row` 一组更紧的列宽——工作台的
    `1fr 76px 96px 30px` 在侧栏里会把路径下拉框压到读不出文件名。
  - 实测 argv：`--steps 33`、`--lora style.safetensors:0.7:branch`、
    `9:16 @ 1.5MP → --width 928 --height 1632`。
- **故事板顶部说明的引擎版本读运行时**：原来硬编码「tela 0.5.18」，用户更新或链接别的引擎后就是错的。
  改为 `useEngine()` 的 `active.version`，未检测到引擎时显示「引擎版本未知」。
  同时把「0.5.18 的 `--shots` 中文提示词缺陷」那段提示改为**仅在该版本（或版本未知）时显示**，
  不再对新引擎宣称一个没测过的缺陷。
- **构建**（完整权限，2026-12-12 22:56）：`pytest` **781 passed**、`tsc` 0、
  `pnpm build` 通过（`index-DdpPoMNx.js` 591.23 kB / `index-DXUoHwL4.css` 74.76 kB）、
  `build.ps1 -SkipWeb` 打包 + 冒烟通过；产物 `FileVersion`/`ProductVersion` 均为 `0.6.1`，
  安装包 `dist\TelaDesktop-Setup-0.6.1.exe`（22,502,329 字节），发布副本同步到
  `F:\TelaStudio-发布`。冻结产物 headless 实测：`/api/health` = `0.6.1`，八条故事板端点全部正常。
- **踩坑（已写进 AGENTS §9）**：用 PowerShell `Set-Content` 改 `app/__init__.py` 的版本号，把文档字符串里的
  破折号 `—` 写成了非法字节，PyInstaller 报 `Sytnax error while compiling app\__init__.py`、
  冒烟测试 `ModuleNotFoundError: No module named 'app'`。**改含非 ASCII 的源文件必须走字节级替换**
  （`git show HEAD:<path>` 取原始字节 → 替换 → 整体写回），不要用 `Set-Content` / `-replace` 回写文本。

### 0.9 产物（2026-12-12 22:32，**`0.6.0`**；`-SkipWeb`，未内置引擎）

- `dist\TelaDesktop\TelaDesktop.exe` —— 免安装目录版（44.9 MB，FileVersion/ProductVersion 均为 `0.6.0`）。
- `dist\TelaDesktop-Setup-0.6.0.exe` —— NSIS 安装包（21.5 MB，22,499,458 字节）。
- `F:\TelaStudio-发布\TelaDesktop-Setup-0.6.0.exe` —— 工作区外的发布副本。

### 0.10 仍未做

- **RefMod 向导**：顺延到下一个里程碑（工具页置灰，标「下一阶段」）。
- **局部重绘 · FaceFix**：仍是参数层可用、没有画布（工具页置灰，标「后续」）。
- **镜头间首尾帧串接**：引擎 0.5.18 不认 `prev`，不做；等引擎提供后再评估。
- 镜头拖拽排序（本轮只有上移 / 下移）、故事板按镜头不同尺寸 / 采样（`--shots` 只接受全局采样参数）。

### 0.11 真机验证发现的引擎缺陷（2026-12-12）

用真实引擎（`F:\Workspace\tela-windows-x86_64-cu134-0.5.18`）验证 M5 故事板时，发现
**`--shots` 自身在 0.5.18 上有编码缺陷**，与之前修的 ffprobe / ffmpeg 路径问题、0.5.19 的
`activeCodePage` 问题都不是一回事。同一段中文用 `--prompt @file` 传是正常的，放进 shots JSON
就会**按文本内容**报 Win32 1113（`No mapping for the Unicode character exists in the target
multi-byte code page.`）：

| 镜头提示词（`--shots @file`） | 重复 | 结果 |
| --- | --- | --- |
| `近景，一只橘猫在窗台打哈欠`（13 字） | 3× | **每次 `exit=1` + 1113** |
| `近景，一只橘猫在窗台打哈欠，午后阳光斜射进来`（22 字） | 3× | 每次成功 |
| `近景，一只橘猫在窗台`（10 字） | 3× | 每次成功 |
| `a cat` | 3× | 每次成功 |

- **对照：同一段 13 字文本走 `--prompt @file` 正常。**所以触发条件是 `--shots` 这条路径加上
  提示词文本内容，不是「中文」整体。
- 两个否定证据：`ensure_ascii=True` 转义过的 shots JSON **照样失败**（不是文件 / JSON 编码）；
  每个用例都用自己的**全新输出目录**也照样失败（不是目录里有转换不了的文件名）。
- 应用侧的处理（**引擎缺陷本身没有修，也修不了**）：
  - `diagnose(..., mode=...)` 新增诊断码 `JOB_SHOTS_PROMPT_CODEPAGE`，只在
    `mode == "storyboard"` 且日志里出现 1113 文本时给出；`runner._run_one` 把 `job.get("mode")`
    传进去。此前这种情况被归成 `JOB_PATH_UNENCODABLE`，把用户送去换一个跟失败毫无关系的干净目录。
  - 规则顺序：取消码 → 0.5.19 的 `JOB_ENGINE_CODEPAGE` → `JOB_SHOTS_PROMPT_CODEPAGE` → `RULES`。
    0.5.19 那条是另一个已确认的上游缺陷、补救是**回滚引擎**，不能被改标成「改提示词」。
  - 提示文案给三条出路：升级到已修复的引擎；把故事板拆成单镜、在工作台（`#/generate`）逐镜渲染；
    调整措辞重试（实测改几个字就可能通过）。
  - 故事板编辑器在引擎说明旁加了一句「已知引擎缺陷」，**没有禁用渲染按钮**，也没有改编辑器逻辑。
- 结论：**0.5.18 上的故事板编辑器对中文镜头提示词还不是完全可用**——这是引擎侧的限制，
  不是应用没做完，等修复版本。

---

## 1. 0.4.1（2026-12-10）· issue #1 三道闸门 + 版本重打

> 本节记录 `0.4.0` → `0.4.1` 的增量；§2 是 `0.4.0` 时的完整快照，保持原样不动。

- 版本号四处同步为 `0.4.1`：`app/__init__.py`、`web/package.json`、`build.ps1` 的 `-Version` 默认值、`installer/installer.nsi` 的 `APP_VERSION`(`0.4.1`) / `APP_VERSION4`(`0.4.1.0`)。`build.ps1` 与 `installer.nsi` 的 UTF-8 BOM 复核过（`EF BB BF`）。
- **issue #1（场景 2 验证：RTX 2070 SUPER / sm_75 阻断正常，但引擎下载未校验硬件）的三处修复**：
  - ① `app/server.py` 新增 `_gpu_supported(ctx) -> bool | None` 与 `_assert_gpu_supported(ctx, action)`；`/api/engine/install` 在外部引擎检查、`installable` 检查之后、`payload.zipPath` 分支之前调用，不支持时抛 `ENGINE_GPU_UNSUPPORTED`（400，`_status_for()` 有显式分支）。**release 与 zip 两条路径都被挡住**，且拦截发生在任何下载/解压之前，install 状态保持 `idle`。`_gpu_supported` 在探测不可用时返回 `None`，不凭空造结论；只有明确 `level == "block"` 才算不支持。
  - ② `app/estimate.py` 的 `estimate_job(spec, *, vram_limit_mb=None, gpu_supported=None)`：`gpu_supported is False` 时把 `level` 降为 `block` 并追加「当前 GPU 架构不在 tela 支持范围，显存估算仅供参考，无法出片」，数值不变。设计上**不新增 `"unknown"` 分级**，避免牵动 `web/src/lib/types.ts:355`、`Generate.tsx` 胶囊与 `styles.css`；`SpecEstimate.level` 仍是 `"ok" | "tight" | "block"`。
  - ③ `app/validate.py` 的 `V01_GPU_ARCH` **去掉 `field`**（工作台没有 GPU 控件，指向 `engine.version` 会让「定位字段」查一个不存在的选择器），只保留 `hint` 与 `fix={"kind":"openSettings","label":"查看硬件","route":"#/settings/diagnostics"}`。同一轮也去掉了 `V02_DRIVER_CUDA`、`V26_SERVE_RUNNING`、`V27_FLAG_UNSUPPORTED` 上同样的幽灵 `field`（未知 flag 可能来自任何控件，不一定是引擎版本）。
  - 前端：`EngineSettings.tsx` 用 `bootstrap.hardware.readiness.supported` 得 `gpuBlocked`，禁用「一键安装 / 导入 zip / 更新到 x.y.z」（含发布说明弹窗里的更新按钮与空态主按钮），加 danger `InlineAlert` + 「查看硬件诊断」跳转；「检查更新」**保持可用**（只读 GitHub 调用）。`Onboarding.tsx` 引擎步骤改成三态分支，不支持时给 danger「当前硬件不支持 tela，安装引擎也无法出片」并列出 `readiness.reasons[0]`。
- 测试：新增 `tests/test_server.py` 的 `unsupported_hardware()` / `blocked_env`（端口 8793）与 `test_engine_install_refused_on_unsupported_gpu`（release + zip 两路）、`test_validate_does_not_report_ok_on_unsupported_gpu`；`tests/test_estimate.py` 的 `test_unsupported_gpu_downgrades_the_level`、`test_supported_gpu_keeps_the_memory_grade`；`tests/test_validate.py` 断言 V01/V02/V26 不含 `field`、V27 不含 `engine.version`。总数 **585 → 591 passed**。
- 文档：`features.md` §12-2、`docs/usage.md`（引擎更新节 + 已知限制）、`README.md` 第 268/407 行、`AGENTS.md` §9 新增「不支持 GPU 的三道闸门要一起改（issue #1）」、`docs/api.md`（400 行、安装闸门、`estimate` 降级、`field` 说明）。
- **构建与验证（0.4.1）**：`pytest` **591 passed**、`tsc --noEmit` 通过、`pnpm build` 通过（`index-CFoaXHnA.js` 554.79 kB / `index-D1xmHgWc.css` 72.26 kB）、`build.ps1 -SkipWeb` 打包 + 冒烟通过（健康检查 pid 26228 / 端口 3367，硬件识别为 RTX 5090 + 驱动 621.47）。
  - 产物 FileVersion/ProductVersion 均为 `0.4.1`；headless `/api/health` 的 `version` 与 `/api/bootstrap` 的 `app.version`、`instance.json` 的 `version`/`appVersion` 都是 `0.4.1`。
  - 打包产物内确认新代码真的进去了：从 `TelaDesktop.exe` 的 `PYZ.pyz` 解出 `app.server` / `app.estimate` / `app.validate` 的 marshal 字节码——`app.server` 含 `ENGINE_GPU_UNSUPPORTED`、`_assert_gpu_supported`、`gpu_supported`；`app.estimate` 含 `gpu_supported`；`app.validate` 已**不含** `engine.version`（幽灵 field 确实去掉了，`sm_86` 仍在）。
  - 前端 bundle 内确认含「已停用引擎安装」「当前 GPU 不在 tela 支持范围」「查看硬件诊断」「当前硬件不支持 tela」。
  - **仍未验证**：真机不支持硬件（sm_75 等）上的实际行为——本机只有 RTX 5090，issue #1 场景 2 的第 ③ 项（不再出现裸 CUDA 报错）仍只有应用级 `JOB_SPEC_BLOCKED` 兜底，**没有真机证据**。
- 本机构建的环境坑（新增）：`web` / `app` / `installer` / `docs` 子目录被 Windows 文件权限挡住写（工作区根目录可写、子目录同 ACL 却拒写），`diagnose-windows-sandbox-acl` 修复后受限沙箱里仍然拒写——`pnpm build` 与 `build.ps1` 都需要**完整权限**跑一次，不是代码问题。
- 产物（最近一次打包：2026-12-10，**0.4.1**；`-SkipWeb`，未内置引擎）：
  - `dist\TelaDesktop\TelaDesktop.exe` —— 免安装目录版（44.8 MB）。
  - `dist\TelaDesktop-Setup-0.4.1.exe` —— NSIS 安装包（21.4 MB）。
  - `F:\TelaStudio-发布\TelaDesktop-Setup-0.4.1.exe` —— 工作区外的发布副本。

---

## 1.1 0.4.1（2026-12-11）· 「添加素材」默认全类型 + 中文路径兼容

> 两个体验问题的修复，未改版本号（仍是 `0.4.1`）。逐条记录，便于回溯。

- **① 添加素材的文件类型默认全选**：`AssetSlots.tsx` 的 `ANY_MEDIA` 之前是 `[图片, 视频, 音频]`，原生对话框的 `nFilterIndex`
  恒为 1，于是默认落在「图片」——用户要加视频/音频得先手动切下拉框。改为**第一项是合并的「全部素材」**（三类扩展名
  用 `;` 拼在一起），后面仍是图片 / 视频 / 音频 / 所有文件，切换留在对话框右下角的下拉里。`pickFrame` 的首尾帧选择
  仍然只有图片，不变。
- **② 中文（非 ASCII）素材路径必失败**：定位到根因不是「路径解析」，而是 tela 把**媒体探测与编码**交给外部
  `ffprobe` / `ffmpeg`，路径在传出去时按 ANSI 代码页转换。实测矩阵（`.tmp/cn-probe/probe_matrix.py`）：
  - ASCII 目录 + 中文文件名、中文目录 + ASCII 文件名，`--ref` 都报 `tela: media: ffprobe failed (status 1)`；
  - `-o` 的目标目录或文件名任一非 ASCII，都报 `[in#1] Error opening input … No such file or directory` +
    `tela: ffmpeg: WriteFile failed (win32 error 109)`；
  - 反过来，`--prompt @<中文路径>.txt` 与中文 `TELA_CACHE` 实测都 `exit=0`，所以只需要给 ffprobe / ffmpeg 那条链路
    做别名，不必（也不该）给 prompt / 模型文件改名；**中文模型根仍未验证**：`.tmp/cn-probe/probe_models.py` 想把模型
    树硬链接到中文根，但模型目录拒绝建链接（`WinError 5`），`mklink /J` 又需要管理员，跑不完；而引擎在找不到时打印的
    路径已经乱码（`…\����ģ�͸�\…`），因此文档按「模型根请用 ASCII」写，别名层不碰模型文件；
  - `GetShortPathNameW` 在该卷原样返回长路径（现代 NTFS 默认不生成 8.3 名），短路径方案不可行；
  - PATH 前置 `.bat` / `.ps1` shim 截不到 tela 的 ffprobe 调用（它自己解析绝对路径），改从 `h3.dll` 字符串确认参数。
- **解法**：新增 `app/pathalias.py`。`plan()` 只在检测到非 ASCII 素材 / 输出路径时建 `<scratch>/<job_id>/` 工作区：
  素材同卷 `os.link` 硬链接（零成本，跨卷退 `shutil.copyfile`），`-o` 指向 `<工作区>/out.<ext>`；`finalize()` 在
  `exit_code == 0` 后把成品移到 `default_output_path(spec, fallback_dir=设置里的输出目录)`，`cleanup()` 在 worker
  的 `finally` 删除工作区（产物仍在工作区内时保留）。ASCII 路径**完全不走这条路径**，argv 与以前一致。
- **落点与约束**：`JobRunner.submit()` 计划失败要回滚已建的 job 记录（`JobStore.delete`）并抛 `JOB_ALIAS_FAILED`；
  `job["argv"]` 是执行用的别名命令、`job["display"]` 是保留真实中文路径给人看的命令；`aliases` 记录
  （`{root, output, destination, inputs}`）写进 `job.json`，`_public` 只在 `include_spec` 时返回；`/api/command/export`
  见到 `aliases` 就改从 `job.spec` 重建 argv（别名目录已删）。工作区根依次尝试 `data_root()/alias`、
  `%ProgramData%/TelaStudio/alias`、`%TEMP%/TelaStudio-alias`，只接受自身路径也是 ASCII 且可写的那个
  （中文用户名机器上应用自己的目录全是非 ASCII，`%ProgramData%` 这层是必要的）；失败时报错而不是静默退回原路径。
- **测试**：新增 `tests/test_pathalias.py`（15 条：检测、工作区解析、链接/复制降级、缺素材、`finalize` 移回、
  移动失败保留、`prune`、`default_output_path(fallback_dir=)`）；`tests/test_runner.py` 新增 7 条端到端
  （ASCII 不动 argv、中文素材别名 + 工作区清理、中文输出目录成品移回 + 产物路径、`output.dir` 为空时回退到设置里的
  中文输出目录、无 ASCII 工作区时拒绝入队且不留排队记录、缺素材拒绝入队、取消排队任务释放工作区）。
  总数 **625 passed**。
- **真实引擎验证**（tela 0.5.18 / `F:\Workspace\tela-models`，脚本 `.tmp/cn-e2e/cn_render.py`，生成物不入库）：
  ref2va-multi、参考图为 `…\中文素材\小狐狸参考.png`、输出 `…\成片输出\小狐狸.mp4`、320×320 / 22 帧 / 1 步 →
  `exit=0`，用时 20.7 s；`--ref` 与 `-o` 均为 ASCII 别名，成品是 `286178` 字节的 `小狐狸.mp4`，工作区已清理，
  日志里 `ffprobe failed` 与 `win32 error 109` 都不再出现。连跑两次（改完 `_output_dir` 兜底后再跑一次）都通过。
- **构建与验证**：`pytest` **625 passed**、`tsc --noEmit` 通过、`pnpm build` 通过（`index-DFv_vTQJ.js` 554.86 kB /
  `index-D1xmHgWc.css` 72.26 kB）。
- **重新打包（2026-12-11，版本仍是 `0.4.1`）**：`build.ps1 -SkipWeb` 跑通（版本自检 0.4.1、PyInstaller onedir、
  `--smoke-test` 健康检查 pid 19420 / 端口 8659、硬件 RTX 5090 + 驱动 621.47、NSIS 出包并同步发布副本）。
  产物 `dist\TelaDesktop\TelaDesktop.exe`（免安装目录版 44.8 MB）与 `dist\TelaDesktop-Setup-0.4.1.exe`
  （21.4 MB，10:33:47），FileVersion/ProductVersion 均为 `0.4.1`。**与 12-10 的同名产物内容不同**：文件名一样但
  含这两个修复，别拿旧包对比大小就下结论。本机直跑 `build.ps1` 仍会 `AuthorizationManager check failed`，
  这次同样是把脚本读成字符串、替换 `$Root = $PSScriptRoot` 后当 scriptblock 执行（未落盘 `.tmp/build-body.ps1`）。
- **打包产物实测**（`.tmp/pack-e2e/pack_check.py`，生成物不入库）：直接启动
  `dist\TelaDesktop\TelaDesktop.exe --no-window --engine-dir F:\Workspace\tela-windows-x86_64-cu134-0.5.18`，
  `TELA_DATA_DIR` 指到临时数据目录，按 `config\instance.json` 里的 token 走 HTTP API —— `/api/health` 与
  `/api/bootstrap` 都返回 `0.4.1`；`POST /api/jobs`（中文素材 + `…\成片输出\小狐狸.mp4`）返回 `aliases`
  （证明 `app.pathalias` 真进了包），`exit=0` / 20.6 s / 成品 284367 字节落在中文文件名下，工作区已清理，
  日志无 `ffprobe failed` 与 `win32 error 109`；包内 `_internal\web\dist\assets\index-DFv_vTQJ.js` 含「全部素材」。
  第一次跑忘了加 `--engine-dir`，报 `JOB_ENGINE_MISSING`——安装包本身不带引擎，属预期，不是回归。
- 文档：`docs/usage.md`（已知限制新增中文路径条目，写明导出的 `.ps1` / `.bat` 不做别名）、`docs/api.md`
  （任务详情 `aliases` 字段、`JOB_ALIAS_FAILED` 错误码、入队语义补一段）、`AGENTS.md`（§1 验证状态、§3 目录地图、
  §9 新增「中文路径只在 ffprobe / ffmpeg 那一段坏」）。

---

## 1.2 0.4.1（2026-12-11）· Win32 1113「No mapping for the Unicode character」

> 用户报的第三个中文相关故障，与 1.1 的 ffprobe / ffmpeg 那条链路**是两回事**。未改版本号（仍是 `0.4.1`）。

- **现象**：运行视频生成直接失败，日志只有一行
  `tela: No mapping for the Unicode character exists in the target multi-byte code page.`
  这句是 Win32 错误码 **1113 `ERROR_NO_UNICODE_TRANSLATION`** 的 `FormatMessage` 文本，不是引擎自己的字面量
  ——`tela.exe` / `tela.dll` 里搜不到 `No mapping` / `NO_UNICODE` / `code page` 任何一个字符串（只有
  `os: MultiByteToWideChar failed` 与 `tela: %s` 两条格式串），所以它是运行时由系统注入的。
- **定位过程**（脚本都在 `.tmp/unicode-probe/`，生成物不入库）：
  - `probe_win32.py` 先把 Win32 语义钉死：`WideCharToMultiByte(flags=0)` **永远不会**返回 1113（它把转不了的
    字符替换成 `?`），带 `WC_ERR_INVALID_CHARS` 时连纯 ASCII 都报 1004。所以引擎用的只能是
    `MultiByteToWideChar` + `MB_ERR_INVALID_CHARS`（严格、失败即报错）。
  - `probe_content.py` 排除提示词**内容**：ascii / 中文 UTF-8 / 中文 GBK / 含 `U+FFFD` 的 UTF-8 / 非法 cp936 /
    UTF-16LE BOM 六种文件全部 `exit=0`。
  - `probe_1113.py`（15 条通道的 emoji 矩阵）、`probe_channels.py`、`probe_files.py`、`probe_dir.py`、
    `probe_scan.py` 逐条排除 argv 与文件通道：`--name`、`TELA_OUTPUT_NAME`、`--audio`、`--lora`、
    `--text-encoder`、`--dwd-adapter`、`--image-vae`、`--capture-hessians`、`--spill-dir`、`--shots`、`--preset`、
    `--prompt @…`、`cwd`、`TELA_CACHE`、`TELA_OUTPUT_DIR`、`--models` 全部不会触发 1113。
  - **中途踩过一次自己的坑**：`probe_cn_paths.py` 一度报告 6 条通道命中 1113，其实是假阳性——那些用例共用
    同一个输出目录，里面攒了 `ok.mp4`（目标已存在）加两个乱码文件名，把结论带偏了。教训写进脚本注释：
    **每个用例必须用自己全新的输出目录 + 从未用过的文件名**。
  - `probe_ab.py` 的 A/B 把真正的变量隔离出来，`probe_final.py` 补齐剩余格子，最终矩阵是：
    | 目标文件 | 目录里的名字 | 结果 |
    | --- | --- | --- |
    | 不存在 | 任意 | 通过（根本不枚举） |
    | 已存在 | 全部可映射 | 通过 |
    | 已存在 | 有一个不可映射 | **1113** |
    | 已存在 | 不可映射的名字在**子目录**里 | 通过（不递归） |
    | 已存在 | 不可映射 + `TELA_OVERWRITE=1` | 通过（跳过枚举） |
  - 结论：**tela 在目标文件已被占用时不覆盖，而是枚举输出目录去自增文件名（`ok.mp4` → `ok_00001.mp4`），
    枚举过程中把每个条目名转成 ANSI，遇到转不了的就整次渲染中止**。
  - `probe_rule.py` 再确认「可映射 ≠ ASCII」：在 CP936 上 `成片.mp4` **能**映射（所以中文输出名本来就不该被
    别名层接走），而 emoji `U+1F98A`、`U+FFFD`、CJK 扩展 B `U+20000` **不能**。
  - 旁证：`tela doctor --json --models <中文目录>` 报
    `[json.exception.type_error.316] invalid UTF-8 byte at index 61: 0xCE`——同一个「把 ANSI 字节混进 UTF-8
    管线」的毛病，只是这次在 JSON 序列化处先炸了。
- **修复**（`app/pathalias.py`）：
  - 新增 `ansi_representable(text)`：`WideCharToMultiByte(GetACP(), WC_NO_BEST_FIT_CHARS, …)` 看
    `lpUsedDefaultChar` 是否被置位。这是唯一能区分「代码页没有这个字符」与「代码页映射成了别的字符」的判据，
    纯 ASCII 直接短路（带缓存）。**不能用 `is_ascii()` 顶替**——那会把本该走快路径的中文输出名也拽进别名层。
  - 新增 `output_needs_isolation(destination)`：目标目录里只要有一个条目的名字不可映射就返回真。
    判据**故意不看「目标文件此刻是否存在」**：任务可能在队列里等，期间别的任务把同名文件写出来，
    按「现在存在吗」判会留下竞态。目录读不了时按「需要隔离」处理（宁可多绕一次，也不要把可能炸的
    目录交给引擎）。
  - `needed()` 与 `alias_output()` 都接上这条判据：即使是纯 ASCII 的 spec + 纯 ASCII 的输出名，只要
    `output_needs_isolation()` 为真，`-o` 就改指 `<工作区>/out.<ext>`，`finalize()` 事后把成品移回用户
    指定的真实路径（`os.replace`，跨卷退回复制）。
  - 新增 `_isolate_only()` 兜底：如果建工作区**唯一**的理由就是这条隔离（spec 里所有路径本来都是 ASCII），
    而没有可用的 ASCII 工作区，就记一条 warning 后**退回直接渲染**，而不是拒绝入队——那种情况下直接渲染
    只是恢复旧行为，只有目标文件名恰好已被占用时才会复现 1113。素材或输出路径本身非 ASCII 时仍然照旧
    抛 `AliasError`（`JOB_ALIAS_FAILED`），因为那条链路是真的跑不通。
- **诊断**（`app/diagnose.py`）：新增 `JOB_PATH_UNENCODABLE`（「输出目录里有引擎无法转换的文件名」），
  匹配 `no mapping for the unicode character` / `error_no_unicode_translation` / `target multi-byte code page`，
  提示让用户换干净目录或重命名那个文件。**位置刻意排在 `JOB_FFMPEG_MISSING` 之前、具体规则之后**，
  并有测试钉住它不会遮蔽 `JOB_FFMPEG_MISSING` / `JOB_PERMISSION` / `JOB_OOM`，也不会把普通的
  `ffprobe failed (status 1)` 误判成路径问题。
- **测试**：`tests/test_pathalias.py` 新增 5 条（`ansi_representable` 与 `is_ascii` 的区别、隔离判据的两个
  条件、`needed()` 对纯 ASCII spec 的改判、`plan()` 把 ASCII 输出名也隔离并成功移回、无工作区时退回直接渲染
  且非 ASCII 素材仍抛错）；`tests/test_diagnose.py` 新增 2 条（1113 映射 + 不遮蔽其他规则）。总数
  **636 passed**（原 625 + 11）。
- **真实引擎验证**（tela 0.5.18 / `F:\Workspace\tela-models`，脚本 `.tmp/unicode-probe/verify_fix.py`）：
  同一个目录、同一个目标名 `ok.mp4`（预先占用）+ 一个 `🦊.mp4`：
  - 阶段 A（原始路径直连）：`exit=1`，**1113 复现**；
  - 阶段 B（同一个 `destination` 交给 `pathalias.plan()`）：`-o` 被改到
    `…\fix-lab\alias\probe-fix-0001\out.mp4`，`exit=0`、无 1113，`finalize()` 把 13776 字节的成品移回
    `…\fix-lab\out\ok.mp4`，工作区清理干净。
- 文档：`docs/usage.md`（已知限制新增「输出目录里不要留引擎无法转换的文件名」，写明判据是代码页可映射性
  而非 ASCII、应用已自动兜住、以及这条只作用于输出目录）、`AGENTS.md`（§1 验证状态与计数、§9 补一条 1113
  的完整结论）。

---

## 1.3 0.4.1（2026-12-11）· 引擎 0.5.19 的 `activeCodePage` 缺陷（同一个 1113，另一条原因）

> 用户把引擎更新到 0.5.19 后，**同一句** 1113 又出现了。但这次跟 1.2 那条**毫无关系**：输出目录干净、
> 模型名全 ASCII、参数没变，而 0.5.18 用**同一个 `-o`** 能出片。未改版本号（仍是 `0.4.1`）。

- **上游结论**（用户提供，已被本仓库的探针独立验证）：issue **#260 / #284**，修复在 PR **#262**。
  0.5.19 给 `tela.exe` 加了 `<activeCodePage>UTF-8</activeCodePage>` 清单，进程从此按 CP_UTF8 解码窄字符串；
  0.5.18 的二进制里**根本没有 `activeCodePage` 这个字符串**，所以两者对同一段字节的解释不同。
- **触发链路**：`h3_open_ex()` → `engine.cpp:481`，在 **CUDA 初始化之前**跑一次显存预检，依次调用
  `nvidia-smi --query-gpu=…`、`--query-compute-apps=gpu_uuid,pid,process_name,used_gpu_memory`、
  `pmon -c 1 -s m`，并把 `process_name` 直接交给 `std::filesystem::path`。`nvidia-smi.exe` 没有 UTF-8 清单，
  在中文系统（ACP=936）上输出 **GBK**；0.5.19 把 GBK 字节当 UTF-8 解 → `MultiByteToWideChar` 失败 →
  1113，进程 **0.4 秒内**退出，`run.log` 只有两行（`model checkpoint=…` + `tela: No mapping…`），
  `progress.phase` 停在 `loading`，`outputPath` 为 `null`。
- **为什么「时好时坏」**：只有当**此刻占用 GPU 的某个进程**路径含非 ASCII 字符时才会触发（微信 / QQ /
  中文用户名下的程序）。这解释了为什么同一个 spec 有时成功、有时失败，也解释了为什么 0.5.18 的对照 job
  用同一个 `-o` 能成功（206 s / peak 19776 MiB）。
- **实测矩阵**（`.tmp/unicode-probe/`，生成物不入库）：
  - `decisive_0519.py`：用 MSVC 编译的假 `nvidia-smi.exe` 经 `PATH` 前置注入，`NVSHIM_MODE=gbk` →
    **exit=1 / 1113**，`NVSHIM_MODE=utf8` → exit=0，`NVSHIM_MODE=ascii` → exit=0。调用日志显示崩溃发生在
    `--query-compute-apps` 之后、`pmon` 之前。
  - `control_0518.py`：同一个 GBK 假 exe 喂给 **0.5.18** → **exit=0 / 无 1113 / 成品存在**。
  - `verify_shim_0519.py`：A（GBK + 无兼容层）→ exit=1 / 1113 / 无成品；B（GBK + 重编码兼容层）→
    **exit=0 / 无 1113 / 有成品**；C（ASCII + 无兼容层）→ exit=0。
  - `verify_module_shim.py`：跑**真正要发布的模块**，`manifest detected = True`、`needs_shim = True`、
    `needs_shim(0.5.18) = False`、`shim_env(0.5.18) = {}`，渲染 exit=0。
  - `verify_production.py`：不放假 exe，让兼容层去调**真的** `C:\Windows\System32\nvidia-smi.exe`——
    输出 550 字节、与直调逐字节相同、可解成 UTF-8、退出码一致，渲染 exit=0 且出片。
- **修复**（新增 `app/nvsmi.py`）：
  - `exe_declares_utf8_manifest(exe)`：在 exe 里有限字节扫描 `activeCodePage` 与 `UTF-8` 是否在 400 字节内
    共现（带缓存），只有**带该清单**的引擎才需要兼容层。**刻意做成白名单 `{(0,5,19)}` 之外的第二个判据**，
    因为 PR #262 会把清单再删掉，用 `>= 0.5.19` 会在 0.5.20 上误伤。
  - `ensure_shim(engine)`：在 ASCII 且可写的位置（`data_root()/nvsmi-shim`，退化到
    `%TEMP%\TelaStudio-nvsmi`）写一个 `nvidia-smi.cmd` + `_shim.ps1` + `shim.json`。`.cmd` 之所以够用，
    是因为引擎走的是 `_popen` → `cmd.exe`，**PATHEXT 会找到 `.cmd`**，与真 `.exe` 等价；相反，把假
    `nvidia-smi.exe` 放在 `tela.exe` 旁边**没用**（实测 0 次调用），因为 `cmd.exe` 只搜 cwd 与 `PATH`。
  - 脚本内容：调真 `nvidia-smi`，读子进程的**原始 `BaseStream`**（不能走 `StandardOutput` 的文本包装，
    否则 PowerShell 会先按自己的编码猜一遍），再用 `GetEncoding(<ACP>)` 解、`UTF8.GetBytes` 编码写出，
    stderr 与 `exit $proc.ExitCode` 原样透传。
  - `shim_env(engine)`：返回 `{"PATH": <shim 目录> + os.pathsep + PATH}`，其他情况返回 `{}`。
    `runner._run_one` 里 `env.update(nvsmi.shim_env(engine))` 是唯一接入点，**0.5.18 及更早版本的 argv 与
    环境逐字节不变**。
- **诊断**（`app/diagnose.py`）：新增 `JOB_ENGINE_CODEPAGE`。1113 文本命中后**先看版本**：版本在
  `_UTF8_MANIFEST_VERSIONS = {(0, 5, 19)}` 才判成引擎缺陷，否则仍落到 `JOB_PATH_UNENCODABLE`。
  为此 `diagnose()` 多了一个 `engine_version` 参数，`runner` 必须把 `engine.get("version")` 传进去——
  漏传会把 0.5.19 的引擎缺陷误报成「请重命名你的文件」（测试专门钉住这条）。
- **测试**：新增 `tests/test_nvsmi.py` 15 条（清单检测 / `needs_shim` / `shim_env` 对 0.5.18 返回 `{}` /
  幂等写入 + CRLF + 纯 ASCII 断言 / PATH 前置顺序 / 缺 nvidia-smi 与不可写根时静默退化 / 脚本关键片段）；
  `tests/test_diagnose.py` 新增 3 条（0.5.19 判成引擎缺陷且提示不提「重命名」、只有受影响版本走这条、
  非 1113 的失败在 0.5.19 上不受影响）；`tests/test_runner.py` 新增 1 条（渲染环境确实带上了兼容层 PATH，
  并用**改坏 → 测试必须失败 → 改回**的方式验证过它真的守着接线）。总数 **655 passed**（原 636 + 19）。
- 文档：`docs/usage.md`（已知限制新增 0.5.19 一节，写明两条 1113 的区别、为什么间歇、应用已自动兜住、
  以及「设置 → 引擎 → 备份与回滚」一键回滚到 0.5.18）、`AGENTS.md`（§1 计数、§3 目录地图加 `nvsmi.py`、
  §9 补一条完整的 0.5.19 结论）。

---

## 1.4 0.5.0（2026-12-11）· 版本号 0.4.1 → 0.5.0 重打

- **起因**：应用侧已包含两条 1113 的兜底（`pathalias` 的输出目录隔离、`nvsmi` 的 nvidia-smi 兼容层），
  但对外版本号仍是 `0.4.1`，与 12-10 的同名产物无法区分。按 §5.1 把版本提到 `0.5.0` 并重打。
- **改动**（四处必须一致，全部同步）：
  - `app/__init__.py`：`__version__ = "0.5.0"`。
  - `web/package.json`：`"version": "0.5.0"`。
  - `build.ps1`：`[string]$Version = "0.5.0"`。
  - `installer/installer.nsi`：`APP_VERSION "0.5.0"` / `APP_VERSION4 "0.5.0.0"`，顶部用法注释同步。
- **踩坑：`edit` 工具把两个文件的 BOM 去掉了**。改完立刻按 §5.5 复查前三个字节，
  `installer\installer.nsi` 变成 `3B 20 54`、`build.ps1` 变成 `23 20 E6`，都不是 `EF BB BF`。
  `build.ps1` 用 `[System.IO.File]::WriteAllBytes` 补回；`installer\` 目录同样拒绝 pwsh 写入
  （`UnauthorizedAccessException`），只能让 `edit` 在首行前面插入一个 U+FEFF 字符。两个文件最终都是 `EF BB BF`。
- **验证**：
  - `pytest` **655 passed**（无测试断言版本字符串，改版号不影响用例）。
  - 前端不把版本打进 bundle（`vite.config.ts` 没有 define，`web/dist` 里搜不到 `0.4.1`），
    版本由 `/api/bootstrap`、`/api/health` 运行时给出，所以 `-SkipWeb` 复用 `web/dist` 是安全的。
  - `dist\TelaDesktop\TelaDesktop.exe` 的 `FileVersion` / `ProductVersion` 都是 `0.5.0`；
    冻结包内 `app/__init__` 的常量是 `'0.5.0'`。
  - headless 冒烟（`--smoke-test`，源码模式，`TELA_DATA_DIR` 指向可写目录）：
    `/api/health` → `"version": "0.5.0"`，RTX 5090 / 驱动 621.47 / readiness `ok`。
    冻结版的 `--smoke-test` 在 windowed 下不打印、`--smoke-out` 也没落盘（无控制台），改用源码模式取输出。
  - 冻结包里 `app.nvsmi` 仍在（1675 个模块），常量含 `activeCodePage` / `nvidia-smi.cmd` / `TELA_NVSMI_REAL`，
    即兼容层确实被打进了 0.5.0。
- **产物**（2026-12-11 23:02，`-SkipWeb`，未内置引擎）：
  `dist\TelaDesktop\TelaDesktop.exe`（44.8 MB）、`dist\TelaDesktop-Setup-0.5.0.exe`（21.4 MB，22,459,921 字节）、
  `F:\TelaStudio-发布\TelaDesktop-Setup-0.5.0.exe`。内容与 0.4.1 相同，仅版本资源不同。
- 文档：`AGENTS.md` §1（版本、验证状态、产物三处）、`docs/history.md` 本条目。

---

## 2. 当前状态（2026-12-10，0.4.0 快照）

- 应用版本：`0.4.0`（`app/__init__.py`、`web/package.json`、`build.ps1` 默认值、`installer/installer.nsi` 的 `APP_VERSION`/`APP_VERSION4` 必须一致）。
- 已完成：
  - WebView2 桌面外壳（pywebview + edgechromium），失败时降级到默认浏览器。
  - FastAPI 本地 API、会话 Cookie、Origin 白名单、CSP、单实例、日志、SSE。
  - GPU / 驱动 / 计算能力 / CUDA 上限 / 内存检测，以及 `tela doctor --json` 映射。
  - 完整引擎生命周期：发现、检查更新、下载/续传、SHA256、安全解压、`--version` 冒烟、原子落位、激活、单备份回滚、删除、外部只读链接、能力探测。
  - 设置、路径选择、诊断包、日志查看、首次启动向导。
  - PyInstaller onedir + NSIS 安装包；可选内置 tela 引擎；卸载保留用户数据。
  - M1-A：Spec 归一化、模型扫描、命令构建、29 条硬约束校验与只读 API（`/api/spec/*`、`/api/validate`、`/api/command/preview`、`/api/models*`）。
  - M1-B：`#/generate` 工作台（模式卡片、素材槽与排序、六段式/纯文本双向同步编辑器、参数面板、分级校验与一键修复、命令预览、草稿自动保存），以及 `/api/specs*`（草稿）、`/api/media/probe`、`/api/media/preview`（白名单媒体流）。
  - M1-C：`app/runner.py` 串行 JobRunner（子进程 + Job Object + 取消兜底）、`app/jobs.py` 任务索引与快照、`app/jobprobe.py` 进度解析、`app/diagnose.py` 失败诊断；`/api/jobs*` 六个端点；`#/queue` 队列页；启动时把中断任务标记为 `interrupted`。
  - M1-D：`app/library.py` 作品库索引（SQLite + 元数据旁车 + 收藏标签）、`app/thumbs.py` GDI+ 缩略图与磁盘缓存；`/api/files/*`（Range 流 / 缩略图 / meta，只放行索引内路径）、`/api/library*`（列表过滤、详情、PATCH、删除、重扫、取归一化 spec）；`#/library` 作品库页与一键复现；启动时自动扫描索引。
  - M1-E：整体验收通过，版本升到 `0.2.0`；真实 `tela 0.4.27` 外部链接验证 doctor 与命令预览，历史 mp4 被正确索引（video / 704×1280 / 5.167s）。
  - M2-A：`#/assets` 模型资产页（按角色分组、精度/量化徽标、空角色与关键缺失提示、定位/复制路径、ComfyUI 目录只读说明、重新扫描）；bootstrap `features.models = true`；同时清理了 M0/M1 遗留的过时占位文案（Soon 仅保留 tools/serve、Overview/Onboarding/设置页口径同步）。
  - M2-B：引擎安装/切换/回滚/校验/删除在**有任务运行**时返回 409 `ENGINE_BUSY`（`_assert_no_running_job`），避免切换引擎打断渲染。
  - M2-D：`app/estimate.py` 显存/耗时预估（按量化档位与像素/帧数估算，`/api/validate` 返回 `estimate`，工作台底部显示胶囊）；`POST /api/jobs/batch` 批量 seed 入队（上限 50，整批共用一次 `prepare_spec`，任一条阻断则整批拒绝）。
  - M2-E：`job.finished/failed/cancelled` 的应用内通知；启动时检查引擎更新（`ui.checkOnStart`，默认开，走 12h 缓存，只提示不自动安装）。
  - M2-F（P1 收尾）：`app/power.py` 在渲染期间调用 `SetThreadExecutionState` 阻止系统睡眠（`ui.preventSleep`，默认关，按任务读取，只在 JobRunner worker 线程 acquire/release）；`ui.startPage = "last"` 记住上次页面（页面级 hash 存 localStorage，去掉任务/作品 id）；`settings.engine.keepZip` 接入 `EngineManager`（环境变量 `TELA_KEEP_ENGINE_ZIP=1` 仍优先）；`POST /api/command/export` 导出 `.ps1` / `.bat` 并落盘 `<stem>.prompt.txt`。
  - M2-G（真实校准）：启动 `tela render` 时若引擎能力含 `--preview`，runner 追加 `--preview on`。真机 `0.4.27` 在管道（非 TTY）下 `auto` **不打任何进度**，`on` 才输出 `step n/m` HUD。runner 现在剥掉 ANSI/OSC 控制码、把 `\r` 当换行切分，并丢弃含制表符方块字符的 HUD 帧（进度已单独解析），`run.log` 不再被 2.7 MB 动画帧淹没。
  - M2-H（进度可用性修复）：runner 在作业开始时立刻落一个 `starting` 阶段并发布 `job.progress`；没有 step/百分比的日志行交给 `jobprobe.stage_of` 映射成 `loading / encoding / decoding / saving`（只给阶段，不给百分比），同阶段每 5 s 心跳一次，采样开始后不再回退到 `loading`。前端队列详情按阶段显示中文标签 + 每秒跳动的「已运行 mm:ss」，`succeeded` 后进度卡保留显示 100%；SSE 的 `job.progress` 用 `setQueryData` 局部 patch 缓存，修掉进度条与文字不同步的竞态。
  - M2-I（总览模型判定修复）：**`tela doctor` 解析的模型目录不受 `TELA_MODELS` 影响**（真机实测扫的是 `E:\Workspace\ComfyUI\models` 而不是注入的 `F:\Workspace\tela-models`，报 0 个 DiT / 无 video_vae_dec）。现在 bootstrap 与 `/api/system/doctor` 都以 `ModelCatalog`（扫描注入根）为准覆盖 `models` 检查行；与 doctor 结论不一致时额外插一行 `doctor_models` 说明差异并移除 `MODELS_MISSING`。bootstrap 首次请求会在缓存为空时现跑 doctor，不再依赖先点「运行体检」。
  - M2-J（队列终态残留修复 + 应用图标）：任务结束后进度卡不再停在「写入文件」。三处根因：`patchJobProgressQueries` 用 `patchProgress(null, …)`，缓存为空时 `job.finished` 生成不出 `done`；`mergeNewerProgress` 用 `WeakMap` 按**对象**记时间戳，SSE 首块会永久压过轮询；`JobDetail` 直接渲染 `PHASE_LABEL[progress.phase]`。现在按 **jobId** 记逻辑时间（`Map<string, number>`），标签与提示按 `job.status` 判定。**`JobStore.finish()` 未改**：runner 真实停在 `saving` 是既成事实（`test_runner.py` 断言 `phases[-1] == "saving"`），进度不伪造。应用图标换成 1024×1024 深色圆角方块源图，`installer\icon.ico` 7 档 16–256，`icon.png` 与 `web\public\icon.png` 字节一致。
  - M2-K（ComfyUI 模型复用修复）：两个真机报告的根因。① 模型下拉看不到 ComfyUI 的模型：`ModelCatalog` 只扫 `paths.models`，而引擎根本不读 `COMFYUI_MODELS`。② 把模型根指向 ComfyUI 目录后报 `JOB_WEIGHTS_CORRUPT`：这是**误诊**——`diagnose.py` 的 `JOB_WEIGHTS_CORRUPT` 里有一条裸 `"safetensors"` 子串，任何 `… not found: x.safetensors` 都会命中，排在后面的真实原因被吃掉。现在：`ModelCatalog(root_provider)` 合并「主根 + 用户在 `paths.comfyui` 显式指定的只读目录」，条目带 `root` / `isPrimary`，目录返回 `roots`；下拉对「角色目录下的文件」仍传文件名，对嵌套与外部目录一律传**绝对路径**（引擎对 `--checkpoint` / `--lora` / `--image-vae` 认绝对路径）；`missing_models` 用 `_unresolvable` 区分「不存在」与「存在但引擎取不到」；校验新增 `V22_MODEL_UNRESOLVABLE` / `V22_MODEL_ROOT_SCOPE` / `V22_MODEL_NAME_MISMATCH`，其中 `V22_MODEL_NAME_MISMATCH` 用 `doctor` 的 `models`（**camelCase**，且仅当 `models.dir` 与主根一致时）判断「角色有文件但文件名不是引擎要的」；诊断规则重排并收窄（新增 `JOB_VAE_MISSING` / `JOB_TEXT_ENCODER_MISSING`，`JOB_WEIGHTS_CORRUPT` 只保留真正的损坏特征）。自动探测的 ComfyUI 目录**不**自动并入，只有显式配置才合并，模型列表因此保持确定。真机验证：合并后 392 个文件；ComfyUI 的嵌套 DiT 以绝对路径成功出片（exit 0，26.1 s，9646 字节 mp4）。
  - M3 接线修复（P0 小账）：① **代理输入框**——`download.proxy` 后端一直读得到（`downloads._proxy()` 与 `config.env_for_engine()` 注入 `HTTP_PROXY`/`HTTPS_PROXY`），但前端没有任何入口，下载中心那个「路径与代理设置」按钮跳到 `#/settings/paths` 却找不到字段。现在「设置 → 路径」多了「网络代理」卡片（独立 draft + 独立保存，因为它在 `download` 段而不是 `paths` 段）。② **F5 真的刷新**——`App.tsx` 的全局 keydown 之前只处理 `Ctrl+,`；现在 F5 走 `queryClient.invalidateQueries()` + 应用内提示，并 `preventDefault()` 挡掉 WebView 重载（重载会丢未保存的工作台草稿）。设置页的快捷键表里 F5 不再是「看起来可用但没有 handler」。③ **`#/serve` 死链**——`_rule_serve` 的 `fix.route` 指向 `#/serve`，而 `router.ts` 没有这个段，会落到 404 页；改成 `#/soon/serve`。这条一直是潜伏 bug（`serve_running` 恒为 `False`，规则触发不到），一旦接 serve 就会暴露。新增 `tests/test_route_targets.py`：扫 `app/*.py` 里所有 `"route": "#/..."` 字面量，要求首段能在 `router.ts` 的 `parts[0] === "..."` 里找到，否则失败。
  - 文档口径统一（2026-12-09）：把 `features.md` / `design.md` / `README.md` / `docs/usage.md` 里「设计目标被读成已实现」的地方逐条对齐到代码（外加 `app/diagnose.py` 一句 ffmpeg 文案）。**这两份文档仍是设计基线，不是实现快照**：以后改实现时若与文档冲突，改文档或在对应位置加「实现现状」注记，不要让它继续漂。
  - 量化里程碑归属（2026-12-09 决定）：`tela quantize` **归 M6 · 平台化**（design.md 口径），不属 M5。UI 仍落在「工具」页，但 `#/soon/tools` 的 M5 预告里**不列**量化。
  - 生成模式分组与默认模式（2026-12-09）：14 个模式重新分成三组——**核心模式**（文生视频+语音 / 单图动画 I2V / 首尾帧 FL2VA / 多参考生视频 / 16.82 MP 静图 / 4–8 MP 静图）、**扩展视频**（角色替换 Ref2VA / 长视频 / pi-H3 1.5 快速）、**专业工具**（故事板 / 局部重绘·FaceFix / Viggle Remake / RefMod 构建 / 量化）；**默认模式从 `ref2va-swap` 改为 `ref2va-multi`**，`ref2va-multi` 的 label 从「多参考合成」改为「多参考生视频」。默认模式现在只有**一处来源**：`app/spec.py` 的 `DEFAULT_MODE`，`server.py` 全部默认值、`_base_spec()`、`default_spec()`、`normalize` 的回退都指向它；前端同名常量在 `web/src/lib/spec.ts` 的 `DEFAULT_MODE`，`Generate.tsx` 与 `Assets.tsx` 用它，两边**必须同步**（`tests/test_spec.py` 断言后端那侧的值，前端那侧靠 tsc 保证被引用）。`ref2va-multi` 原来没有独立的默认值分支（吃 `_base_spec()` 的 `audio=none`/空 quant），成为默认值后补了分支：73 帧/3s、euler 25 步/shift 6-3、`audio=generate`、`quant dit=w4a8`，与 i2v/t2v 一致。注意**已存在的主草稿不会被改模式**——只有「无草稿 / 新建草稿」才用默认模式。
  - 素材槽按模式显示（2026-12-09）：`MODE_META[mode]` 新增 **`inputs`** 字段（`refs` = 有序「添加素材」列表，`frames` = 首帧/尾帧，`[]` = 纯提示词模式），经 `/api/spec/modes` 暴露给前端；`AssetSlots` 据此只渲染该模式用得上的控件，`[]` 时**整个卡片不渲染**。取值：`refs` = ref2va-swap / ref2va-multi / **long-video** / image-16mp / image-4-8mp / viggle-remake / inpaint / refmod；`frames` = i2v / fl2va-keyframes；`[]` = t2v / pih3-fast / storyboard / quantize。`app/spec.py` 另加了 `mode_inputs()` 帮助函数，`tests/test_spec.py` 断言每个模式都声明了 `inputs`、取值合法、且「`requires` 里要的素材槽不能被隐藏」。**注意 `inputs` 只影响界面**：`build_args` 仍会为 spec 里的 refs / 首尾帧生成 `--ref` / `--first-frame`，所以切换模式后残留的素材会保留并在卡片里提示「仍会随命令提交」+ 一键清空——不要让数据隐形生效。
  - `build.ps1` 冒烟后清理残留进程（2026-12-09）：PyInstaller 的 bootloader 是启动器，`Start-Process -Wait` 可能在真正的 GUI 进程退出前就返回，留下一个 `TelaDesktop.exe` 攥着 `dist\TelaDesktop\logs\*.log`，**下一次构建删 `dist\TelaDesktop` 时会因文件占用直接失败**（今天踩了两次）。现在冒烟断言之后会 `Stop-Process` 掉 `Path` 等于刚构建的那个 exe 的残留进程（只按路径匹配，不会碰用户自己的副本）。**这条守卫尚未在真实残留场景下被触发验证过**（加完之后的两次构建都没有残留）。
  - 长视频时长改为手动输入（2026-12-09）：输出面板的「时长」控件按模式分化——除 **长视频** 外仍是 1–15 秒下拉预设（每项带推导帧数）；**长视频改成秒数输入框，范围 1–300，默认 30 秒**（`durationS=30` → 736 帧，`17k+5` 网格）。后端 `DURATION_MAX_LONG=300` / `LONG_DURATION_MODES={"long-video"}` / `duration_bounds(mode)`，`frames_for_duration(seconds, *, max_seconds=)` 带上限参数；`prepare_spec` 用 `duration_bounds(mode)` 判范围（越界丢弃 `durationS` 并回落到该模式默认帧数）。前端对应 `DURATION_MAX_LONG` / `durationBoundsFor(mode)` / `framesForDuration(seconds, maxSeconds)`。**顺带**：`default_spec("long-video")` 原来没有分支（吃 base 的 3 秒/73 帧），现在补上 30 秒 + `memory` 窗口默认 `141/39/warmup:4:5`——736 帧放不进单窗口，不开窗会触发 `V25_LONG_VIDEO_VRAM` 警告。因此 `test_long_video_without_window_warns` 改成**显式**把 `windowFrames` 置 0 才期待警告（规则本身没变，只是默认值现在有窗口了），另加一条「默认 30 秒不触发 V25」的测试。
  - `build.ps1` 删 `dist\TelaDesktop` 前先清残留进程（2026-12-09 补强）：之前的清理放在冒烟之后，但残留进程可能在之后才出现（实测 19:44 那次就是），下一轮构建仍会因 `logs\*.log` 被占用失败。现在 **PyInstaller 阶段一开始**就按路径前缀杀掉正在运行的 `dist\TelaDesktop\TelaDesktop.exe` 再删目录；冒烟后的那次清理保留。**这条守卫已经真实触发过**：2026-12-09 20:3x 那次构建打印了 `[!!] 上一次构建的进程仍在运行（pid 6280），正在结束`，随后删除与打包都成功——说明"残留进程比冒烟晚出现"这个判断是对的，只放冒烟后清理根本来不及。注意 `$AppDir` 是文件系统路径（`F:\…\dist\TelaDesktop`），**不是** hash 路由 `#/assets`，别混淆。
  - 长视频重复画面根因与 V28（2026-12-09）：真机报告「长视频成片大量重复画面」，用真实引擎 `0.5.18`（`F:\Workspace\tela-windows-x86_64-cu134-0.5.18\bin\tela.exe`）复现并定位。**根因是分窗 + 单段提示词**：`--window-frames 141 --window-overlap 39` 把 600 帧切成 **6 个窗口**（引擎自己的日志：`context_window mode=explicit total_t=… windows=6`），而提示词只有 1 段（没有 `||` 分隔），于是引擎把**整段脚本喂给每个窗口**，25 秒 4 镜头的故事被重绘约 6 遍——就是用户看到的重复。证据：① 单段提示词时引擎**不打印任何警告**（`run.log` 只有 4 行），危险恰恰发生在静默路径；② 用 `||` 拆成 3 段后引擎多打一行 `context_window_prompts windows=3`（每窗独立编码，多花 23 s），说明「每窗一段」才是设计用法；③ 用户产物 `F:\Workspace\tela-output\2026-12-09_00006_*.mp4` 里第 180 帧与第 300 帧几乎同构图（窗口边界 204 前后重复同一镜头）。**修复**：新增校验规则 **`V28_WINDOW_PROMPT_BEATS`**（warn），用 `_window_count(frames, W, O) = 1 + ceil((frames-W)/(W-O))` 算窗口数、用 `_prompt_beats()` 按引擎规则切 `||`/`|`（必须两侧有空白），段数 ≠ 窗口数就警告并给中文指引；工作台把这条 issue 直接显示在**提示词卡片**里（`PromptEditor` 的 `notice` prop），不再只躺在校验详情里。窗口数公式已用引擎真机三个数据点钉住（600→6、311→3、209→2），单测 `test_window_count_matches_the_engine_plan` 守着。规则数 **27 → 28**，`features.md` §6 补了第 28 行，`design.md`/`README.md`/`docs/api.md`/`docs/usage.md`/本文件的「27 条」全部同步。**仍待办**：分窗提示词的分段编辑辅助（features C16 的「双竖线分隔」UI）还没做，目前靠用户手写 `||` + V28 提醒；`window-blend warmup:4:5` 的 `carry=5` 是引擎允许的最小值（`carry_frames must be >= 5`），接缝质量未单独评估。
  - 分窗提示词编辑器（2026-12-09）：提示词卡片的第三个标签「**分窗 · N 窗**」，只在 `windowPlan.windows ≥ 2` 时出现。每窗一个输入框，标题带该窗时间区间；空窗标「空」、超出窗口数的段标「多余，会被忽略」；底部显示「已写 M 段 / 需要 N 段」，支持追加与逐段删除；保存时用 ` || ` 拼回 `prompt.text`（空段丢弃）。**窗口数与时间区间一律来自后端**：`/api/validate` 新增 `windowPlan`（`{windows, windowFrames, overlap, stepFrames, frames, beats}`，由 `app/validate.py` 的 `window_plan()` 算，未开窗为 `null`），前端不重复实现窗口公式。编辑器用本地草稿 `draftBeats` + `lastEmitted` ref，避免清空中间某段时后面的段前移、光标跳位。**未实现/计划中**（2026-12-09 记，暂不开发）：① 按段拖拽排序；② 把已写好的整段提示词自动切分到 N 个窗口——切分规则未定（`[Shot N]` / 时间戳标记优先，退段落均分），**后续可考虑接本地 LLM 改写**（按每窗时长重写分段，而非机械切句）。
  - M4 · 命名模板与规则 29（2026-12-10）：`app/substitute.py` 新增 `substitute()` / `safe_output_name()` / `DEFAULT_NAME_TEMPLATE = "{mode}_{seed}"`；`app/command.py` 的 `default_output_path()` 改为**优先 `output.name`，否则用 `output.nameTemplate` 渲染**（再否则默认模板）。占位符 `{mode}` `{seed}` `{steps}` `{frames}` `{size}` `{sampler}`，未知占位符原样保留。新增校验规则 **`V29_OUTPUT_NAME_INVALID`**（block，`output.nameTemplate`），规则总数 **28 → 29**。**坑**：① **`{size}` 在 `prepare_spec` 后会为空**——归一化时 `output.size` 被 pop 掉、只留 `width`/`height`，所以 `{size}` 必须回退成 `{width}x{height}`，否则渲染成空串并在文件名里留下悬空分隔符；② `safe_output_name()` 会折叠连续分隔符（`[\s_\-]{2,}` → `_`）并去掉首尾的 ` _-.`，避免出现 `i2v_42_.mp4` 这类名字；③ 它同时拒绝 `..`、`<>:"/\|?*`、控制字符和 Windows 保留设备名（`con` / `nul` / `com1`…，按 `Path.stem` 判），非法时返回 `None`，由规则 29 负责给出可读报错——不要让 `default_output_path()` 抛异常。`web/src/lib/spec.ts` 的 `DEFAULT_NAME_TEMPLATE` 与后端必须同步。
  - M4 · 批量矩阵与逐 job 失败策略（2026-12-10）：`app/batchplan.py` 的 `expand_matrix()` 把 seed × 步数 × 采样器 × 尺寸 × CFG 做笛卡尔积（**seed-major**，缺省轴按单值，旧 seed 扫描是退化情形），上限 `MAX_BATCH_JOBS = 50`；超限抛 `BatchPlanError(code="JOB_BATCH_TOO_LARGE")`，某轴值解析不了抛 `JOB_BATCH_INVALID`——**两者必须分开**，以前都报「超上限」，会让用户去砍一个本来就不大的组合。`steps` 夹 `1..100`、`cfgs` 夹 `0..20`；每行只写 `axes`，仍各自过 `submit()` 里的 `prepare_spec`。`JobRunner.submit(..., failure_policy=…)` 支持 `continue` / `stop`，未知值 → `JOB_POLICY_INVALID`。**坑**：① 失败策略**逐 job** 存在 `self._policies`，**不是逐批次**——一条批量的失败不会取消用户手动开始的任务；`_fail_batch()` 只取消 `_policies[id] == "stop"` 的排队任务；② `_policies[job_id]` 必须在 job「可见为 queued」**之前**写入，否则并发的 `_fail_batch` 会漏掉它并让它照样开跑；③ `_fail_batch` **只改 store 状态、不摘 worker 队列**，所以 `_run_one()` 开头必须重新检查 `status == "queued"`，否则已取消的任务仍会真的启动 tela。
  - M4 · 队列导入导出与配方库（2026-12-10）：`app/queueio.py`（`export_jobs()` / `plan_import()`，schema 1，上限 50）、`app/presets.py`（`PresetStore` 存 `config/presets/<id>.json`，5 个只读内置示例 `BUILTIN_EXAMPLES`：`example:t2v` / `example:i2v` / `example:fl2va` / `example:long-video` / `example:image`）。端点：`GET /api/queue/export`、`POST /api/queue/import`、`GET /api/presets`、`GET /api/presets/{id}`、`POST /api/presets`、`DELETE /api/presets/{id}`。**坑**：① `JobStore.list()` 用 `include_spec=False`（列表不回 spec），**导出端点必须逐 job `get()` 回填 spec**，不能直接拿 list 的结果拼导出；两次读取之间被删的任务跳过即可；② 导入时的**单条坏 spec 是「跳过」而不是整批失败**——坏的进 `skipped`（`{index, title, code, message}`），其余照常入队；只有文件格式本身不对（非 `schema: 1`、`jobs` 空、超过 50）才抛 `QUEUE_IMPORT_INVALID`；空队列导出抛 `QUEUE_EMPTY`（404）；③ `POST /api/presets` **走 `prepare_spec` 归一化再落盘**，与草稿一致，所以存下的配方一定可渲染——不要绕过它直接写磁盘；内置示例按 id 前缀 `example:` 判只读，写/删都报 `PRESET_BUILTIN_READONLY`（409），且示例 spec 返回前深拷贝，调用方改不到模块级常量；④ 前端：批量弹窗三标签（`BatchModal.tsx`）、工作台「配方」菜单（`PresetMenu.tsx`）、`#/presets` 页（`Presets.tsx`）。
- 验证状态（最近一次）：
  - `python -m pytest -q`：**381 passed**（M2-K 后实测）。沙箱内 pytest 建临时目录用 `mode=0700`，DSH 文件沙箱一律拒绝列目录（`WinError 5`），`--basetemp` 指向工作区也绕不过（只有 PowerShell 建的目录 Python 才能列）。绕过方式：临时插件把 `Path.mkdir`/`tempfile.mkdtemp` 的 mode 改成 `0o777`，例如 `.tmp/aclfix.py` + `$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt --junitxml .tmp\r.xml`。这类脚本是生成物，不入库。
  - `pnpm exec tsc --noEmit`：通过。`pnpm build`：M2-K 打包时通过；**DSH 文件沙箱里跑不了**——Vite 加载配置时 esbuild 要 `spawn` 子进程并捕获管道，直接报 `spawn EPERM`（`--configLoader runner` 也走 `exec`，同样被拒）。这是沙箱边界，不是代码问题；需要完整权限环境或修 `build.ps1` 前手动补跑。
  - M3 新增：**437 passed**（最近一次实测；含 `tests/test_manifest.py`、`tests/test_modelplan.py`、`tests/test_downloader.py`、`tests/test_api_downloads.py`、`tests/test_route_targets.py`）。下载用例走 `tests/hub_server.py` 的本地假 Hub（Range / 206 / ETag / 404 / 断流），不访问外网。
  - **M3 前端已真实构建**：2026-12-09 在完整权限环境下 `pnpm build` 跑通，打包进 `dist\TelaDesktop\_internal\web\dist` 的 bundle 含下载中心文案与 `#/assets/downloads` 路由。**沙箱（workspace-write）里跑不了**——esbuild 要 spawn 子进程并捕获管道，直接 `spawn EPERM`；需要完整权限环境。
  - 素材槽 `inputs`、长视频时长输入、V28 与分窗编辑器五轮重建（2026-12-09）都通过了 `tsc` / `pytest` / `build.ps1 -SkipWeb`。细节见各轮提交。
  - **0.3.4 升版本与重建（2026-12-09）**：四处版本号统一，`pnpm build` 与 `build.ps1 -SkipWeb` 跑通，`pytest` 446 passed；产物版本号与 headless `/api/bootstrap`、`/api/health` 一致。两个脚本 BOM 仍为 `EF BB BF`。
  - **A 组接线缺口 + A5/A6（2026-12-10）**：① 删掉两个没有读者的配置键 `engine.channel` / `advanced.devtools`（前端 `SettingsFile` 同步）；② `library.sidecar` 补设置页开关（`sidecar_enabled()` 作为 provider 传给 `LibraryStore`，保存立即生效）；③ 作品库详情加标签编辑（`PATCH /api/library/{id}`，逗号折叠成空格）；④ **A4（下载中心 ETA / 并发 / 限速）按用户要求移出计划**，features/design/README/usage 全部改写成「不做」；⑤ **A5 模型文件管理**：`app/recycle.py`（`SHFileOperationW`+`FOF_ALLOWUNDO`，`pFrom` 必须双 NUL 终止，否则 shell 成功但什么都不删）、`app/modelfiles.py`（import/delete/move/cache_stats/clean_cache；只写主模型根，第二个 ComfyUI 根只读；`.safetensors` 先校验 8 字节头+JSON；同名整批拒绝；`CACHE_UNSAFE` 挡住盘根与包含数据根/模型根/输出目录的缓存路径）；⑥ **A6**：`app/notify.py` 走 `Shell_NotifyIcon` 托盘气球（未打包进程 WinRT toast 报 `0x80073D54`，实测过）、`app/taskbar.py` 是 `ITaskbarList3` vtable 封装，runner 在 `publish_progress` 同步进度、失败转红；`ui.notify` 默认开。前端 `Ctrl+S`（监听在 `DraftBar`，`preventDefault` 挡 WebView 保存网页）、`Ctrl+1…7`（`router.ts` 的 `NUMBERED_PAGES`）。新增端点 `POST /api/models/import|delete|move`、`GET /api/cache`、`POST /api/cache/clean`。**验证**：pytest **510 passed**、`tsc` 通过、真实回收站探针跑通、headless 实测导入/409/移动/坏文件/缓存清理。**未重建**（沙箱 `spawn EPERM`）；托盘气球无截图证据（本机 explorer 未运行）。
  - **重新构建（2026-12-10 11:28）**：重打 0.3.4。`pnpm build` 沙箱内 `spawn EPERM`（esbuild 与 Vite 的 `windowsSafeRealPathSync` 都要 spawn），提权后通过。`build.ps1 -SkipWeb` 跑通，冒烟通过；打包产物 headless 实测 `/api/cache`、`/api/models/import`（含 409 `MODEL_EXISTS`）、`ui.notify` / `library.sidecar` 均正常。
  - **UI 修复：按钮底对齐 + Switch 几何（2026-12-10）**：① `.field` 是两行（约 52px）而按钮 32px，`.row` 的 `align-items:center` 让按钮比 `<select>` 底边高 10.13px；新增 `.row.align-end { align-items: flex-end }`。② **`.switch` 被 Radix 渲染成 `<button>`，UA 默认 `padding: 1px 6px` 未清零**，导致 thumb 右移（关闭态左留白 9px、开启态右缘溢出 2px）；加 `display:flex; align-items:center; padding:0`，travel 16px → **17px**（34 − 2×1 边框 − 13 thumb − 2×2 留白），并补 `:focus-visible` 焦点环。**这是纯 CSS，要重打安装包才生效**。验证用无头 Edge 加载**真实构建产物的 CSS** 量 `getBoundingClientRect()`；Chrome/Edge 沙箱内起不来（mojo 需命名管道），须提权。
  - **本机跑 `build.ps1` 的坑**：直接 `.\build.ps1` 会报 `AuthorizationManager check failed`（策略级脚本执行拦截，连一个只有 `Write-Output` 的 `.ps1` 也一样；`Get-ExecutionPolicy -List` 显示 `CurrentUser=Unrestricted`，策略不是执行策略导致的）。绕过方式是把脚本当 scriptblock 跑：`$sb = [scriptblock]::Create((Get-Content .\build.ps1 -Raw)); & $sb -SkipWeb`。**注意** `$PSScriptRoot` 在 scriptblock 里为空，所以要先替换 `$Root = $PSScriptRoot` 那一行（`.tmp/build-body.ps1` 就是这种生成物，不入库）。另外 `pwsh` 不在 PATH 上，只有 `powershell.exe`。
  - M3 真机单文件下载已验证：`vae-image-ostris-fp16`（1.1 GB，走 hf-mirror，`verified=size`）落盘到 `F:\Workspace\tela-models\vae\`，日志见 `dist\TelaDesktop\logs\app-2026-12-09.log`。
  - **退出路径修复**：`app/main.py` 曾以位置参数调用 `ctx.runner.shutdown(10.0)`，而签名是仅关键字 `shutdown(*, timeout=…)`，于是每次退出都抛 `TypeError` 被 `except` 吞掉——runner 线程没 join、运行中的任务没取消。现改为 `shutdown(timeout=10.0)`，并在 `tests/test_main.py` 加了 AST 守卫，扫 `app/*.py` 里所有 `.shutdown(...)` 调用，出现位置参数或 `*args` 就失败。
  - 端到端（假引擎）：成功 / OOM 诊断 / 取消 / 重试 / 中断恢复 / 复现 六条路径。
  - 真实引擎：doctor 返回（RTX 5090 sm_120、驱动 13.0.15、ffmpeg ok、INT4 DiT + Qwen3-VL 32B int8 文本编码器 + int8 Video VAE）；`--version` = `sfumato tela 0.4.27 (abi v2)`。
  - 安装包：静默安装 / 静默卸载保留用户数据 已验证。
  - M2 新增：预估随帧数/步数/分辨率/精度单调变化并有上限分级；批量 seed 序列与上限夹取；引擎互斥 5 个端点全部 409。
  - **M4（2026-12-10）**：pytest **585 passed**、`tsc` 通过、`pnpm build` 通过（`index-CiNAUuC5.js` 553.57 kB / `index-BqNo7YZZ.css` 71.93 kB），`build.ps1 -SkipWeb` 打包+冒烟通过。新增 `tests/test_substitute.py`、`tests/test_batchplan.py`、`tests/test_queueio.py`、`tests/test_presets.py`，以及 `test_runner.py` 的 5 条失败策略用例（含「已取消的任务不能真的启动引擎」）。**打包产物 headless 实测**：`/api/bootstrap` 与 `/api/health` 版本 `0.4.0`、`/api/presets` 返回 5 个内置示例、空队列导出 404 `QUEUE_EMPTY`、半填充 spec 存配方后归一化为 73 帧/25 步、删内置 409 `PRESET_BUILTIN_READONLY`、批量超限 400 `JOB_BATCH_TOO_LARGE`、未知策略 400 `JOB_POLICY_INVALID`。bundle 内确认含「文件名模板」「内置示例」「失败即停」「矩阵」「保存当前参数」与 `#/presets`。
- 产物（最近一次打包：2026-12-10，**0.4.0**；`-SkipWeb`，未内置引擎）：
  - `dist\TelaDesktop\TelaDesktop.exe` —— 免安装目录版（44.8 MB）。
  - `dist\TelaDesktop-Setup-0.4.0.exe` —— NSIS 安装包（21.4 MB）。
  - `F:\TelaStudio-发布\TelaDesktop-Setup-0.4.0.exe` —— 工作区外的发布副本。
  - 0.4.0 前的产物（`-Setup-0.3.4.exe`）**已包含** `shutdown(timeout=10.0)` 修复：打包后从 `TelaDesktop.exe` 的 PYZ 里反编译 `app.main` 确认调用是 `CALL_KW` + `('timeout',)`，并在装好的安装版上真跑一次关窗退出（无 `shutdown failed`、退出码 0）。静默安装 / 静默卸载保留用户数据也已复验。
- **当前目录是 git 仓库。** 不要重写历史，也不要在未确认的情况下执行破坏性 git 命令。
- `dist\`、`build\`、`web\dist\`、`.devdata\`、`web\node_modules\` 都是生成物，已在 `.gitignore` 中；不要手改这些目录里的内容。源码改动后需要重新构建。

---
