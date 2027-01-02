# Tela Desktop 本地 API

Tela Desktop 的桌面外壳与前端 SPA 都通过本机 HTTP API 通信。这份文档是端点的权威清单，
实现见 [`app/server.py`](../app/server.py)；鉴权判定（会话凭据与局域网口令门）在
[`app/auth.py`](../app/auth.py)。

## 1. 约定

### 1.1 绑定与同源

- 默认只监听 `127.0.0.1` 的随机端口（开发模式可固定 `--port 8765`），**不对外暴露**。
- 局域网模式是显式 opt-in：`--host 0.0.0.0`（或环境变量 `TELA_BIND`）把端口开到网卡上，
  且只能和 `--no-window` / `--browser` 搭配——窗口模式始终加载 `http://127.0.0.1:<port>/`，
  在那里绑定内网地址会被拒绝并退出（退出码 2），避免「端口已对外开放但界面无提示」。
- `--dev` 不能和非回环地址同时使用：开发模式关掉会话校验并开放 `/api/docs`，
  等同于没有鉴权，绑到内网等于把整套 API 交出去（同样退出码 2）。
- 非回环绑定**必须有访问口令**（见 §1.2）：没有就自动生成一个并持久化，
  启动时打印到控制台；日志里只写口令指纹，完整口令不落日志。
- SPA 与 API 同源：FastAPI 直接托管 `web/dist`，没有独立的前端服务器。
  开发时 Vite 把 `/api` 代理到后端。
- 所有响应都是 JSON；文件流与 SSE 例外，见 §4、§5。

### 1.2 鉴权

除 `/api/health` 外，`/api` 下的请求必须携带会话凭证，二选一：

| 方式 | 说明 |
| --- | --- |
| `tela_session` Cookie | HttpOnly、`SameSite=Strict`，首次加载 SPA 时由服务端下发。**cookie 里装的是会话令牌的派生值**（`HMAC-SHA256(key=会话令牌, msg="tela-session")`），不是令牌本身：令牌明文落盘在单实例文件里，从 cookie 反推不出令牌。但 **cookie 本身就是有效凭据**——拿到它就能以该会话身份调用整套 API，泄露后果与泄露令牌等同 |
| `X-Tela-Token` 头 | 给非浏览器客户端（脚本、curl）使用，值是**原始令牌**（脚本不受 cookie 派生值影响） |

缺少凭证返回 `403 AUTH_REQUIRED`。开发模式（`--dev`）跳过校验。

**会话 cookie 只发给受信来源**：请求来自回环地址（`127.0.0.1` / `localhost` / `127.0.0.0/8`），
或者该请求已经过了局域网口令门。其余来源一律不下发——否则任何能连到端口的客户端
`GET /assets/<任意>.js` 就能拿到会话凭据，等于拿到整套 API（文件浏览、启动渲染、改设置）。
判定在 `app/auth.py`，单测见 `tests/test_auth.py`。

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

**非回环绑定必须有口令**（`--host` 不是 `127.0.0.1` / `localhost`）：没有口令时局域网里
任何设备都能拿到会话凭据。口令的来源按优先级：

1. 环境变量 `TELA_SHARED_SECRET`；
2. `config/secrets.json` 里持久化的 `lanAccessSecret`（`app/secrets.py` 的 `SecretStore`）；
3. 首次需要时随机生成（`secrets.token_urlsafe(24)`）并写进 `SecretStore`——**下次启动读到同一个口令**。

绑定回环时口令门默认关闭（除非显式设了 `TELA_SHARED_SECRET`），行为与现状一致。

设置后未授权的请求连首页都打不开，`/api/health` 例外（保留给外部探活）。

| 场景 | 行为 |
| --- | --- |
| 页面（非 `/api`）带 `?k=<口令>` | 校验通过 → 下发 `tela_access`（**进程内随机密钥的派生值**，HttpOnly、`SameSite=Lax`）→ 首页 `303` 跳回干净地址 |
| API 带 `?k=<口令>` | **不接受**：query 会进访问日志、代理日志和 `Referer`，API 侧只认 cookie 或请求头 |
| API 带 `X-Tela-Access: <口令>` | 校验通过，给脚本/curl 用（仍需 `X-Tela-Token` 或 `tela_session`） |
| 未授权 | 页面 `401` + 口令提示页；API `401 ACCESS_DENIED` |
| 连续猜错 | 同一来源达到 `TELA_ACCESS_MAX_FAILURES`（默认 5）后锁定 `TELA_ACCESS_LOCKOUT` 秒（默认 60），期间 `429 ACCESS_LOCKED` 并带 `Retry-After` |
| 已授权用户在同一来源失败后 | **同样被锁**：锁定发生在口令校验之前，`tela_access` cookie 不豁免；换个来源（或等锁过期）才能恢复 |

`tela_access` cookie 的值是 `HMAC-SHA256(key=进程内随机 32 字节, msg="tela-access")`：
与口令无关（被截获也无法反推口令），进程重启即失效（旧的 cookie 不能复用）。
所有凭据比较都走 `hmac.compare_digest`，且错的凭据一律返回同一个错误码，
不泄露「是哪一项错了」。

**本机来源不受口令门约束**（仅在非回环绑定下）：能连到 `127.0.0.1` 的就是这台机器，
它的操作者本来就能读到单实例文件里的会话令牌——口令门是给局域网里别的设备设的。
绑定回环时口令门照旧对所有来源生效（显式设了 `TELA_SHARED_SECRET` 就是要求本机也过一遍）。

`GET /api/system/access` 回显绑定地址、局域网地址与口令；`secret` 字段只对
「本机来源」或「过了口令门」的请求返回，否则是 `null`。

#### 访问状态契约（`GET /api/system/access`）

「这台实例现在能被谁访问」只有一处定义：`app/auth.py` 的 `access_state()`
（形状是 `AccessState` / `AccessSummary` 两个 `TypedDict`），端点只做序列化，
前端（首启向导与设置页）消费的是同一份定义。字段变了一定要同步本表。

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `bindHost` | `string` | 本地 API 绑定的地址（`127.0.0.1` / `0.0.0.0` / 具体网卡地址） |
| `port` | `number` | 实际监听的端口 |
| `loopback` | `boolean` | `true` 表示只有本机能访问 |
| `wildcard` | `boolean` | `true` 表示绑在 `0.0.0.0`（所有网卡） |
| `lanUrls` | `string[]` | 局域网里别的设备能打开的地址（带结尾 `/`）；回环绑定时为空数组 |
| `localUrl` | `string` | 本机自己能打开的地址；绑到具体网卡地址时为空串（那种绑定下 `127.0.0.1` 并不在监听范围内） |
| `secretRequired` | `boolean` | 口令门是否开着（调用方必须出示口令才能过） |
| `secretSet` | `boolean` | 是否已经配置了口令 |
| `secretMandatory` | `boolean` | 该绑定下口令是否**强制**：非回环绑定为 `true`（没有口令就等于把整套 API 敞开给局域网，应用会自动生成并持久化一份）。本机来源不受这道门约束 |
| `secretSource` | `string` | 口令来源：`none`（无）/ `env`（`TELA_SHARED_SECRET`）/ `store`（`config/secrets.json` 里的 `lanAccessSecret`，首次非回环启动自动生成的那份也属于此类）/ `manual`（既不来自环境变量也不来自本地持久化） |
| `secretVisible` | `boolean` | **本次调用方**有没有权限看到口令明文（与口令是否已设置无关） |
| `secret` | `string \| null` | 口令明文；只有「本机来源」或「过了口令门」的请求拿得到，否则为 `null` |

```json
{
  "bindHost": "0.0.0.0",
  "port": 8800,
  "loopback": false,
  "wildcard": true,
  "lanUrls": ["http://192.168.1.6:8800/"],
  "localUrl": "http://127.0.0.1:8800/",
  "secretRequired": true,
  "secretSet": true,
  "secretMandatory": true,
  "secretSource": "store",
  "secretVisible": true,
  "secret": "…"
}
```

`/api/bootstrap` 额外带一份 `access` 摘要：字段同上但**没有 `secret`**（口令明文
只走 `GET /api/system/access`）。首启向导因此不用在渲染时多打一次请求。
> 两个轴要分开看：`secretMandatory` 是**绑定策略**（非回环绑定必须设口令）；`secretRequired`
> 是**当前口令门是否真的开着**。回环绑定 + 显式设置 `TELA_SHARED_SECRET` 时，后者为 `true`、
> 前者为 `false`——那种情况下本机来源也要过门。
>
> 当前 `secretRequired` 与 `secretSet` 恒等（`gate.enabled == bool(secret)`）；保留前者是为兼容
> 既有前端，新代码请优先读 `secretMandatory` / `secretSource`。
>
> `secretSource=manual` 是兜底：正常启动路径只有 `env` 或 `store`（首次非回环启动自动生成的
> 口令也会持久化进 `store`），`manual` 只用于显式注入或测试。

**完整口令只出现在控制台、`config/secrets.json`、单实例文件与这个端点**；`logs/app-*.log`
里只有 `app/auth.py` 的 `secret_fingerprint()`（前 4 位 + SHA-256 前 8 位）。诊断包会原样
带走日志，所以不要把口令写进 `log.info`。

**带转发头的请求不享受本机豁免**：`is_loopback_request()` 会排除带 `X-Forwarded-For` /
`X-Forwarded-Proto` / `X-Forwarded-Host` / `Forwarded` 的请求（失败关闭）。同机反向代理必须
把 `X-Forwarded-For` 转进来；同时不要放宽 `FORWARDED_ALLOW_IPS`，否则伪造
`X-Forwarded-For: 127.0.0.1` 会把自己变成本机。

**脚本兼容**：非回环绑定下只带 `X-Tela-Token` 的旧脚本会先收到 `401 ACCESS_DENIED`，
需要再带 `X-Tela-Access: <口令>`，或先用 `?k=` 打开首页换 cookie；桌面 / 回环用法不变。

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
| 404 | `ENGINE_NOT_FOUND`、`ENGINE_NO_BACKUP`、`ENGINE_ZIP_MISSING`、`DRAFT_NOT_FOUND`、`JOB_NOT_FOUND`、`LIBRARY_NOT_FOUND`、`PRESET_NOT_FOUND`、`QUEUE_EMPTY`、`STORYBOARD_NOT_FOUND` |
| 502 | `ENGINE_OFFLINE`、`ENGINE_RATE_LIMIT`、`ENGINE_DOWNLOAD_FAILED`、`ENGINE_UPDATE_FAILED`、`ENGINE_ASSET_MISSING`、`ENGINE_SMOKE_FAILED`、`DOCTOR_PARSE_FAILED` |
| 422 | `VALIDATION`（请求体不合法） |
| 400 | 其他业务错误，含 `ENGINE_LINKED`、`ENGINE_IN_USE`、`ENGINE_HASH_MISMATCH`、`ENGINE_GPU_UNSUPPORTED`、`ENGINE_SM75_KERNEL_REQUIRED`、`STORYBOARD_ID_INVALID`、`STORYBOARD_TOO_LARGE`、`STORYBOARD_SPEC_INVALID`、`STORYBOARD_EMPTY`、`STORYBOARD_IMPORT_INVALID`、`STORYBOARD_IMPORT_EMPTY`、`JOB_STORYBOARD_UNSUPPORTED` |

鉴权与网关层另有一套，中间件直接返回，但状态码同样取自 `_status_for()`
（不是另写一份数字，所以这张表和实现不会分叉）：

| 状态 | code | 触发条件 |
| --- | --- | --- |
| 401 | `ACCESS_DENIED` | 口令门生效（非回环绑定，或设了 `TELA_SHARED_SECRET`）但请求没带有效口令 |
| 429 | `ACCESS_LOCKED` | 同一来源连续猜错达到阈值，响应带 `Retry-After` |
| 403 | `CSRF_ORIGIN` | `Origin` 不在白名单（局域网来源没登记也是这个） |
| 403 | `AUTH_REQUIRED` | 缺 `tela_session` / `X-Tela-Token` |
| 500 | `INTERNAL` | 未捕获异常 |
| 4xx/5xx | `HTTP_ERROR` | 框架级错误的包装 |

批量、队列导入与配方的业务错误码：

| code | 状态 | 含义 |
| --- | --- | --- |
| `JOB_BATCH_TOO_LARGE` | 400 | 矩阵展开后的组合数超过 50（消息里会给出当前组合数） |
| `JOB_BATCH_INVALID` | 400 | 批量入队某一轴的取值无法解析（`steps` 不是整数、`cfgs` 不是数字、seed 无法解析等）；或批量删除的 `ids` 为空 / 超过 500 |
| `LIBRARY_BATCH_INVALID` | 400 | 作品库批量删除的 `ids` 为空 / 超过 500 |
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

故事板（`app/tools.py` 的 `StoryboardError`，由 `server.py` 的 `storyboard_error_handler` 统一成标准信封）：

| code | 状态 | 含义 |
| --- | --- | --- |
| `STORYBOARD_NOT_FOUND` | 404 | 故事板不存在或 JSON 已损坏 |
| `STORYBOARD_ID_INVALID` | 400 | id 不合 `^[a-z0-9][a-z0-9._-]{0,63}$`，或撞上 Windows 保留设备名（`con` / `com1`…`com9` / `lpt1`…`lpt9`） |
| `STORYBOARD_TOO_LARGE` | 400 | 序列化后的整份文档（**含 title**）超过 2 MiB |
| `STORYBOARD_SPEC_INVALID` | 400 | `shots` 不是数组，或 spec 归一化失败 / 无法序列化 |
| `STORYBOARD_EMPTY` | 400 | 提交时没有镜头（`POST /api/storyboards/{id}/submit` 只判这一种；消息「故事板还没有镜头」，无 `detail`），或在入队阶段发现有镜头缺 `prompt` / 有其它 block 级镜头问题（`JobRunner.submit` 抛，`detail` 里带前三条阻断的 `code: message`） |
| `STORYBOARD_IMPORT_INVALID` | 400 | 导入文件不存在、不是 `.json`、超过 2 MiB、非 UTF-8、不是合法 JSON，或既不是镜头数组也不是含 `shots` 数组的文档 |
| `STORYBOARD_IMPORT_EMPTY` | 400 | 文件解析成功但没有一个可用镜头 |
| `STORYBOARD_EXPORT_INVALID` | 400 | 导出路径为空、扩展名不是 `.json`、目标目录不存在、镜头为空，或写盘失败 |
| `JOB_STORYBOARD_UNSUPPORTED` | 400 | 引擎不支持 `--shots`（`subcommands` 不含 `render`，或 `flags` 不含 `--shots`）。**注意今天没有代码直接抛它**：入队实际是被校验拦下的 `400 JOB_SPEC_BLOCKED`，其 `detail` 里带 `V30_STORYBOARD_UNSUPPORTED`；这个码保留在 `_status_for()` 的 400 映射里，供将来直接调用 |
| `JOB_STORYBOARD_SHOT_INVALID` | — | **引擎侧诊断码**（不是 HTTP 错误码）：`run.log` 出现 `--shots: shot N is missing a string 'prompt'`。出现在任务详情 `error.code`，规则排在 `JOB_PATH_UNENCODABLE` / `JOB_MODEL_MISSING` 之后，避免被无关的路径或文件错误遮蔽 |
| `JOB_SUBMIT_FAILED` | 400 | 任务记录已创建、但落盘镜头文件等提交后步骤失败；`submit()` 回滚该记录、失败策略与 ASCII 工作区后抛出 |
| `JOB_SHOTS_PROMPT_CODEPAGE` | — | **引擎侧诊断码**：storyboard 任务（`mode: "storyboard"`）的 `run.log` 出现 Win32 1113。原因是 tela 0.5.18 的 `--shots` 读取非 ASCII 镜头提示词时的编码缺陷（同一段文字走 `--prompt` 正常），与输出目录无关。分流顺序：取消码 → `JOB_ENGINE_CODEPAGE`（0.5.19 的 `activeCodePage` 缺陷）→ 本码 → `JOB_PATH_UNENCODABLE`。补救是升级引擎 / 拆成单镜在工作台渲染 / 调整措辞 |

