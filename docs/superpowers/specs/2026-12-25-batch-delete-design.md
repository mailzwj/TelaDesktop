# 任务队列 / 作品库批量删除设计

> 状态：已评审。日期：2026-12-25。基线：Tela Desktop `0.18.1`。

## 摘要

- 任务队列与作品库增加**选择模式**：头部按钮进入，条目出现复选框，列表上方出现
  「已选 N 项 / 全选 / 删除选中 / 退出批量」操作条。
- 全选只覆盖**当前已加载**的结果；筛选、搜索变化时清空选择。队列只允许选择已结束的任务
  （运行中 / 排队中不可选），作品库的**批量删除只移除索引，不删除磁盘文件**。
- 新增 `POST /api/jobs/batch-delete` 与 `POST /api/library/batch-delete`，一次请求返回成功与
  逐项失败明细；不提供跨筛选全选、删文件、先取消再删或撤销。
- 删除成功后刷新列表；全部成功时退出选择模式，部分失败时保留失败项被选中并提示数量。

## 1. 现状

- `web/src/pages/Queue.tsx` 只支持单条删除：选中任务详情里的「删除」→ 确认弹窗 →
  `DELETE /api/jobs/{id}`。前端 `QueueActions` 对 `queued` / `running` 隐藏删除按钮；
  后端 `jobs_delete` 再检查一次，活动任务返回 `409 JOB_ACTIVE`。任务删除只移除记录与日志，
  不动产物文件。
- `web/src/pages/Library.tsx` 只支持单条「移除」→ `DELETE /api/library/{id}`，
  `delete_file` 默认 false（界面始终传 false）。后端 `LibraryStore.delete` 在保留文件时写入
  `dismissed` 表，避免下次扫描把作品重新索引回来。
- 作品库列表：`GET /api/library` 单次最多返回 200 条（`app/library.py` 的 limit 上限），
  UI 用 `limit` 递增配合「加载更多」；队列：`GET /api/jobs` 默认/最多返回 200 条。
- 两个列表页目前都没有选择状态、批量操作条或复选框；`LibraryCard` / `JobList` 的行本身是
  `<button>`，批量模式需要避免把复选框嵌在按钮里。

## 2. 目标与非目标

### 目标

- 用少量点击清理多个已结束任务记录，以及从作品库移除多件已索引作品。
- 批量操作与单条操作语义一致：队列不吃产物文件，作品库不删磁盘文件。
- 一次请求返回逐项结果，部分失败可见、可重试；服务端状态保护仍然生效。
- 选择只覆盖当前加载结果，避免误删不可见的条目。

### 非目标

- 跨筛选 / 跨分页全选、普通用户不可见的后台全量删除。
- 批量删除磁盘产物、回收站、撤销。
- 先取消运行中任务再删除，或批量取消 / 重试 / 改标签。
- 键盘范围选择、拖拽选择。

## 3. 关键决策

### D1：进入选择模式，不常驻复选框

- 头部按钮进入批量模式；普通模式下界面与现在相同，不改变卡片/列表的日常外观。
- 选择模式下，点击条目本身切换选中，不再打开 / 切换详情；复选框与条目按钮同级（不嵌套），
  既有详情区保持不变。
- 列表上方显示操作条；`退出批量` 清空选择并回到普通模式。

### D2：只选择当前已加载的结果

- 队列用 `useJobs(statusFilter)` 返回的最近 200 条；作品库用当前 `items`（分页加载）。
- 切换状态 / 搜索 / 类型 / 模式 / 收藏 / 排序时清空选择；「加载更多」后新条目默认不选，
  用户再次点全选才会选中它们。
- 列表刷新后，选中集合中已不存在的 id 会被清掉，保证不会删除不在当前结果里的记录。

### D3：队列活动任务不可选

- 状态为 `queued` / `running` 的条目复选框禁用，并给出「需先取消」提示；全选只选可删除任务。
- 后端批量端点仍逐条检查：活动任务进入 `failed`（`JOB_ACTIVE`），不会因为绕过前端而误删。

### D4：作品库批量只移除索引

- 批量端点不接受 `delete_file`，固定 `delete_file=False`，复用 `LibraryStore.delete` 的
  `dismissed` 标记；磁盘产物与 sidecar 文件保留。
- 单条「移除」保持现状；用户确实要删磁盘文件时仍走现有单条 API 的能力（本次界面不提供）。

### D5：两个批量端点，部分成功返回明细

- 不使用前端循环单条 DELETE：一次网络请求、服务端统一做状态检查与事件发布。
- 逐条执行、不提供事务回滚。响应：
  `{ deleted: string[], deletedCount: number, failed: [{ id, code, message }] }`。
- 空 `ids` 或超过 500 项返回 400：队列 `JOB_BATCH_INVALID`，作品库 `LIBRARY_BATCH_INVALID`。
- 队列删除成功时逐条发布 `job.deleted`；作品库沿用现有无事件行为。

## 4. 接口

| 方法 | 路径 | 请求 | 响应 |
| --- | --- | --- | --- |
| POST | `/api/jobs/batch-delete` | `{ "ids": ["..."] }` | `{ deleted, deletedCount, failed }` |
| POST | `/api/library/batch-delete` | `{ "ids": ["..."] }` | `{ deleted, deletedCount, failed }` |

