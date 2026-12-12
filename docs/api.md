# Tela Desktop 本地 API

Tela Desktop 的桌面外壳与前端 SPA 都通过本机 HTTP API 通信。这份文档是端点的权威清单，
实现见 [`app/server.py`](../app/server.py)。

## 1. 约定

### 1.1 绑定与同源

- 默认只监听 `127.0.0.1` 的随机端口（开发模式可固定 `--port 8765`），**不对外暴露**。
- 局域网模式是显式 opt-in：`--host 0.0.0.0`（或环境变量 `TELA_BIND`）把端口开到网卡上，
  且只能和 `--no-window` / `--browser` 搭配——窗口模式始终加载 `http://127.0.0.1:<port>/`，
  在那里绑定内网地址会被拒绝并退出（退出码 2），避免「端口已对外开放但界面无提示」。
- SPA 与 API 同源：FastAPI 直接托管 `web/dist`，没有独立的前端服务器。
  开发时 Vite 把 `/api` 代理到后端。
- 所有响应都是 JSON；文件流与 SSE 例外，见 §4、§5。

### 1.2 鉴权

除 `/api/health` 外，`/api` 下的请求必须携带会话凭证，二选一：

| 方式 | 说明 |
| --- | --- |
| `tela_session` Cookie | HttpOnly、`SameSite=Strict`，首次加载 SPA 时由服务端下发 |
| `X-Tela-Token` 头 | 给非浏览器客户端（脚本、curl）使用，值同 Cookie |

缺少凭证返回 `403 AUTH_REQUIRED`。开发模式（`--dev`）跳过校验。

`Origin` 头必须等于当前端口（`http://127.0.0.1:<port>` 或 `http://localhost:<port>`），
开发模式额外放行任意 `http://localhost:*`；其他来源返回 `403 CSRF_ORIGIN`。

局域网模式下浏览器发出的 `Origin` 是内网地址。**绑定地址自身会进入白名单**：
`--host 192.168.1.6` 放行 `http://192.168.1.6:<port>`；`--host 0.0.0.0` 放行本机**拥有的每一个**
IPv4 地址（`getaddrinfo(hostname)` 的结果并上默认出口地址），所以两张网卡、TUN 代理同时存在时
也不会只放行其中一个。于是「用这台机器的网卡地址打开 UI」开箱可用，不必先猜环境变量。

注意「放行」与「打印」用的是同一份地址表但不同的过滤：`198.18.0.0/15`（RFC 2544 测试段，
Clash 之类 TUN 代理的 fake-ip 默认池）与 `169.254.0.0/16`（DHCP 失败后的自分配）属于本机、
可以进白名单，但**不会**被当成「局域网访问」地址打印出来——别的设备连不上它们。

自定义主机名、前面挂了反向代理等情形仍需 `TELA_ALLOW_ORIGINS` 登记（逗号分隔，
容忍首尾空格与结尾斜杠），例如 `TELA_ALLOW_ORIGINS=http://nas.local:8800,http://10.0.0.9:8800`。
未登记的来源一律 `403 CSRF_ORIGIN`，`detail` 会写明该实例应当使用的地址以及这个变量名——
这类 403 基本都是配置没跟上，指路比含糊更省事。

白名单始终是固定地址列表，**不是**「`Origin` 与 `Host` 相等就放行」：DNS rebinding
（把恶意域名解析到内网 IP）正是靠两者相等来绕过同源检查的，那样做等于把门打开。

响应默认带 `X-Content-Type-Options`、`Referrer-Policy`、`X-Frame-Options`、
`Permissions-Policy`；HTML 页面额外带 CSP 与 `Cache-Control: no-store`。
这些头对 `401` 口令页与 `303` 跳转同样生效——口令页是一个完整 HTML 文档，
没有 CSP 与 `X-Frame-Options: DENY` 就能被 iframe 嵌套，而那正是诱导用户
「把口令拼进 URL」的页面。

#### 局域网访问口令（`TELA_SHARED_SECRET`）

设置后未授权的请求连首页都打不开，`/api/health` 例外（保留给外部探活）。

| 场景 | 行为 |
| --- | --- |
| 页面（非 `/api`）带 `?k=<口令>` | 校验通过 → 下发 `tela_access`（口令的 SHA-256，HttpOnly、`SameSite=Lax`）→ 首页 `303` 跳回干净地址 |
| API 带 `?k=<口令>` | **不接受**：query 会进访问日志、代理日志和 `Referer`，API 侧只认 cookie 或请求头 |
| API 带 `X-Tela-Access: <口令>` | 校验通过，给脚本/curl 用（仍需 `X-Tela-Token` 或 `tela_session`） |
| 未授权 | 页面 `401` + 口令提示页；API `401 ACCESS_DENIED` |
| 连续猜错 | 同一来源达到 `TELA_ACCESS_MAX_FAILURES`（默认 5）后锁定 `TELA_ACCESS_LOCKOUT` 秒（默认 60），期间 `429 ACCESS_LOCKED` 并带 `Retry-After` |
| 已授权用户在同一来源失败后 | **同样被锁**：锁定发生在口令校验之前，`tela_access` cookie 不豁免；换个来源（或等锁过期）才能恢复 |

