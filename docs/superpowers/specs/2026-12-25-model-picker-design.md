# Checkpoint / LoRA 分类与搜索选择器设计

> 状态：设计稿，待评审。日期：2026-12-25。基线：Tela Desktop `0.18.0`。
> 范围：工作台 `#/generate/workbench` 与故事板编辑器 `#/tools/storyboard/<id>` 的 checkpoint / LoRA 选择；其他页面的模型下拉本次不迁移。

## 摘要

- 用共享的「模型选择弹窗」替换工作台与故事板的 checkpoint / LoRA 原生 `<select>`：左侧按收藏、全部、文件夹、自动标签分类，右侧是搜索、来源/可用性筛选、排序与列表。
- 分类来自现有扫描结果：角色目录下的第一层文件夹、文件名中的精度/步数/用途 token、来源与 DiT 布局标记。不读取 LoRA 内容，不改变扫描逻辑，不把分类写进 Spec。
- 收藏保存到后端 `config/model-prefs.json`，通过 `GET /api/models/prefs` 与 `POST /api/models/favorite` 读写。不写浏览器 `localStorage`（窗口模式默认随机端口，origin 不稳定）。
- 模型值的生成规则从 `web/src/components/workbench/ParamsPanel.tsx` 与 `web/src/components/storyboard/ModelCard.tsx` 收敛到 `web/src/lib/modelOptions.ts`，值与现在完全一致：主根顶层文件传文件名，其余传绝对路径；校验、命令生成、引擎参数不变。
- 本次只做单选。多选、拼音搜索、手工标签/别名、其它页面及 LoRA 内容级兼容性检测不在范围。

## 1. 现状与问题

- 工作台（`web/src/components/workbench/ParamsPanel.tsx`）和故事板（`web/src/components/storyboard/ModelCard.tsx`）用原生 `<select>` 展示 `roles.diffusion` / `roles.lora`。列表平铺了主模型根与显式配置的 ComfyUI 只读目录中的全部文件（`app/models.py` 的 `scan_models` 递归扫描），只按角色区分，没有搜索、子分类、收藏。
- 两个页面各自维护一份取值规则 `toOptions` / `roleOptions`。值必须精确匹配：只有主根角色目录的顶层文件能传裸文件名；嵌套文件与外部目录文件必须传绝对路径。两处规则一旦漂移，选中的模型会无法加载。
- `withCurrent` 保留已选但不在扫描结果中的值，标注「旧值，请重选」或「未在模型目录中」。新选择器必须保留这个行为。
- `ParamsPanel` 的 `chooseCheckpoint` 选中后按文件精度对齐 `quant.dit`；`ModelCard` 通过 `supportsUnpruned` 标记未剪枝模型。这些行为需要原样保留。
- `diffusionOptions` / `roleOptions` 还从 `ModelCard.tsx` 导出，供 `Storyboard.tsx`、`Dub.tsx`、`Inpaint.tsx` 使用；迁移后导入路径需要同步修改，保持它们的标签与值不变。
- 现有模态框组件 `Modal`（`web/src/components/ui.tsx`）与「从作品库选」弹窗（`web/src/components/library/LibraryPickerDialog.tsx`）提供了可复用的搜索、筛选、弹窗模式。项目没有 Radix Popover 依赖。

## 2. 目标与非目标

### 2.1 目标

- 在几百个 checkpoint / LoRA 中，用户能通过搜索、文件夹分类、自动标签、来源筛选和收藏快速定位目标模型。
- 两个页面的选择值、校验结果、命令预览与引擎参数保持不变。
- 收藏重启后保留；选择器可在后续平滑接入其余页面。

### 2.2 非目标

- 不新增模型扫描、下载或内容解析逻辑；不做 LoRA 与 checkpoint 的兼容性判定。
- 不迁移配音、局部重绘、`tela serve`、MV、极简生成、模型资产页的下拉。
- 不做人工分类、别名、手工标签、拼音搜索、多选 LoRA。
- 不修改 `/api/models` 的返回结构（扫描缓存保持现状）。

