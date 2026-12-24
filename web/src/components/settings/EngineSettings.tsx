import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import {
  ArrowDownToLine,
  ArrowUpCircle,
  BadgeCheck,
  Box,
  Check,
  ChevronRight,
  CircleDot,
  Download,
  FileArchive,
  History,
  Info,
  PackageOpen,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Trash2,
  TriangleAlert,
  Waypoints,
  X,
} from "lucide-react";
import { useMemo, useState } from "react";
import { api, ApiError } from "../../lib/api";
import type { Bootstrap, EngineCheck, EngineState, EngineVersion, InstallState } from "../../lib/types";
import { bytes, compareVersion, dateTime, relativeTime } from "../../lib/format";
import { needsSm75Kernel } from "../../lib/gpu";
import { settingsHash } from "../../lib/router";
import { resolveInstall, useLiveStore } from "../../stores/live";
import { toast } from "../../stores/toasts";
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardFooter,
  CardHeader,
  ConfirmDialog,
  CopyButton,
  EmptyState,
  InlineAlert,
  Input,
  Modal,
  Preformatted,
  Progress,
  Spinner,
  Switch,
  Tooltip,
} from "../ui";

const PHASES = [
  { key: "download", label: "下载" },
  { key: "verify", label: "校验" },
  { key: "extract", label: "解压" },
  { key: "smoke", label: "冒烟" },
  { key: "install", label: "安装" },
  { key: "activate", label: "切换" },
] as const;