每次猜错还会固定延迟 `TELA_ACCESS_DELAY` 秒（默认 0.35），把在线爆破从线路速度压到每秒几次。
计数只在进程内，重启即清空；口令是那个模式下唯一的缓解手段，但仍不替代防火墙、TLS 与反向代理。
锁定按 `request.client`（直连来源 IP）计，不读 `X-Forwarded-For`：放在反向代理后面时所有客户端
共用代理这一个计数桶，此时应把限速交给代理层，或把三个阈值调宽。

### 1.3 错误信封

所有业务错误统一返回：

```json
{
  "error": {
    "code": "ENGINE_BUSY",
    "message": "给用户看的中文",
    "detail": "给排查用的细节"
  }
}
```

`detail` 永远是字符串（没有细节时是 `""`，不是 `null`），前端按 `error?.detail || ""` 兜底。

`code` 与 HTTP 状态的对应关系（`app/server.py` 的 `_status_for()`）：

| 状态 | code |
| --- | --- |
| 409 | `ENGINE_BUSY`、`JOB_NOT_CANCELLABLE`、`JOB_ALREADY_RUNNING`、`JOB_ACTIVE`、`LIBRARY_NO_SPEC`、`PRESET_BUILTIN_READONLY`、任何 `*_CANCELLED` |
| 404 | `ENGINE_NOT_FOUND`、`ENGINE_NO_BACKUP`、`ENGINE_ZIP_MISSING`、`DRAFT_NOT_FOUND`、`JOB_NOT_FOUND`、`LIBRARY_NOT_FOUND`、`PRESET_NOT_FOUND`、`QUEUE_EMPTY` |
| 502 | `ENGINE_OFFLINE`、`ENGINE_RATE_LIMIT`、`ENGINE_DOWNLOAD_FAILED`、`ENGINE_UPDATE_FAILED`、`ENGINE_ASSET_MISSING`、`ENGINE_SMOKE_FAILED`、`DOCTOR_PARSE_FAILED` |
| 422 | `VALIDATION`（请求体不合法） |
| 400 | 其他业务错误，含 `ENGINE_LINKED`、`ENGINE_IN_USE`、`ENGINE_HASH_MISMATCH`、`ENGINE_GPU_UNSUPPORTED` |

鉴权与网关层另有一套，中间件直接返回，但状态码同样取自 `_status_for()`
（不是另写一份数字，所以这张表和实现不会分叉）：

| 状态 | code | 触发条件 |
| --- | --- | --- |
| 401 | `ACCESS_DENIED` | 设了 `TELA_SHARED_SECRET` 但请求没带有效口令 |
| 429 | `ACCESS_LOCKED` | 同一来源连续猜错达到阈值，响应带 `Retry-After` |
| 403 | `CSRF_ORIGIN` | `Origin` 不在白名单（局域网来源没登记也是这个） |
| 403 | `AUTH_REQUIRED` | 缺 `tela_session` / `X-Tela-Token` |
| 500 | `INTERNAL` | 未捕获异常 |
| 4xx/5xx | `HTTP_ERROR` | 框架级错误的包装 |

批量、队列导入与配方的业务错误码：

| code | 状态 | 含义 |
| --- | --- | --- |
| `JOB_BATCH_TOO_LARGE` | 400 | 矩阵展开后的组合数超过 50（消息里会给出当前组合数） |
| `JOB_BATCH_INVALID` | 400 | 某一轴的取值无法解析（`steps` 不是整数、`cfgs` 不是数字、seed 无法解析等） |
| `JOB_POLICY_INVALID` | 400 | `failurePolicy` 不是 `continue` / `stop` |
| `QUEUE_EMPTY` | 404 | 没有可导出的任务（空队列，或没有任何任务带 spec） |
| `QUEUE_IMPORT_INVALID` | 400 | 导入文件格式不对：不是 `schema: 1` 的对象、`jobs` 不是非空数组、超过 50 条、某一条不是对象或缺 `spec` |
| `PRESET_NOT_FOUND` | 404 | 配方不存在 |
| `PRESET_BUILTIN_READONLY` | 409 | 试图写入或删除 `example:` 开头的内置示例 |
| `JOB_ALIAS_FAILED` | 400 | 非 ASCII 素材 / 输出路径无法映射到 ASCII 别名：素材不存在、或找不到可写的纯 ASCII 临时目录（见 §6） |
| `JOB_PATH_UNENCODABLE` | — | 引擎侧的**诊断码**（不是 HTTP 错误码）：输出目录里存在当前 ANSI 代码页无法表示的文件名，引擎在自增输出名时中止（Win32 1113）。出现在任务详情 `error.code`，应用已自动隔离该目录 |
| `JOB_ENGINE_CODEPAGE` | — | 引擎侧的**诊断码**：同样是 Win32 1113，但原因是 0.5.19 的 `activeCodePage=UTF-8` 清单把 `nvidia-smi` 的 GBK 输出当 UTF-8 解码，启动预检就崩。只有 `engineVersion` 在受影响列表（目前仅 `0.5.19`）时才出这条，否则同一句报错仍判成 `JOB_PATH_UNENCODABLE`。应用已自动加 `nvidia-smi` 兼容层，仍失败时提示回滚引擎 |

