# Tela Desktop 0.19.0 — Ideogram 4.6 图像模式与 tela 0.6.1 适配

**发布日期**：2026-12-26

**安装包**：`TelaDesktop-Setup-0.19.0.exe`

## 亮点

- **新增 Ideogram 4.6 图像模式（`ideogram`）**：0 张参考图 = 文生图，1–3 张图片参考 = 编辑，
  单帧 PNG 输出；`snapback auto/on/off`、`followRefSize`、`euler` / 12 步 / CFG 1.0（CFG-free，
  不读负面提示词）、`quant.dit` 仅 `int8` / `bf16`、尺寸上限（短边 ≥256、长边 ≤8192、
  总像素 ≤4096²、长宽比 ≤6:1）。
- **模型家族 `ideogram4`**：扫描、doctor、能力探测都识别 `ideogram4` 检查点、
  `qwen3vl_8b_*` 文本编码器与 `flux2*vae*`；模型就绪按 H3 / Ideogram 家族分别汇报，
  `/api/bootstrap` 与 `/api/system/doctor` 字段一致。`CAPABILITY_PROBE_VERSION=5`。
- **引擎 0.6.1 适配**：推荐引擎基线升到 0.6.1（`ideogram` 模式从 **0.5.21** 起可用）；
  0.6.1 起 H3 故事板 `--shots` 上限 64 镜（新增 `V30_STORYBOARD_SHOT_CAP`，超出会被入队前拦截）；
  `V22_MODEL_NAME_MISMATCH` / `V22_MODEL_ROOT_SCOPE` 在 0.6.1+ 降为 warn，并提示模型解析会回退
  到 `COMFYUI_MODELS` 与 Hugging Face 缓存。
- **规则 36（`V36_*`）**：引擎版本、家族、采样器、CFG、负面提示词、步数、DiT 量化、参考图、
  H3 视频字段、尺寸与输出格式；错误提示均带可操作 hint。
- **Ideogram 专用命令白名单**：只发送 checkpoint / LoRA、图片参考、尺寸（跟随参考时省略）、
  `--snapback`、prompt、采样、量化、`--cuda-graph` / `--vram-budget` 等安全参数，绝不透传
  H3 专属参数；P1 不显式传 `--vae`（由引擎自动发现 `flux2-vae.safetensors`）。
- **界面**：工作台新增 Ideogram 模式，隐藏 H3 专属控件；素材槽只接受图片且最多 3 张；
  提示词改为纯文本英文输入（无六段式页签、无 `@` / `<Picture N>`、无 AI 优化与负面提示词）；
  切换模式时清理 H3 残留字段；总览按家族显示就绪与缺失组件；资产页「导入模型文件」新增
  Ideogram gated 权重说明与 Hugging Face 链接（不新增下载条目）。
- **工作台生成模式改为分组下拉**：原有 12 张模式卡片替换为一个下拉选择，仍按核心模式 / 扩展视频 /
  专业工具分组，每项保留图标、名称与说明；收起后显示当前模式、所属分组与说明。支持键盘导航、
  Esc 与点击外部关闭，模式列表与切换逻辑不变。
- **可选 text-encoder 选择**：工作台「模型」卡新增 text-encoder 下拉，列出主模型根与 ComfyUI
  只读目录里的 `text_encoders/`；主根顶层文件用裸名，外部或子目录文件用绝对路径，通过
  `--text-encoder` 传给引擎；留空则按引擎默认名自动查找。H3 与 Ideogram 都支持，H3 同家族
  切换模式时保留选择，跨 Ideogram 家族切换时恢复自动。显式选择时文本编码器不再触发固定名
  V22 检查，模型计划也不再把它列为缺件；引擎能力未声明该参数时控件隐藏，旧引擎 / 手写 spec
  由 V27 拦截。
- **Ideogram 预览区块隐藏**：tela 0.6.1 的 Ideogram 4.6 pipeline 只发步数进度、不发预览像素，
  因此任务详情不再为 `ideogram` 任务显示采样预览卡（H3 视频 / 静图预览保持不变），避免空白
  或静止的预览区造成“功能坏了”的误解。
- **其它**：RenderSpec 可还原 Ideogram 参数（`snapback` / `followRefSize`）与显式 text-encoder；
  预估使用 Ideogram 权重表（int8 9.0 GB / bf16 18.0 GB）并标注耗时沿用 H3 公式；`minimal` 与
  `serve` 的 H3 专用检查点列表隐藏 Ideogram 文件。

## 验证

- 后端 `pytest`：**1559 passed**。
- 前端 `tsc --noEmit`：0 error。
- `pnpm build` 通过（1806 modules；`index-8bAgXfWP.js` 995,106 B / `index-BCcI3-N8.css` 138,186 B）。
- `build.ps1 -Version 0.19.0` 完整流水线通过（同版本重打包：包含 text-encoder 选择与工作台生成模式
  分组下拉）：前端、PyInstaller、冒烟、NSIS 均成功。
- 冒烟 `/api/health` 返回 `version 0.19.0`；安装包 FileVersion / ProductVersion 为 `0.19.0`。
- **未执行真机验收**：本机应用未激活 tela 0.6.1 引擎且没有 Ideogram 权重，未在真实 tela 0.6.1 +
  gated `ideogram-ai/Ideogram-4.6-dev-Comfy` 权重上跑 T2I / 编辑 / snapback / 64 镜阻断 / V22
  回退与 RenderSpec 还原；上述路径由假引擎、夹具与自动化测试覆盖。

## 产物

| 产物 | 大小 | SHA256 |
| --- | --- | --- |
| `dist\TelaDesktop-Setup-0.19.0.exe` | 24,144,825 B | `2325B4CA2FCAF12BC3553FF90B067CEDEB3B1FEDA207F3C0AF9DE7410A7B1068` |

安装包同时同步到 `F:\TelaStudio-发布\TelaDesktop-Setup-0.19.0.exe`（SHA256 相同）。
安装包未内置 tela 引擎与任何模型。

## 已知限制与 P2

- Ideogram 模型权重来自 gated Hugging Face 仓库，需先接受许可并 `huggingface-cli login`；
  应用内只提供手动下载指引，下载中心不代下。
- `snapback on` 在参数面板中会强制跟随参考图尺寸；直接导入的旧 spec 若同时写了
  `snapback: on` 与 `followRefSize: false`，需真机确认引擎行为（后续可补 V36 规则）。
- 0 张参考图时显式 `snapback on/off` 会把 flag 原样传给引擎，真机需确认引擎接受行为。
- masked inpaint（需 tela 0.5.24+）、Ideogram AI 提示词优化、`example:ideogram`、下载中心接入
  与专用 LoRA 校验留待 P2。