## 3. 关键决策

### D1：共享弹窗选择器，不在原生 `<select>` 上打补丁

- 采用 `Modal` + 左侧分类 + 右侧列表。弹窗空间足够放分类、标签、路径/大小等元数据与收藏；与现有「从作品库选」一致；无需引入新依赖。
- 不采用内嵌浮层：工作台卡片空间有限，自建弹层要处理定位、滚动、焦点与遮挡，且放不下分类导航。
- 不采用原生 `<select>` + `<optgroup>`：浏览器原生下拉不能输入搜索、不能展示徽标或收藏，无法解决选项过多的问题。

### D2：分类 = 文件夹 + 自动标签，均为只读派生

- 文件夹取角色目录（`diffusion_models/`、`loras/` 或 `lora/`）后的第一层子目录；直接放在角色目录里的文件归「根目录」。更深层路径作为行的子路径展示并参与搜索。
- 自动标签只从文件名与扫描字段派生：精度、加速/步数、用途（T2VA/I2VA/FL2VA/L2VA/Ref2VA）。它们不写入任何文件，也不进入 Spec。
- 来源（主目录/外部目录）、未剪枝、引擎无法加载作为行徽标与筛选维度，不伪装成语义标签。
- 不做手工分类/别名；收藏是唯一需要持久化的用户输入。

### D3：收藏存后端，不放 localStorage

- 窗口模式默认随机端口，`localStorage` 以 origin 隔离，重启应用后会丢；多页面同步也不便。
- 收藏写入 `config/model-prefs.json`，由服务端进程内锁保护、原子写入；不进 `settings.json`，避免与设置表单的整体提交耦合。
- 提供 `GET /api/models/prefs` 与 `POST /api/models/favorite`，前端在弹窗内查询与切换。

### D4：取值规则收敛为共享模块

- 新增 `web/src/lib/modelOptions.ts`，统一生成 `{ value, label, broken, ... }` 选项。值的规则与现在等价：`entry.isPrimary && entry.engineResolvable`（等价于主根角色目录顶层）时写裸文件名，否则写条目绝对路径。
- 保留 `withCurrent` 的旧值/缺失值处理，并继续对 LoRA 的保留值 `none` 按「不挂载」处理（旧草稿可能仍带这个值）。
- 旧调用方（故事板、配音、局部重绘）继续使用 `value` / `label` / `broken` 字段；新增字段供选择器使用。迁移时同步更新它们的导入路径，不改变行为。

### D5：单选、点击即生效

- 行点击即选中并关闭弹窗；收藏星标与行点击分离。这样不用为一次选择多按一次「确定」。
- checkpoint 提供「清除选择」（写回空字符串）；LoRA 通过移除行清除。
- 「添加 LoRA」不再默认塞入第一个文件，而是打开选择器；选中后追加 `{ path, strength: 1 }`。
- 多选、批量添加留到后续；本次单选已覆盖核心痛点。

## 4. 数据与分类规则

### 4.1 输入数据

直接使用 `/api/models` 返回的 `ModelEntry`（`web/src/lib/types.ts`）：

- 名称、`relPath`、绝对 `path`、`root`、`isPrimary`、`role`、`sizeBytes`、`modifiedAt`。
- `precision`（来自文件名正则）、`quant`。
- DiT：`ditLayout`（`pruned` / `unpruned` / `unsupported`）、`engineLoadable`。
- `engineResolvable` 由扫描器标记。

没有新增字段。

### 4.2 文件夹

- 用 `relPath` 去掉第一段（角色目录名）后，按 `/` 切分：第一段是文件夹分类；没有剩余目录则归「根目录」。
- 行内显示剩余路径（含更深的子目录与文件名）；搜索覆盖完整 `relPath`。
- 仅在读取时派生，不持久化。

### 4.3 自动标签

从文件名按大小写不敏感、按非字母数字边界匹配（只做保守识别；UI 明确标「自动标签」）：