配方另有 `PRESET_ID_INVALID`（400，id 不合 `DRAFT_ID_RE`）、`PRESET_SPEC_INVALID`（400，spec 不是 JSON 对象）、
`PRESET_TOO_LARGE`（400，超过 512 KB），都在 `app/presets.py`。

### 1.4 返回信封

列表与状态类端点用固定的单键信封，不裸返回数组：

| 形状 | 端点 |
| --- | --- |
| `{ "engine": …, "install": … }` | `GET /api/engine` |
| `{ "check": … }` / `{ "install": … }` / `{ "verify": … }` | 引擎检查 / 安装 / 校验 |
| `{ "capabilities": … }` | `GET /api/engine/capabilities` |
| `{ "spec": …, "issues": …, "summary": … }` | 归一化 / 校验 / 命令预览 |
| `{ "models": … }` / `{ "drafts": … }` / `{ "draft": … }` | 模型与草稿 |
| `{ "job": … }` / `{ "jobs": … }` | 任务 |
| `{ "jobs": …, "count": …, "policy": … }` | `POST /api/jobs/batch` |
| `{ "queue": …, "count": … }` | `GET /api/queue/export` |
| `{ "jobs": …, "count": …, "skipped": [] }` | `POST /api/queue/import` |
| `{ "presets": … }` / `{ "preset": … }` / `{ "ok": …, "id": … }` | 配方（列表 / 单个 / 保存 / 删除） |
| `{ "item": … }` | 作品 |
| `{ "settings": …, "resolved": …, "env": … }` | 设置 |
| `{ "assets": … }` / `{ "asset": … }` | 素材探测 |

新增端点请沿用同样的形状，前端 `web/src/lib/api.ts` 与 `web/src/lib/types.ts` 要同步。

### 1.5 局域网相关环境变量

全部 opt-in：不设任何一项时行为与单机模式完全一致。

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `TELA_BIND` | `127.0.0.1` | `--host` 的默认值；非回环地址只在 `--no-window` / `--browser` 下被接受 |
| `TELA_ALLOW_ORIGINS` | 空 | 追加允许的 `Origin`，逗号分隔（`http://192.168.1.6:8800`），自动去掉首尾空格与结尾斜杠 |
| `TELA_SHARED_SECRET` | 空 | 访问口令；设置后页面必须带一次 `?k=`，API 走 cookie 或 `X-Tela-Access` 头 |
| `TELA_ACCESS_MAX_FAILURES` | `5` | 同一来源连续猜错多少次后锁定 |
| `TELA_ACCESS_LOCKOUT` | `60` | 锁定秒数 |
| `TELA_ACCESS_DELAY` | `0.35` | 每次猜错的固定延迟（秒） |

---

## 2. 基础与系统

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 存活检查（唯一免鉴权端点）：`ok`、`version`、`pid`、`port`、`uptimeS`、`dev` |
| GET | `/api/bootstrap` | 首屏聚合：`app`、`hardware`、`engine`、`engineInstall`、`settings`、`doctor`、`firstRun`、`features` |
| GET | `/api/system/hardware` | 硬件检测；`?refresh=1` 强制刷新 |
| GET | `/api/system/doctor` | `tela doctor --json` 映射；`?refresh=1`。模型检查行以 `ModelCatalog` 为准覆盖 |
| GET | `/api/system/ports?port=` | 端口占用探测：`{ port, free, inUse }` |
| POST | `/api/system/open-external` | 用默认浏览器打开 `{ url }`，仅允许 http(s) |
| POST | `/api/system/diagnostics` | 生成诊断 zip：`{ includeSettings, includeLogs }`，返回 `path` / `sizeBytes` / `createdAt` |
| GET | `/api/logs/tail?file=&lines=` | 应用日志尾部；`file` 必须位于 `logs/` 下 |
| GET | `/api/instance` | 当前实例的 `pid` / `port` / `token` / `dataRoot`（仅本机可见） |
| POST | `/api/window/focus` | 把已有窗口拉到前台（单实例二次启动时用） |
| POST | `/api/shutdown` | 标记后端在窗口关闭后退出 |

`/api/bootstrap` 的 `features` 决定前端哪些入口可用：

```json
{
  "generation": true, "workbench": true, "queue": true,
  "library": true, "models": true, "serve": false,
  "engineManagement": true
}
```

`serve` 恒为 `false`（本地服务页尚未交付）；`engineManagement` 在外部链接引擎
（`--engine-dir`）时为 `false`。

---

## 3. 引擎