RefMod（`app/refmods.py` 的 `RefModError`，由 `refmod_error_handler` 统一成标准信封）：

| code | 状态 | 含义 |
| --- | --- | --- |
| `REFMOD_NOT_FOUND` | 404 | `refmods/<id>.safetensors` 不存在或头部无法解析 |
| `REFMOD_EXISTS` | 409 | 同名文件已存在（构建未勾选覆盖，或重命名撞名） |
| `REFMOD_NAME_REQUIRED` | 400 | 输出名为空 |
| `REFMOD_NAME_INVALID` | 400 | 含路径分隔符 / 非法字符 / Windows 保留设备名，或不是 `.safetensors` |
| `REFMOD_ID_INVALID` | 400 | 路由里的 id 为空 |
| `REFMOD_ROOT_MISSING` | 400 | 还没有配置模型根 |
| `REFMOD_OP_FAILED` | 400 | 重命名 / 回收站操作失败 |
| `JOB_SPEC_BLOCKED` | 400 | 入队门禁发现 `V31_*` 等阻断；`detail` 里带前三条 `code: message`（同名文件的竞态也走这条） |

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
| `{ "storyboards": … }` / `{ "storyboard": … }` / `{ "limits": … }` / `{ "shots": … }` / `{ "job": … }` | 故事板（列表 / 单个 / 上限 / 导入结果 / 整板入队，见 §4.1） |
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
| `TELA_SHARED_SECRET` | 空 | 访问口令；设置后页面必须带一次 `?k=`，API 走 cookie 或 `X-Tela-Access` 头。**非回环绑定时必填**：没设就用持久化的 `lanAccessSecret`，再没有就自动生成一个 |
| `TELA_ACCESS_MAX_FAILURES` | `5` | 同一来源连续猜错多少次后锁定 |
| `TELA_ACCESS_LOCKOUT` | `60` | 锁定秒数 |
| `TELA_ACCESS_DELAY` | `0.35` | 每次猜错的固定延迟（秒） |

---

## 2. 基础与系统

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 存活检查（唯一免鉴权端点）：`ok`、`version`、`pid`、`port`、`uptimeS`、`dev` |
| GET | `/api/bootstrap` | 首屏聚合：`app`、`hardware`、`engine`、`engineInstall`、`deps`、`depInstall`、`settings`、`doctor`、`models`、`firstRun`、`access`、`features`。`models` 是目录扫描结果与家族就绪状态，带 `families` / `h3Ready` / `ideogramReady` / `ideogramText` / `ideogramVae`。`access` 是访问状态摘要（不含口令明文，见 §1.2） |
| GET | `/api/system/hardware` | 硬件检测；`?refresh=1` 强制刷新 |
| GET | `/api/system/doctor` | `tela doctor --json` 映射；`?refresh=1`。模型检查行以 `ModelCatalog` 为准覆盖。`models` 额外带 `checkpointFamilies`（文件名 → 家族）、`families`、`h3Ready`、`ideogramReady`、`ideogramText`、`ideogramVae`；模型就绪按 `h3Ready || ideogramReady` 判定，`MODELS_MISSING` 只在两者都不完整时出现，detail 会列出已识别家族并点名缺失的 Ideogram 组件（Qwen3-VL-8B 文本编码器 / Flux.2 VAE）。`gpu.kernelImageOk` / `gpu.cudaArchitectures` 反映引擎包是否含当前架构内核与构建架构；缺内核时 issues 为 `GPU_KERNEL_MISSING`（不是 `GPU_UNSUPPORTED`） |
| GET | `/api/system/ports?port=` | 端口占用探测：`{ port, free, inUse }` |
| GET | `/api/system/access` | 访问状态：`{ bindHost, port, loopback, wildcard, lanUrls, localUrl, secretRequired, secretSet, secretMandatory, secretSource, secretVisible, secret }`。字段含义见 §1.2 的「访问状态契约」。`secret` 只对本机来源或过了口令门的请求返回，否则为 `null` |
| POST | `/api/system/open-external` | 用默认浏览器打开 `{ url }`，仅允许 http(s) |
| GET | `/api/tutorials` | 内置视频教程清单（`resources/tutorials/manifest.json`），按清单顺序返回 `{ tutorials: [{ id, title, url, imageUrl }] }` |
| GET | `/api/tutorials/{id}/qr` | 教程二维码 PNG（`image/png`）；`Cache-Control: private, max-age=3600`；未知 id 返回 `404 TUTORIAL_IMAGE_NOT_FOUND` |
| POST | `/api/system/diagnostics` | 生成诊断 zip：`{ includeSettings, includeLogs }`，返回 `path` / `sizeBytes` / `createdAt` |
| GET | `/api/logs/tail?file=&lines=` | 应用日志尾部；`file` 必须位于 `logs/` 下 |
| GET | `/api/instance` | 当前实例的 `pid` / `port` / `token` / `dataRoot`（仅本机可见） |
| POST | `/api/window/focus` | 把已有窗口拉到前台（单实例二次启动时用） |
| POST | `/api/shutdown` | 标记后端在窗口关闭后退出 |

`/api/bootstrap` 的 `features` 决定前端哪些入口可用：

```json
{
  "generation": true, "workbench": true, "queue": true,
  "library": true, "models": true, "downloads": true,
  "serve": true, "engineManagement": true
}
```

`serve` 为 `true`（`#/serve` 控制台已交付）；`engineManagement` 在外部链接引擎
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
| GET | `/api/engine/capabilities?version=&refresh=` | flags、子命令、`textQuant`（`--help` 探测到的 text 精度值）、`latentUpscaler`（按版本判断，0.5.20+）、`unprunedCheckpoints`（按版本判断，0.5.21+）、`ideogram`（0.5.21+）、`upscaler`（按版本判断，0.5.19+）、`modelFamilies`（0.5.21+ 为 `["h3","ideogram4"]`，否则 `["h3"]`）与 `storyboardMaxShots`（0.6.1+ → 64，否则 100）。探测缓存版本为 `CAPABILITY_PROBE_VERSION=6`；读取旧缓存时会补全这些字段 |

约定：

- `activate` / `rollback` / `verify` / `install` / 删除版本在**有任务运行时**一律返回
  `409 ENGINE_BUSY`，避免切换引擎打断渲染。
- 外部链接引擎（`--engine-dir` / `TELA_ENGINE_DIR`）标记 `source=linked`，只读；
  安装与删除返回 `ENGINE_LINKED`。
- **硬件不支持时不安装**：`readiness.level == "block"`（例如 A100 / H100）时，
  `install` 在选源之前就返回 `400 ENGINE_GPU_UNSUPPORTED`，`detail` 里带上判定原因；
  `{ zipPath }` 的本地导入同样被拒绝。`check` 不受影响（只读的 GitHub 调用）。
- **`sm_75` 不安装官方包**：RTX 20 / GTX 16（Turing）的 `readiness.supported == true`，但官方
  Release 不含 `sm_75` 内核，因此 `{ version }` 这条路径返回 `400 ENGINE_SM75_KERNEL_REQUIRED`；
  `{ zipPath }` 的本地导入**仍被允许**，用于加载自编译的引擎。`check` 同样不受影响。
- 安装是后台线程 + SSE 推送，HTTP 请求立即返回 `{ install }`。

### 3.1 运行时依赖（llama.cpp / audio.cpp / FFmpeg）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/deps?refresh=1&deep=1` | 三个依赖的快照 + 安装状态；`deep` 会跑 `llama-server --list-devices` / `audiocpp_cli --list-devices` |
| POST | `/api/deps/install` | 启动安装：`{ name: "llama" \| "ffmpeg" \| "audio", force? }`，返回 `{ install }` |
| POST | `/api/deps/install/cancel` | 取消当前依赖安装 |
| DELETE | `/api/deps/{name}` | 仅卸载应用托管的版本；全局/手动指定返回 `DEP_NOT_MANAGED` |

`GET /api/deps` 的形状：

```json
{
  "deps": {
    "llama": {"state": "ok", "source": "path", "version": "b13171", "build": 13171,
              "path": "D:\\...\\llama-server.exe", "devices": ["CUDA0: ..."], "managed": false},
    "ffmpeg": {"state": "ok", "source": "path", "version": "8.0.1", "managed": false,
               "ffprobePath": "...", "ffprobeVersion": "8.0.1"},
    "audio": {"state": "ok", "source": "override", "version": "0.9.9", "managed": false,
              "path": "F:\\...\\audiocpp_cli.exe", "backends": ["cpu", "cuda"],
              "devices": ["CUDA0: ..."]}
  },
  "install": {"state": "idle", "name": null, "phase": null, "message": "", "pct": null, "busy": false}
}
```

来源优先级：显式覆盖 > 全局 `PATH` > 应用托管 `tools/` > 常见位置；显式覆盖失败时
`state=broken`，不回退。`tools.audioPath` 可指向 `audiocpp_cli.exe`，也可直接指向
解压后的 audio.cpp 包目录。audio.cpp 是可选依赖（`required: false`）：安装到
`tools/audio/<version>/`，下载 GitHub Release 的 Windows 包，按驱动选择 CUDA
（13.3 / 12.4，同主版本按 CUDA 次版本兼容规则）或 CPU，并一并下载对应的 cudart 包；
没有匹配的 cudart 时回退 CPU。安装成功后的托管目录同样会加入工具 `PATH`。
安装成功后应用会把 `tools/ffmpeg/bin` 与 `tools/llama/<build>` 前置到自身与子进程的 `PATH`。

### 3.2 音频（audio.cpp：语音识别 / 音色克隆）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/audio/status` | audio.cpp 依赖（浅探测，60 秒缓存；不启动 CUDA）、音频模型状态（`models.clones` 列出全部音色克隆模型）、`renderBusy` / `serveRunning` |
| POST | `/api/audio/asr` | `{ sourcePath, language, outputFormat: "text" \| "srt", title?, lyricsText? }` → `{ job }`；音频或视频（视频先由 FFmpeg 抽取 16 kHz 单声道 WAV），SRT 需要 `Qwen3-ForcedAligner-0.6B-GGUF` 且语言不能是 `auto`。`lyricsText` 非空时切换为**歌词强制对齐**（`--task align` + `--text`，family 固定 `qwen3_forced_aligner`）：语言必填（`AUDIO_ALIGN_LANGUAGE_REQUIRED`）、需要对齐模型（`AUDIO_ALIGNER_MISSING`）、行数上限 400 行 / 12 000 字（`AUDIO_LYRICS_TOO_LONG`），输出固定 `transcript.srt`（按用户行逐行给出时间轴，词级时间戳不匹配时按字比例摊到各行，`meta.alignExact` 标记是否逐字命中）；粘贴的 SRT 行号与时间轴行会被自动剔除 |
| POST | `/api/audio/clone` | `{ referencePath, referenceText? ≤ 1000 字, text ≤ 1000 字, language, title?, seed?, model?, emoText? ≤ 200 字, emoVector?[8], emoAlpha?, useRandom?, durationFactor?, instruct? ≤ 200 字, stylePrefix? ≤ 100 字 }` → `{ job }`；`referenceText` 是参考音频里说的文字，存在时通过 `--reference-text` 交给模型（F5-TTS / Qwen3 TTS / CosyVoice3 会使用，IndexTTS2 忽略）；`model` 是 `audio_models/tts` 下的模型目录名（省略时用默认模型，优先 `IndexTTS2.5-GGUF`）。情感/风格参数按家族差异化下发：IndexTTS2 走情感参数（`emoText` 情感描述、`emoVector` 八维向量 `[happy, angry, sad, afraid, disgusted, melancholic, surprised, calm]` 各维度 0–1 且**各维度之和 ≤ 1.0**、全 0 视为未设置、`emoText` 与 `emoVector` **互斥**（同时非空返回 `AUDIO_EMO_SOURCE_CONFLICT`）、`emoAlpha` 情感强度 0.0–1.0、`useRandom` 情绪随机性、`durationFactor` 语速 0.5–2.0，仅在模型 `options.request` 声明对应 option 时下发，且 `emoAlpha=1.0` / `durationFactor=1.0` 这两个引擎默认值不额外下发）；CosyVoice3 走 `instruct` 自然语言指令（后端补 `<|endofprompt|>` 结束符，切换 `template_name=instruct`；仅非空指令才下发，空指令不会切模板）；VoxCPM2 走 `stylePrefix` 风格前缀（作为括号前缀拼到朗读文本开头）；参考音频统一转 WAV 后由所选 TTS 模型合成 |
| POST | `/api/audio/trim` | `{ sourcePath, startSec, endSec, preserveQuality? }` → `{ path, name, durationS, sizeBytes }`：用 FFmpeg 切出源媒体的 `[startSec, endSec)` 片段（区间按 ffprobe 时长夹取，非法区间 / 不足 0.05 秒返回 `AUDIO_TRIM_RANGE`，FFmpeg 失败返回 `AUDIO_TRIM_FAILED`）。按扩展名分流：视频源重编码为 H.264 + AAC 的 MP4（`yuv420p`、`+faststart`，奇数宽高会先向下取偶；源无音轨则输出也无音轨），音频源默认转 16 kHz 单声道 WAV；`preserveQuality: true` 时保留源采样率与声道（WAV / `pcm_s16le`），供 MV 这类要拿裁剪结果当配乐的场景使用。产物写入 `{TELA_DATA}/audio/trim/clip-<时间戳>.{mp4,wav}`（`{TELA_DATA}` 即数据根目录），由前端的「裁剪音频 / 裁剪视频」对话框（`AudioTrimDialog` / `VideoTrimDialog`）调用；需要 FFmpeg（缺失 `AUDIO_FFMPEG_MISSING`），`tela serve` 运行中拒绝（`AUDIO_SERVE_BUSY`）。该端点不创建任务，只返回裁好的文件路径，由页面回填到输入槽位 |
| GET | `/api/audio/jobs/{job_id}/files/{name}` | 读取本任务产物：`source.wav` / `reference.wav` / `transcript.txt` / `transcript.srt` / `output.wav` / `meta.json`；仅允许白名单文件名，未知任务或非音频任务 404 |
| POST | `/api/audio/jobs/{job_id}/save` | `{ name, path }`：把指定产物复制到用户通过原生保存对话框选择的位置（WebView2 不触发 `<a download>`）；缺扩展名时补上产物扩展名，返回 `{ ok, path, sizeBytes }` |