| 标签 | 识别 | 显示与搜索 |
| --- | --- | --- |
| 精度 | `entry.precision`：`int4` / `int8` / `w4a8` / `w4a4` / `bf16` / `fp16` / `fp32` / `nvfp4` / `nvfp4a8` | `INT8` 等 |
| 用途 | `t2va` / `i2va` / `fl2va` / `l2va` / `ref2va` | `T2VA` 等 |
| 步数 | 名称中的 `Nstep` / `N steps` / `N步`（N 为 1–3 位数字，允许连字符或下划线） | `8 步`；搜索别名含 `8step`、`8-step`、`8 steps` |
| 加速 | `turbo` / `lightx2v` / `anyflow` / `distill` / `lightning` / `lcm` / `hyper` | `加速`；搜索别名含触发词 |

- `未剪枝` 来自 `ditLayout === "unpruned"`；`外部目录` 来自 `!isPrimary`；`引擎无法加载` 来自 `engineLoadable === false`。三者是徽标/筛选维度：`外部目录` 走工具栏来源筛选，`引擎无法加载` 走可用性开关，`未剪枝` 只作为徽标与搜索词，不参与左侧「自动标签」计数。
- 这些规则只作用于文件名（不读文件夹名作为标签，文件夹已可单独分类）；目录名仍可被搜索。
- 不解析 safetensors 元数据或 LoRA 头；标签可能有误报，因此不作为兼容性结论。真正的可用性仍以 `engineLoadable` 与校验规则为准。

### 4.4 来源与可用性

- 来源筛选：全部 / 主目录 / 外部目录（`isPrimary`）。
- checkpoint：`engineLoadable === false` 的条目默认隐藏；工具栏显示「显示 tela 无法加载的 (N)」开关，默认关闭。打开后条目以「引擎无法加载」徽标显示。`engineLoadable === null`（读不到头）不隐藏。
- `unpruned` 在当前引擎低于 0.5.21 时仍显示、仍可选择，但带「未剪枝（需 tela 0.5.21+）」徽标；校验规则保持原样。
- LoRA 不做加载兼容性判断（现状如此）。

### 4.5 搜索

- 输入 trim、转小写，按空白（含全角空格）分词；每个 token 都必须命中（AND）。
- 命中范围：文件名、完整相对路径（含角色目录与所有子目录）、文件夹、自动标签及其别名、精度、来源文字（`主目录` / `外部目录`）、`未剪枝` / `unpruned`、`引擎无法加载`。
- 不搜绝对根路径，避免把整台机器的目录名带进结果。
- 搜索与左侧分类、来源筛选、可用性开关叠加；搜索不改变左侧计数。

### 4.6 排序与分页

- 排序：名称（默认，不区分大小写）、最近修改（`modifiedAt` 倒序）、体积（倒序）。副排序一律名称。
- 分类为「全部」或「收藏」时，按文件夹分组显示（根目录在前，其余按名称排序）；分类为某个文件夹或标签时平铺。
- 每次渲染 200 行，底部「显示更多」再追加 200；搜索/筛选/分类变化时重置。
- 左侧计数基于「可用性开关 + 来源筛选」后的集合、在分类与搜索之前计算；避免输入搜索词时数字跳动。

## 5. 交互设计

### 5.1 触发按钮

- 在原字段位置用 `<button>` 替代 `<select>`（保留 `data-field`、标签与 hint）。按钮显示当前模型的文件名与关键徽标，完整路径放在 `title`/tooltip 中。
- checkpoint 未选择时显示「（未选择）」或按现有空态提示；候选为空时显示无模型提示，不打开弹窗。
- LoRA 每行显示当前文件名 + 强度 + 模式 + 移除；没有当前文件时显示「选择 LoRA」。
- 触发器有 `aria-haspopup="dialog"`；弹窗关闭后焦点回到触发按钮。
- 字段下的统计/模型根/未剪枝说明保持现有文案与位置。

### 5.2 弹窗布局

