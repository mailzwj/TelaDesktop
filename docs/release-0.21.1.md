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

## 升级说明

- 引擎、模型与依赖没有变化，仍使用 tela 0.6.1；升级无需重新下载模型。
- 已有导演项目若使用旧版本生成的资产图，首次确认资产 / 提示词或开始渲染会被要求重新生成资产图、重新编译提示词。

## 验证

- `python -m pytest -q -p aclfix`：**1742 passed / 1 failed**。唯一失败项 `test_forest_source_records_sha256_for_every_file` 是工作区既有环境问题（Windows 检出把 `forest-laoli-h3/SKILL.md` 转成 CRLF，`SOURCE.md` 记录的是 LF 版），与本次改动无关。
- `pnpm exec tsc --noEmit`：0 error。
- `build.ps1 -Version 0.21.1` 完整流水线通过（前端 → PyInstaller → 冒烟 → NSIS）；冒烟健康检查通过，`/api/health` 为 `version 0.21.1`（源模式复测同为 0.21.1；RTX 5090 / 驱动 621.47、引擎 installable）。

## 产物

| 文件 | 大小 | SHA256 |
| --- | --- | --- |
| `dist\TelaDesktop-Setup-0.21.1.exe` | 24,469,791 B | `5C35AA2E933A62F21EA97A005CFB01598E3CD671E6E065BB2DA361469201D1CB` |

安装包同时同步到 `F:\TelaStudio-发布\TelaDesktop-Setup-0.21.1.exe`（SHA256 相同）。安装包未内置 tela 引擎，首次启动可在应用内下载。