音频模型固定扫描 `{TELA_MODELS}/audio_models/`：

- `Qwen3-ASR-1.7B-GGUF`（语音识别）
- `Qwen3-ForcedAligner-0.6B-GGUF`（SRT 时间轴，可选）
- `tts/<模型目录>`（音色克隆，例如 `tts/IndexTTS2.5-GGUF`、`tts/CosyVoice3-GGUF`）

`tts/` 下每个子目录视为一个音色克隆模型；模型家族、任务、语言列表与
`options.request` 请求参数从 GGUF 文件头的 `audiocpp.model_spec.*` 元数据读取（无法读取
时交给 audio.cpp 自动识别，语言回退到 IndexTTS 的集合）。只列出任务包含 `clone` 的模型；
`/api/audio/status` 用 `models.clones` 返回全部可选模型，`models.clone` 保留为默认模型
（优先 `IndexTTS2.5-GGUF`），每个模型另带 `requestOptions` / `legacyModel`（true 表示权重头里没有
`options.request`，能力位是按 IndexTTS2 兼容模式推断的） / `supportsLanguage` /
`supportsSeed` / `requiresReferenceText` / 情感与风格能力位（`supportsEmoText` /
`supportsEmoVector` / `supportsEmoAlpha` / `supportsRandom` / `supportsDurationFactor` /
`supportsEmotion` / `supportsInstruct`（CosyVoice3 自然语言指令）/
`supportsStylePrefix`（VoxCPM2 文本前缀，需模型声明 `reference_text` 或 `ultimate_clone`））。
模型在 `options.request` 中把 `reference_text` 标为 `required` 时 `requiresReferenceText`
为 true（例如 F5-TTS）；**CosyVoice3 家族始终为 true**（零样本克隆必须用参考音频的
文字对齐），无论权重头是否标注 `required`。选中的模型 `requiresReferenceText` 为 true
而 `referenceText` 为空（或只有空白）时，`POST /api/audio/clone` 在入队前返回
`400 AUDIO_REFERENCE_TEXT_REQUIRED`；其他模型仍可留空。命令行只传模型声明支持的参数：
`interval_silence_ms`、`--language`、`--seed` 在模型不支持时省略；`--reference-text`
在任务带有非空 `referenceText` 时传入。IndexTTS2 情感参数经 `--request-option <name>=<value>` 下发，
CLI 名对齐内嵌 model_spec：`use_emotion_text` / `emotion_text` / `emotion_vector=[v,...]` /
`emotion_alpha` / `use_random_emotion` / `duration_scale`，模型未声明对应 option 即省略；
`emoText` 与 `emoVector` 互斥，二选一非空。CosyVoice3 的 `instruct` 非空时下发
`template_name=instruct` 与 `instruct=<文本><|endofprompt|>`（结束符已存在则不重复追加）；
VoxCPM2 的 `stylePrefix` 不进 `--request-option`，而是拼进 `--text` 开头的括号前缀。
VoxCPM2 会先探测参考音频时长，并按 16 kHz
`AudioVAE` 编码容量追加 `--session-option voxcpm2.audiovae_encoder_sample_capacity=<对齐到 640 的样本数>`，
避免超过默认 15 秒的参考音频在模型内部失败。CosyVoice3 语言由模型自行识别，任务按
`language: auto` 记录。无规格的旧模型继续按 IndexTTS2 兼容模式处理。
`POST /api/audio/clone` 的 `model` 只接受 `tts/` 下的裸目录名；任务 `spec.cloneModel`
记录所选目录，重试与队列导入会沿用同一模型。

`POST` 先校验依赖、模型、源文件与输出目录，再入队；音频任务与 tela 渲染共享同一个
GPU 串行锁（同一个 `JobStore` 与 SSE 事件流，`mode` 为 `audio-asr` / `audio-clone`）。
取消与重试继续走 `/api/jobs/{id}/cancel`、`/api/jobs/{id}/retry`，服务端按任务 `spec.kind`
分派到音频执行器。产物落在 `{TELA_OUTPUT_DIR}/audio/{asr,clone}/<jobId>/`；任务详情与
进度仍通过 `/api/jobs/{id}` 读取。SRT 由应用把词级 JSON 分组生成（UTF-8 BOM + CRLF），
CLI 只负责输出 ASR 文本与词时间戳。

`POST /api/audio/trim` 的裁剪产物是页面自己消费的临时片段（不是任务产物）：放在数据根的
`audio/trim/` 下，路径在 `/api/media/preview` 的允许根之内，因此保存 / 回填后可以直接内嵌预览；
该目录只增不减，用户可自行清理，不影响任务记录。

`POST /api/fs/probe` 探测到存在的媒体文件后会把路径加入进程内 `MediaGuard`，
所以**手动在输入框里键入**的素材路径（不走原生选择框）同样能通过 `/api/media/preview`
内嵌预览；非媒体文件与不存在的路径不会被记住。

### 3.3 提示词助手（云端 / 本地）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/llm` | provider、云端配置（不含 Key）、本地模型列表/状态、`renderBusy`、`canOptimize`；本地状态含 `modelLabel`（跟随设置里选中的模型，不一定是正在运行的那个）、`runningModel` / `runningModelLabel`、`modelPendingRestart`（设置与运行中模型不一致时为 true，重启生效）、`mmprojPath`（当前生效的 mmproj，显式配置优先）与 `mmprojAvailable` |
| POST | `/api/llm/start` | 启动本地 `llama-server`（异步，立即返回 `starting`） |
| POST | `/api/llm/stop` | 停止本地 `llama-server` |
| POST | `/api/llm/test` | 用 1 条短消息自检；返回 `{ ok, reply, model, elapsedMs }` |
| PUT | `/api/llm/credentials` | 保存云端 API Key：`{ apiKey }`；不回显 |
| DELETE | `/api/llm/credentials` | 清除云端 API Key |
| POST | `/api/prompt/optimize` | 生成提示词：`{ spec, brief, action, options }`；`spec.mode=dub` 时走 `--dub` 声音规范，返回 `format: "dub"` |
| POST | `/api/prompt/optimize/cancel` | 取消当前生成：`{ requestId? }` |
| POST | `/api/prompt/assets/understand` | 理解一项参考素材：`{ spec, label, note?, force?, outputLanguage? }`；返回 `{ asset }` |

`action` 为 `draft` / `rewrite` / `polish` / `translate`。`options` 可含
`durationSeconds`、`shots`、`outputLanguage`（`zh` / `en`，也接受 `language` 旧字段；
缺省取 `settings.promptAssistant.defaults.language`，再缺省为 `en`）、`fullGuide`、
`existingPrompt`；工具页独立使用时
可传 `target` 强制 `T2VA` / `I2VA` / `FL2VA` / `L2VA` / `Ref2VA`。
`outputLanguage` 只影响描述正文；H3 字段名、参考标签与 `<d>[Language]` 台词标签保持原格式。
响应 `meta.outputLanguage` 回显实际使用的语言（H3 / dub / inpaint 三条路径都带）。
H3 路径会做一次解析归一化：接受中文/空格分隔的字段名（如 `综合多模态描述`、`overall soundscape`）、
编号或 `【】` 包裹的小标题、`【镜头 1】` / `<图片 1>` 等本地化格式标记，以及 `在 00:03.5`
时间戳；缺失的 `[Shot 1]` 会自动补上，中文输出时 `<d>` 内缺语言标签会补 `[Chinese]`。
`prompt.defects` 是缺失字段 +「值得重试」的警告（台词标签缺失、镜头数超限、标签越界、
语言不匹配等），后端最多重试 `MAX_REPAIR_ATTEMPTS`（2）次并保留缺陷最少的一版；
本地 provider 仍失败时会再用 compact 契约重试一次，`meta.repaired` 表示是否发生过重试。
`options.assetBriefs` 是已编辑好的素材理解条目
（`[{ label, kind?, name?, text }]`），后端只接受当前 `spec` 实际存在的标签，
最多 12 条 / 每条 1200 字符 / 合计 6000 字符，超出会截断并在 `meta.assetBriefsTruncated` 标出。

`spec.mode=dub` 时 `target` 与 `assetBriefs` 会被忽略：配音没有参考槽，也不需要 H3 字段。
该路径把 `existingPrompt`（或 `brief`）改写成一段声音描述，`prompt` 形状为
`{ text, format: "dub", h3Mode: "DUB", sections: {}, missing: [], warnings, charCount }`，
`meta.dub.durationSeconds` 是台词预算用的时长（`options.durationSeconds` → 源视频 ffprobe →
`null`）。首轮缺少 `<d>[Language]` 标签时会自动重试一次，`meta.repaired` 标出。

`spec.mode=ideogram` 时返回 `PROMPT_MODE_UNSUPPORTED`，`detail` 说明 Ideogram 4.6 使用自然语言英文提示词、
需直接在提示词卡手写（AI 优化只覆盖 H3 / 配音 / FaceFix）；工具页提示词助手也不会把结果写回 Ideogram 草稿。

响应：

```json
{
  "requestId": "p-8f3a2c",
  "prompt": {"text": "...", "format": "base", "h3Mode": "FL2VA",
             "sections": {"...": "..."}, "missing": [], "warnings": [], "charCount": 1234},
  "meta": {"provider": "cloud", "model": "m", "elapsedMs": 8200,
           "usage": {"promptTokens": 0, "completionTokens": 0},
           "finishReason": "stop", "repaired": false, "outputLanguage": "en",
           "assetsUsed": 2, "assetBriefsTruncated": false}
}
```

素材理解响应：

```json
{
  "asset": {
    "label": "<Picture 1>", "kind": "image", "name": "hero.png",
    "path": "D:/refs/hero.png", "text": "A young woman with long dark hair…",
    "cached": false, "frames": 0, "model": "vision-model",
    "warnings": [], "meta": {"provider": "cloud", "elapsedMs": 2100}
  }
}
```

音频不调用视觉模型：`text` 为元数据 + 手写备注，`warnings` 说明「音频无法自动理解」。
`outputLanguage`（`zh` / `en`）控制描述正文语言，缺省取 `promptAssistant.defaults.language`；
缓存键包含语言，切换语言不会复用语种不符的描述，`asset.meta.outputLanguage` 回显。
路径只允许当前草稿引用、输出/模型/数据目录与任务产物；越界返回
`403 ASSET_PATH_FORBIDDEN`。

错误码：`LLM_DISABLED`、`LLM_NOT_CONFIGURED`、`LLM_NOT_INSTALLED`、`LLM_MODEL_MISSING`、
`LLM_MMPROJ_MISSING`（开启了「加载 mmproj」但没有可用的 mmproj 文件，或显式指定的文件不存在）、
`LLM_MODEL_RUNNING`（本地服务运行中切换模型会被设置接口拒绝，详见 §8）、
`LLM_START_FAILED`、`LLM_LOAD_TIMEOUT`、`LLM_RENDER_BUSY`、`LLM_BUSY`、`LLM_OFFLINE`、
`LLM_AUTH_FAILED`、`LLM_RATE_LIMITED`、`LLM_TIMEOUT`、`LLM_BAD_RESPONSE`、
`LLM_CONTEXT_TOO_SMALL`、`LLM_ENV_KEY`、`LLM_CANCELLED`；
提示词层的 `PROMPT_MODE_UNSUPPORTED`、`PROMPT_EMPTY_BRIEF`、`PROMPT_ACTION_INVALID`；
素材理解的 `ASSET_LABEL_UNKNOWN`、`ASSET_NOT_FOUND`、`ASSET_FORMAT_UNSUPPORTED`、
`ASSET_FFMPEG_MISSING`、`ASSET_TOO_LARGE`、`ASSET_VISION_UNAVAILABLE`、
`ASSET_UNDERSTANDING_EMPTY`、`ASSET_PATH_FORBIDDEN`。
`LLM_RENDER_BUSY` 只在本地 provider 且渲染运行/排队时出现；云端不受影响。

### 3.4 客户端自更新（Tela Desktop 本体）