- `Modal`（`size="xl"`；必要时加宽样式），标题「选择 checkpoint」或「选择 LoRA」；描述显示角色与模型总数。
- 顶部工具栏：搜索框（自动聚焦）、来源下拉、排序下拉、可用性开关（仅 checkpoint 且存在不可加载项时显示）、结果计数。
- 左侧分类栏：收藏 / 全部 / 文件夹（含根目录）/ 自动标签。单选，带计数，可滚动。收藏使用星标图标。
- 右侧：若当前值不在候选集，先显示警告条；其下是分组/平铺列表；底部「显示更多」。
- 底部：当前值说明、取消（关闭）、checkpoint 的「清除选择」。

收藏筛选只放在左侧分类栏，不在工具栏重复一个开关。来源筛选与可用性开关在工具栏。

### 5.3 列表行

- 左侧收藏星标（`aria-pressed`）；中间两行：第一行文件名 + 徽标（精度、步数、加速、用途、未剪枝、外部目录、引擎无法加载），第二行剩余子路径（若有）与体积；悬停显示绝对路径与修改时间。
- 当前值已选中的行加勾选样式（`aria-current`）。可加载性警告行用警告色。整个行是按钮；星标阻止冒泡。
- 文件重名（不同文件夹）时以第二行路径区分；React key 用 `value`（绝对路径/裸名）而非 name，避免重复 key。

### 5.4 当前值、旧值与特殊值

- 当前值在候选中：正常显示并高亮。
- 当前值不在候选中：顶部警告条显示现有值（复用 `withCurrent` 的「旧值，请重选」/「未在模型目录中」文案），不自动改写 Spec；用户主动选择或清除才会变。
- LoRA 的 `none` 视为已知的「不挂载」值，不显示为缺失；也不提供从弹窗新选 `none`（行可移除）。
- 选择与清除都调用调用方传入的回调，沿用 `chooseCheckpoint`（对齐 `quant.dit`）或 `setCheckpoint`。

### 5.5 空态、加载与错误

- 模型扫描中：显示加载样式；扫描失败：提示可到设置里确认模型根（沿用现有文案）；角色目录为空：显示「diffusion_models / loras 里没有模型」。
- 筛选/搜索无结果：显示「没有匹配的模型」，提供「清空筛选」重置搜索与分类。
- 收藏请求失败：星标回滚，toast 显示错误（复用 `toast.error`）；弹窗仍可用。

### 5.6 键盘与可访问性

- 搜索框自动聚焦；↑/↓ 在可见行间移动高亮，Home/End 首尾，Enter 应用高亮项，Esc 关闭（`Modal` 负责）。
- 搜索或筛选后高亮越界时回到第一项/清空。
- 分类栏按钮可 Tab 聚焦，当前分类 `aria-pressed`；列表用 listbox/option 语义（或等价的按钮列表），星标有可读标签（「收藏 模型名」/「取消收藏 模型名」）。
- 不要求拖拽、多选或右键菜单。

## 6. 后端

### 6.1 存储

- 文件：`config_dir() / "model-prefs.json"`。结构：`{ "version": 1, "favorites": ["C:/..."] }`。
- 新增 `app/modelprefs.py`，类名 `ModelPrefs`：
  - 进程内 `threading.Lock` 保护读改写；用现有 `atomic_write_json` 原子写。
  - 懒加载；文件缺失或 JSON 损坏时按空列表处理并记录 warning（不删除原文件，下一次写入覆盖）。
  - `favorites()` 返回副本；`set_favorite(path, favorite)` 更新并返回完整列表；取消不存在的收藏是幂等的。
  - 路径校验：非空、绝对路径、长度 ≤ 4096；按 `os.path.normcase` 做大小写不敏感去重；保留调用方传入的绝对路径字符串（不 `resolve()`，避免网络盘/符号链接意外改写）。上限 10000 条，超出拒绝。