export function EngineSettings({ bootstrap }: { bootstrap: Bootstrap }) {
  const queryClient = useQueryClient();
  const engineQuery = useQuery({
    queryKey: ["engine"],
    queryFn: api.engine,
    refetchInterval: (query) => (query.state.data?.install?.busy ? 2000 : false),
  });
  const liveInstall = useLiveStore((state) => state.install);
  const engine: EngineState = engineQuery.data?.engine ?? bootstrap.engine;
  const install: InstallState = resolveInstall(engineQuery.data?.install, liveInstall);

  const [checkResult, setCheckResult] = useState<EngineCheck | null>(null);
  const [checkError, setCheckError] = useState<string>("");
  const [notesOpen, setNotesOpen] = useState(false);
  const [capsOpen, setCapsOpen] = useState(false);
  const [confirm, setConfirm] = useState<null | { kind: "rollback" | "activate" | "remove"; version?: string }>(null);
  const [lastAction, setLastAction] = useState<null | { kind: "release"; version?: string } | { kind: "zip"; path: string }>(null);

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ["engine"] });
    void queryClient.invalidateQueries({ queryKey: ["bootstrap"] });
    void queryClient.invalidateQueries({ queryKey: ["doctor"] });
  };

  const check = useMutation({
    mutationFn: () => api.checkUpdate(true),
    onSuccess: (result) => {
      setCheckResult(result.check);
      setCheckError("");
      invalidate();
      if (result.check.updateAvailable) {
        toast.success(`发现新版本 ${result.check.latest}`, "可查看发布说明后更新");
      } else {
        toast.info("已是最新版本", `当前 ${engine.active?.version ?? "—"}`);
      }
    },
    onError: (error) => {
      const message = error instanceof ApiError ? error.message : String(error);
      setCheckError(message);
      toast.error("检查更新失败", message);
    },
  });

  const verify = useMutation({
    mutationFn: (version?: string) => api.verify(version),
    onSuccess: (result) => {
      if (result.verify.ok) {
        toast.success("引擎校验通过", `tela ${result.verify.version} · ${result.verify.output}`);
      } else {
        toast.warn("版本不一致", `期望 ${result.verify.expected}，实际 ${result.verify.version}`);
      }
      invalidate();
    },
    onError: (error) => toast.error("校验失败", error instanceof ApiError ? error.message : String(error)),
  });

  const installRelease = useMutation({
    mutationFn: (version?: string) => api.install({ version }),
    onMutate: (version) => setLastAction({ kind: "release", version }),
    onSuccess: (_data, version) => {
      toast.info(
        version ? "已开始引擎更新" : "已开始下载并安装最新引擎",
        version ? "下载进度将实时显示" : "安装完成后会自动激活，进度实时显示",
      );
      void queryClient.invalidateQueries({ queryKey: ["engine"] });
    },
    onError: (error) => toast.error("无法开始更新", error instanceof ApiError ? error.message : String(error)),
  });

  const installZip = useMutation({
    mutationFn: (zipPath: string) => api.install({ zipPath }),
    onMutate: (zipPath) => setLastAction({ kind: "zip", path: zipPath }),
    onSuccess: () => {
      toast.info("已开始导入引擎包", "解压与校验进度将实时显示");
      void queryClient.invalidateQueries({ queryKey: ["engine"] });
    },
    onError: (error) => toast.error("无法导入引擎包", error instanceof ApiError ? error.message : String(error)),
  });

  const cancel = useMutation({
    mutationFn: () => api.cancelInstall(),
    onSuccess: () => toast.warn("正在取消…", "已完成的阶段不会回滚"),
    onError: (error) => toast.error("取消失败", error instanceof ApiError ? error.message : String(error)),
  });

  const saveKeepZip = useMutation({
    mutationFn: (keep: boolean) => api.saveSettings({ engine: { keepZip: keep } }),
    onSuccess: () => {
      toast.success("设置已保存");
      void queryClient.invalidateQueries({ queryKey: ["bootstrap"] });
      void queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
    onError: (error) => toast.error("保存失败", error instanceof ApiError ? error.message : String(error)),
  });

  const activate = useMutation({
    mutationFn: (version: string) => api.activate(version),
    onSuccess: (result) => {
      toast.success("已切换引擎版本", `当前 tela ${result.engine.active?.version ?? "—"}`);
      setConfirm(null);
      invalidate();
    },
    onError: (error) => toast.error("切换失败", error instanceof ApiError ? error.message : String(error)),
  });

  const rollback = useMutation({
    mutationFn: () => api.rollback(),
    onSuccess: (result) => {
      const data = result.engine as EngineState & { rolledBackTo?: string };
      toast.success("已回滚", `当前 tela ${data.active?.version ?? data.rolledBackTo ?? "—"}`);
      setConfirm(null);
      invalidate();
    },
    onError: (error) => toast.error("回滚失败", error instanceof ApiError ? error.message : String(error)),
  });

  const removeVersion = useMutation({
    mutationFn: (version: string) => api.removeVersion(version),
    onSuccess: () => {
      toast.success("版本已删除");
      setConfirm(null);
      invalidate();
    },
    onError: (error) => toast.error("删除失败", error instanceof ApiError ? error.message : String(error)),
  });

  const pickZip = async () => {
    try {
      const result = await api.pick({
        kind: "file",
        title: "选择 tela Windows 发布包",
        filters: [{ label: "tela Windows 发布包", pattern: "*.zip" }],
      });
      if (result.paths[0]) installZip.mutate(result.paths[0]);
    } catch (error) {
      toast.error("无法选择文件", error instanceof ApiError ? error.message : String(error));
    }
  };

  const latest = checkResult?.latest ?? engine.lastCheck?.latest ?? "";
  const updateAvailable =
    checkResult?.updateAvailable ??
    (engine.lastCheck?.updateAvailable ||
      (latest && engine.active ? compareVersion(latest, engine.active.version) > 0 : false));
  const notes = checkResult?.notes || "";

  // With no engine installed, "check for updates" is useless: jump straight to
  // downloading and activating the latest GitHub release instead.
  const hasEngine = Boolean(engine.active);
  // An unsupported GPU cannot render whatever we install, so downloading a
  // ~600 MB engine for it only wastes bandwidth. The backend refuses too
  // (``ENGINE_GPU_UNSUPPORTED``); this is the same rule, up front.
  const gpuBlocked = !bootstrap.hardware.readiness.supported;
  // Turing cards are supported, but official releases have no sm_75 kernel.
  // Importing a self-compiled zip is the only useful install path on them.
  const sm75KernelRequired = needsSm75Kernel(bootstrap.hardware.gpu);
  const gpuReason =
    bootstrap.hardware.readiness.reasons[0] ||
    bootstrap.hardware.readiness.detail ||
    "当前 GPU 不在 tela 支持范围。";
  const primaryBusy = hasEngine ? check.isPending : installRelease.isPending;
  const primaryAction = {
    label: hasEngine ? "检查更新" : "一键安装",
    icon: hasEngine ? <RefreshCw size={14} /> : <ArrowDownToLine size={14} />,
    run: () => (hasEngine ? check.mutate() : installRelease.mutate(undefined)),
    loading: primaryBusy,
    // Checking for updates is still allowed: it is a read-only GitHub call.
    disabled: !hasEngine && (gpuBlocked || sm75KernelRequired),
    title: gpuBlocked
      ? "当前 GPU 不在 tela 支持范围"
      : sm75KernelRequired
        ? "sm_75 请导入自编译引擎"
        : undefined,
  };

  return (
    <div className="settings-section">
      {engine.external && (
        <InlineAlert tone="info" title="外部引擎链接模式">
          当前通过 <code>TELA_ENGINE_DIR</code> 使用外部目录中的 tela。版本安装、切换与回滚已禁用；可执行校验、能力探测与体检。
        </InlineAlert>
      )}

      {gpuBlocked && !engine.external && (
        <InlineAlert
          tone="danger"
          title="当前硬件不在 tela 支持范围，已停用引擎安装"
          actions={
            <Button
              size="sm"
              variant="secondary"
              onClick={() => {
                window.location.hash = settingsHash("diagnostics");
              }}
              icon={<ChevronRight size={13} />}
            >
              查看硬件诊断
            </Button>
          }
        >
          {gpuReason} 下载引擎也无法出片，因此安装与更新已被禁用；更换到 RTX 20/30/40/50 或 GTX 16 系后可在此重新安装。
        </InlineAlert>
      )}

      {!gpuBlocked &&
        !engine.external &&
        sm75KernelRequired && (
          <InlineAlert tone="warn" title="Turing（sm_75）需要自编译内核">
            tela 引擎已支持 sm_75，但官方发布包只带 sm_86 / 89 / 120 内核，一键安装/更新在
            RTX 20 / GTX 16 上会报 no kernel image，因此已停用。请用 tela 源码按
            -DCMAKE_CUDA_ARCHITECTURES=75 编译引擎，再用下方「导入 zip」加载自编译目录打成的包，
            然后切换过去。
          </InlineAlert>
        )}

      <div className="settings-grid">
        <Card>
          <CardHeader
            title="当前引擎"
            subtitle={engine.active ? `tela ${engine.active.version}` : "尚无可用版本"}
            icon={<Waypoints size={18} />}
            actions={
              engine.active ? (
                <Badge tone={engine.active.exists ? "success" : "danger"} dot>
                  {engine.active.exists ? "ACTIVE" : "MISSING"}
                </Badge>
              ) : (
                <Badge tone="danger">未安装</Badge>
              )
            }
          />
          <CardBody>
            {engine.active ? (
              <>
                <div className="engine-current">
                  <div className="engine-current-version">
                    <span className="engine-version-big">{engine.active.version}</span>
                    <div className="engine-current-meta">
                      <Badge tone={engine.active.source === "bundled" ? "accent" : engine.active.source === "linked" ? "info" : "neutral"}>
                        {engine.active.source === "bundled" ? "内置" : engine.active.source === "linked" ? "外部链接" : engine.active.source === "github" ? "在线更新" : "本地导入"}
                      </Badge>
                      <span>ABI {engine.active.abi ?? "—"}</span>
                      <span>{bytes(engine.active.sizeBytes)}</span>
                      <span>{engine.active.exists ? "文件就绪" : "文件缺失"}</span>
                    </div>
                  </div>
                  <div className="engine-current-actions">
                    <Button
                      size="sm"
                      variant="secondary"
                      icon={verify.isPending ? <Spinner size={13} /> : <ShieldCheck size={14} />}
                      onClick={() => verify.mutate(engine.active?.version)}
                      disabled={!engine.active.exists || verify.isPending}
                    >
                      校验
                    </Button>
                    <Tooltip content="在资源管理器中定位">
                      <Button size="sm" variant="ghost" icon={<PackageOpen size={14} />} onClick={() => void api.reveal(engine.active!.path)}>
                        定位
                      </Button>
                    </Tooltip>
                  </div>
                </div>
                <div className="detail-grid">
                  <div className="detail-row span-2">
                    <span className="detail-label">可执行文件</span>
                    <span className="detail-value mono path-ellipsis" title={engine.active.exePath}>
                      {engine.active.exePath || "—"}
                    </span>
                    <CopyButton value={engine.active.exePath} label="" />
                  </div>
                  <div className="detail-row">
                    <span className="detail-label">安装时间</span>
                    <span className="detail-value">{dateTime(engine.active.installedAt)}</span>
                  </div>
                  <div className="detail-row">
                    <span className="detail-label">最近校验</span>
                    <span className="detail-value">{engine.active.verifiedAt ? relativeTime(engine.active.verifiedAt) : "尚未校验"}</span>
                  </div>
                  <div className="detail-row span-2">
                    <span className="detail-label">版本目录</span>
                    <span className="detail-value mono path-ellipsis" title={engine.active.path}>
                      {engine.active.path}
                    </span>
                    <CopyButton value={engine.active.path} label="" />
                  </div>
                </div>
                {engine.capabilitySummary && (
                  <div className="capability-strip">
                    <span className="muted small">能力</span>
                    {engine.capabilitySummary.subcommands.map((command) => (
                      <Badge key={command} tone="neutral">
                        {command}
                      </Badge>
                    ))}
                    <span className="muted small">{engine.capabilitySummary.flagCount} 个 flag</span>
                    <Button variant="ghost" size="sm" onClick={() => setCapsOpen(true)} trailing={<ChevronRight size={13} />}>
                      查看
                    </Button>
                  </div>
                )}
              </>
            ) : (
              <EmptyState
                icon={<Download size={28} />}
                title="还没有可用的 tela 引擎"
                description="内置引擎未找到。请检查网络后在线安装，或导入 tela 的 Windows 发布包（.zip）。"
                actions={
                  <div className="row gap-2">
                    <Button
                      variant="primary"
                      icon={primaryAction.icon}
                      onClick={primaryAction.run}
                      loading={primaryAction.loading}
                      disabled={primaryAction.disabled}
                      title={primaryAction.title}
                    >
                      {primaryAction.label}
                    </Button>
                    <Button
                      variant="secondary"
                      icon={<FileArchive size={14} />}
                      onClick={() => void pickZip()}
                      loading={installZip.isPending}
                      disabled={!engine.installable || gpuBlocked}
                    >
                      导入 zip
                    </Button>
                  </div>
                }
              />
            )}
          </CardBody>
          <CardFooter>
            <span className="muted small">
              引擎目录：<span className="mono">{engine.root}</span>
            </span>
            <span className="spacer" />
            <span className="muted small">
              占用 {bytes(engine.disk.engineBytes)} · 磁盘可用 {bytes(engine.disk.freeBytes)}
            </span>
          </CardFooter>
        </Card>

        <Card>
          <CardHeader title="备份与回滚" subtitle="始终保留最近一个旧版本" icon={<History size={18} />} />
          <CardBody>
            {engine.backup ? (
              <div className="backup-card">
                <div className="backup-main">
                  <span className="backup-version">tela {engine.backup.version}</span>
                  <span className="muted small">
                    {bytes(engine.backup.sizeBytes)} · 安装于 {dateTime(engine.backup.installedAt)}
                  </span>
                </div>
                <Button
                  variant="secondary"
                  size="sm"
                  icon={<RotateCcw size={14} />}
                  disabled={!engine.installable || Boolean(install.busy)}
                  onClick={() => setConfirm({ kind: "rollback" })}
                >
                  回滚
                </Button>
              </div>
            ) : (
              <EmptyState
                compact
                icon={<History size={24} />}
                title="没有备份版本"
                description="安装或更新到新版本后，旧版本会自动保留为备份，可在此一键切回。"
              />
            )}
            <div className="backup-note">
              <Info size={14} />
              <span>回滚会与当前版本互换；两个版本都会保留，可反复切换。</span>
            </div>
          </CardBody>
        </Card>
      </div>

      <Card>
        <CardHeader
          title="在线更新"
          subtitle="从 GitHub Releases 获取官方 Windows 发布包"
          icon={<ArrowUpCircle size={18} />}
          actions={
            <div className="row gap-2">
              <Button
                variant="secondary"
                size="sm"
                icon={primaryAction.icon}
                onClick={primaryAction.run}
                loading={primaryAction.loading}
                disabled={primaryAction.disabled}
                title={primaryAction.title}
              >
                {primaryAction.label}
              </Button>
              <Button
                variant="ghost"
                size="sm"
                icon={<FileArchive size={14} />}
                onClick={() => void pickZip()}
                loading={installZip.isPending}
                disabled={!engine.installable || gpuBlocked}
                title={gpuBlocked ? "当前 GPU 不在 tela 支持范围" : undefined}
              >
                导入 zip
              </Button>
            </div>
          }
        />
        <CardBody>
          {checkError && !checkResult ? (
            <InlineAlert
              tone="danger"
              title="检查更新失败"
              actions={
                <Button size="sm" variant="secondary" onClick={() => check.mutate()} icon={<RefreshCw size={13} />}>
                  重试
                </Button>
              }
            >
              {checkError}
            </InlineAlert>
          ) : latest ? (
            <div className="update-card">
              <div className={clsx("update-icon", updateAvailable ? "is-available" : "is-current")}>
                {updateAvailable ? <Sparkles size={22} /> : <BadgeCheck size={22} />}
              </div>
              <div className="update-body">
                <div className="update-head">
                  <span className="update-version">tela {latest}</span>
                  {updateAvailable ? <Badge tone="accent">有可用更新</Badge> : <Badge tone="success">已是最新</Badge>}
                  {checkResult?.prerelease && <Badge tone="warn">PRERELEASE</Badge>}
                  {checkResult?.cached && <Badge tone="neutral">缓存</Badge>}
                </div>
                <div className="update-meta">
                  {checkResult?.publishedAt ? `发布于 ${dateTime(checkResult.publishedAt)}` : "未获取发布信息"}
                  {checkResult?.windowsAsset ? ` · 包大小 ${bytes(checkResult.windowsAsset.size)}` : ""}
                  {engine.active ? ` · 当前 ${engine.active.version}` : ""}
                </div>
                <div className="update-actions">
                  {checkResult && notes && (
                    <Button variant="ghost" size="sm" onClick={() => setNotesOpen(true)}>
                      查看发布说明
                    </Button>
                  )}
                  {updateAvailable && (
                    <Button
                      variant="primary"
                      size="sm"
                      icon={<ArrowDownToLine size={14} />}
                      disabled={
                        !engine.installable || Boolean(install.busy) || gpuBlocked || sm75KernelRequired
                      }
                      onClick={() => installRelease.mutate(latest)}
                      loading={installRelease.isPending}
                      title={
                        gpuBlocked
                          ? "当前 GPU 不在 tela 支持范围"
                          : sm75KernelRequired
                            ? "sm_75 请导入自编译引擎"
                            : undefined
                      }
                    >
                      更新到 {latest}
                    </Button>
                  )}
                  {checkResult?.htmlUrl && (
                    <Button variant="ghost" size="sm" onClick={() => void api.openExternal(checkResult.htmlUrl)}>
                      在浏览器打开
                    </Button>
                  )}
                </div>
              </div>
              {checkResult?.sumsAsset && (
                <div className="update-integrity">
                  <ShieldCheck size={14} />
                  <span>SHA256SUMS 可用</span>
                </div>
              )}
            </div>
          ) : (
            <EmptyState
              compact
              icon={<Download size={24} />}
              title="尚未检查更新"
              description="检查 GitHub 上的最新稳定版；下载、校验、解压与切换均有进度与失败保护。"
              actions={
                <Button
                  variant="primary"
                  size="sm"
                  icon={primaryAction.icon}
                  onClick={primaryAction.run}
                  loading={primaryAction.loading}
                  disabled={primaryAction.disabled}
                  title={primaryAction.title}
                >
                  {primaryAction.label}
                </Button>
              }
            />
          )}

          {install.state !== "idle" && <InstallProgress install={install} engine={engine} onCancel={() => cancel.mutate()} cancelling={cancel.isPending} />}

          {!engine.external && (
            <div className="setting-row is-static">
              <div className="setting-row-text">
                <span className="setting-label">安装成功后保留引擎包</span>
                <span className="setting-desc">
                  保留下载的 zip 以便离线复用或手动校验；默认在安装成功后删除。环境变量 <code>TELA_KEEP_ENGINE_ZIP=1</code> 仍会强制保留。
                </span>
              </div>
              <Switch
                checked={bootstrap.settings.settings.engine.keepZip === true}
                onCheckedChange={(value) => saveKeepZip.mutate(value)}
                disabled={saveKeepZip.isPending}
              />
            </div>
          )}

          {install.state === "failed" && install.error && lastAction && (
            <div className="install-retry">
              <Button
                variant="secondary"
                size="sm"
                icon={<RefreshCw size={13} />}
                onClick={() =>
                  lastAction.kind === "release" ? installRelease.mutate(lastAction.version) : installZip.mutate(lastAction.path)
                }
              >
                重试
              </Button>
              <span className="muted small">任何阶段的失败都不会影响当前可用版本。</span>
            </div>
          )}
        </CardBody>
      </Card>

      <Card>
        <CardHeader
          title="已安装版本"
          subtitle="最多保留当前版本与一个备份版本"
          icon={<Box size={18} />}
          actions={<Badge tone="neutral">{engine.installed.length} 个</Badge>}
        />
        <CardBody className="is-flush">
          {engine.installed.length ? (
            <table className="data-table">
              <thead>
                <tr>
                  <th>版本</th>
                  <th>状态</th>
                  <th>来源</th>
                  <th>大小</th>
                  <th>安装时间</th>
                  <th className="align-right">操作</th>
                </tr>
              </thead>
              <tbody>
                {engine.installed.map((item) => (
                  <VersionRow
                    key={item.version}
                    item={item}
                    busy={Boolean(install.busy)}
                    installable={engine.installable}
                    onActivate={() => setConfirm({ kind: "activate", version: item.version })}
                    onVerify={() => verify.mutate(item.version)}
                    onRemove={() => setConfirm({ kind: "remove", version: item.version })}
                  />
                ))}
              </tbody>
            </table>
          ) : (
            <EmptyState compact title="没有已安装版本" description="在线安装或导入 zip 后会显示在这里。" />
          )}
        </CardBody>
        <CardFooter>
          <TriangleAlert size={14} className="warn-text" />
          <span className="muted small">
            更新或切换前会自动检查是否有运行中的任务；tela serve 运行时也会拒绝，请先在「服务」页停止。
          </span>
          <span className="spacer" />
          <span className="muted small">推荐保留至少 3 GB 可用磁盘</span>
        </CardFooter>
      </Card>

      <ConfirmDialog
        open={confirm?.kind === "rollback"}
        onOpenChange={(open) => !open && setConfirm(null)}
        title="回滚到备份版本？"
        description={
          engine.backup
            ? `将切换到 tela ${engine.backup.version}，当前 tela ${engine.active?.version ?? "—"} 将成为新的备份。`
            : undefined
        }
        confirmLabel="回滚"
        loading={rollback.isPending}
        onConfirm={() => rollback.mutate()}
      />
      <ConfirmDialog
        open={confirm?.kind === "activate"}
        onOpenChange={(open) => !open && setConfirm(null)}
        title={`切换到 tela ${confirm?.version ?? ""}？`}
        description={`当前版本 ${engine.active?.version ?? "—"} 将保留为备份。正在运行的任务不受影响，但请避免在生成过程中切换。`}
        confirmLabel="切换"
        loading={activate.isPending}
        onConfirm={() => confirm?.version && activate.mutate(confirm.version)}
      />
      <ConfirmDialog
        open={confirm?.kind === "remove"}
        onOpenChange={(open) => !open && setConfirm(null)}
        title={`删除 tela ${confirm?.version ?? ""}？`}
        description="该版本的文件将从磁盘移除。仅非活动、非备份版本可删除。"
        confirmLabel="删除"
        tone="danger"
        loading={removeVersion.isPending}
        onConfirm={() => confirm?.version && removeVersion.mutate(confirm.version)}
      />

      <Modal
        open={notesOpen}
        onOpenChange={setNotesOpen}
        title={`tela ${checkResult?.latest ?? ""} 发布说明`}
        description={checkResult?.publishedAt ? `发布于 ${dateTime(checkResult.publishedAt)}` : undefined}
        size="lg"
        footer={
          <>
            {checkResult?.htmlUrl && (
              <Button variant="ghost" onClick={() => void api.openExternal(checkResult.htmlUrl)}>
                在浏览器打开
              </Button>
            )}
            <span className="spacer" />
            <Button variant="secondary" onClick={() => setNotesOpen(false)}>
              关闭
            </Button>
            {checkResult?.updateAvailable && (
              <Button
                variant="primary"
                icon={<ArrowDownToLine size={14} />}
                disabled={gpuBlocked || sm75KernelRequired}
                title={
                  gpuBlocked
                    ? "当前 GPU 不在 tela 支持范围"
                    : sm75KernelRequired
                      ? "sm_75 请导入自编译引擎"
                      : undefined
                }
                onClick={() => {
                  setNotesOpen(false);
                  installRelease.mutate(checkResult.latest);
                }}
              >
                更新到 {checkResult.latest}
              </Button>
            )}
          </>
        }
      >
        {notes ? <Preformatted text={notes} /> : <p className="muted">上游未提供发布说明。</p>}
      </Modal>

      <CapabilitiesDialog open={capsOpen} onOpenChange={setCapsOpen} version={engine.active?.version} />
    </div>
  );
}