应用本体的更新通道是 `mailzwj/TelaDesktop` 的 GitHub Release；安装包资产名
`TelaDesktop-Setup-<version>.exe`，资产 `digest`（`sha256:...`）用于校验。与第 3 节的
tela 引擎更新完全独立。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/app/update` | 当前下载/安装状态 + 最近一次检查结果（**不发起网络请求**） |
| POST | `/api/app/update/check` | 检查 Release：`{ force }`；30 分钟内存缓存，`force` 跳过 |
| POST | `/api/app/update/download` | 后台下载安装包并校验；立即返回 `{ update }`，进度走 SSE |
| POST | `/api/app/update/cancel` | 取消下载 |
| POST | `/api/app/update/install` | 启动分离的更新助手（绝对路径 PowerShell，缺失时回退 `cmd.exe` 批处理）：等待本进程退出 → `安装包 /S` → 重新启动应用 |

约定：

- `GET /api/app/update` 的 `check` 为 `null` 表示本次运行还没检查过；前端启动时按
  `settings.ui.checkAppUpdate`（默认开）调用一次 `check`。
- `check` 只接受非 draft / 非 prerelease 的版本；`updateAvailable` 由三段版本号比较得出。
- `download` / `install` 一次只允许一个；并发返回 `409 UPDATE_BUSY`。
- `install` 在**有任务渲染或排队**、**引擎正在更新**时返回 `409 UPDATE_BUSY`；安装前会
  取消进行中的提示词请求并停止本地 `llama-server`。
- 只有冻结版且 `HKCU\Software\TelaStudio\InstallDir` 与当前程序目录一致时才允许安装；
  源码模式、免安装目录版返回 `400 UPDATE_UNSUPPORTED`（`installReason` 给出原因），
  前端改为「打开发布页」。
- 安装包下载到 `<数据目录>/updates/<version>/`，助手脚本为 `updates/apply-update.ps1`
  （UTF-8 with BOM），日志写 `updates/apply.log`。
- SSE：`app.update.started`、`app.update.state`、`app.update.finished`、
  `app.update.failed`、`app.update.cancelled`、`app.update.installing`、
  `app.update.available`。
- 错误码：`UPDATE_OFFLINE`、`UPDATE_RATE_LIMIT`、`UPDATE_CHECK_FAILED`、
  `UPDATE_NOT_FOUND`、`UPDATE_ASSET_MISSING`、`UPDATE_DOWNLOAD_FAILED`、
  `UPDATE_HASH_MISMATCH`、`UPDATE_SIZE_MISMATCH`、`UPDATE_LAUNCH_FAILED`（502）；
  `UPDATE_BUSY`（409）；`UPDATE_NOT_AVAILABLE`、`UPDATE_NOT_READY`、
  `UPDATE_UNSUPPORTED`（400）。

### 3.5 本地服务（`tela serve`）

`app/serve.py` 的 `ServeManager` 拥有一个常驻子进程；控制台页面是 `#/serve`。
进程随应用退出（先 `POST /free`，3 秒优雅后强杀）。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/serve` | `{ serve, options }`：当前状态 + 启动表单所需的模型 / preset / 局域网地址 |
| POST | `/api/serve/start` | 启动：`{ checkpoint, preset, port, crf, pixFmt, preloadCodecs, quant, loras, extraArgs, lan, lanConfirmed }` |
| POST | `/api/serve/stop` | 停止（先尝试 `/free` 再终止进程树） |
| POST | `/api/serve/free` | `POST /free`，返回释放前后 `vram_free_mb` 与差值 |
| GET | `/api/serve/log?lines=` | 子进程 stdout/stderr 的日志尾部 |

`serve` 状态对象（节选）：

```json
{
  "state": "ready",
  "running": true, "ready": true,
  "pid": 20884, "host": "127.0.0.1", "port": 8765,
  "url": "http://127.0.0.1:8765", "lan": false, "lanUrls": [],
  "startedAt": "2026-12-15T02:57:47Z", "uptimeS": 15.6,
  "checkpoint": "…\\minimax_h3_…int4.safetensors",
  "health": {"ready": true, "status": "ok", "vram_free_mb": 19665, "vram_total_mb": 32579},
  "vram": {"freeMb": 19665.0, "totalMb": 32579.0, "usedMb": 12914.0},
  "error": null, "logPath": "…\\logs\\serve-20261215-105747-8765.log"
}
```

约定：

- 状态机：`stopped` → `starting` → `ready` → `degraded` / `stopping` → `stopped`，
  任一步失败进入 `failed`（`error` 带错误信封）。`degraded` = 进程还在但 `/health`
  连续 3 次没有 `ready:true`。
- **就绪判定必须看 `ready === true`**：tela 0.5.18 在加载权重期间就返回 HTTP 200，
  但 body 是 `{"ready": false, "status": "loading"}`。
- `start` 立即返回 `starting`（权重加载约 13–25 秒），前端轮询 / SSE 跟进。
- 启动前检查：引擎存在、端口可用、`checkpoint` 与 `preset` 二选一、CRF 0–51、
  `pixFmt` 仅 `yuv420p|yuv444p`、高级参数不能覆盖 `--listen` / `--models` 等受管 flag。
- 有渲染任务运行或排队时启动返回 `409 SERVE_RENDER_BUSY`；serve 运行时工作台开始生成
  会提示「停止 serve 并继续」，批量生成直接拒绝。
- 局域网监听：`settings.serve.allowLan` 必须先为 `true`，且请求带 `lanConfirmed: true`，
  否则 `403 SERVE_LAN_DISABLED` / `403 SERVE_LAN_CONFIRM`。默认只监听 `127.0.0.1`。
- 错误码：`SERVE_BUSY` / `SERVE_NOT_RUNNING` / `SERVE_PORT_IN_USE` / `SERVE_RENDER_BUSY`
  （409）；`SERVE_LAN_DISABLED` / `SERVE_LAN_CONFIRM`（403）；`SERVE_NO_ENGINE` /
  `SERVE_UNSUPPORTED` / `SERVE_INVALID`（400）；`SERVE_START_FAILED` / `SERVE_OFFLINE` /
  `SERVE_HTTP_FAILED` / `SERVE_EXITED` / `SERVE_BAD_RESPONSE`（502）；`SERVE_TIMEOUT`（504）。

---

## 4. Spec、校验与命令

Spec 是工作台的唯一事实来源：所有控件只改 Spec，校验与命令一律走后端。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/spec/modes` | 生成模式元数据（`id` / `label` / `output` / `p0` / `requires`）与 `SPEC_VERSION`；共 **18** 个模式（含 `ideogram` 与隐藏的 `replay` / `dub` / `upscale`） |
| GET | `/api/spec/defaults?mode=` | 指定模式的默认 Spec（省略 `mode` 时用 `ref2va-multi`，即工作台的默认模式） |
| GET | `/api/minimal/profile?mode=&checkpoint=` | 极简生成配置：默认 Spec、`euler/8`、SelfLift `5+3/x2`、可选主模型列表与依赖状态；`mode` 仅接受 `t2v` / `i2v` / `fl2va-keyframes` / `ref2va-multi`，`checkpoint` 可选（缺省用 Singularity 默认模型） |
| POST | `/api/spec/normalize` | 归一化 Spec，返回自动吸附产生的 `issues` 与 `summary` |
| POST | `/api/validate` | 37 条硬约束校验（后端权威，含 SelfLift V33 / 局部重绘 V34 / Ideogram V36 / 超分 V37），额外返回显存 / 耗时 `estimate` |
| POST | `/api/command/preview` | 生成 argv、展示串、`.ps1` / `.bat` 片段；`{ engineExe }` 可覆盖可执行文件。`mode=ideogram` 时只生成图像渲染命令（见下） |
| POST | `/api/command/export` | 导出脚本：`{ spec \| jobId, format: "ps1" \| "bat", path }` |

`0.11.0` 新增的 Spec 字段（都可选，旧草稿缺省时按引擎默认）：

| 字段 | 说明 |
| --- | --- |
| `refs[].promptOnly` | `--ref ...:prompt`，只进提示词编码器 |
| `output.metadata` | `embed`（默认，省略 flag）/ `none`（`--metadata none`） |
| `output.format` | `dub` 输出容器：`mp4` / `wav` / `flac` / `mp3` |
| `sampling.guidance` / `sampling.slg` | `--guidance` / `--slg` 字符串 |
| `dials[]` | `{ ref, strength?, hold? }`，序列化为 `--dial` |
| `extend[]` | `{ path, frames?, at?, noAudio?, soft? }`，序列化为 `--extend` |
| `extendFollowSource` | 为真时不写 `--width` / `--height` / `--size` |
| `dub.source` | `--dub` 的源视频 |
| `replay.from` | `mode=replay` 的 `--from` 源文件 |

`0.12.0` 新增的 Spec 字段（都可选，旧草稿缺省时关闭）：

| 字段 | 说明 |
| --- | --- |
| `latentUpscale.enabled` | 启用 `--latent-upscaler` 两段式 |
| `latentUpscale.model` | `latent_upscale_models/` 里的权重名或绝对路径 |
| `latentUpscale.stage1Steps` | 首段步数；第二段 = `sampling.steps - stage1Steps` |
| `latentUpscale.scale` | `:x<scale>` 目标倍率（`targetWidth/Height` 为 0 时使用） |
| `latentUpscale.targetWidth` / `targetHeight` | `:size=WxH` 目标尺寸，32 的倍数且大于首段 |
| `latentUpscale.splitSigma` | 可选 `:split=<sigma>`，`(0, 1)` |

`0.20.0` 新增的 Spec 字段（`mode=upscale` 独立超分，都可选）：

| 字段 | 说明 |
| --- | --- |
| `upscale.source` | 要超分的源图像 / 视频（`-i`） |
| `upscale.model` | `upscale_models/` 里的超分模型，默认 RelayVSR x2；token 首项 |
| `upscale.scale` | 倍率（`(0, 8]`，默认 2），`--upscaler` 的 `:x<scale>` |
| `upscale.vae` | 可选 `:vae=<path>` |
| `upscale.quant` | `int8` / `bf16`（留空自动），`:quant=` |
| `upscale.detail` / `upscale.colorFix` | `:detail=0–1` / `:color-fix=lab\|wavelet\|adain` |
| `upscale.noise` / `upscale.seed` | `:noise=0–2`（仅 SeedVR2）/ `:seed=` |
| `upscale.tile` / `tileOverlap` / `batch` / `overlap` / `interval` | `:tile=` / `:tile-overlap=` / `:batch=` / `:overlap=` / `:interval=` |

规则 36（`V36_*`，Ideogram 4.6 家族）在 `mode=ideogram` 或选中 Ideogram checkpoint 时启用：

| code | 含义 |
| --- | --- |
| `V36_FAMILY` | Ideogram checkpoint 只能用于 `ideogram` 模式；该模式也必须选 Ideogram checkpoint |
| `V36_ENGINE` | 需要 tela **0.5.21+**；引擎报告 `capabilities.ideogram=false` 也会阻断 |
| `V36_SAMPLER` | 只支持 `euler` |
| `V36_CFG` | CFG-free，`sampling.cfg` 必须为 `1.0` |
| `V36_NEG_PROMPT` | 不读负面提示词，`prompt.negative` 必须为空 |
| `V36_STEPS` | `sampling.steps` 必须 ≥ 1 |
| `V36_DIT_QUANT` | `quant.dit` 只能是 `int8` / `bf16`；INT8 checkpoint 不能配 `bf16` |
| `V36_REFS` | 只接受 0–3 张图片参考，不接受视频 / 音频 / `promptOnly`（`:prompt`） |
| `V36_VIDEO` | 图片模式专属：`frames` 必须为 1；音频、首尾帧、knots / guidance / slg、extend、RefMod、dials、SelfLift 与长视频分窗字段都会被阻断 |
| `V36_SIZE` | 短边 ≥ 256、长边 ≤ 8192、总像素 ≤ 4096×4096、长宽比 ≤ 6:1；`followRefSize` 对图片参考生效时跳过（命令不写尺寸） |
| `V36_OUTPUT` | `output.format` 必须为 `png`；输出名后缀接受 `.png` / `.jpg` / `.jpeg` / `.webp`，其他后缀阻断 |

`V30_STORYBOARD_SHOT_CAP`（block）按活动引擎限制整板镜头数：tela **0.6.1+ → 64**，旧引擎 / 未知版本 → 100；
`V30_STORYBOARD_SHOTS` 仍是空故事板。

`mode=ideogram` 时跳过 H3 专属的模型根 / checkpoint 可加载性检查，改跑 `V36_*`（`V36_FAMILY` 会拒绝 H3 checkpoint）；缺文件仍会报 `V22_MODEL_MISSING`。
`/api/command/preview` 只输出 Ideogram 白名单参数：`--checkpoint`、可选 `--preset`、`--lora`、
图片 `--ref`（不带 `:prompt` / 尺寸后缀）、`--width` / `--height`（跟随参考图时省略）或 `--size`、
`--snapback`（`auto` 在 0–1 参考时省略、2–3 参考时发 `off`）、`--prompt @file`、`--steps`、`--sampler`、
`--cfg`、`--quant dit=…` / `--quant text=…`、`--cuda-graph`、`--vram-budget`、`--seed`、
`--metadata none`、`--name` 与 `-o`。**不会**出现 `--image-vae`、`--dwd-adapter`、shift / knots /
guidance / slg / dial、audio、frames、crf、pix-fmt、keyframes、canvas / mask、window-*、extend、
latent-upscaler、refmod、`--shots` 或 `--vae`（P1 由引擎自动发现 `flux2-vae.safetensors`）。

隐藏模式 `replay` / `dub` / `upscale` 也会出现在 `/api/spec/modes` 的 `modes` 列表中（都带
`hidden: true`）；工作台不展示它们，分别由作品库「1:1 回放」、`#/tools/dub` 与 `#/tools/upscale` 创建。

规则 37（`V37_*`，`mode=upscale`）覆盖独立图像 / 视频超分：

| code | 含义 |
| --- | --- |
| `V37_SOURCE_REQUIRED` | 缺少要超分的源图像 / 视频（`upscale.source`） |
| `V37_SOURCE_KIND` | 只接受图像（png / jpg / webp / bmp / tif）或视频（mp4 / mov / mkv / webm / avi / m4v） |
| `V37_SOURCE_MISSING` | 源图像 / 视频文件不存在 |
| `V37_MODEL_REQUIRED` | 缺少超分模型（`upscale.model`，可跳转下载中心） |
| `V37_MODEL_KIND` | 必须是 `.safetensors` 等模型文件，且角色为 `upscale` |
| `V37_MODEL_MISSING` | 超分模型文件不存在 |
| `V37_SCALE` | 倍率必须在 `(0, 8]`；RelayVSR x2 / x4 必须用与模型名对应的倍率 |
| `V37_VAE` | 指定的超分 VAE 文件不存在 |
| `V37_QUANT` | 量化只能留空（自动）或 `int8` / `bf16` |
| `V37_NOISE` | `noise` 必须在 0–2 之间；RelayVSR 不支持 `noise` |
| `V37_VIDEO_OUTPUT` | 输出扩展名必须与源类型一致（图像源 `.png`，视频源 `.mp4`） |
| `V37_ENGINE` | 需要 tela **0.5.19+**；引擎报告 `capabilities.upscaler=false` 也会阻断 |
| `V37_CONFLICT` | 与 `latentUpscale` / `model.checkpoint` / `dub.source` / `audio` 等采样栈字段冲突 |

`mode=upscale` 只生成超分命令：`render -i <source> --upscaler <token> -o <out>`，另可选
`--seed` / `--crf` / `--pix-fmt` / `--metadata none` / `--name`；`--upscaler` 的 token 为
`<模型路径>[:x<倍率>][:vae=<path>][:quant=int8|bf16][:detail=..][:color-fix=..][:tile=..][:tile-overlap=..][:batch=..][:overlap=..][:interval=..][:noise=..][:seed=..]`。
**不会**出现 `--checkpoint`、提示词、参考 / 音频、`--width` / `--height` / `--size`、`--frames`、采样器与 `--preview`。
`prepare_spec` 会把 H3 字段（采样 / 音频 / 帧数 / 画布等）清掉，图像源固定 `frames=1`、视频源 `frames=0`，
不写几何尺寸、`metadata=none`；超分没有 `--preview` 采样预览。

### 4.1 极简生成固定配置

`GET /api/minimal/profile?mode=&checkpoint=` 返回 `{ profile, spec }`，只读，不落盘：

- `mode`：`t2v` / `i2v` / `fl2va-keyframes` / `ref2va-multi`，默认 `ref2va-multi`；
  其他值返回 400。
- `checkpoint`：可选；按 name / path / 引擎值匹配一个 `diffusion` 模型。缺省时优先
  `diffusion_models/` 里名称包含 `Singularity` 的第一个，否则取第一个可用模型。
- `profile.checkpoints`：当前引擎可加载的主模型列表（`name` / `value` / `path` / `quant` /
  `precision` / `ditLayout` / `experimental` / `selected`），`profile.defaultCheckpoint`
  为当前选择。
- `spec`：`default_spec(mode)` 叠加固定项后经 `prepare_spec` 归一化：
  - checkpoint：当前选中的 `diffusion_models/` 模型；
  - LoRA：全能参考用 `pika_h3_flex_turbo_8step_hd_ref2va.safetensors`，其他模式用
    `pika_h3_flex_turbo_8step_hd_fl2va.safetensors`，均为 `branch` / strength `1.0`；
  - `sampler=euler`、`steps=8`、`latentUpscale={enabled:true, stage1Steps:5, scale:2}`；
  - `quant.dit=int8`、`16:9`、`0.5 MP`、`5 s`。