- 不进入 `settings.json`。路径不是密钥，诊断包无需额外脱敏；沿用 `data_root()` 布局。
- 启动时在服务上下文中创建实例，与其它 store 一致。

### 6.2 API

| 方法 | 路径 | 请求 | 响应 |
| --- | --- | --- | --- |
| GET | `/api/models/prefs` | — | `{ "favorites": ["C:/..."] }` |
| POST | `/api/models/favorite` | `{ "path": "C:/...", "favorite": true }` | `{ "favorites": [...] }` |

- 响应直接返回完整收藏数组，前端覆盖缓存；重复调用幂等。
- 错误使用现有错误信封 `{ error: { code, message, detail } }`：`MODEL_FAVORITE_PATH_INVALID`（空/相对/过长/超过上限）→ 400。无新鉴权，沿用现有 `/api` 会话中间件与来源校验。
- 不校验文件此刻是否存在：网络盘/可移动盘可能暂时离线；界面只对扫描到的条目提供星标。

### 6.3 文档

- `docs/api.md` 增加两条端点与错误码。
- `docs/usage.md` 增加「模型选择」小节：分类来源、自动标签识别规则、收藏文件位置与移动/改名失效说明、不可加载检查点的隐藏与显示。
- `features.md` 更新 B09（LoRA 管理）的已实现描述：仍无独立管理页，但选择器支持搜索/分类/收藏。按交付情况更新 `README.md` 的功能列表。

## 7. 前端实现边界

### 7.1 新增

- `web/src/lib/modelOptions.ts` — 共享取值与选项构造（替代两处 `toOptions` / `roleOptions`，并保留 `withCurrent`）；返回值兼容现有 `{value,label,broken}` 调用方，另带 `entry` 等字段。
- `web/src/lib/modelTags.ts` — 文件夹、自动标签、来源、搜索匹配、过滤/排序/分页纯函数。
- `web/src/components/models/ModelPickerDialog.tsx` — 弹窗主体（含收藏查询与切换）。
- `web/src/components/models/ModelPickerButton.tsx` — 触发按钮（可选拆分；若拆，状态由调用方传入）。

### 7.2 修改

- `web/src/components/workbench/ParamsPanel.tsx`：checkpoint 与 LoRA 的 `<select>` 换成触发按钮 + 弹窗；LoRA「添加」打开选择器；删除本地 `toOptions` / `withCurrent`；`chooseCheckpoint` 的 `quant.dit` 对齐保留。
- `web/src/components/storyboard/ModelCard.tsx`：checkpoint / LoRA 同样迁移；删除本地 `roleOptions` / `withCurrent`；保留 `supportsUnpruned`。
- `web/src/pages/Storyboard.tsx`、`web/src/pages/Dub.tsx`、`web/src/pages/Inpaint.tsx`：把 `diffusionOptions` / `roleOptions` 的导入改到 `lib/modelOptions`，行为与标签不变（它们的下拉控件本次不换）。
- `web/src/lib/api.ts`、`web/src/lib/types.ts`：加收藏查询/切换方法与 `ModelPrefs` 类型。
- `web/src/styles.css`：新增弹窗布局与行样式，复用现有设计令牌；不引入新颜色体系。
- `app/server.py`：注册两个端点并接入 `ModelPrefs`。
- 文档见 6.3。
- 不需要改 `app/models.py`、`app/validate.py`、`app/command.py`、`app/spec.py`。

### 7.3 组件接口（建议）

```ts
// lib/modelOptions.ts
export interface ModelOption {
  value: string;          // 写进 Spec 的值
  label: string;          // 既有调用方使用的显示文本
  broken: boolean;        // 引擎无法加载
  entry: ModelEntry;      // 原始扫描条目（供分类/展示）
  unpruned: boolean;
  external: boolean;
}
export function roleOptions(
  catalog: ModelCatalog | undefined,
  role: string,
  options?: { supportsUnpruned?: boolean },
): ModelOption[];
export function diffusionOptions(catalog: ModelCatalog | undefined): ModelOption[];
export function resolveCurrent(options: ModelOption[], current: string): {
  option: ModelOption | null;
  missing: boolean;
  label: string;
};
```