受管引擎的目录布局、安装流水线与硬性约束见 [`AGENTS.md`](../AGENTS.md) 的「引擎生命周期」一节。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/engine` | 引擎状态 + 当前安装进度 |
| POST | `/api/engine/check` | 检查 GitHub Release；`{ force }` 跳过 12h 缓存 |
| POST | `/api/engine/install` | 安装：`{ version }` 走 Release，`{ zipPath, expectedVersion }` 走本地 zip |
| POST | `/api/engine/install/cancel` | 取消当前安装 |
| POST | `/api/engine/activate` | 激活 `{ version }` |
| POST | `/api/engine/rollback` | 回滚到唯一备份 |
| POST | `/api/engine/verify` | 校验 `{ version? }`（默认活动版本） |
| DELETE | `/api/engine/versions/{version}` | 删除非活动版本；active / backup 返回 `ENGINE_IN_USE` |
| GET | `/api/engine/capabilities?version=&refresh=` | flags 与子命令能力表 |

约定：

- `activate` / `rollback` / `verify` / `install` / 删除版本在**有任务运行时**一律返回
  `409 ENGINE_BUSY`，避免切换引擎打断渲染。
- 外部链接引擎（`--engine-dir` / `TELA_ENGINE_DIR`）标记 `source=linked`，只读；
  安装与删除返回 `ENGINE_LINKED`。
- **硬件不支持时不安装**：`readiness.level == "block"`（例如 sm_75 的 RTX 20 系）时，
  `install` 在选源之前就返回 `400 ENGINE_GPU_UNSUPPORTED`，`detail` 里带上判定原因；
  `{ zipPath }` 的本地导入同样被拒绝。`check` 不受影响（只读的 GitHub 调用）。
- 安装是后台线程 + SSE 推送，HTTP 请求立即返回 `{ install }`。

---

## 4. Spec、校验与命令

Spec 是工作台的唯一事实来源：所有控件只改 Spec，校验与命令一律走后端。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/spec/modes` | 生成模式元数据（`id` / `label` / `output` / `p0` / `requires`）与 `SPEC_VERSION` |
| GET | `/api/spec/defaults?mode=` | 指定模式的默认 Spec（省略 `mode` 时用 `ref2va-multi`，即工作台的默认模式） |
| POST | `/api/spec/normalize` | 归一化 Spec，返回自动吸附产生的 `issues` 与 `summary` |
| POST | `/api/validate` | 29 条硬约束校验（后端权威），额外返回显存 / 耗时 `estimate` |
| POST | `/api/command/preview` | 生成 argv、展示串、`.ps1` / `.bat` 片段；`{ engineExe }` 可覆盖可执行文件 |
| POST | `/api/command/export` | 导出脚本：`{ spec \| jobId, format: "ps1" \| "bat", path }` |

规则 22 的模型类阻断码（都在 `model.checkpoint` 字段上报，修复入口指向模型路径设置）：

| code | 含义 |
| --- | --- |
| `V22_MODEL_MISSING` | 模型根里没有该文件（也没选 preset） |
| `V22_MODEL_UNRESOLVABLE` | 文件存在，但值的形式引擎取不到：相对路径落在角色目录的子目录里或来自外部根；按提示重选即可换成绝对路径 |
| `V22_MODEL_ROOT_SCOPE` | 文本编码器 / 视频 VAE 只存在于外部（ComfyUI）目录；引擎按固定文件名只从模型根读取 |
| `V22_MODEL_NAME_MISMATCH` | 模型根里该角色有文件，但引擎取不到：文件在子目录里，或名字不是引擎要的固定文件名（`tela doctor` 与主根目录一致时才能判定） |
| `V22_CHECKPOINT_UNLOADABLE` | 选中的 DiT 不是 tela 可加载的格式（缺 `adaln_t_table`，或量化不是 int8 convrot），引擎会在加载权重时直接报错。ComfyUI 目录里这类文件很常见，换用 tela 格式或用 `tela quantize` 转换 |

`/api/command/export` 的行为：

- `format` 只接受 `ps1` / `bat`，`path` 的扩展名必须与之一致，父目录必须已存在。
- 按 `spec` 导出时会先落盘 `<stem>.prompt.txt`（有负面提示词时再加
  `<stem>.prompt-neg.txt`），脚本用 `@file` 引用，避免命令行转义问题。
- `.ps1` 写 UTF-8 with BOM，`.bat` 写 UTF-8 并加 `chcp 65001`。
- 按 `jobId` 导出时复用 `job.json` 里保存的 argv，只把首项替换成当前活动引擎的可执行文件。

生成模式（`app/spec.py` 的 `MODE_META`，共 14 个）：

| id | 名称 | 输出 | P0 | 素材槽（`inputs`） |
| --- | --- | --- | --- | --- |
| `ref2va-swap` | 角色替换 Ref2VA | mp4 | ✅ | `refs` |
| `ref2va-multi` | 多参考生视频 | mp4 | | `refs` |
| `i2v` | 单图动画 I2V | mp4 | ✅ | `frames` |
| `t2v` | 文生视频 + 语音 | mp4 | | — |
| `fl2va-keyframes` | 首尾帧 FL2VA | mp4 | | `frames` |
| `image-16mp` | 16.82 MP 静图 | png | ✅ | `refs` |
| `image-4-8mp` | 4–8 MP 静图 | png | | `refs` |
| `pih3-fast` | pi-H3 1.5 快速 | mp4 | | — |
| `viggle-remake` | Viggle Remake | mp4 | | `refs` |
| `long-video` | 长视频 | mp4 | | `refs` |
| `storyboard` | 故事板 | mp4 | | — |
| `inpaint` | 局部重绘 / FaceFix | mp4 | | `refs` |
| `refmod` | RefMod 构建 | safetensors | | `refs` |
| `quantize` | 量化 | safetensors | | — |