function VersionRow({
  item,
  busy,
  installable,
  onActivate,
  onVerify,
  onRemove,
}: {
  item: EngineVersion;
  busy: boolean;
  installable: boolean;
  onActivate: () => void;
  onVerify: () => void;
  onRemove: () => void;
}) {
  return (
    <tr className={clsx(item.slot === "active" && "is-active-row")}>
      <td className="mono">{item.version}</td>
      <td>
        {item.slot === "active" ? (
          <Badge tone="success" dot>
            当前
          </Badge>
        ) : item.slot === "backup" ? (
          <Badge tone="info" dot>
            备份
          </Badge>
        ) : (
          <Badge tone="neutral">已安装</Badge>
        )}
      </td>
      <td>
        <span className="muted">
          {item.source === "bundled"
            ? "内置"
            : item.source === "github"
              ? "在线更新"
              : item.source === "local"
                ? "本地导入"
                : item.source === "linked"
                  ? "外部链接"
                  : item.source}
        </span>
      </td>
      <td className="mono muted">{bytes(item.sizeBytes)}</td>
      <td className="muted">{dateTime(item.installedAt)}</td>
      <td className="align-right">
        <div className="row-actions">
          {item.slot !== "active" && (
            <Tooltip content={installable ? "设为当前版本" : "外部链接模式不可切换"}>
              <Button size="sm" variant="ghost" disabled={!installable || busy} onClick={onActivate}>
                切换
              </Button>
            </Tooltip>
          )}
          <Button size="sm" variant="ghost" onClick={onVerify}>
            校验
          </Button>
          {item.slot === "installed" && (
            <Button size="sm" variant="ghost" icon={<Trash2 size={13} />} onClick={onRemove} aria-label="删除版本">
              删除
            </Button>
          )}
        </div>
      </td>
    </tr>
  );
}

