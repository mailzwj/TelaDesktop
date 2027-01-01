# Tela Desktop 0.21.1 —— 导演台修复：画风基底贯穿与 SelfLift 两段式显示

**发布日期**：2027-01-01

**安装包**：`TelaDesktop-Setup-0.21.1.exe`

## 修复

### 1. 画风基底贯穿资产与视频

- **问题**：G0 锁定的 `BASE_LIVE` / `BASE_ANIME` / `BASE_2D` / `BASE_INK` 只以代码形式送给 LLM，随包技能只定义机位规则、没有对应的视觉风格描述；资产出图提示词和编译后的 H3 提示词都没有强制风格，最终资产图与成片容易偏离锁定的画风基底。旧资产图 / 提示词也没有记录生成时的基底，改 G0 后重新点「确认」仍可能让旧产物进入渲染。
- **修复**：
  - 新增四种基底的固定英文风格句映射；资产抽取、资产实际出图提示词、分镜 / 编译系统提示、编译 brief、编译结果与渲染前都会幂等注入同一句，改基底时替换旧风格句而不是叠加。
  - 资产图记录 `image.styleBase`，编译提示词记录 `prompt.styleBase`。
  - 确认资产 / 确认提示词 / 开始渲染时校验当前基底，不一致返回 `DIRECTOR_ASSET_STYLE_STALE` / `DIRECTOR_PROMPT_STYLE_STALE`，并提示重新生成对应产物。
- **注意**：旧版本生成的资产图没有画风记录、旧提示词没有风格句；打开旧项目后需要重新生成资产图并重新编译提示词，才能再次确认或渲染。

### 2. 导演台 SelfLift 两段式的显示口径

- **问题**：应用传给引擎的 `--latent-upscaler …:5+3:x2 --width 544 --height 928 --steps 8` 是正确的，引擎也确实执行了 5 步低分辨率 + 3 步高分辨率；但引擎摘要只显示最终尺寸 `at 1.93 MP`，界面也没有把两段拆开，容易被误认为「全程高分辨率采样」。
- **修复**：导演台渲染设置、渲染进度、任务详情按 `job.spec` 显示「首段 544×928 × 5 步（低分辨率）→ 目标 1088×1856 × 3 步（高分辨率）」，运行中标出当前段，并注明摘要里的 MP 是最终输出尺寸；任务进度与采样预览的步数标注「首段 / 目标段」。

## 同版本重打包（2027-01-01）：MV / 导演台重跑仍使用旧输出修复

- **问题**：MV 制作与导演台渲染重新生成后，引擎把新视频写成带 `_00001` 后缀的新文件（`tela` 不会覆盖已存在的 `-o` 目标），但任务产物收集没有识别这个自增文件；旧文件又因修改时间早于本次开始时间被过滤，导致任务 `artifacts` 为空，服务层回退到旧的 `outputPath`。结果截帧、界面预览和最终合成都沿用上一版，重新合成看起来没有任何变化。
- **修复**：
  - `app/runner.py` 的产物收集识别同目录的 `<原名>_<序号>.<扩展名>` 家族，按修改时间与序号选出本次实际写出的最新文件并放在 `artifacts[0]`；旧的同名 / 旧自增文件不会被当作主产物。
  - MV 单镜重跑、导演台单段重跑 / 重置渲染 / 重新合成都会拿到新 raw，截帧与成片随之更新。
  - MV 单镜视频与成片、导演台成片的预览地址附加版本参数，同一路径的新内容会重新加载，不会停在旧画面。
  - 导演台「重跑首段」改为取真实首段段号（原来固定传 `0`，会报 `DIRECTOR_SHOT_NOT_FOUND`）；单段重跑使用 `allow_done=True` 旁路「已有分镜完成」的渲染锁，只重做目标段并重新合成。
- **验证**：新增 2 条 runner 自增输出回归与 1 条导演台单段重跑回归；全量 `pytest` **1745 passed / 1 failed**（既有 `forest-laoli-h3/SKILL.md` CRLF 哈希环境问题）；`tsc --noEmit` 0 error；真实 `tela 0.6.1` 复现输出自增行为；`build.ps1 -Version 0.21.1` 完整流水线通过。

## 同版本重打包（2027-01-01 第二次）：本地 Inkling 导演台大纲空转修复