- `profile.dependencies`：`checkpoint` / `lora` / `latentUpscaler` / `textEncoder` /
  `videoVae` / `audioVae` 六项，`state` 为 `ok` / `missing` / `unsupported` /
  `unreachable` / `external`；音频 VAE 为必需（四个模式都默认 `audio=generate`）。
- `profile.fixed`：页面展示用的固定参数和分辨率范围（`0.2–1.0 MP`，步长 `0.1`）。

规则 22 的模型类问题码（`V22_MODEL_MISSING` 也可上报在 `model.textEncoder` 字段；其余在 `model.checkpoint` 上报，修复入口指向模型路径设置）：

| code | 含义 |
| --- | --- |
| `V22_MODEL_MISSING` | 模型根里没有该文件（也没选 preset） |
| `V22_MODEL_UNRESOLVABLE` | 文件存在，但值的形式引擎取不到：相对路径落在角色目录的子目录里或来自外部根；按提示重选即可换成绝对路径 |
| `V22_MODEL_ROOT_SCOPE` | 文本编码器 / 视频 VAE 只存在于外部（ComfyUI）目录。tela <0.6.1 按固定文件名只从模型根读取（block）；0.6.1+ 会回退查找，降为 warn。显式选择了 `model.textEncoder`（`--text-encoder`）时跳过文本编码器这项检查；VAE 仍按固定名检查 |
| `V22_MODEL_NAME_MISMATCH` | 模型根里该角色有文件，但引擎取不到：文件在子目录里，或名字不是引擎要的固定文件名（`tela doctor` 与主根目录一致时才能判定）。0.6.1+ 因有 `COMFYUI_MODELS` / Hugging Face 缓存回退而降为 warn |
| `V22_CHECKPOINT_UNLOADABLE` | 选中的 DiT 两种可加载格式都不是：既没有 `adaln_t_table`（剪枝格式），也不是完整的未剪枝 Comfy-Org 检查点（`time_embedder` + `token_refiner` / `condition_proj`），或量化描述不是 tela 的 int8 convrot。引擎会在加载权重时直接报错 |
| `V22_CHECKPOINT_UNPRUNED_UNSUPPORTED` | 未剪枝 Comfy-Org 检查点需要 tela **0.5.21+**（加载时把 AdaLN 投影为 rank-8）；当前引擎更旧。升级引擎或用 `tela quantize` 转成剪枝格式 |
| `V22_UNPRUNED_DWD` | 未剪枝 checkpoint 与 `--dwd-adapter` 互斥：pi-H3 DWD 仍要求剪枝检查点 |
| `V22_UNPRUNED_ADALN_LORA` | 该 LoRA 命中 `adaln_proj.linear`，未剪枝 checkpoint 没有可折叠/挂载的目标层 |
| `V22_QUANT_CHECKPOINT_MISMATCH` | `quant.dit` 与 checkpoint 精度不一致：预量化 INT4/NVFP4 只能配 `w4a8`/`w4a4` 或 `nvfp4`/`nvfp4a8`，INT8 不能配 `bf16`（均 block）；其余组合给 warn 与一键修正（例如 INT8 文件仍写着预设的 `w4a8`） |

`/api/command/export` 的行为：

- `format` 只接受 `ps1` / `bat`，`path` 的扩展名必须与之一致，父目录必须已存在。
- 按 `spec` 导出时会先落盘 `<stem>.prompt.txt`（有负面提示词时再加
  `<stem>.prompt-neg.txt`），脚本用 `@file` 引用，避免命令行转义问题。
- `.ps1` 写 UTF-8 with BOM，`.bat` 写 UTF-8 并加 `chcp 65001`。
- 按 `jobId` 导出时复用 `job.json` 里保存的 argv，只把首项替换成当前活动引擎的可执行文件。

生成模式（`app/spec.py` 的 `MODE_META`，共 **18** 个）：

| id | 名称 | 输出 | P0 | 素材槽（`inputs`） |
| --- | --- | --- | --- | --- |
| `ref2va-swap` | 角色替换 Ref2VA | mp4 | ✅ | `refs` |
| `ref2va-multi` | 多参考生视频 | mp4 | | `refs` |
| `i2v` | 单图动画 I2V | mp4 | ✅ | `frames` |
| `t2v` | 文生视频 + 语音 | mp4 | | — |
| `fl2va-keyframes` | 首尾帧 FL2VA | mp4 | | `frames` |
| `image-16mp` | 16.82 MP 静图 | png | ✅ | `refs` |
| `image-4-8mp` | 4–8 MP 静图 | png | | `refs` |
| `ideogram` | Ideogram 4.6 图像 | png | | `refs` |
| `pih3-fast` | pi-H3 1.5 快速 | mp4 | | — |
| `viggle-remake` | Viggle Remake | mp4 | | `refs` |
| `long-video` | 长视频 | mp4 | | `refs` |
| `storyboard` | 故事板 | mp4 | | — |
| `inpaint` | 局部重绘 / FaceFix | mp4（图片画布 → png） | | `refs` |
| `refmod` | RefMod 构建 | safetensors | | `refs` |
| `quantize` | 量化 | safetensors | | — |
| `replay` | 引擎回放 | mp4 | | — |
| `dub` | 配音 | mp4 | | `dubSource` |
| `upscale` | 图像/视频超分 | png/mp4 | | `upscaleSource` |

`inputs` 表明该模式真正消费哪些素材槽（`refs` = 有序「添加素材」列表，`frames` = 首帧/尾帧），
工作台据此隐藏其余控件；为空表示纯提示词模式，整个素材槽卡片不渲染。
它只影响界面——`build_args` 仍然会为 spec 里已有的 refs / 首尾帧生成参数，所以切换模式后残留的素材
会在界面上给出「仍会随命令提交」的提示。

`issues` 每条包含 `level`（`block` / `warn` / `info`）、`rule`、`message`、定位字段与
可选的 `fix`（一键修复）。**没有 `field` 就没有定位按钮**——例如 `V01_GPU_ARCH`：工作台没有
GPU 控件，它只给 `fix.route` 跳到 `#/settings/diagnostics`。

`estimate` 的 `level`（`ok` / `tight` / `block`）只按显存上限分级，但**硬件不支持时一律降为
`block`** 并追加一条说明性 `note`，否则界面会读成「差一点就能跑」。`sm_75` 现在是受支持架构
（`V01_GPU_ARCH` 不再拦它），但它是 `warn` 而不是 `ok`，因为官方包需要自编译 75 内核；引擎小于
0.5.20 时校验另报 `V01_GPU_ENGINE_VERSION`。`mode=ideogram` 的显存按 DiT 权重
`int8` 9.0 GB / `bf16` 18.0 GB 估算（不含 Qwen3-VL-8B 文本编码器与 Flux.2 VAE），耗时沿用 H3 公式并在
`note` 里标注仅供参考。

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

### 4.1 故事板（M5）

故事板是一份 **镜头列表 + 完整渲染 spec**，存在 `config/storyboards/<id>.json`（`app/tools.py` 的
`StoryboardStore`，与草稿同一套约定：id 校验、原子写、体积上限、损坏文件在 `list()` 里跳过）。
`schema` 为 `1`，文档里 `spec.mode` 恒为 `storyboard`、`spec.storyboard.source` 恒为 `inline`、
`filePath` 恒为空——`save()` 先把镜头内联进 spec 再归一化，所以磁盘上的每一份都一定可渲染。

`spec.refs` 是**可选的全板参考**（图片 / 视频 / 音频），保存时与普通 spec 一起归一化，渲染时作为
全局 `--ref` 追加到唯一的 `--shots` 命令上：每个镜头共用同一组参考，不写进
`<job_dir>/assets/storyboard.json`。镜头提示词里的 `<Picture N>` 按**图片**参考的先后编号
（视频用 `<Video K>`、音频用 `<Audio N>`）；`V30_STORYBOARD_PICTURE_RANGE` 会对越界图片编号报 block
（字段定位到 `storyboard.shots.<i>.prompt`）。`spec.audio.mode` 是整板播放模式，新建故事板的
`default_spec("storyboard")` 默认 `generate`（生成语音）；已保存的 `none` / `forced` 不会被默认值改写。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/storyboards` | 列表 `{ storyboards }`：`id` / `title` / `shotCount` / `createdAt` / `updatedAt`，按 `savedAtEpoch`（缺失时用 mtime）倒序；损坏或不合法 id 的文件直接跳过 |
| GET | `/api/storyboards/limits` | 上限与默认值 `{ limits }`：`maxShots` 跟随活动引擎（tela **0.6.1+ → 64**，旧引擎 / 未知版本 → 100）、`defaultFrames`（取自 `default_spec("storyboard")`，不在这里重复数字）、`maxShotPrompt`（8000）、`maxBytes`（2 MiB）。**必须注册在 `/{id}` 之前**，否则 `limits` 会被当成一个故事板 id |
| GET | `/api/storyboards/{id}` | 单个故事板 `{ storyboard }`：`id` / `title` / `shots` / `spec` / `shotCount` / `createdAt` / `updatedAt`；不存在或损坏 → `404 STORYBOARD_NOT_FOUND` |
| POST | `/api/storyboards` | 新建 / 保存 `{ id?, title, shots, spec }` → `{ storyboard }`。`id` 为空就生成 `sb-YYYYMMDD-HHMMSS-mmm-NNN`；存储上限 100 条（超过直接截断，引擎上限以 `/api/storyboards/limits` 为准）；写盘前跑 `prepare_spec` |
| POST | `/api/storyboards/import` | 导入 `{ path }` → `{ shots }`（已按引擎白名单清洗）。见下方「导入」 |
| POST | `/api/storyboards/export` | 导出 `{ path, shots }` → `{ ok, path, sizeBytes, shots }`；用原生保存框选路径，后端写**裸镜头数组**。扩展名必须是 `.json`，空镜头 / 目录不存在 → `400 STORYBOARD_EXPORT_INVALID` |
| DELETE | `/api/storyboards/{id}` | 删除 `{ ok, id }`；不存在 → `404 STORYBOARD_NOT_FOUND` |
| POST | `/api/storyboards/preflight` | 只校验不入队 `{ spec }`，形状见下 |
| POST | `/api/storyboards/{id}/submit` | 从磁盘读故事板并入队，返回 `{ job }`；没有镜头 → `400 STORYBOARD_EMPTY` |

**真实路径数是 9 条**（`GET /api/storyboards`、`GET /api/storyboards/limits`、`GET /api/storyboards/{id}`、
`POST /api/storyboards`、`POST /api/storyboards/import`、`POST /api/storyboards/export`、
`DELETE /api/storyboards/{id}`、`POST /api/storyboards/preflight`、`POST /api/storyboards/{id}/submit`）。
它们不是一个「7 个端点」的整齐集合：`limits` / `import` / `export` 是后补的三条
（`limits` 让前端不必私藏一份镜头上限，`import` / `export` 让 `.json` 读写不必借用媒体白名单，
也避开 WebView2 里不可靠的 `a.download`）。

`preflight` 的响应：

```json
{
  "spec": { "...": "归一化后的 storyboard spec" },
  "shots": [{ "prompt": "…", "frames": 73 }],
  "shotFrames": [73, 97],
  "totalFrames": 170,
  "totalSeconds": 7.083,
  "frameMode": "sum",
  "issues": [{ "code": "V30_STORYBOARD_SHOTS", "level": "block", "...": "…" }],
  "summary": { "block": 1, "warn": 0, "info": 0, "total": 1, "ok": false },
  "estimate": { "level": "ok", "...": "…" }
}
```

- `shotFrames` 是逐镜帧数（没写 `frames` / `seconds` 的镜头取全局 `output.frames`），
  `totalFrames` 是它们的和，`totalSeconds` 按 24 fps 折算。
- **`frameMode: "sum"` 是在说明这个数字从哪来**：引擎在 `--shots` 下的 dry-run 只回显全局
  `--frames`（不给就是 `0`），**不会按镜头求和**。所以进度条要用的总量只能由
  `validate.storyboard_totals()` 求和得到，并必须标注为「估算」——任何界面都不能把它说成引擎自报的总量。
- `estimate` 是用克隆 spec（把 `output.frames` 换成 `totalFrames`）跑 `estimate_job()` 的结果。
- 允许 `shots` 为空（编辑器要边写边看），此时 `summary.ok` 为 `false` 而不是报 400。

**导入（`POST /api/storyboards/import`）**：`path` 走原生选择框选出的**任意绝对路径 `.json`**，
不经过 `/api/media/preview` 的白名单——那条路由只服务可解码的图片 / 视频 / 音频，为 JSON 放开它
等于把媒体接口变成通用文件读取器。约束只有三条：后缀必须是 `.json`、必须是文件、不超过 2 MiB；
内容可以是裸镜头数组（`tela render --shots` 的格式），也可以是含 `shots` 数组的导出文档。
解析后逐镜过 `storyboard_payload()`，一个可用镜头都没有 → `STORYBOARD_IMPORT_EMPTY`。

**`--shots` 与 `--prompt` 互斥**（引擎原文：`--shots cannot be combined with --prompt`），所以：

- 故事板的 argv 一律走 `build_storyboard_args()`（或按 mode 分派的 `build_spec_args()`），
  只发一条 `--shots @<file>`，**绝不发 `--prompt` / `--prompt-neg`**。可选的全局参考走普通
  `--ref`（在 `--shots` 之前），与提示词渲染共用同一个 `format_ref()`。
- `build_args(prompt_path=None)` 也支持不发提示词文件，但故事板路径应当用专用构造器，避免两处漂移。
- `POST /api/command/export` 与 `command.preview_command()` 都按 mode 分支：故事板导出会在脚本旁
  写出 `<stem>.storyboard.json`，脚本里是同一条 `--shots @…`；有阻断镜头时拒绝导出而不是产出
  引擎会拒绝的脚本。
- `JobRunner.submit()` 走同一条分支：把清洗后的镜头原子写入 `<job_dir>/assets/storyboard.json`，
  再构造 argv；`--preview` 只在 body 的首个子命令是 `render` 时追加（`refmod` 没有这个 flag）。
- 入队门禁会把 `prepare_spec` 的 notices 一并算作阻断，但对非故事板模式**只保留镜头以外的通知**
  （`SHOT_` 前缀以外的项）——别的模式 spec 里残留的 `storyboard.shots` 不该挡住一次与它无关的渲染。

### 4.2 RefMod（M5 · 创作增强）

RefMod 构建不是一次渲染：`mode: "refmod"` 的 spec 只带 `refs` 与 `refmod` 块，走
`tela refmod --ref … -o <模型根>/refmods/<名字>.safetensors`。产物由引擎直接写入模型树，
**没有** `config/` 下的元数据文件——引擎把 `refmod_meta` 写进 safetensors 头部，列表直接读这个头，
所以外部放进去的文件也能列出（没有该块的标记 `readable: false`）。

`spec.refmod` 字段：

```json
{
  "outName": "hero",
  "concept": "character",
  "description": "…",
  "retention": 0.8,
  "mask": "",
  "maxSeconds": 0,
  "frames": 0,
  "size": "0.25mp",
  "dtype": "f16",
  "overwrite": false
}
```

`outName` 只写名字（`.safetensors` 可带可不带）；`0` 表示“交给引擎”
（`frames` / `maxSeconds`），`retention` 必须在 0–1，`dtype` 只能是 `f32` / `f16` / `bf16`。
目标目录不存在时 runner 会创建；同名文件已存在且 `overwrite` 不为真时规则 31 阻断。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/refmods` | 列表 `{ refmods, root, refmodDir, limits }`：扫描主模型根的 `refmods/*.safetensors`，读头部 `refmod_meta` 后按修改时间倒序 |
| GET | `/api/refmods/limits` | `{ limits, root }`：dtype 选项、concept / description 上限、最大帧数与秒数、扩展名 |
| GET | `/api/refmods/{id}` | 单个 `{ refmod }`；`id` 是文件 stem（可带 `.safetensors`），不存在 → `404 REFMOD_NOT_FOUND` |
| POST | `/api/refmods` | 构建入队 `{ spec, title?, overwrite? }` → `{ job, target }`；复用 `JobRunner`，任务 `mode=refmod`、argv 以 `refmod` 开头、不写 `prompt.txt` |
| POST | `/api/refmods/batch` | 批量构建 `{ spec, items: [{ path, outName }], overwrite? }`（最多 50）：一图一个任务；重名 / 同名目标在入队前返回 `REFMOD_EXISTS`；成功 → `{ jobs, count, targets }` |
| POST | `/api/refmods/import` | 导入外部 RefMod `{ paths: string[], overwrite? }`：只接受带 `refmod_meta` 头的 `.safetensors`，复制进主模型根 `refmods/`；同名默认 `409 REFMOD_EXISTS`，缺头 → `400 REFMOD_INVALID`；成功 → `{ imported, count, dir }` |
| POST | `/api/refmods/preflight` | 只校验不入队 `{ spec, overwrite? }`，见下 |
| POST | `/api/refmods/{id}/rename` | 重命名 `{ name }` → `{ refmod }`；同名 → `409 REFMOD_EXISTS`，非法名 → `400 REFMOD_NAME_INVALID` |
| DELETE | `/api/refmods/{id}` | 移入回收站 `{ ok, id, path, recycle }`；只允许主模型根 |