`inputs` 表明该模式真正消费哪些素材槽（`refs` = 有序「添加素材」列表，`frames` = 首帧/尾帧），
工作台据此隐藏其余控件；为空表示纯提示词模式，整个素材槽卡片不渲染。
它只影响界面——`build_args` 仍然会为 spec 里已有的 refs / 首尾帧生成参数，所以切换模式后残留的素材
会在界面上给出「仍会随命令提交」的提示。

`issues` 每条包含 `level`（`block` / `warn` / `info`）、`rule`、`message`、定位字段与
可选的 `fix`（一键修复）。**没有 `field` 就没有定位按钮**——例如 `V01_GPU_ARCH`：工作台没有
GPU 控件，它只给 `fix.route` 跳到 `#/settings/diagnostics`。

`estimate` 的 `level`（`ok` / `tight` / `block`）只按显存上限分级，但**硬件不支持时一律降为
`block`** 并追加一条说明性 `note`：sm_75 这类显卡显存够也不会报 `ok`，否则界面会读成
「差一点就能跑」。

`POST /api/validate` 额外返回 `downloads`（清单计划，M3）：`modelIds` 是当前 spec 需要的模型
（每角色取一个候选，已选 checkpoint 视为满足），`missing` / `missingRequired` 列出磁盘上还没有的文件
与体积。清单能提供的必填模型缺失时，对应的 `V22_MODEL_MISSING` 的 `fix` 变成
`{ kind: "download", route: "#/assets/downloads" }`，工作台可以直接跳到下载中心。

`POST /api/validate` 还返回 `windowPlan`（分窗几何，开了窗才有，否则 `null`）：
`{ windows, windowFrames, overlap, stepFrames, frames, beats }`。窗口数按引擎的规划算
（`1 + ceil((frames - windowFrames) / stepFrames)`），`beats` 是按 `||` 切开后的提示词段数。
工作台的「分窗」提示词编辑器直接读它来画每窗的时间区间（`第 k 窗 =
k·stepFrames/24 .. (k·stepFrames+windowFrames)/24 秒`），所以界面上的窗口数不会和引擎算出的一致。
`beats != windows` 时同时会有一条 `V28_WINDOW_PROMPT_BEATS` 警告。

规则 29 `V29_OUTPUT_NAME_INVALID`（block，定位 `output.nameTemplate`）：填了 `output.name` 或
`output.nameTemplate`、且输出目录可写时，若 `app.command.default_output_path()` 渲染不出可用文件名
（含 `..`、路径分隔符、控制字符、Windows 保留设备名如 `con`，或渲染为空）就阻断。
模板渲染优先级：`output.name`（原样文件名）> `output.nameTemplate` > 默认 `{mode}_{seed}`。
可用占位符 `{mode}` `{seed}` `{steps}` `{frames}` `{size}` `{sampler}`；`{size}` 在 `prepare_spec`
丢弃 `output.size` 后回退为 `{width}x{height}`；`safe_output_name()` 会把空占位符留下的连续分隔符折叠掉。

---