- **问题**：导演台使用本地 `Inkling-2-Mini-UD-Q4_K_XL` 生成大纲时多次失败。日志显示请求本身返回 200，但 `completion_tokens=16384`、`finish_reason=length`，`content` / `reasoning_content` 都为空；进度提示「上一次输出达到长度上限，改为更短结构重试…」后再次空转，最终因为空闲看门狗在请求进行中停掉 llama-server，界面报 `WinError 10054 远程主机强迫关闭了一个现有的连接。`
- **根因**：Inkling 在「关闭思考」（`enable_thinking=false` / 预算 0）时会反复输出控制 token `<|message_model|><|content_thinking|><|end_message|>` 直到 token 上限；流式 SSE 中表现为空内容。原有重试在导演阶段 `prompt_cache=False` 时仍重复发送同一个关闭缓存请求，外层阶段重试也保持关闭思考与 16k 预算，因此连续空转。另外 `_last_used` 只在成功返回内容时更新，长请求会被空闲看门狗误停。
- **修复**：
  - 本地模型在关闭思考遇到空答（长度上限、纯控制 token 或任意空内容）时，自动改用带小预算的思考模式重试一次（`max(256, min(1024, max_tokens // 8))`）；缓存已经关闭时不再重复发相同请求；首次空转后记住这台 server 需要思考预算，后续剧本 / 资产 / 分镜 / 提示词阶段直接使用，不再重复 16k 空转。
  - 空闲看门狗记录请求活跃状态，请求进行中不会按 idle 停止 llama-server，避免 `WinError 10054`。
- **验证**：真实 `llama-b13171` + Inkling 复现关闭思考 2/4 次空转、开启思考 5/5 正常；修复后 3/3 次恢复并产出可解析大纲（其中 2 次经过空转回退）。逐环节检查确认大纲 / 剧本 / 资产 / 分镜走 `_run_director_json`、提示词编译走 `_run_director_compile`，五者都经 `_director_stage_chat → _chat → LlamaServer.chat` 且传 `prompt_cache=False`；修复后首次空转回退成功会记住该 server 需要思考预算，后续阶段不再重复 16k 空转；已知 Inkling 模型启动后的第一次调用就直接使用带预算的思考模式，不再先空转；用户选择关闭思考但内部使用思考预算时，推理 delta 不发送给前端，不再误报「模型仍返回了推理内容」。新增 7 条 `test_llm_local.py` 回归；全量 `pytest` **1752 passed / 1 failed**（既有 `forest-laoli-h3/SKILL.md` CRLF 哈希环境问题）。详见 `docs/history.md`。

## 升级说明

- 引擎、模型与依赖没有变化，仍使用 tela 0.6.1；升级无需重新下载模型。
- 已有导演项目若使用旧版本生成的资产图，首次确认资产 / 提示词或开始渲染会被要求重新生成资产图、重新编译提示词。

## 验证

- `python -m pytest -q -p aclfix`：**1752 passed / 1 failed**。唯一失败项 `test_forest_source_records_sha256_for_every_file` 是工作区既有环境问题（Windows 检出把 `forest-laoli-h3/SKILL.md` 转成 CRLF，`SOURCE.md` 记录的是 LF 版），与本次改动无关。
- `pnpm exec tsc --noEmit`：0 error。
- `build.ps1 -Version 0.21.1` 完整流水线通过（前端 → PyInstaller → 冒烟 → NSIS）；冒烟健康检查通过，`/api/health` 为 `version 0.21.1`（RTX 5090 / 驱动 621.47、引擎 installable）。
- 同版本重打包（含后续本地模型空转修复）后均重新完整构建通过；最终安装包 SHA256 见下方产物表（较早构建的 `5C35AA2E…` / `00055048…` 已被后续重打包替换）。

## 产物

| 文件 | 大小 | SHA256 |
| --- | --- | --- |
| `dist\TelaDesktop-Setup-0.21.1.exe` | 24,482,541 B | `C529D2D29D8E0B86AD126DF562DD68A246D146DDE2663E6DEBAEB1A5FEADDA64` |

安装包同时同步到 `F:\TelaStudio-发布\TelaDesktop-Setup-0.21.1.exe`（SHA256 相同）。FileVersion / ProductVersion 为 `0.21.1`。前端 bundle 为 `index-DCwAdr0G.js` 1,089,172 B / `index-CKgbqY3h.css` 160,031 B。安装包未内置 tela 引擎，首次启动可在应用内下载。第二次同版本重打包后的完整构建通过（`build.ps1 -Version 0.21.1`），安装包 SHA256 以本表为准。