`preflight` 响应：

```json
{
  "spec": { "...": "归一化后的 refmod spec" },
  "issues": [],
  "summary": { "block": 0, "warn": 0, "info": 0, "total": 0, "ok": true },
  "target": "D:\\models\\refmods\\hero.safetensors",
  "exists": false,
  "overwrite": false,
  "buildEstimate": { "sizeBytes": 110000, "seconds": 4.0, "note": "…", "target": "hero.safetensors" },
  "preview": { "argv": ["tela.exe", "refmod", "…"], "display": "…", "ps1": "…", "bat": "…", "promptPath": "", "outputPath": "…" }
}
```

- **`buildEstimate` 不是 `estimate`**：`SpecValidation.estimate` 是渲染的显存/耗时估算，RefMod 构建用另一个键，
  避免前端类型与语义冲突；它只是按帧数 / dtype 的粗略提示，不参与阻断。
- 规则 **31**（`V31_*`）负责 RefMod 阻断：没有图片/视频参考、输出名为空或非法、同名已存在、
  dtype / retention / frames / maxSeconds / size 越界、mask 不存在、模型根未配置、引擎没有 `refmod` 子命令。
  音频参考只 warn（不参与视觉编码）。
- `build_refmod_args()` 的 flag 顺序是 `refmod` → `--ref`×N → `-o` → `--name` → `--mask` →
  `--concept` → `--description` → `--retention` → `--max-seconds` → `--frames` → `--size` → `--dtype`；
  `--preview` 永远不会追加（引擎只在 `render` 下有它）。
- `command.preview_command(..., models_root=…)`、`POST /api/command/export` 与 runner 都按 mode 分派；
  导出的脚本里 `-o` 是绝对路径，不写 prompt 文件。

### 4.3 提示词库（C07）

片段 / 整段提示词保存在 `config/prompts/<id>.json`；**内置模板在代码里**（`app/promptlib.py`，
id 前缀 `builtin:`，只读）。记录形状：`{ id, title, tags, text, mode, builtin, createdAt, updatedAt }`。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/prompts` | `{ prompts, tags }`：内置模板在前，用户条目按更新时间倒序 |
| POST | `/api/prompts` | 新建或更新 `{ id?, title, text, tags?, mode? }`；省略 `id` 时按标题生成唯一 id；正文上限 64 KiB |
| DELETE | `/api/prompts/{id}` | 删除用户条目；内置 `builtin:*` → `409 PROMPT_LIBRARY_BUILTIN_READONLY` |
| POST | `/api/prompts/import` | `{ path }`：读取导出的 JSON（`{ prompts: [...] }` 或数组），逐条新建；返回 `{ imported, count, skipped }` |
| POST | `/api/prompts/export` | `{ path }`：把**用户条目**写成 `{ schema: 1, exportedAt, prompts }`；只接受 `.json` |

- 标签最多 12 个、每个 ≤24 字符；标题 ≤120；正文 ≤64 KiB。
- 错误码：`PROMPT_LIBRARY_INVALID` / `PROMPT_LIBRARY_TAGS` / `PROMPT_LIBRARY_TOO_LARGE` /
  `PROMPT_LIBRARY_ID_INVALID`（400）；`PROMPT_LIBRARY_NOT_FOUND`（404）；
  `PROMPT_LIBRARY_BUILTIN_READONLY`（409）。

---

### 4.4 MV 工作台

MV 项目的元数据与中间产物保存在 `<data_root>/mv/<projectId>/`：`project.json` 记录输入、
分镜 JSON、逐镜状态与成片信息；`audio/` 保存音频切片，`raw/<NNN>/` 保存引擎原始产物，
`final/concat.mp4` 保存拼接中间件。用户可见的生成产物按 `TELA_OUTPUT_DIR` 输出到
`<output_dir>/mv/<projectId>/`：`shots/shot_<NNN>.mp4` 与成片 `mv.mp4`，与其它渲染产物一样
会被作品库索引。删除项目会同时清理这两棵树。项目 JSON 为原子写，单进程内由 `MvStore` 的
锁串行更新。分镜提示词使用内置 `h3-mv-spec-v2` 技能，返回 `shot_1..shot_N`。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/mv/options` | 可用的 Ref2VA 基础模型（每项含引擎可直接使用的 `value`、`external`、`quant` / `precision` / `ditLayout` / `experimental`）、`defaultCheckpoint`（同样是 `value`）、比例与分辨率候选、以及每个比例×分辨率的实际 `dimensions`（`width` / `height`） |
| POST | `/api/mv/storyboard` | `{ audioPath, imagePath, songName, singerName, style, lyrics }` → 图像输入 + 技能 + JSON 契约；返回 `{ storyboard, warnings, meta, durationS, shotCount, singerImage }`，`singerImage` 记录参考图 `name` / `sent` / `bytes` / `mime` 与实际引用 `<Picture 1>` 的 `referencedShots`；**不落盘** |
| POST | `/api/mv/prompt/validate` | `{ prompt, shotIndex, songName, singerName, lyrics }`：校验单条提示词的六段式与 `<Audio 1>`（`songName` / `singerName` 保留兼容，是否出现画面文字由所选规范决定）；返回 `{ issues, warnings }`，供编辑框失焦时调用 |
| POST | `/api/mv/storyboard/cancel` | 取消正在生成的分镜请求 |
| GET | `/api/mv/projects` | `{ projects }`：最近项目摘要（歌名 / 歌手 / 状态 / 完成镜数 / 更新时间） |
| POST | `/api/mv/projects` | `{ inputs, storyboard, render }`：确认分镜并持久化；`inputs.durationS` 必须由 `/api/media/probe` 探测后传入 |
| GET | `/api/mv/projects/{id}` | `{ project }`：输入、`storyboard`、`render`、`shots`、`final`、`status` |
| DELETE | `/api/mv/projects/{id}` | 删除项目目录与全部媒体 |
| PATCH | `/api/mv/projects/{id}/render-settings` | 首次有镜头成功前修改 `checkpoint` / `quantDit` / `aspect` / `megapixels` / `selfLift.enabled`；成功后 `409 MV_RENDER_LOCKED` |
| POST | `/api/mv/projects/{id}/shots/{index}/regenerate` | `{ prompt }`：修改单镜提示词、清空该镜视频与成片，随后只重跑该镜并自动重新合成；必须保留 `<Audio 1>` 引用 |
| POST | `/api/mv/projects/{id}/render` | 开始或继续逐镜生成；一次只允许一个 MV 项目在跑（`409 MV_BUSY`），`tela serve` 运行时返回 `SERVE_BUSY` |
| POST | `/api/mv/projects/{id}/stop` | 取消当前镜并停止后续提交；已完成镜头保留 |
| POST | `/api/mv/projects/{id}/merge` | 重新拼接并替换完整音轨；要求所有镜头 `succeeded` |
| POST | `/api/mv/projects/{id}/reset-render` | 清空分镜视频与成片、保留分镜 JSON，解锁参数 |
| GET | `/api/mv/skills` | `{ skills }`：分镜规范清单，内置 `builtin:h3-mv-spec-v2` 恒排首位（`builtin: true`、`sizeBytes: 0`），其后是 `config/mvskills/*.md` 按更新时间倒序；列表不含正文 |
| GET | `/api/mv/skills/{skill_id}` | `{ skill }`：含 `text` 正文；内置项的 `text` 为空串（内置正文由打包资源提供，不重复注入） |
| POST | `/api/mv/skills` | `{ id?, title, description?, text }`：`id` 为空时新建（标题派生文件名，重名自动加 `-2`），带 `id` 时覆盖；正文上限 64 KiB。标题与说明写入同目录 `<id>.json` 旁车文件（正文的 H1 同步为最新标题），删除时一并清理 |
| DELETE | `/api/mv/skills/{skill_id}` | 删除自定义规范；内置项返回 `MV_SKILL_BUILTIN_READONLY` |
| POST | `/api/mv/skills/import` | `{ path }`：导入 `.md` / `.markdown` / `.txt`，取首个 Markdown 标题作为名称，UTF-8 读取 |

分镜规则：

- `/api/mv/storyboard` 可带 `skillId`：选中自定义规范时，其正文叠加在内置 `h3-mv-spec-v2` 之后、Ref2VA 参考与 JSON 契约之前（冲突以自定义为准，JSON 契约始终优先）；返回的 `meta.skill` 记录 `builtin` / `extra` / `extraChars`。

- `duration < 14` 时生成 `floor(duration) + 1` 秒，`duration >= 14` 时按 15 秒；生成帧数吸附到
  `5 + 17k`，最终只保留 `ceil(duration * 24)` 帧并加上该时间段的原音频。
- 基础模型的 `value` 是引擎能直接打开的值：主模型根顶层文件用裸文件名，ComfyUI 等外部根或子目录文件用绝对路径；`external` 标记后者。旧项目里若仍保存裸文件名，提交任务时 `build_shot_spec()` 也会按当前模型目录把它改写成绝对路径。
- 每镜先在数据根 `raw/<NNN>/` 下接收引擎原始产物，经 ffmpeg 截帧/加音频后写到
  `<output_dir>/mv/<id>/shots/shot_<NNN>.mp4`；全部完成后在数据根 `final/concat.mp4` 重编码拼接，
  再由 `<output_dir>/mv/<id>/mv.mp4` 用完整歌曲替换音轨（`-shortest`，以视频/歌曲较短者为准）。
- 每个分镜的 spec 复用 `ref2va-multi`：`<Picture 1>` 仅在该镜提示词引用歌手时传入；音频切片
  始终作为 `<Audio 1>` 参考，`audio.mode = forced`，不生成新音频。分镜生成会强制检查至少一个
  镜头引用 `<Picture 1>` / `<Subject 1>`：全部不引用时按 `MV_SINGER_NOT_USED` 回给模型修订，
  否则逐镜渲染会静默丢掉歌手参考图。
- 重启后 `rendering/queued` 会被对账为 `stopped/interrupted`，点「继续生成」只重投未完成镜头。
- 前端 1.5 秒轮询项目详情；当前镜的实时进度/采样预览仍走 `/api/jobs/{id}` 与
  `/api/jobs/{id}/preview`。
- 媒体白名单新增 MV 项目引用：旧项目重新打开后，歌曲、参考图、切片与产物仍可预览。
- 错误码：`MV_*` 默认 400；`MV_BUSY` / `MV_CANCELLED` / `MV_RENDER_LOCKED` → 409；
  `MV_NOT_FOUND` → 404；`MV_FFMPEG_FAILED` / `MV_FFMPEG_TIMEOUT` / `MV_FFPROBE_MISSING` → 502。

---

### 4.5 导演台（`/api/director`）

