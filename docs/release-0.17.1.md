# Tela Desktop 0.17.1 — MV 修复与音色克隆模型切换

**发布日期**：2026-12-23

**安装包**：`TelaDesktop-Setup-0.17.1.exe`

## 亮点

- **MV 素材路径支持非常规字符**：歌曲、歌手形象参考图、输出路径里出现 `%`、`&`、`'`、
  `#`、括号等字符时，不再直接交给引擎的 ffprobe / ffmpeg；应用会把它们映射到任务私有的
  ASCII 别名工作区，成功后成品再移回用户原路径。
- **修复 ComfyUI 模型「开始生成」直接报错**：MV 分镜页选择 ComfyUI 只读目录里的
  `minimax_h3_ref2va_int8_convrot.safetensors` 等模型后，项目会保存引擎可直接打开的绝对路径；
  旧项目若仍保存裸文件名，提交任务时也会按当前模型目录自动改写，不再被入队校验拦下。
- **MV「渲染设置」展示模型依赖**：分镜页与项目页的渲染设置新增依赖状态条与「必读」弹窗，
  复用极简生成的固定参数、六项依赖模型与目录结构；依赖缺失时阻断「开始生成 / 继续生成」，
  切换基础模型后会重新探测。同一版本重新构建安装包。
- **音色克隆模型切换（同版本重打包）**：音色克隆模型检测路径调整为 `audio_models/tts`，
  页面可从下拉框切换 IndexTTS2.5 / CosyVoice3 等 TTS 模型，语言列表随模型元数据更新，
  并按模型能力裁剪 `interval_silence_ms` / 语言 / 种子参数（修复 CosyVoice3 参数报错）。

## MV 素材路径

`app/pathalias.py` 原来只在路径含非 ASCII 字符时才创建别名工作区。现在判断条件改为
「安全路径」：只有 ASCII 字母、数字、空格以及路径结构必需的 `._-\/:` 才走原来的快速路径，
其余字符（中文、emoji、`%`、`&`、`'`、`#`、括号等）都进入别名工作区。

这一改动的直接原因之一是 ffmpeg 的 image2 解复用器会把图片路径中的 `%03d` 当成序列模板：
真实存在的 `100%03d.png` 会让 ffprobe / ffmpeg 报
`Could find no file with path ... and index in the range 0-4`。此外，复制命令时容易出问题的
ASCII 标点也一并纳入兜底。别名层覆盖参考素材、首尾帧、`--audio`、画布 / 遮罩与 `-o`，
输出别名成功后会迁回 `spec.output.dir` 与用户指定的文件名。

## MV 基础模型

- `/api/mv/options` 的每个模型新增引擎可直接使用的 `value` 与 `external` 标记；
  `defaultCheckpoint` 也改为 `value`。主模型根顶层文件仍传裸文件名，ComfyUI 外部根或
  子目录文件传绝对路径。
- 分镜页与项目页的模型下拉框使用 `value`，外部目录模型会标「外部目录」；旧项目里
  无法匹配的裸文件名仍会显示为旧值并提示重新选择。
- `build_shot_spec()` 在提交任务前再次按当前模型目录解析 `checkpoint`，因此升级前
  保存、仍带裸文件名的项目也能直接继续生成。
- 抽出 `engine_model_value()` 供工作台、极简生成与 MV 共用，避免三处对「引擎能打开的值」
  给出不同答案。

## 同版本重打包（2026-12-24）：音色克隆模型目录与切换、系统通知与作品库修复

- 模型检测路径改为 `{TELA_MODELS}/audio_models/tts/<模型目录>/`，旧顶层
  `audio_models/IndexTTS2.5-GGUF` 不再被识别。
- 扫描 `audio_models/tts` 的每个子目录，从 GGUF 文件头读取
  `audiocpp.model_spec.*` 元数据（模型家族、任务、语言）；只列出任务包含 `clone` 的模型，
  无法读取元数据时交给 audio.cpp 自动识别，默认模型优先 `IndexTTS2.5-GGUF`。
- `/api/audio/status` 新增 `models.clones`（全部可选模型）与 `models.ttsRoot`；
  `POST /api/audio/clone` 支持 `model`（`tts` 下的裸目录名）；任务 `spec.cloneModel` /
  `spec.family` 记录所选模型，重试与队列导入沿用同一模型。
- 音色克隆页新增「克隆模型」下拉框，切换后语言选项随模型语言列表更新；运行环境卡片
  列出全部已检测到的 TTS 模型与 `audio_models/tts` 目录。