function InstallProgress({
  install,
  engine,
  onCancel,
  cancelling,
}: {
  install: InstallState;
  engine: EngineState;
  onCancel: () => void;
  cancelling: boolean;
}) {
  const phaseIndex = PHASES.findIndex((phase) => phase.key === install.phase);
  const isImport = install.operation === "import";
  const visiblePhases = isImport ? PHASES.filter((phase) => phase.key !== "download") : PHASES;
  const failed = install.state === "failed";
  const succeeded = install.state === "succeeded";
  const cancelled = install.state === "cancelled";
  const canCancel = install.busy && !["activate", "install"].includes(install.phase ?? "");

  return (
    <div className={clsx("install-panel", install.state)}>
      <div className="install-panel-head">
        <div className="install-state-icon">
          {failed ? (
            <TriangleAlert size={18} />
          ) : succeeded ? (
            <BadgeCheck size={18} />
          ) : cancelled ? (
            <X size={18} />
          ) : (
            <Spinner size={16} />
          )}
        </div>
        <div className="install-panel-title">
          <span>{isImport ? "导入引擎" : "更新引擎"}</span>
          <span className="muted small">
            {install.version ? `tela ${install.version}` : ""} {install.message ? `· ${install.message}` : ""}
          </span>
        </div>
        <span className="spacer" />
        {install.pct !== null && install.busy && <span className="mono install-pct">{install.pct.toFixed(1)}%</span>}
        {canCancel && (
          <Button size="sm" variant="ghost" onClick={onCancel} loading={cancelling} disabled={cancelling}>
            取消
          </Button>
        )}
      </div>

      {install.busy && (
        <Progress
          value={install.pct}
          indeterminate={install.pct === null}
          tone={failed ? "danger" : "accent"}
          height={6}
        />
      )}

      <ol className="phase-steps">
        {visiblePhases.map((phase) => {
          const index = PHASES.findIndex((item) => item.key === phase.key);
          const done = succeeded || (phaseIndex >= 0 && index < phaseIndex);
          const active = !succeeded && !failed && phaseIndex === index;
          return (
            <li key={phase.key} className={clsx(done && "is-done", active && "is-active")}>
              <span className="phase-dot">{done ? <Check size={10} /> : active ? <CircleDot size={10} /> : null}</span>
              <span>{phase.label}</span>
            </li>
          );
        })}
      </ol>

      {install.busy && install.phase === "download" && install.receivedBytes !== undefined && (
        <div className="install-stats mono">
          <span>
            {bytes(install.receivedBytes)} / {bytes(install.totalBytes)}
          </span>
          {install.speedBps ? <span>{bytes(install.speedBps)}/s</span> : null}
        </div>
      )}

      {failed && install.error && (
        <div className="install-error">
          <div className="install-error-code mono">{install.error.code}</div>
          <div className="install-error-message">{install.error.message}</div>
          {install.error.detail && <Preformatted text={install.error.detail} className="install-error-detail" />}
          <div className="muted small">当前版本 tela {engine.active?.version ?? "—"} 未受影响。</div>
        </div>
      )}
      {cancelled && <div className="muted small">已取消。临时目录已被清理，当前版本保持可用。</div>}
      {succeeded && (
        <div className="install-success">
          <Check size={14} />
          已切换到 tela {install.version ?? engine.active?.version}；上一版本已保留为备份。
        </div>
      )}
    </div>
  );
}