导演台把「一句话创意 / 已有剧本」两条链串成同一条阶段流水线：
`g0 → outline → script → assets → shots → compile → render`。项目元数据与中间产物保存在
`<data_root>/director/<id>/`（`project.json`、`raw/assets/`、`raw/shots/`、`raw/feed/`），
用户可见产物按 `TELA_OUTPUT_DIR` 输出到 `<output_dir>/director/<id>/`
（`assets/{character,scene,prop,frame}/`、`shots/`、`final/`、`feed/`）。删除项目同时清两棵树。
资产出图走 `ideogram` 模式（纯文生图、0 张参考图），随后自动提交 `upscale`（RelayVSR ×2 + x2 VAE）。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/director/options` | 画幅 / 分辨率 / 实际尺寸（`width/height` 与 SelfLift ×2 的 `width2x/height2x`）、`ideogram: {ready,name,reason}`、`upscale: {ready,model,vae,reason}`、`selfLift` 默认值 |
| GET | `/api/director/projects` | `{ projects }`：最近项目摘要（标题 / 入口 / 资产数 / 段数 / 更新时间） |
| POST | `/api/director/projects` | `{ entry, title, idea?, script?, g0 }`：创建项目；`entry` 为 `idea` 或 `script` |
| GET | `/api/director/projects/{id}` | `{ project }`：g0、space、inputs、outline、script、scriptCheck、assets、shots、render、final、feed、stages、llm |
| PATCH | `/api/director/projects/{id}` | 改 `title` / `g0` / `space` / `inputs` / `assets` / `llm`；除 `llm` 外，改动把已完成的阶段标 `stale`；`llm` 为 `{ thinking: "off"|"low"|"medium"|"high" }` |
| DELETE | `/api/director/projects/{id}` | 删除项目目录与输出树 |
| POST | `/api/director/projects/{id}/script/skip` | 链 2 跳过剧本体检：`scriptCheck = {status:"skipped", at, by}`，`script` 阶段记 `done` |
| POST | `/api/director/projects/{id}/outline` | 链 1 大纲（LLM，流式）；body 可带 `thinking` 覆盖项目级设置（默认读 `project.llm.thinking`） |
| POST | `/api/director/projects/{id}/script` | 链 1 剧本 / 链 2 剧本体检（LLM） |
| POST | `/api/director/projects/{id}/assets/extract` | 三清单 → 资产清单与出图提示词（LLM，SSE 流式 `stage="assets"`） |
| POST | `/api/director/projects/{id}/assets/generate` | 后台：逐张 ideogram → upscale；缺权重 `DIRECTOR_IDEOGRAM_UNAVAILABLE` / `DIRECTOR_UPSCALER_MISSING` |
| POST | `/api/director/projects/{id}/assets/{assetId}/regenerate` | `{ seed?, prompt? }`：更新该资产并只启动这一张出图（清状态为 pending）；文字档 / 已无空闲槽返回错误 |
| PATCH | `/api/director/projects/{id}/assets/{assetId}/voice` | `{ path }`：给**角色**资产绑定 / 清除音色参考（`path=""` 清除）；非角色返回 `DIRECTOR_VOICE_ROLE_INVALID`，文件不存在 `DIRECTOR_VOICE_MISSING`；绑定后把已完成的 `compile` / `render` 标 `stale` |
| POST | `/api/director/projects/{id}/shots/split` | 分镜段（LLM）；`space` 为空时 `DIRECTOR_SPACE_REQUIRED` |
| POST | `/api/director/projects/{id}/shots/{index}/compile` | 单段 H3 提示词（LLM） |
| POST | `/api/director/projects/{id}/shots/compile-all` | 逐段依次编译全部 H3 提示词（LLM）；遇错即停并把 `compile` 标 `failed`（终止生成时保留已完成结果）；返回最后项目 |
| PATCH | `/api/director/projects/{id}/shots/{index}` | 改结构字段（标 `prompt.stale`）或 `promptText`（清 `stale` 并写 `charCount`） |
| POST | `/api/director/projects/{id}/validate` | 整片机检（无需 LLM）：`{ issues, fails, warns }` |
| POST | `/api/director/projects/{id}/stages/{name}/confirm` | 阶段确认（校验门；`compile` 要求机检 `fails == 0`） |
| POST | `/api/director/projects/{id}/stages/{name}/reopen` | 打回重开，下游标 `stale` |
| PATCH | `/api/director/projects/{id}/render-settings` | 改 `checkpoint/quantDit/aspect/megapixels/lora/sampler/steps/selfLift`；有分镜成功后 `DIRECTOR_RENDER_LOCKED` |
| POST | `/api/director/projects/{id}/render` | 后台：逐段 `ref2va-multi` → 截帧 → `concat_shots(keep_audio=True)` 合成 |
| POST | `/api/director/projects/{id}/llm/cancel` | 取消正在进行的 LLM 阶段（大纲/剧本/分镜/编译）；阶段状态恢复为此前状态；没有活动 LLM 请求时返回 `{cancelled:false}` |
| POST | `/api/director/projects/{id}/stop` | 取消当前渲染任务并停止后续提交 |
| POST | `/api/director/projects/{id}/shots/{index}/regenerate` | 单段重跑 |
| POST | `/api/director/projects/{id}/merge` | 重新合成成片 |
| POST | `/api/director/projects/{id}/reset-render` | 清渲染结果并解锁参数 |
| POST | `/api/director/projects/{id}/export/feed` | 导出投喂包：`段NN_时长_标题.txt` + `图槽表.md` + `清单.json` 到 `<output>/director/<id>/feed/` |

导演台规则：

- G0 六锁：`mode=Ref2VA`、`modelTier=H3`（4–15 s）、`aspect ∈ {9:16,16:9}`（禁 `auto`）、
  `durationTier ∈ {4,5,8,12,15}`、`styleBase ∈ {BASE_LIVE,BASE_ANIME,BASE_2D,BASE_INK}`（必填）、
  `seam ∈ {hard-cut,tail-anchor,empty-transition}`。
- 画风基底：`app.director.STYLE_BASE_PROFILES` 把 `styleBase` 映射为固定英文风格句。资产抽取阶段把它
  写进每个图槽 `prompt` 开头；`build_asset_spec` / `build_shot_spec` 在实际提交前再次幂等注入（同时移除
  旧风格句），所以旧资产 / 手改提示词也不会带着冲突风格渲染。`assets[].image.styleBase` 记录资产图
  生成时的基底，`shots[].prompt.styleBase` 记录编译时的基底；`confirm assets`、`confirm compile` 与
  `start_render` 发现与当前 `g0.styleBase` 不一致时分别返回 `DIRECTOR_ASSET_STYLE_STALE` /
  `DIRECTOR_PROMPT_STYLE_STALE`（没有 `styleBase` 记录的旧资产图也会被要求重出）。
- 资产：`role ∈ {character,scene,prop,frame}`；`slot` 连续 `1..9`，超出降级 `textOnly`；
  `id`（`a1`…）是分镜引用键；角色必需 `seed`；默认画幅 character `4:3@2.0`、scene `g0.aspect@2.0`、
  prop `1:1@1.0`、frame `g0.aspect@2.0`。
- 分镜：`durationS ∈ [4,15]`，`cuts[].at` 递增且 `< durationS`，首镜 `at=0`；`subjectIds` / `dialogue[].speaker`
  引用资产 `id`；`anchorIds` 只允许 `frame` 资产且 ≤2 张；分镜阶段不写 `<Picture N>`。
- 编译：复用 `prompt_h3.build_messages(..., extra_system=DIRECTOR_CONTRACT + VISUAL STYLE LOCK)`，
  强制 `output_language="en"`；brief 同时带 `style_base` / `visual_style_lock`；保存时把同一风格句幂等
  注入 `detailed_description` 开头并记录 `prompt.styleBase`。`labels` 按槽位 1..N；`textOnly` 资产的
  `definition` 作为文字档写入 brief。
- 角色音色参考：角色资产可带 `voice: {path, name}`（5–10 s 干净干声）。`shot_voice_assets()` 按
  分镜 `subjectIds` + 台词 `speaker` 找出参与的已绑定角色，按资产 `slot` 顺序最多取 3 个；**编译与渲染
  使用同一组**，所以 `<Audio N>` 与角色一一对应（N 与 `labels` 中的 Audio 顺序一致）。编译时该音频
  作为 `<Audio N>` 标签与说明写进 brief（只作音色 / 语速参考，不是画面参考，不写进
  `subject_definitions`），渲染时同一路径追加到 `refs`（`audio.mode` 仍为 `generate`，音色样本不是
  成片音轨）。`director_lint` 对越界的 `<Audio N>` 记 `D_LINT_AUDIO`，`validate_prompt` 不再要求
  音频标签出现在 `subject_definitions`。
- 渲染：每段 `build_minimal_spec("ref2va-multi")` + refs 按槽位顺序 + `audio={"mode":"generate"}` +
  `output.frames = directorspec.render_frames(durationS)`（实际时长 × 24 向上吸到 H3 `5+17k`；**不沿用**
  `mv.shot_frames` 的 `floor+1` 秒生成）。`keepFrames` 与 `generationFrames` 同值（引擎网格帧数），
  成片直接使用引擎产出的网格帧数，不再按另一目标裁剪；6 s 段 = 158 帧 / 6.583 s。
  引擎原始产物落 `raw/`，截帧落 `shots/shot_00N.mp4`；默认 `megapixels=0.5`、SelfLift
  `{enabled:true,stage1Steps:5,scale:2.0}`，可改可关。截帧用 `mvmedia.trim_shot(..., audio_segment=None)`
  （保留内嵌音轨），合成用 `concat_shots(..., keep_audio=True)`。**重跑同名输出**：tela 不覆盖已存在的
  `-o`，会写 `shot_00N_00001`（递增）；任务产物收集取最新自增文件为 `artifacts[0]`，MV / 导演台随之
  使用新 raw。`POST …/shots/{index}/regenerate` 只重做该段（其余 `succeeded` 段保留，绕过
  `DIRECTOR_RENDER_LOCKED`），完成后重新合成；段号从 1 开始。
- 机检：`POST …/validate` 落阻断子集（`D_LINT_FIELDS` / `_TIMESTAMP` / `_DURATION` / `_ENGLISH` / `_LABEL` /
  `_ASPECT` / `_DENSITY` / `_WORDS` / `_DIALOGUE` / `_FREEZE` / `_ROOT` / `_SLOT`）；完整 H1–H42 由
  `forest-laoli-h3/scripts/h3_lint.py` 负责，P2 接入（设置里指定脚本路径，`run_capture --json`）。
- 阶段状态：`idle / ready / running / done / confirmed / failed / stale`；上游改动把下游标 `stale`。
- SSE：`director.state`，载荷 `{projectId, stage, status, message, jobId, shotIndex, progress}`。
- SSE：`director.stream`，大纲、剧本、资产抽取与分镜阶段（`stage="outline"` / `"script"` / `"assets"` / `"shots"`）。载荷
  `{projectId, stage, requestId, kind, text?, message?, detail?, meta?, elapsedMs?, thinking?}`：
  `start` / `phase`（阶段进度）/ `reasoning`（模型推理增量）/ `content`（大纲 JSON 增量）/
  `done` / `error`；`start` 携带本次实际思考强度 `thinking`。前端累积显示「思考过程」与「生成结果」；
  思考强度为 `off` 时左栏只显示阶段进度，若模型仍返回推理则折叠并提示端点未接受关闭设置。
- 思考强度：项目级 `llm.thinking`（`off | low | medium | high`，默认 `off`，PATCH 改）作用于导演台
  全部 LLM 阶段（大纲 / 剧本 / 资产抽取 / 分镜 / 编译）；各阶段请求体也接受同名 `thinking` 覆盖。
  本地 provider：`off` → `chat_template_kwargs.enable_thinking=false` + `reasoning_effort=none` +
  `reasoning_budget_tokens=0`（部分模板忽略前两者，但预算 0 可强制结束思考）；`low/medium/high` →
  `enable_thinking=true` + `reasoning_budget_tokens`（1024 / 4096 / 8192，且不超过阶段 token 上限的一半）。
  云端 provider：发送 `reasoning_effort`（`off` → `none`，其余同名），并同时尝试
  `enable_thinking` / `chat_template_kwargs.enable_thinking`（禁用或启用）；端点返回 400/422 时
  先去掉模板开关、再去掉 `reasoning_effort` 重试。大纲、剧本、资产抽取与分镜阶段把以上设置以 SSE 流式展示；
  其它阶段同样生效但非流式返回。`POST …/llm/cancel` 可中断当前 LLM 阶段。
- 终止生成：只要传入取消令牌，本地与云端请求都会强制使用流式响应（即使该阶段不向前端展示流式内容），
  所以资产抽取 / 分镜 / 编译等非流式阶段也能在下一个 token 到达前停止；发起请求前和每次重试前都会
  检查取消标记。取消后阶段恢复此前状态、不记失败，也不会自动启动下一次修复。
- 本地模型空答恢复：llama-server 偶尔会在复用前缀缓存时一直生成到 token 上限却没有任何可见输出
  （`finish_reason=length`、`content_chars=0`、`reasoning_chars=0`，`delta` 只有 `role` 和
  `content: null`）。导演台全部本地 LLM 阶段都显式带 `cache_prompt: false`；`LlamaServer.chat()`
  在遇到这种空答时还会自动用 `cache_prompt: false` 再重试一次（即使原本已禁用缓存），并请求
  `stream_options.include_usage` 让流式响应带回真实的 `prompt_tokens` / `completion_tokens`
  （此前错误详情里恒为 0/0）。错误 `detail` 新增 `retried_without_prompt_cache` 与
  `retried_after_empty_limit` 两个标记。
- 剧本结构校验：`script` 阶段必须同时返回非空 `episodes[].scenes[].text` 与
  `segments[]`（每段 4–15 s，且 `episode`/`scene` 指向已存在的场次）；缺失或引用错误会进入最多
  3 次修复，仍不合格时返回 `DIRECTOR_STAGE_FAILED`，不会把只有分镜段、没有场次的残缺结果落盘。
- 资产结构校验：`textOnly` 为 true 的条目保留 `slot=null`、`status="text-only"`，不要求 `prompt`
  也不需要 `seed`；其余图槽条目仍要求 role/name/prompt/definition 与角色 seed。模型漏写
  `textOnly` 但 `prompt` 为空且 `slot` 为空（或 `usage` 标为文字档）时，自动按文字档处理。资产抽取遇到
  截断 / 非法 JSON 同样走紧凑重试，三次仍不合格返回 `DIRECTOR_STAGE_FAILED`。
- 截断 / 非法 JSON 重试：本地请求在已关闭思考且没有推理内容时不再重复同一请求（避免无意义的
  「第二次生成」）；大纲 / 剧本阶段遇到 `finish_reason=length` 或非 JSON 时会丢弃坏答案，
  用紧凑指令重新生成，不再把被截断的长答案拼进下一轮上下文。剧本提示限定每场 1–3 句台词、
  中文 ≤200 字符、每集 1–2 场，禁止重复循环；`prompt_tokens`/`completion_tokens` 为 0 时按
  llama-server 未回传 usage 处理，阶段级重试可继续。
  只有没有活动 LLM 请求（例如资产图生成线程不在调用模型）时 `{cancelled:false}`。
- 错误码：`DIRECTOR_*` 默认 400；`DIRECTOR_BUSY` / `DIRECTOR_LLM_BUSY` / `DIRECTOR_RENDER_LOCKED` /
  `DIRECTOR_CANCELLED` → 409；`DIRECTOR_NOT_FOUND` / `DIRECTOR_SHOT_NOT_FOUND` / `DIRECTOR_ASSET_NOT_FOUND` → 404；
  `DIRECTOR_FFMPEG_FAILED` / `DIRECTOR_FFMPEG_TIMEOUT` → 502。
- 技能：`forest-laoli-h3` v3.3.1（MIT）随包分发放 `resources/skills/forest-laoli-h3/`；设置 `director.skillDir`
  可覆盖；`director-contract/` 为内置兜底契约。

---

## 5. 模型、草稿与素材

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/models` | 模型目录扫描（缓存 10 秒），按角色分组；`root` 为主根，`roots` 是全部扫描根（主根 + 显式配置的只读 ComfyUI 目录），每个条目带 `root`、`isPrimary` 与 `engineResolvable`（后者为 `true` 才表示引擎真能打开：只有主根角色目录顶层的文件才算，扫描本身会递归）；DiT 条目另有 `modelFamily`（`h3` / `ideogram4`）、`engineLoadable`（是否存在能打开它的引擎版本；`null` = 头部读不出来）与 `ditLayout`（`pruned` / `unpruned` / `ideogram4` / `unsupported`，未剪枝需 tela 0.5.21+，版本门在校验里） |
| POST | `/api/models/scan` | 强制刷新扫描 |
| GET | `/api/models/prefs` | 模型选择器的用户偏好（目前只有收藏）：`{ favorites: string[] }`。收藏保存在 `config/model-prefs.json`，不进 `settings.json`，按绝对路径大小写不敏感去重 |
| POST | `/api/models/favorite` | 添加 / 取消收藏 `{ path, favorite }`，返回 `{ favorites }`（完整列表）；`path` 为空、相对路径、超长或收藏超上限时返回 `400 MODEL_FAVORITE_PATH_INVALID`。重复调用幂等 |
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
| POST | `/api/media/probe` | 素材探测 `{ paths }`（最多 64 个）：类型、尺寸、时长、大小；视频另带 `hasAudio`（ffprobe 不可用时缺省，按“未知/静音”处理） |
| GET | `/api/media/preview?path=` | 白名单内的媒体流（图片 / 视频 / 音频） |
| GET | `/api/media/thumb?path=&size=` | 队列页用的缩略图；图片走 GDI+，视频在检测到 ffmpeg 时抽帧；都无法解码时回退原文件 |
| POST | `/api/inpaint/mask` | 保存局部重绘遮罩：`{ session?, png }`（base64），返回 `{ path, width, height, bytes }`；见 §5.2 |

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
| `role` / `target` | 角色：`diffusion` / `text_encoder` / `vae` / `lora` / `refmod` / `upscale`；`target` 是模型根下的落盘子目录 |
| `repo` / `revision` / `file` | Hugging Face 仓库、revision（默认 `main`）与仓库内路径 |