- `ModelPickerDialog` 建议 props：`open`、`onOpenChange`、`role`、`options`、`value`、`onPick(value)`、`supportsUnpruned`、`title`、`allowClear`。收藏通过 `api` 自行查询/变更；`options` 由调用方的 `useModels` 查询生成。
- `roleOptions` / `diffusionOptions` 对不传能力参数的旧调用方（Dub、Inpaint、Storyboard 的现有下拉）保持现状标签；需要能力文案的调用方可传 `supportsUnpruned`，或在选择器内按徽标展示。

## 8. 测试与验收

### 8.1 自动化

- 新增 `tests/test_modelprefs.py`：
  - 空文件/损坏文件读取为空且不抛错；写入后能读回。
  - 添加、取消收藏；重复添加不重复；大小写不同的同一路径只算一条。
  - 相对路径、空路径、超长路径、超过上限时拒绝并报错；取消不存在的路径幂等。
  - 原子写后文件可被重新解析；并发切换不丢更新（至少线程级别的交错测试）。
  - API：`GET /api/models/prefs` 初始为空；`POST /api/models/favorite` 返回新的收藏列表；非法请求返回 400 与错误信封；沿用现有会话鉴权测试模式。
- 后端全量 `python -m pytest -q` 通过。
- 前端 `pnpm exec tsc --noEmit`、`pnpm build` 通过。
- 不新增前端测试运行器（项目当前没有）；纯函数由类型检查和手工走查覆盖。

### 8.2 手工走查（在开发模式下）

1. 工作台选择 checkpoint / 添加 LoRA：搜索中文文件夹名、`ref2va`、`8步`；分类、来源、排序、分页与「显示更多」行为正确。
2. 选中的值写入 Spec 与旧下拉相同；命令预览 / `/api/validate` 结果不变；checkpoint 选中后 `quant.dit` 仍自动对齐。
3. 故事板：选择、保存、重开同一故事板后值仍在；`supportsUnpruned` 徽标正确。
4. 收藏：星标后重启应用仍保留；取消收藏；收藏文件离线时记录仍在但不显示；接口失败时星标回滚并提示。
5. 旧草稿：缺失路径、旧裸文件名、LoRA `none`、未剪枝模型均按设计显示，不被静默改写。
6. 数量：在数百个 LoRA 的目录下弹窗渲染和搜索不卡顿；200 条分页生效。
7. 可访问性：仅键盘可以完成搜索、选择、收藏切换、关闭；焦点回到触发按钮。

## 9. 风险与取舍

- **标签误报**：文件名 token 只能近似识别。UI 标「自动标签」，不用于兼容性判定；文件夹与搜索仍可独立使用。
- **默认隐藏不可加载 checkpoint**：可能让用户以为模型消失；工具栏显示隐藏数量与开关，模型根缺失时仍给出路径提示。
- **收藏随移动/改名失效**：按绝对路径存储的必然结果；文档写明。未做按文件名回退，避免同名误认。
- **路径表示差异**：收藏按绝对路径大小写不敏感匹配；目录别名/符号链接或不同斜杠写法可能导致不同记录，属已知限制。
- **其他页面未迁移**：Dub / Inpaint / Serve / MV / 极简 / 模型资产页仍是原生下拉（导入路径变更不影响其界面）；后续复用选择器组件即可。
- **无前端单测**：纯函数逻辑依赖手工走查；实现时把规则集中在 `modelTags.ts`，便于后续补测试。

## 10. 后续（不在本次）

- 把同一选择器接入配音、局部重绘、`tela serve`、MV、极简生成与模型资产页。
- 多选 LoRA 与批量添加。
- 手工标签/别名/隐藏、收藏导入导出。
- 拼音搜索、模糊匹配。
- 基于 LoRA 张量头的兼容性标记（与 `engineLoadable` 类似的只读探测）。