- `ids` 去重并保持传入顺序；上限 500。
- 队列逐条：先 `ctx.jobs.get`，不存在 → `failed`（`JOB_NOT_FOUND`）；状态为
  `queued` / `running` → `failed`（`JOB_ACTIVE`）；否则 `ctx.jobs.delete` 并发布
  `job.deleted`。删除期间的意外异常也进入 `failed`（不伪造成功）。
- 作品库逐条调用 `ctx.library.delete(id, delete_file=False)`；`KeyError` →
  `LIBRARY_NOT_FOUND`，`OSError` → `LIBRARY_DELETE_FAILED`，其余异常 →
  `LIBRARY_DELETE_FAILED`（带原因）。
- 端点定义为静态路径，放在 `/api/jobs/{job_id}`、`/api/library/{item_id}` 动态路由之前。
- 错误信封沿用 `{ error: { code, message, detail } }`；两个新错误码登记进 400 组。

## 5. 前端交互

### 5.1 共用行为

- 头部按钮：队列「批量删除」，作品库「批量移除」。进入后按钮变为「退出批量」（或由操作条提供
  两个入口保持一致，只保留一处退出）。
- 操作条内容：已选数量、`全选` / `取消全选`、`删除选中`（0 项时禁用）、`退出批量`。
- 队列全选只选可删除且已加载的任务；作品库全选选当前已加载的全部条目。
- 确认弹窗复用 `ConfirmDialog`（danger）：
  - 队列：`删除选中的任务记录`，说明记录与日志会删除、产物文件保留、活动任务不可选。
  - 作品库：`从作品库移除选中的作品`，说明只从索引移除、磁盘文件保留。
- 删除中按钮显示 loading 并禁用操作条；成功后**刷新/失效查询**。
- 全部成功：清空选择、退出批量；队列若当前详情被删则清空并让自动选中逻辑工作；作品库若当前
  详情被移除则清空。
- 部分失败：仍失效列表查询，退出 loading，保留批量模式与操作条；选中集合只保留失败项；
  toast 显示「已删除 X 项，Y 项失败」。全部失败时同样保留原选择。
- 失败项重试：再次点「删除选中」只提交失败项。
- 详情查询缓存：对成功删除的队列任务 `queryClient.removeQueries(["job", id])`；作品库失效
  `["library"]` 与 `["library-item"]`。

### 5.2 任务队列

- `JobList` 接收选择模式、已选集合与切换回调；`li` 行在批量模式下显示复选框，行主按钮在
  批量模式下切换选中而非切换详情；活动任务复选框禁用（`title` / `aria-label` 说明）。
- 列表上方操作条放在 `JobList` 内部（筛选标签上方或下方），保持与列表同一列。
- 切换 `statusFilter` 清空选择；批量模式本身不自动退出（用户可继续在另一个筛选下选）。

### 5.3 作品库

- `LibraryCard` 旁边不再嵌套复选框：卡片外层加包装，复选框作为同级按钮定位在左上角；
  批量模式下点击卡片切换选中，不改变当前详情。
- 操作条放在网格上方、`library-grid-wrap` 内，跟随列表滚动区域。
- 筛选/搜索防抖后的查询变化（`debounced`、`kind`、`mode`、`favorite`、`sort`）清空选择。

### 5.4 可访问性

- 复选框使用原生 `<input type="checkbox">` 或带 `aria-checked` 的按钮，标签包含条目名称；
  行主按钮保留 `aria-current` / `aria-pressed` 语义。
- 批量模式下活动任务的禁用原因写入 `title` 与可读标签；操作条按钮有明确文案，不只用图标。

## 6. 后端测试计划

- 队列：
  - 两个已结束任务批量删除成功：`deletedCount=2`、`failed=[]`，两个任务 GET 均 404。
  - 混入运行中 / 排队中任务：该 id 出现在 `failed` 且 `code=JOB_ACTIVE`，任务仍可 GET。
  - 混入不存在 id：`failed` 中 `JOB_NOT_FOUND`；空 ids / 超过 500 项返回 400。
  - 成功删除后发布 `job.deleted`（沿用事件测试写法，或至少验证任务不再可读）。
  - 重复 id 去重只删一次。
- 作品库：
  - 两件作品批量移除：`deletedCount=2`、`failed=[]`、文件仍在磁盘、列表 total 归零。
  - 混入不存在 id：`failed` 中 `LIBRARY_NOT_FOUND`；空 ids / 超 500 项返回 400。
  - 同一路径再次扫描不会复活（沿用 `dismissed` 语义）。
- 全量后端 `pytest` 通过；前端 `tsc --noEmit` 与 `pnpm build` 通过。

## 7. 影响文件

- 后端：`app/server.py`（请求模型、错误码、两个端点），`tests/test_api_jobs.py`、
  `tests/test_api_library.py`。
- 前端：`web/src/lib/api.ts`、`web/src/lib/types.ts`（批量响应类型）、
  `web/src/pages/Queue.tsx`、`web/src/components/queue/JobList.tsx`、
  `web/src/pages/Library.tsx`、`web/src/components/library/LibraryCard.tsx`、
  `web/src/styles.css`。
- 文档：`docs/api.md`、`docs/usage.md`，必要时更新 `features.md` / `README.md` 的功能列表。