- **修复选择 CosyVoice3 后报错**：`interval_silence_ms` 是 IndexTTS 专用请求参数，
  CosyVoice3 会以 `unknown CosyVoice3 request option` 拒绝。现在从 GGUF 模型规格读取
  `options.request`，只传入模型声明支持的参数（`interval_silence_ms`、`--language`、
  `--seed`）；CosyVoice3 的语言由模型自行判断，界面在模型不支持时禁用语言 / 种子输入。
  旧模型没有规格时继续按 IndexTTS2 兼容模式处理。
- **修复「无故」渲染失败系统通知**：引擎缺失 / 无法启动（`JOB_ENGINE_MISSING` /
  `JOB_ENGINE_UNAVAILABLE`）属于任务真正开始前的预检错误，过去仍会弹
  「渲染失败 · 没有可用的 tela 引擎」的 Windows 通知。现在这类错误只写入任务错误与队列，
  不再发系统通知；任务完成 / 真正渲染失败 / 取消的通知保持不变。
- **修复作品库扫描崩溃**：音频任务的 `spec.model` 是模型路径字符串，而渲染任务把它当作
  对象；作品库启动扫描在音频产出进入输出目录后抛出
  `AttributeError: 'str' object has no attribute 'get'`，导致整次索引失败。现在按字段类型
  安全读取 `model` / `output` / `prompt`，音频任务与旧任务也能正常索引。
- 文档同步更新：[docs/api.md](docs/api.md)、[docs/usage.md](docs/usage.md)、README。

## 验证

- 后端 `pytest`：**1433 passed**。
- 前端 `tsc --noEmit`：0 error。
- `pnpm build` 通过（1798 modules，bundle 945.77 kB / CSS 126.98 kB）。
- `build.ps1 -Version 0.17.1` 完整流水线通过：前端、PyInstaller、冒烟、NSIS 均成功。
- 冒烟 `/api/health` 返回 `version 0.17.1`（RTX 5090 / 驱动 621.47、引擎 installable）。
- 前端生产构建产物：`index-w0ckQdoE.js` 945.77 kB / `index-lD8ny4pL.css` 126.98 kB。
- 真机复现：ffmpeg / ffprobe 对 `100%03d.png` 报 image2 序列找不到；同一文件经别名工作区
  变成 `in-1.png` 后可正常探测。
- 真实 GGUF 元数据探测：本机 `audio_models/tts` 下识别到 `IndexTTS2.5-GGUF`
  （`index_tts2`）与 `CosyVoice3-GGUF`（`cosyvoice3`）；audio.cpp CLI 无 `--family`
  时也能从模型头自动识别家族。
- 真机音色克隆冒烟：用 1 秒参考音频 + 文本「你好」分别调用真实
  `CosyVoice3-GGUF`（不传 `--language` / `interval_silence_ms`，传 `--seed 7`）与
  `IndexTTS2.5-GGUF`（保留 `--language` / `interval_silence_ms` / `--seed`），均退出码 0
  并生成非空 WAV；修复前 CosyVoice3 在参数校验阶段即失败。
- 真机作品库扫描：用安装版现有音频 / 渲染任务与输出目录在临时作品库中扫描，95 项全部
  成功索引，不再出现 `AttributeError: 'str' object has no attribute 'get'`。
- 自动化覆盖：非常规 ASCII 路径的检测与别名、ComfyUI 模型转绝对路径、旧项目裸文件名
  解析、`/api/mv/options` 的 `value` / `external` 与 `defaultCheckpoint`；音频侧覆盖
  `tts` 目录扫描、GGUF 家族 / 任务 / 语言 / 请求参数读取、模型切换、未知模型与路径穿越
  拒绝、按模型能力裁剪命令行参数、任务 Spec / 命令构造、重试沿用与接口转发；通知侧覆盖
  引擎缺失失败不发系统通知，作品库覆盖音频 `spec.model` 为字符串时仍能完成索引。
- **尚未执行**：用真实 Ref2VA 模型跑一条含 `%` 素材路径的完整 MV 逐镜渲染。

## 产物

| 产物 | 大小 | SHA256 |
| --- | --- | --- |
| `dist\TelaDesktop-Setup-0.17.1.exe` | 23,112,307 B | `C51D71E67CEA76B2C87DD70FBB4CF82A39DBD35994AC1E7112F2758B0D8BE6C8` |

安装包同时同步到 `F:\TelaStudio-发布\TelaDesktop-Setup-0.17.1.exe`（SHA256 相同）。
安装包未内置 tela 引擎、audio.cpp 依赖与任何模型。
