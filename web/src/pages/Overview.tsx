import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import {
  Activity,
  ArrowRight,
  CheckCircle2,
  ChevronRight,
  CircleDashed,
  Cpu,
  Database,
  Download,
  FolderCog,
  Gauge,
  HardDrive,
  HeartPulse,
  Info,
  MemoryStick,
  PackageCheck,
  RefreshCw,
  Rocket,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Waypoints,
  XCircle,
} from "lucide-react";
import type { ReactNode } from "react";
import { api, ApiError } from "../lib/api";
import type { Bootstrap, DoctorResult } from "../lib/types";
import { bytes, dateTime, gb, relativeTime } from "../lib/format";
import { needsSm75Kernel } from "../lib/gpu";
import { settingsHash } from "../lib/router";
import { useAppUpdate } from "../lib/queries";
import { toast } from "../stores/toasts";
import { useUpdateStore } from "../stores/update";
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardFooter,
  CardHeader,
  CopyButton,
  EmptyState,
  InlineAlert,
  KeyValue,
  Progress,
  Spinner,
  StatusPill,
  Tooltip,
  usePageMeta,
} from "../components/ui";

export function OverviewPage({
  bootstrap,
  onNavigate,
}: {
  bootstrap: Bootstrap;
  onNavigate: (hash: string) => void;
}) {
  usePageMeta("总览", "环境、引擎与准备状态");
  const queryClient = useQueryClient();
  const appCheck = useAppUpdate().data?.check;
  const openUpdateDialog = useUpdateStore((state) => state.openDialog);
  const doctorQuery = useQuery({
    queryKey: ["doctor"],
    queryFn: () => api.doctor(false),
    staleTime: 45_000,
    retry: 0,
  });
  const refresh = useMutation({
    mutationFn: () => api.doctor(true),
    onSuccess: (data) => {
      queryClient.setQueryData(["doctor"], data);
      if (data.ok) toast.success("体检完成", "所有关键项均已通过");
      else toast.warn("体检完成", "存在需要注意的项目");
    },
    onError: (error) => toast.error("体检失败", error instanceof ApiError ? error.message : String(error)),
  });

  const hardware = bootstrap.hardware;
  const engine = bootstrap.engine;
  const settings = bootstrap.settings;
  const doctor: DoctorResult | undefined = doctorQuery.data;
  const checks = doctor?.checks?.length ? doctor.checks : bootstrap.doctor.checks;
  const readiness = hardware.readiness;
  const vramUsed =
    doctor?.gpu?.vramTotalMb && doctor.gpu.vramFreeMb !== undefined
      ? doctor.gpu.vramTotalMb - doctor.gpu.vramFreeMb
      : null;

  // Prefer the catalog-backed verdict from either source: doctor resolves the
  // model root from its own working directory, while the app actually injects
  // TELA_MODELS. Both payloads now carry the catalog result in `models`.
  //
  // If an older/hand-rolled payload has no `ready` flag, only conclude "not
  // ready" when it actually reports zero files. Falling back to a bare
  // `textEncoder` check used to claim nothing was found for a root whose text
  // encoders were right there.
  const models = doctor?.models ?? bootstrap.doctor.models;
  const hasAnyRoleFile =
    Boolean(models?.checkpoints?.length) || models?.textEncoder === true || models?.videoVae === true;
  const modelsReady =
    typeof models?.ready === "boolean" ? models.ready : hasAnyRoleFile;
  const diffusionCount = models?.checkpoints?.length ?? 0;
  const presentFamilyLabels = (models?.families ?? []).map((family) =>
    family === "ideogram4" ? "Ideogram 4.6" : "H3",
  );
  const hasReadyFlags = models?.h3Ready !== undefined || models?.ideogramReady !== undefined;
  const readyFamilyLabels = hasReadyFlags
    ? [
        ...(models?.h3Ready ? ["H3"] : []),
        ...(models?.ideogramReady ? ["Ideogram 4.6"] : []),
      ]
    : presentFamilyLabels;
  const familyText = presentFamilyLabels.join(" + ");
  const readyFamilyText = readyFamilyLabels.join(" + ");
  const engineReady = Boolean(engine.active?.exists);
  const pathsReady = Boolean(settings.resolved.models);

  const bannerTone = readiness.level === "ok" ? "success" : readiness.level === "warn" ? "warn" : "danger";

  return (
    <div className="page overview-page">
      <div className={clsx("readiness-banner", `tone-${bannerTone}`)}>
        <div className="readiness-icon">
          {readiness.level === "ok" ? (
            <ShieldCheck size={30} />
          ) : readiness.level === "warn" ? (
            <ShieldAlert size={30} />
          ) : (
            <XCircle size={30} />
          )}
        </div>
        <div className="readiness-body">
          <div className="readiness-head">
            <h2>{readiness.title}</h2>
            <Badge tone={readiness.level === "ok" ? "success" : readiness.level === "warn" ? "warn" : "danger"}>
              {readiness.level === "ok" ? "READY" : readiness.level === "warn" ? "LIMITED" : "BLOCKED"}
            </Badge>
            {hardware.gpu.smArch && <Badge tone="info">{hardware.gpu.smArch}</Badge>}
            {hardware.driverCudaCeiling && <Badge tone="neutral">CUDA ≤ {hardware.driverCudaCeiling}</Badge>}
          </div>
          <p className="readiness-detail">{readiness.detail}</p>
          {readiness.reasons.length > 0 && (
            <ul className="readiness-reasons">
              {readiness.reasons.map((reason) => (
                <li key={reason}>{reason}</li>
              ))}
            </ul>
          )}
          <div className="readiness-hint">
            <Sparkles size={14} />
            <span>生成、队列、作品库、资产扫描与模型下载均已可用</span>
          </div>
        </div>
        <div className="readiness-actions">
          <Button
            variant="secondary"
            icon={refresh.isPending ? <Spinner size={14} /> : <HeartPulse size={15} />}
            onClick={() => refresh.mutate()}
            disabled={!engine.active || refresh.isPending}
          >
            运行体检
          </Button>
          <Button variant="ghost" onClick={() => onNavigate(settingsHash("engine"))} trailing={<ChevronRight size={14} />}>
            引擎设置
          </Button>
        </div>
      </div>

      <div className="overview-grid">
        <Card className="col-7">
          <CardHeader
            title="图形硬件"
            subtitle="tela 支持 NVIDIA Turing（RTX 20 / GTX 16）与 RTX 30 / 40 / 50 系列"
            icon={<Cpu size={18} />}
            actions={<StatusPill tone={readiness.supported ? "ok" : "error"}>{readiness.supported ? "受支持" : "不受支持"}</StatusPill>}
          />
          <CardBody>
            <div className="gpu-hero">
              <div>
                <div className="gpu-name">{hardware.gpu.name || "未检测到 NVIDIA GPU"}</div>
                <div className="gpu-sub">
                  {hardware.gpu.smArch ? `计算能力 ${hardware.gpu.computeCap} · ${hardware.gpu.smArch}` : "无法读取计算能力"}
                  {hardware.gpu.deviceCount > 1 ? ` · ${hardware.gpu.deviceCount} 块显卡` : ""}
                </div>
              </div>
              <Badge tone={hardware.gpu.present ? "success" : "danger"} dot>
                {hardware.gpu.present ? "已检测" : "缺失"}
              </Badge>
            </div>
            <div className="stat-tiles">
              <StatTile icon={<MemoryStick size={15} />} label="显存" value={gb(hardware.gpu.memoryMb)} hint={vramUsed ? `已用 ${gb(vramUsed)}` : "总容量"} />
              <StatTile icon={<Activity size={15} />} label="驱动" value={hardware.gpu.driver || "—"} hint={`CUDA 上限 ${hardware.driverCudaCeiling || "—"}`} />
              <StatTile icon={<Gauge size={15} />} label="主机内存" value={gb(hardware.host.totalMb)} hint={`可用 ${gb(hardware.host.availableMb)}`} />
            </div>
            {vramUsed !== null && doctor?.gpu?.vramTotalMb ? (
              <div className="vram-bar">
                <div className="vram-bar-head">
                  <span>显存占用</span>
                  <span className="mono">
                    {gb(vramUsed)} / {gb(doctor.gpu.vramTotalMb)}
                  </span>
                </div>
                <Progress value={(vramUsed / doctor.gpu.vramTotalMb) * 100} height={5} />
              </div>
            ) : null}
            {hardware.gpu.notes.length > 0 && (
              <div className="note-list">
                {hardware.gpu.notes.map((note) => (
                  <span key={note} className="muted small">
                    · {note}
                  </span>
                ))}
              </div>
            )}
            {readiness.supported &&
              needsSm75Kernel(hardware.gpu) &&
              doctor?.gpu?.kernelImageOk !== true && (
                <InlineAlert tone="warn" title="Turing（sm_75）需要自编译内核">
                  官方 tela 发布包不含 sm_75 内核：若使用官方包，需用 tela 源码按
                  -DCMAKE_CUDA_ARCHITECTURES=75 自编译后再导入，否则出片会报 no kernel image。
                  RTX 20 / GTX 16 同属 sm_75。
                </InlineAlert>
              )}
          </CardBody>
        </Card>

        <Card className="col-5">
          <CardHeader
            title="推理引擎"
            subtitle={engine.external ? "外部链接模式（TELA_ENGINE_DIR）" : "随应用管理，支持更新与回滚"}
            icon={<Waypoints size={18} />}
            actions={
              engine.active ? (
                <Badge tone={engine.active.exists ? "success" : "danger"} dot>
                  {engine.active.exists ? "可用" : "文件缺失"}
                </Badge>
              ) : (
                <Badge tone="danger">未安装</Badge>
              )
            }
          />
          <CardBody>
            {engine.active ? (
              <>
                <div className="engine-hero">
                  <div className="engine-version">tela {engine.active.version}</div>
                  <div className="engine-meta">
                    ABI {engine.active.abi ?? "—"} · {bytes(engine.active.sizeBytes)} ·{" "}
                    {engine.external ? "外部目录" : engine.active.source === "bundled" ? "内置" : "已安装"}
                  </div>
                </div>
                <KeyValue label="可执行文件" mono>
                  <span className="path-inline" title={engine.active.exePath}>
                    {engine.active.exePath || "—"}
                  </span>
                </KeyValue>
                <KeyValue label="安装时间">{dateTime(engine.active.installedAt)}</KeyValue>
                <KeyValue label="最近校验">{engine.active.verifiedAt ? relativeTime(engine.active.verifiedAt) : "尚未校验"}</KeyValue>
                {engine.backup && <KeyValue label="备份版本">tela {engine.backup.version}</KeyValue>}
                {engine.lastCheck?.latest && (
                  <KeyValue label="最新发布">
                    {engine.lastCheck.latest}
                    {engine.lastCheck.updateAvailable ? (
                      <Badge tone="accent" className="ml-2">
                        可更新
                      </Badge>
                    ) : (
                      <span className="muted"> · 已是最新</span>
                    )}
                  </KeyValue>
                )}
              </>
            ) : (
              <EmptyState
                compact
                icon={<PackageCheck size={26} />}
                title="尚未安装引擎"
                description="内置引擎缺失。到「设置 → 引擎」点「一键安装」自动下载最新版，或导入 tela 的 Windows 发布包。"
              />
            )}
          </CardBody>
          <CardFooter>
            <Button variant="secondary" size="sm" icon={<ArrowRight size={14} />} onClick={() => onNavigate(settingsHash("engine"))}>
              管理引擎
            </Button>
            {engine.active && <CopyButton value={engine.active.exePath} label="复制路径" />}
            <span className="spacer" />
            {engine.disk.engineBytes > 0 && <span className="muted small">引擎占用 {bytes(engine.disk.engineBytes)}</span>}
          </CardFooter>
        </Card>

        <Card className="col-7">
          <CardHeader
            title="环境体检"
            subtitle={doctor?.ranAt ? `上次运行 ${relativeTime(doctor.ranAt)}` : "读取 tela doctor --json"}
            icon={<HeartPulse size={18} />}
            actions={
              <Button
                variant="ghost"
                size="sm"
                icon={refresh.isPending || doctorQuery.isFetching ? <Spinner size={13} /> : <RefreshCw size={14} />}
                onClick={() => refresh.mutate()}
                disabled={!engine.active || refresh.isPending}
              >
                重新体检
              </Button>
            }
          />
          <CardBody className="is-flush">
            {doctorQuery.isLoading && !checks.length ? (
              <div className="check-skeleton">
                <Spinner />
                正在读取引擎诊断…
              </div>
            ) : checks.length ? (
              <ul className="check-list">
                {checks.map((check) => (
                  <li key={check.id} className="check-row">
                    <span className={clsx("check-icon", `is-${check.status}`)}>
                      {check.status === "ok" ? <CheckCircle2 size={16} /> : check.status === "warn" ? <ShieldAlert size={16} /> : <XCircle size={16} />}
                    </span>
                    <span className="check-label">{check.label}</span>
                    <span className="check-detail">{check.detail}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <EmptyState
                compact
                icon={<Info size={24} />}
                title="暂无体检结果"
                description={
                  doctor?.error?.message ||
                  (doctorQuery.error instanceof ApiError ? doctorQuery.error.message : "安装引擎后可运行体检。")
                }
              />
            )}
          </CardBody>
          <CardFooter>
            <Button variant="ghost" size="sm" onClick={() => onNavigate(settingsHash("diagnostics"))} trailing={<ChevronRight size={14} />}>
              打开诊断工具
            </Button>
            <span className="spacer" />
            {doctor?.durationMs !== undefined && <span className="muted small">耗时 {doctor.durationMs} ms</span>}
          </CardFooter>
        </Card>

        <Card className="col-5">
          <CardHeader title="准备清单" subtitle="开始生成前的必要步骤" icon={<Rocket size={18} />} />
          <CardBody>
            <ul className="checklist">
              <ChecklistItem
                done={engineReady}
                title="推理引擎"
                description={engineReady ? `tela ${engine.active?.version}` : "安装或导入引擎"}
                action={
                  !engineReady && (
                    <Button size="sm" variant="ghost" onClick={() => onNavigate(settingsHash("engine"))}>
                      去安装
                    </Button>
                  )
                }
              />
              <ChecklistItem
                done={pathsReady}
                title="模型目录"
                description={settings.resolved.models}
                action={
                  <Button size="sm" variant="ghost" onClick={() => onNavigate(settingsHash("paths"))}>
                    修改
                  </Button>
                }
              />
              <ChecklistItem
                done={modelsReady}
                title="模型文件"
                description={
                  modelsReady
                    ? `${diffusionCount} 个 DiT · ${
                        readyFamilyText ? `${readyFamilyText} 就绪` : "文本编码器就绪"
                      }`
                    : (() => {
                        // Say what is actually missing instead of a blanket
                        // "没找到 DiT / 文本编码器".
                        const missing: string[] = [];
                        if (!diffusionCount) missing.push("DiT");
                        if (!models?.textEncoder) missing.push("文本编码器");
                        if (models?.families?.includes("ideogram4")) {
                          if (models?.ideogramText === false) {
                            if (!models?.textEncoder) missing[missing.length - 1] = "Qwen3-VL-8B 文本编码器";
                            else missing.push("Qwen3-VL-8B 文本编码器");
                          }
                          if (models?.ideogramVae === false) missing.push("Flux.2 VAE");
                        }
                        const what = missing.length ? missing.join(" / ") : "模型";
                        const need = familyText ? `（${familyText}）` : "";
                        return models?.dir
                          ? `模型根 ${models.dir} 里还没有${what}${need}；可在「资产」页的下载中心下载`
                          : `尚未检测到模型${need}；可在「资产」页的下载中心下载`;
                    })()
                }
                action={
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => onNavigate(modelsReady ? "#/assets" : "#/assets/downloads")}
                  >
                    {modelsReady ? "查看" : "去下载"}
                  </Button>
                }
              />
              <ChecklistItem
                done
                title="生成工作台"
                description="参数校验、素材槽、任务队列与作品库已可用"
                action={<Badge tone="accent">可用</Badge>}
              />
            </ul>
          </CardBody>
        </Card>

        <Card className="col-7">
          <CardHeader
            title="关键路径"
            subtitle="引擎读取的环境变量均来自此处的设置"
            icon={<FolderCog size={18} />}
            actions={
              <Button variant="ghost" size="sm" onClick={() => onNavigate(settingsHash("paths"))} trailing={<ChevronRight size={14} />}>
                路径设置
              </Button>
            }
          />
          <CardBody className="is-flush">
            <div className="path-table">
              <PathRow label="模型根" path={settings.resolved.models} />
              <PathRow label="输出目录" path={settings.resolved.output} />
              <PathRow label="缓存" path={settings.resolved.cache} />
              <PathRow label="数据目录" path={settings.resolved.dataRoot} muted />
            </div>
          </CardBody>
          <CardFooter>
            <span className="muted small">模型根为唯一写入目标；ComfyUI 目录仅只读复用。</span>
            <span className="spacer" />
            {settings.resolved.comfyui && <Badge tone="info">ComfyUI {settings.resolved.comfyui}</Badge>}
          </CardFooter>
        </Card>

        <Card className="col-5">
          <CardHeader title="运行时" subtitle="本地服务与日志" icon={<Database size={18} />} />
          <CardBody>
            <KeyValue label="应用版本">
              {bootstrap.app.version}
              {bootstrap.app.dev && <Badge tone="warn" className="ml-2">DEV</Badge>}
              {appCheck?.updateAvailable && (
                <Badge tone="accent" className="ml-2">
                  {appCheck.latest} 可更新
                </Badge>
              )}
            </KeyValue>
            <KeyValue label="本地端口" mono>
              127.0.0.1:{bootstrap.app.port}
            </KeyValue>
            <KeyValue label="操作系统">{bootstrap.hardware.platform.os || "—"}</KeyValue>
            <KeyValue label="日志目录" mono>
              <span className="path-inline" title={settings.resolved.logsPath}>
                {settings.resolved.logsPath}
              </span>
            </KeyValue>
            <KeyValue label="引擎根" mono>
              <span className="path-inline" title={engine.root}>
                {engine.root}
              </span>
            </KeyValue>
          </CardBody>
          <CardFooter>
            <Button variant="ghost" size="sm" icon={<Download size={14} />} onClick={openUpdateDialog}>
              检查客户端更新
            </Button>
            <Button variant="ghost" size="sm" icon={<HardDrive size={14} />} onClick={() => onNavigate(settingsHash("diagnostics"))}>
              诊断与日志
            </Button>
            <span className="spacer" />
            <StatusPill tone="ok">本地运行</StatusPill>
          </CardFooter>
        </Card>
      </div>

      <InlineAlert tone="info" title="当前能力">
        WebView2 桌面外壳、本地 API/SSE、硬件与 doctor 检测、引擎管理与客户端自更新、生成工作台
        （含「从作品库选」素材）、任务队列、作品库、模型下载中心、故事板、提示词助手与提示词库、
        RefMod 构建器、tela serve 控制台均已可用；任务详情支持运行中采样预览。
        仍在后续里程碑：模型离线 zip 导入、tela quantize 向导、serve 在线试调、独立示例工程与安装包代码签名。
      </InlineAlert>
    </div>
  );
}

function StatTile({
  icon,
  label,
  value,
  hint,
}: {
  icon: ReactNode;
  label: string;
  value: string;
  hint?: string;
}) {
  return (
    <div className="stat-tile">
      <span className="stat-icon">{icon}</span>
      <span className="stat-label">{label}</span>
      <span className="stat-value">{value}</span>
      {hint && <span className="stat-hint">{hint}</span>}
    </div>
  );
}

function ChecklistItem({
  done,
  title,
  description,
  action,
}: {
  done: boolean;
  title: string;
  description: string;
  action?: ReactNode;
}) {
  return (
    <li className={clsx("checklist-item", done && "is-done")}>
      <span className="checklist-mark">{done ? <CheckCircle2 size={17} /> : <CircleDashed size={17} />}</span>
      <span className="checklist-text">
        <span className="checklist-title">{title}</span>
        <span className="checklist-desc" title={description}>
          {description}
        </span>
      </span>
      {action && <span className="checklist-action">{action}</span>}
    </li>
  );
}

function PathRow({
  label,
  path,
  muted = false,
}: {
  label: string;
  path: string;
  muted?: boolean;
}) {
  return (
    <div className="path-row">
      <span className="path-row-label">{label}</span>
      <Tooltip content={path || "—"}>
        <span className={clsx("path-row-value mono", muted && "is-muted")}>{path || "—"}</span>
      </Tooltip>
      {path && <CopyButton value={path} label="" size="sm" />}
    </div>
  );
}
