# Tela Desktop 0.18.1 — checkpoint / LoRA 分类与搜索选择器

**发布日期**：2026-12-25

**安装包**：`TelaDesktop-Setup-0.18.1.exe`

## 亮点

- **模型选择弹窗**：工作台与故事板的 checkpoint / LoRA 不再用原生下拉平铺全部文件，
  改为共享选择弹窗：左侧「收藏 / 全部 / 文件夹 / 自动标签」，右侧搜索、来源筛选、排序与分组列表。
- **文件夹分类**：按角色目录（`diffusion_models/`、`loras/`）下第一层子目录分组；
  直接放在角色目录里的文件归「根目录」；ComfyUI 只读目录合并来的文件同样参与分类并标「外部目录」。
- **自动标签**：只根据文件名与扫描字段只读推导，不读取模型内容，也不写入 Spec——
  精度（INT8 / BF16 / NVFP4 等）、用途（T2VA / I2VA / FL2VA / L2VA / Ref2VA）、
  步数（`8step` / `8步` → 「8 步」）、加速（`turbo` / `lightx2v` / `anyflow` / `distill` 等 → 「加速」）。
- **搜索**：空格分词、多关键词 AND；匹配文件名、相对路径、文件夹、标签与别名（`8步` 能搜到 `8step`）、
  来源、`未剪枝`、`引擎无法加载`；与分类、来源筛选叠加。
- **排序与分页**：名称 / 最近修改 / 体积最大；每组先显示 200 条，底部「显示更多」继续加载。
- **收藏**：行首星标切换收藏，不触发选择；之后写入 `config/model-prefs.json`（后端持久化），
  重启后保留；收藏按绝对路径记录，文件移动或改名后失效；接口失败时星标回滚并提示。
- **不可加载 checkpoint**：默认隐藏，工具栏显示「显示 tela 无法加载的 (N)」开关；
  `ditLayout: unpruned` 在旧引擎上仍显示并带能力徽标，校验规则不变。
- **旧值保留**：当前值不在扫描结果里时，按钮与弹窗显示「旧值，请重选」/「未在模型目录中」，
  不改写 Spec；可点「清除选择」。LoRA 的 legacy `none` 仍正常显示。
- **键盘**：搜索框自动聚焦；↑↓、Home / End、Enter 选中、Esc 关闭。
- **故事板全局素材行修复**：侧栏 480px 下，「仅提示词」+ 尺寸修饰 + 4 个操作按钮原先会超出卡片，
  最右侧「删除」被裁切；现改为两行网格（操作按钮固定在第一行，可选控件下移），删除按钮不再越界。

## 验证

- 后端 `pytest`：**1467 passed**（新增 `tests/test_modelprefs.py`）。
- 前端 `tsc --noEmit`：0 error。
- `pnpm build` 通过（1803 modules；`index-DppIEqSY.js` 968,039 B / `index-CBXf6qqx.css` 132,277 B）。
- `build.ps1 -Version 0.18.1` 完整流水线通过：前端、PyInstaller、冒烟、NSIS 均成功。
- 冒烟 `/api/health` 返回 `version 0.18.1`（RTX 5090 / 驱动 621.47、引擎 installable）。
- **尚未执行**：真实 GUI 点击走查（搜索 / 分类 / 收藏 / 重启保留 / 故事板取值）；本次只做了自动化与构建验证。

## 产物

| 产物 | 大小 | SHA256 |
| --- | --- | --- |
| `dist\TelaDesktop-Setup-0.18.1.exe` | 23,123,716 B | `A8FD05DB27833EEC92251D7A6DE38212D5A6892DF5AA74B2CF20F420832D0F43` |

安装包同时同步到 `F:\TelaStudio-发布\TelaDesktop-Setup-0.18.1.exe`（SHA256 相同）。
安装包未内置 tela 引擎与任何模型。