function CapabilitiesDialog({
  open,
  onOpenChange,
  version,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  version?: string;
}) {
  const [search, setSearch] = useState("");
  const query = useQuery({
    queryKey: ["capabilities", version],
    queryFn: () => api.capabilities(version),
    enabled: open && Boolean(version),
    staleTime: 60_000,
  });
  const flags = query.data?.capabilities.flags ?? [];
  const filtered = useMemo(
    () => (search.trim() ? flags.filter((flag) => flag.includes(search.trim().toLowerCase())) : flags),
    [flags, search],
  );

  return (
    <Modal
      open={open}
      onOpenChange={onOpenChange}
      title={`引擎能力 · tela ${version ?? ""}`}
      description="来自 --help 的 flag 探测结果，用于界面门控"
      size="lg"
      footer={
        <>
          <span className="muted small">{flags.length} 个 flag</span>
          <span className="spacer" />
          <Button variant="secondary" onClick={() => onOpenChange(false)}>
            关闭
          </Button>
        </>
      }
    >
      {query.isLoading ? (
        <div className="check-skeleton">
          <Spinner /> 正在读取 --help…
        </div>
      ) : query.error ? (
        <InlineAlert tone="danger" title="无法读取能力">
          {query.error instanceof ApiError ? query.error.message : String(query.error)}
        </InlineAlert>
      ) : (
        <>
          <div className="row gap-2 wrap">
            {(query.data?.capabilities.subcommands ?? []).map((command) => (
              <Badge key={command} tone="accent">
                {command}
              </Badge>
            ))}
            <span className="muted small">ABI {query.data?.capabilities.abi ?? "—"}</span>
            <span className="muted small">探测于 {relativeTime(query.data?.capabilities.probedAt)}</span>
          </div>
          <Input
            placeholder="筛选 flag，例如 lora / quant / spark"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            className="mono"
          />
          <div className="flag-grid">
            {filtered.map((flag) => (
              <code key={flag} className="flag-chip">
                {flag}
              </code>
            ))}
            {filtered.length === 0 && <span className="muted">没有匹配的 flag。</span>}
          </div>
        </>
      )}
    </Modal>
  );
}