`upscale` 角色（落盘 `upscale_models/`）的清单条目共 7 个，全部 `optional: true`、`packs` 为空，
由用户在下载中心按需下载：`upscale-relayvsr-x2` / `upscale-relayvsr-x4`（默认 RelayVSR x2）、
`upscale-relayvsr-vae-x2` / `upscale-relayvsr-vae-x4`、`upscale-seedvr2-3b` /
`upscale-seedvr2-7b-sharp` / `upscale-seedvr2-vae`。模型页分组标题为「超分模型」。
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

### 5.2 局部重绘遮罩（`inpaint`）

`POST /api/inpaint/mask` 保存一张遮罩 PNG，请求体 `{ "session": "inpaint", "png": "<base64>" }`；
`session` 可省略（默认 `inpaint`），只接受小写字母、数字、`.` `_` `-`（≤32 字符），不能是
Windows 设备名或以点结尾。

- 成功返回 `200 { "path": "...", "width": 320, "height": 240, "bytes": 4096 }`。
- 遮罩必须是有效 PNG（只读 IHDR 宽高，宽高上限 16384）；base64 非法、PNG 非法或
  `session` 不合法返回 `400`。`png` 字段长度超过 `32 MiB × 4/3 + 4`（base64 预检）或解码后的
  PNG 超过 32 MiB 都返回 `413`。
- 落盘路径是 `data_root()/inpaint/<session>/mask-<UTC 时间戳>-<随机>.png`。文件名唯一，
  已写入的文件不会被覆盖；换遮罩就是换一个新文件（工具页依赖这一点保持历史遮罩可追溯）。
- 该目录在数据根内，因此可以直接用 `GET /api/media/preview?path=<path>` 预览。
  JPG / WebP 遮罩由工具页在浏览器里先转成灰度 PNG 再调用本端点；MP4 遮罩不经过这里。

---

## 6. 任务队列

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/jobs?status=&limit=` | 队列列表；`status` 取 `queued` / `running` / `succeeded` / `failed` / `cancelled` / `interrupted` |
| POST | `/api/jobs` | 校验通过后入队 `{ spec, title }`，返回 `{ job }` |
| POST | `/api/jobs/batch` | 批量入队 `{ spec, title, count ≤ 50, seed, seedStep, steps[], samplers[], sizes[], cfgs[], failurePolicy, nameTemplate }`：seed 轴 + 四个可选轴做笛卡尔积，返回 `{ jobs, count, policy }` |
| GET | `/api/jobs/{id}` | 任务详情（含 spec、argv、进度、诊断、产物、最新 `preview` 元数据；素材或输出路径非 ASCII 时另有 `aliases`） |
| GET | `/api/jobs/{id}/logs?after=&limit=` | 增量日志分页；未知任务返回 404 而不是空日志 |
| GET | `/api/jobs/{id}/preview` | 最新采样预览 PNG（`image/png`，`Cache-Control: no-store`）；尚无预览或未知任务返回 404。只接受任务 id，没有任意 `path` 参数 |
| POST | `/api/jobs/{id}/cancel` | 取消排队中或运行中的任务（终止整棵进程树） |
| POST | `/api/jobs/{id}/retry` | 复制为新任务重跑，不覆盖原记录 |
| POST | `/api/jobs/{id}/reveal` | 在资源管理器中定位第一个产物 |
| DELETE | `/api/jobs/{id}` | 删除已结束任务的记录；产物文件不动，进行中返回 `JOB_ACTIVE` |
| POST | `/api/jobs/batch-delete` | 批量删除 `{ ids: string[] }`（≤ 500，去重）；返回 `{ deleted, deletedCount, failed }`，`failed` 每项带 `{ id, code, message }`。活动任务进 `failed`（`JOB_ACTIVE`），不存在进 `JOB_NOT_FOUND`；成功项发布 `job.deleted` |
| GET | `/api/queue/export?includeFinished=&limit=` | 导出队列：`{ queue: { schema: 1, jobs: [{ title, mode, spec }] }, count }`；丢掉 id / argv / artifacts / progress。空队列返回 `404 QUEUE_EMPTY` |
| POST | `/api/queue/import` | 导入队列 `{ queue: {schema: 1, jobs:[…]}, failurePolicy }`，上限 50；返回 `{ jobs, count, skipped }`，`skipped` 每条带 `{ index, title, code, message }`。格式错返回 `400 QUEUE_IMPORT_INVALID` |

批量删除语义：

- `POST /api/jobs/batch-delete` 逐条删除已结束任务的记录与日志，**不删产物文件**；
  活动任务（`queued` / `running`）进入 `failed`（`JOB_ACTIVE`），不会被删。
- `POST /api/library/batch-delete` 逐条调用索引删除，**固定 `delete_file=False`**，磁盘产物与
  sidecar 保留；不会出现“批量删文件”的路径。
- 两个端点都逐条执行、无事务回滚；`deleted` 是成功 id，`failed` 的 id 可原样再次提交重试。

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
  音频任务（`spec.kind` 为 `audio-asr` / `audio-clone`，`mode` 同名）同样可以导出；导入时
  服务端按 `kind` 分派到音频执行器，不会交给 tela 的 `prepare_spec`。取消 / 重试也按
  `spec.kind` 分派（见 §3.2）。
- **采样实时预览（TAEH3）**：`render` 任务运行中，runner 解码 tela 的预览流成 PNG，
  **约 4 帧/秒**（同一采样步内可多次），写入 `<jobDir>/preview.png`，任务详情带
  `preview: { seq, step, total, width, height, source, transport, fps, at }`：
  - `source`：`taeh3` = TAEH3 神经解码；`linear` = 线性估算（缺
    `vae_approx/taeh3*.safetensors`、引擎运行时降级、或预览已关闭）；`auto` = 0.5.18/0.5.19
    旧引擎的 HUD 预览。
  - `transport`：`ansi`（truecolor 半块，约 120–160 px 宽）或 `kitty`（base64 RGB，
    512/768 px 长边）。Kitty 需要 `ui.samplingPreviewTransport=kitty`、引擎 advertises
    Kitty、且渲染子进程不带 `NO_COLOR`；任一条件不满足都回退 `ansi`。
  - `fps`：TAEH3 的发布节流（4），其他来源为 0。图片本身走
    `GET /api/jobs/{id}/preview`（`image/png`、`no-store`），只服务由任务 id 推导出的文件。
  - 参数选择：装了 TAEH3 且引擎 advertises `--preview vae` → `--preview vae:fps=4`；
    否则（或预览关闭）→ `--preview linear`。`--preview vae` 在缺文件时会**让渲染失败**，
    `--preview on` 会在渲染中联网下载 9.9 MB，所以两者都不能盲用。
  - 关闭 `ui.samplingPreview` 时仍带 `--preview linear --preview-scale 0.5`：HUD 必须留着
    （它是 `step n/m` 的来源），但不再加载 TAEH3。`ui.samplingPreviewQuality` 取
    `standard` / `high`；ANSI 用 scale 3/4，Kitty 用 2/3。
  - 解码器是可选清单条目 `vae-taeh3-preview`（`sfumato-ai/TAEH3` →
    `vae_approx/taeh3_decoder_int8.safetensors`，约 9.9 MB），设置页可一键下载。
  - `--preview` / `--preview-scale` 仍是 runner 运行时追加，不出现在命令预览或导出的脚本里。
- 导出端点用 `JobStore.list()`（不带 spec）拿列表，再逐条 `get()` 回填 spec；两次读取之间被删掉的任务直接不导出。
- **非 ASCII / 非常规字符素材与输出路径**（`app/pathalias.py`）：入队时把参考素材、首尾帧、
  `--audio`、画布 / 遮罩与 `-o` 改写成任务私有 ASCII 工作区的路径（同卷硬链接、跨卷复制），
  只要路径里有字母、数字、空格与 `._-\\/:` 之外的字符就会走别名（包括 `%`、`&`、`'`、`#`、
  括号等）。`%` 不只是编码问题：ffmpeg 的 image2 解复用器会把图片路径里的 `%03d` 当成序列
  模板，真实存在的 `100%03d.png` 会让 ffprobe 报 "Could find no file ... in the range 0-4"。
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
| POST | `/api/library/batch-delete` | 批量移除索引 `{ ids: string[] }`（≤ 500，去重）；固定保留磁盘文件与 sidecar。返回 `{ deleted, deletedCount, failed }`，失败项带 `{ id, code, message }` |
| POST | `/api/library/{id}/export` | 把一个已索引产物复制到原生保存框选定的路径 `{ path }`；目标没有后缀时自动补源文件后缀。返回 `{ ok, path, sizeBytes }`；源文件缺失 404，作品不存在 `LIBRARY_NOT_FOUND`。WebView2 不触发 `<a download>`，界面导出走这个端点 |
| POST | `/api/library/scan` | 重新扫描输出目录，返回统计 |
| GET | `/api/library/{id}/spec` | 取该作品的归一化 Spec（一键复现） |
| GET | `/api/library/{id}/renderspec` | 读取成品内嵌的 RenderSpec，返回 `{ spec, source, issues }` |
| POST | `/api/library/{id}/replay` | 创建 `mode=replay` 任务，引擎用 `--from <成品>` 1:1 重跑 |
| GET | `/api/files/stream?path=` | 支持 `Range` 的文件流（206） |
| GET | `/api/files/thumb?path=&size=` | 磁盘缓存的缩略图；图片走 GDI+，视频用 ffmpeg 抽帧；检测不到 ffmpeg 时视频 / 音频返回 415 |
| GET | `/api/files/meta?path=` | 单文件探测 |

批量移除与单条「移除」都只从索引移除、不删磁盘文件；单条 API 的 `delete_file=1` 仍可直接删文件。
**文件访问白名单只认索引行**（外加任务产物）：手工放进输出目录的文件必须先
`POST /api/library/scan` 才能流式访问，否则 403。缩略图缓存按
`path + mtime + size` 命中，未命中时图片用 GDI+ 现渲染；视频用依赖探测找到的 ffmpeg
（设置里指定的路径 / 全局 `PATH` / 应用安装的 `tools/ffmpeg/bin`）在 1 s 处抽一帧并缩放，
检测不到 ffmpeg 时返回 415，前端显示占位而不是报错。抽帧最多尝试两次（1 s 与 0 s），
防止短视频 seek 越界拿到空文件。

---

## 8. 设置与文件系统

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/settings` | 公开设置 + `resolved` 路径 + 注入引擎的环境变量 |
| PUT | `/api/settings` | 深合并写入：`{ patch }` 或 `{ settings }`；本地模型运行（`starting` / `ready`）时修改 `promptAssistant.local.modelPath` 会被拒绝：`409 LLM_MODEL_RUNNING`（必须先停止 llama-server） |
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
| `dep.install.started` | 依赖安装开始（`name`） |
| `dep.install.state` | 依赖安装进度与状态（节流） |
| `dep.install.finished` | 依赖安装成功（`name` / `version` / `source`） |
| `dep.install.failed` | 依赖安装失败（含错误信封） |
| `dep.install.cancelled` | 用户取消依赖安装 |
| `dep.changed` | 依赖可用性变化 |
| `llm.state` | 本地 llama-server 状态：`stopped` / `starting` / `ready` / `stopping` / `failed` |
| `serve.state` | `tela serve` 状态快照（`state` / `pid` / `port` / `health` / `error`；状态变化时发） |
| `prompt.state` | 提示词生成阶段（`requestId` / `phase` / `message` / `elapsedMs`，不含正文） |
| `job.created` | 任务入队 |
| `job.started` | 子进程启动（带 `pid`、`engineVersion`） |
| `job.log` | 日志批次（100ms 合并推送） |
| `job.progress` | 进度（250ms 或百分点变化 ≥1 才推） |
| `job.preview` | 采样实时预览更新（`seq` / `step` / `total` / `width` / `height` / `source` / `transport` / `fps` / `at`；约 4 帧/秒，同一采样步内可多次；图片本身走 `GET /api/jobs/{id}/preview`） |
| `job.finished` | 成功，带 `artifacts` 与耗时 |
| `job.failed` | 失败，带中文诊断 `error` |
| `job.cancelled` | 取消完成 |
| `job.deleted` | 任务记录被删除 |
| `model.download.state` | 模型下载进度与状态（`modelId` / `state` / `pct` / `bytesDone` / `totalBytes` / `speedBps` / `verified` / `error`，同模型 250 ms 节流） |
| `app.update.available` | 客户端检查发现新版本（带 `check`） |
| `app.update.started` | 客户端安装包开始下载 |
| `app.update.state` | 客户端下载进度与状态（`state` / `phase` / `message` / `pct` / `receivedBytes` / `totalBytes` / `speedBps`） |
| `app.update.finished` | 安装包下载并校验完成（`update` / `result`） |
| `app.update.failed` | 下载或校验失败（含错误信封） |
| `app.update.cancelled` | 用户取消下载 |
| `app.update.installing` | 已启动更新助手，应用即将退出并静默安装 |
| `director.state` | 导演台阶段/任务状态（`projectId` / `stage` / `status` / `message` / `jobId` / `shotIndex` / `progress`） |
| `director.stream` | 导演台大纲流式增量（`kind` = `start` / `phase` / `reasoning` / `content` / `done` / `error`，`text` 为增量） |

前端只在 `web/src/lib/useEvents.ts` 建一个 `EventSource`，由它把事件映射到 Zustand live
store 与 TanStack Query 缓存；不要在多个组件里重复创建连接。

---

## 10. 静态资源

- `web/dist` 存在时，`/` 与其余路径都由 `StaticFiles(html=True)` 托管；
- 不存在时（纯后端开发）返回一个占位页，提示先 `cd web; pnpm build`；
- `/assets/*` 带 `Cache-Control: public, max-age=31536000, immutable`，
  HTML 带 `Cache-Control: no-store`。
- 教程二维码不在 `web/dist` 内：`GET /api/tutorials/{id}/qr` 从打包的
  `resources/tutorials/` 读取 PNG，返回 `Cache-Control: private, max-age=3600`。