## 5. 模型、草稿与素材

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/models` | 模型目录扫描（缓存 10 秒），按角色分组；`root` 为主根，`roots` 是全部扫描根（主根 + 显式配置的只读 ComfyUI 目录），每个条目带 `root`、`isPrimary` 与 `engineResolvable`（后者为 `true` 才表示引擎真能打开：只有主根角色目录顶层的文件才算，扫描本身会递归）；DiT 条目另有 `engineLoadable`，`false` 表示不是 tela 可加载的格式（缺 `adaln_t_table` 或量化描述不兼容），`null` 表示头部读不出来 |
| POST | `/api/models/scan` | 强制刷新扫描 |
| GET | `/api/models/downloads` | 下载中心快照：清单、每个模型的状态、推荐包与当前进行中的 `active` |
| POST | `/api/models/downloads` | 开始下载 `{ modelIds: string[] }` 或整包 `{ pack: "minimal" \| "standard" \| "nvfp4" }` |
| POST | `/api/models/downloads/{id}/pause` | 暂停（保留 `.part` 以便续传） |
| POST | `/api/models/downloads/{id}/cancel` | 取消（删除 `.part`） |
| POST | `/api/models/downloads/cancel-all` | 取消全部进行中 / 排队的下载 |
| POST | `/api/models/import` | 导入模型文件 `{ role, paths: string[] }`：复制进主模型根的角色目录；`.safetensors` 先校验 8 字节头 + JSON 头，损坏/截断报 `MODEL_FILE_INVALID`；目录源递归展开；同名整批拒绝（`MODEL_EXISTS`）。返回 `{ import, models }`（`models` 是导入后的新扫描） |
| POST | `/api/models/delete` | 删除到回收站 `{ path }`：只接受主模型根内的模型文件；只读根返回 `403 MODEL_READ_ONLY`，根外返回 `404 MODEL_FILE_NOT_FOUND`。返回 `{ deleted, models }` |
| POST | `/api/models/move` | 同根移动 `{ path, role }`：目标已存在 `409 MODEL_EXISTS`，同路径 `MODEL_SAME_PATH`。返回 `{ moved, models }` |
| GET | `/api/cache` | 缓存占用 `{ cache: {path, exists, files, bytes, modifiedAt}, disks: {cache, models, output}, protected }` |
| POST | `/api/cache/clean` | 把 `TELA_CACHE` 整个移入回收站并重建空目录；缓存路径是盘根 / 无父目录 / reparse point，或包含数据根、模型根、输出目录时拒绝（`400 CACHE_UNSAFE`）。返回 `{ clean: {path, files, bytes, freedBytes}, cache }` |
| GET | `/api/specs` | 草稿列表 |
| GET | `/api/specs/{id}` | 读取草稿 |
| PUT | `/api/specs/{id}` | 归一化后保存草稿：`{ spec, title }` |
| DELETE | `/api/specs/{id}` | 删除草稿 |
| GET | `/api/presets` | 配方列表 `{ presets }`：先内置 5 个只读示例（`id` 以 `example:` 开头），再按文件名排序列出 `config/presets/*.json`；每条带 `id` / `title` / `description` / `mode` / `spec` / `builtin` / `createdAt` / `updatedAt` |
| GET | `/api/presets/{id}` | 读取单个配方 `{ preset }`；不存在 → `404 PRESET_NOT_FOUND` |
| POST | `/api/presets` | 保存配方 `{ id, title, spec }`：先跑 `prepare_spec` 归一化（与草稿一致），再写 `config/presets/<id>.json`，返回 `{ preset }`；`example:` 开头 → `409 PRESET_BUILTIN_READONLY` |
| DELETE | `/api/presets/{id}` | 删除用户配方，返回 `{ ok, id }`；内置示例 → `409 PRESET_BUILTIN_READONLY`；不存在 → `404 PRESET_NOT_FOUND` |
| POST | `/api/media/probe` | 素材探测 `{ paths }`（最多 64 个）：类型、尺寸、时长、大小 |
| GET | `/api/media/preview?path=` | 白名单内的媒体流（图片 / 视频 / 音频） |
| GET | `/api/media/thumb?path=&size=` | 队列页用的缩略图；无法解码时回退原文件 |

素材预览的白名单只放行三类路径：设置里的输出根 / 模型根 / 数据根、用户刚通过原生选择框
选过的路径、已保存草稿引用的路径。其余返回 `403`。

配方（`app/presets.py`）就是一份可复用的 spec，加载配方与加载草稿是同一种操作：

- 用户配方存 `config/presets/<id>.json`（schema 1，原子写，上限 512 KB）。`id` 与草稿共用校验；
  `title` 为空时回退为原标题或 id；不提供 `description`。
- 写盘前统一过 `prepare_spec`，所以存下来的配方一定可渲染（网格吸附、默认值合并都已落盘）。
- 内置示例写在代码里（`BUILTIN_EXAMPLES`），**不落盘、不可改不可删**，id 为 `example:t2v` /
  `example:i2v` / `example:fl2va` / `example:long-video` / `example:image`；它们不引用任何素材文件，
  在只有模型、还没有素材的机器上也能直接加载。

### 5.1 模型下载中心（M3）

清单随应用分发在 `resources/models/manifest.json`（schema 1），条目字段：

| 字段 | 说明 |
| --- | --- |
| `id` | 稳定 id（小写、数字、`.` `_` `-`），前端与 `active` 都用它 |
| `role` / `target` | 角色：`diffusion` / `text_encoder` / `vae` / `lora` / `refmod`；`target` 是模型根下的落盘子目录 |
| `repo` / `revision` / `file` | Hugging Face 仓库、revision（默认 `main`）与仓库内路径 |
| `sizeBytes` | **近似**体积；真实大小以下载时的 `Content-Length` 为准 |
| `sha256` | 可选；为空表示只校验大小与 ETag，结果里记为 `verified: "size"` |
| `optional` / `packs` / `arch` / `license` / `homepage` | 可选标记、所属推荐包、适用架构、许可与仓库地址 |

推荐包按显卡挑选（`recommended`）：Blackwell 且显存 ≥ 46 GB → `nvfp4`；≥ 16 GB → `standard`；
其余 → `minimal`。`packs[]` 里每项带 `totalBytes` / `missingBytes` / `missingCount` / `complete`。

`downloads.models[]` 的状态机：`missing` → `queued` → `running`（附带 `pct` / `bytesDone` /
`totalBytes` / `speedBps`）→ `complete`（`verified` 为 `sha256` / `md5` / `size`），
或 `paused` / `failed` / `cancelled`。本会话之外的已完成文件以 `complete`、未完成的以 `partial` 出现。

行为约定：

- 目标路径是 `<模型根>/<target>/<fileName>`；`.part` 与 `.part.json`（URL、ETag、总大小）放在
  数据目录的 `downloads/` 下，**不进模型根**，避免半截文件被扫描成可用模型。
- 续传发 `Range: bytes=<已下载>-`；服务器回 `200` 而不是 `206` 时清空重下。换镜像（只换 origin）
  仍按同一 `/resolve/...` 尾巴续传；repo / revision 变了则丢弃 `.part`。
- 网络中断 / 5xx 指数退避重试 3 次（2 s、4 s）；403 提示许可或令牌，404 提示镜像 / revision。
- 并发 2 个文件；暂停保留已下载字节，恢复就是把同一个 `modelIds` 再 `POST` 一次。
- 进度通过 SSE `model.download.state` 推送（同一模型 250 ms 节流）。

---

## 6. 任务队列

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/jobs?status=&limit=` | 队列列表；`status` 取 `queued` / `running` / `succeeded` / `failed` / `cancelled` / `interrupted` |
| POST | `/api/jobs` | 校验通过后入队 `{ spec, title }`，返回 `{ job }` |
| POST | `/api/jobs/batch` | 批量入队 `{ spec, title, count ≤ 50, seed, seedStep, steps[], samplers[], sizes[], cfgs[], failurePolicy, nameTemplate }`：seed 轴 + 四个可选轴做笛卡尔积，返回 `{ jobs, count, policy }` |
| GET | `/api/jobs/{id}` | 任务详情（含 spec、argv、进度、诊断、产物；素材或输出路径非 ASCII 时另有 `aliases`） |
| GET | `/api/jobs/{id}/logs?after=&limit=` | 增量日志分页；未知任务返回 404 而不是空日志 |
| POST | `/api/jobs/{id}/cancel` | 取消排队中或运行中的任务（终止整棵进程树） |
| POST | `/api/jobs/{id}/retry` | 复制为新任务重跑，不覆盖原记录 |
| POST | `/api/jobs/{id}/reveal` | 在资源管理器中定位第一个产物 |
| DELETE | `/api/jobs/{id}` | 删除已结束任务的记录；产物文件不动，进行中返回 `JOB_ACTIVE` |
| GET | `/api/queue/export?includeFinished=&limit=` | 导出队列：`{ queue: { schema: 1, jobs: [{ title, mode, spec }] }, count }`；丢掉 id / argv / artifacts / progress。空队列返回 `404 QUEUE_EMPTY` |
| POST | `/api/queue/import` | 导入队列 `{ queue: {schema: 1, jobs:[…]}, failurePolicy }`，上限 50；返回 `{ jobs, count, skipped }`，`skipped` 每条带 `{ index, title, code, message }`。格式错返回 `400 QUEUE_IMPORT_INVALID` |

入队语义：

- `POST /api/jobs` 先跑 `prepare_spec` 再跑权威校验，有阻断项直接拒绝并带规则号。
  **校验上下文构建失败时拒绝入队**（`JOB_VALIDATION_UNAVAILABLE`），不会静默放行。
- `POST /api/jobs/batch` 整批共用一次 `prepare_spec`，任一条阻断则整批拒绝；
  `count` 夹取到 `1..50`，`seed` 为 `-1` 时退化为从 0 开始的序号。
- 批量矩阵（`app/batchplan.py` 的 `expand_matrix()`）：五个轴 seed（`seed` + `count` + `seedStep`）×
  步数 × 采样器 × 尺寸 × CFG 做笛卡尔积，**seed 为最外层**（seed-major）；缺省的轴按单值处理，
  所以旧的 seed 扫描是它的退化情形。展开后总组合数超过 **50** → `JOB_BATCH_TOO_LARGE`；
  某轴的值解析不了 → `JOB_BATCH_INVALID`。`steps` 夹到 `1..100`、`cfgs` 夹到 `0..20`。
  每个展开出来的 spec 仍各自走 `prepare_spec` / `validate_spec`。
- `failurePolicy`（`continue` / `stop`）是**逐 job** 存的（`JobRunner._policies`），不是逐批次：
  一个 `stop` 的 job 失败后，只取消同样标了 `stop` 的排队任务，不影响用户手动开始（默认 `continue`）的任务。
  未知值 → `400 JOB_POLICY_INVALID`。
- `nameTemplate` 写入 `spec.output.nameTemplate`，入队时由 `default_output_path()` 渲染成最终文件名（见 §4 规则 29）。
- `POST /api/queue/import` 的坏 spec 是**单条跳过**：该条进 `skipped`，其余照常入队，不整批失败。
- 导出端点用 `JobStore.list()`（不带 spec）拿列表，再逐条 `get()` 回填 spec；两次读取之间被删掉的任务直接不导出。
- **非 ASCII 素材 / 输出路径**（`app/pathalias.py`）：入队时把参考素材、首尾帧、`--audio`、
  画布 / 遮罩与 `-o` 改写成任务私有 ASCII 工作区的路径（同卷硬链接、跨卷复制），
  `argv` 里是执行用的别名路径，`display` 里仍是用户原本的中文路径；成功后成品移回
  `spec.output.dir`（为空则用设置里的输出目录）与渲染出的文件名，工作区随即删除。
  任务详情因此多一个可选字段：

  ```json
  "aliases": { "root": "…\\alias\\<jobId>", "output": "…\\out.mp4",
               "destination": "…\\成片\\小狐狸.mp4", "inputs": 1 }
  ```

  全 ASCII 的 spec 没有这个字段（值为 `null`），行为与以前完全一致。别名计划失败
  （素材不存在、找不到可写的 ASCII 目录）返回 `400 JOB_ALIAS_FAILED`，不会留下排队任务。
  `POST /api/command/export` 遇到带 `aliases` 的任务会改用 `job.spec` 重建 argv（别名目录已经不存在了）。
  **一个例外**：输出目录里若有引擎代码页无法表示的文件名（emoji、`U+FFFD`、少见的 CJK 扩展 B 字符），
  即使是纯 ASCII 的 spec 也会生成 `aliases`——引擎在目标文件名被占用时会枚举该目录自增文件名，遇到这种
  名字直接报 Win32 1113。此时 `output` 指向工作区、`destination` 仍是用户指定的真实路径，`finalize()`
  负责移回。找不到可写 ASCII 目录时**不报错**，退回直接渲染（只有目标名恰好被占用才会复现 1113）。

---

## 7. 作品库与文件

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/library?query=&kind=&mode=&favorite=&sort=&limit=&offset=&refresh=` | 作品列表；`refresh=1` 先增量扫描 |
| GET | `/api/library/{id}` | 作品详情：尺寸、时长、模型、seed、argv、路径 |
| PATCH | `/api/library/{id}` | 更新 `{ favorite, tags }` |
| DELETE | `/api/library/{id}?delete_file=` | 移除索引；`delete_file=1` 连磁盘文件一起删 |
| POST | `/api/library/scan` | 重新扫描输出目录，返回统计 |
| GET | `/api/library/{id}/spec` | 取该作品的归一化 Spec（一键复现） |
| GET | `/api/files/stream?path=` | 支持 `Range` 的文件流（206） |
| GET | `/api/files/thumb?path=&size=` | 磁盘缓存的缩略图；视频 / 音频返回 415 |
| GET | `/api/files/meta?path=` | 单文件探测 |

**文件访问白名单只认索引行**（外加任务产物）：手工放进输出目录的文件必须先
`POST /api/library/scan` 才能流式访问，否则 403。缩略图缓存按
`path + mtime + size` 命中，未命中时用 GDI+ 现渲染；视频没有 ffmpeg 抽帧，直接返回 415，
前端显示占位而不是报错。

---

## 8. 设置与文件系统

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/settings` | 公开设置 + `resolved` 路径 + 注入引擎的环境变量 |
| PUT | `/api/settings` | 深合并写入：`{ patch }` 或 `{ settings }` |
| POST | `/api/fs/pick` | 原生文件 / 目录选择框：`{ kind, title, initialDir, filters, defaultName }` |
| POST | `/api/fs/probe` | 路径探测 `{ path }`：是否存在、是否可写、容量 |
| POST | `/api/fs/reveal` | 在资源管理器中定位 |
| POST | `/api/fs/open` | 用默认程序打开 |

设置写入是「临时文件 + 原子替换」；通过 `/api/fs/pick` 选中的路径会被记入素材白名单。

---

## 9. 事件流（SSE）

`GET /api/events` 是唯一的实时通道，`Content-Type: text/event-stream`。

- 心跳：每 15 秒发一行 `: ping`。
- 事件格式：`id: <seq>` / `event: <type>` / `data: <json>`。
- **新连接**（没有 `Last-Event-ID` / `?since=`）只回放最近一条 `engine.state`，
  不回放历史通知——否则每次打开窗口都会重复弹出旧的「更新完成」提示。
- **断线重连**带 `Last-Event-ID`（或 `?since=`）时补发该 id 之后的事件。
- 进程内保留最近 300 条事件。

事件类型：

| 事件 | 触发时机 |
| --- | --- |
| `engine.state` | 安装 / 导入进度与状态变化（节流） |
| `engine.install.started` | 后台安装开始 |
| `engine.install.finished` | 安装成功并已激活 |
| `engine.install.failed` | 安装失败（含错误信封） |
| `engine.install.cancelled` | 用户取消安装 |
| `job.created` | 任务入队 |
| `job.started` | 子进程启动（带 `pid`、`engineVersion`） |
| `job.log` | 日志批次（100ms 合并推送） |
| `job.progress` | 进度（250ms 或百分点变化 ≥1 才推） |
| `job.finished` | 成功，带 `artifacts` 与耗时 |
| `job.failed` | 失败，带中文诊断 `error` |
| `job.cancelled` | 取消完成 |
| `job.deleted` | 任务记录被删除 |
| `model.download.state` | 模型下载进度与状态（`modelId` / `state` / `pct` / `bytesDone` / `totalBytes` / `speedBps` / `verified` / `error`，同模型 250 ms 节流） |

前端只在 `web/src/lib/useEvents.ts` 建一个 `EventSource`，由它把事件映射到 Zustand live
store 与 TanStack Query 缓存；不要在多个组件里重复创建连接。

---

## 10. 静态资源

- `web/dist` 存在时，`/` 与其余路径都由 `StaticFiles(html=True)` 托管；
- 不存在时（纯后端开发）返回一个占位页，提示先 `cd web; pnpm build`；
- `/assets/*` 带 `Cache-Control: public, max-age=31536000, immutable`，
  HTML 带 `Cache-Control: no-store`。
