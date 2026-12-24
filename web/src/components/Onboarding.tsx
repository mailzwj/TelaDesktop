import { useMutation, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import {
  AudioLines,
  ArrowLeft,
  ArrowRight,
  Check,
  CheckCircle2,
  CircleAlert,
  Cpu,
  Film,
  FolderCog,
  Globe2,
  PackageCheck,
  RefreshCw,
  Rocket,
  ServerCog,
  ShieldCheck,
  Sparkles,
  Waypoints,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { api, ApiError } from "../lib/api";
import { useAccessInfo } from "../lib/access";
import { useDeps } from "../lib/queries";
import type { Bootstrap, DepInfo } from "../lib/types";
import { gb } from "../lib/format";
import { needsSm75Kernel } from "../lib/gpu";
import { toast } from "../stores/toasts";
import { useUiStore } from "../stores/ui";
import { PathPicker } from "./PathPicker";
import { LanAccessCard } from "./LanAccessCard";
import { Badge, Button, InlineAlert, Modal, Spinner, StatusPill } from "./ui";

type WizardStepKey = "hardware" | "deps" | "engine" | "paths" | "access" | "done";

/**
 * Wizard steps.
 *
 * The "access" step is inserted only when the local API is reachable from the
 * LAN (`useAccessInfo().loopback === false`); on a loopback bind the access
 * info is collapsed into one summary row of the "done" step instead.
 */
const BASE_STEPS: { key: WizardStepKey; label: string }[] = [
  { key: "hardware", label: "硬件" },
  { key: "deps", label: "依赖" },
  { key: "engine", label: "引擎" },
  { key: "paths", label: "路径" },
  { key: "done", label: "完成" },
];

const ACCESS_STEP: { key: WizardStepKey; label: string } = { key: "access", label: "访问" };

export function Onboarding({
  open,
  bootstrap,
  onClose,
  onNavigate,
}: {
  open: boolean;
  bootstrap: Bootstrap;
  onClose: () => void;
  onNavigate: (hash: string) => void;
}) {
  const queryClient = useQueryClient();
  const dismissWizard = useUiStore((state) => state.dismissWizard);
  const [stepKey, setStepKey] = useState<WizardStepKey>("hardware");
  const [models, setModels] = useState(bootstrap.settings.settings.paths.models || "");
  const [output, setOutput] = useState(bootstrap.settings.settings.paths.output || "");
  const [verifyResult, setVerifyResult] = useState<null | { ok: boolean; message: string }>(null);

  const hardware = bootstrap.hardware;
  const engine = bootstrap.engine.active;
  const depsQuery = useDeps(open);
  // Same query key as the settings card (`["access"]`): one fetch, one state.
  const access = useAccessInfo(open);
  const lanOpen = access.data ? !access.data.loopback : false;
  const steps = useMemo(() => {
    if (!lanOpen) return BASE_STEPS;
    const doneIndex = BASE_STEPS.findIndex((item) => item.key === "done");
    return [...BASE_STEPS.slice(0, doneIndex), ACCESS_STEP, ...BASE_STEPS.slice(doneIndex)];
  }, [lanOpen]);
  // Access info is async: if the step disappears (LAN -> loopback), fall back to
  // the final step instead of jumping back to the first one.
  const activeKey = steps.some((item) => item.key === stepKey) ? stepKey : "done";
  const current = steps.find((item) => item.key === activeKey) ?? steps[0];
  const stepIndex = steps.indexOf(current);

  // If the "access" step is inserted after the user already reached "done",
  // move them onto it instead of rendering it as an already-finished step.
  const accessStepApplied = useRef(false);
  useEffect(() => {
    if (!lanOpen || accessStepApplied.current) return;
    accessStepApplied.current = true;
    if (stepKey === "done") setStepKey("access");
  }, [lanOpen, stepKey]);

  const verify = useMutation({
    mutationFn: () => api.verify(engine?.version),
    onSuccess: (result) => {
      setVerifyResult({
        ok: result.verify.ok,
        message: result.verify.ok ? `tela ${result.verify.version} · ${result.verify.output}` : "版本号不一致",
      });
      void queryClient.invalidateQueries({ queryKey: ["engine"] });
    },
    onError: (error) => {
      setVerifyResult({ ok: false, message: error instanceof ApiError ? error.message : String(error) });
    },
  });

  const save = useMutation({
    mutationFn: () =>
      api.saveSettings({
        ui: { onboarded: true },
        paths: {
          models: models.trim(),
          output: output.trim(),
        },
      }),
    onSuccess: () => {
      toast.success("设置完成", "可以从总览进入引擎与诊断工具");
      void queryClient.invalidateQueries({ queryKey: ["bootstrap"] });
      void queryClient.invalidateQueries({ queryKey: ["settings"] });
      onClose();
    },
    onError: (error) => toast.error("保存失败", error instanceof ApiError ? error.message : String(error)),
  });

  const skip = () => {
    dismissWizard();
    onClose();
  };

  const stepBody = useMemo(() => {
    switch (current.key) {
      case "hardware":
        return <HardwareStep bootstrap={bootstrap} />;
      case "deps":
        return (
          <DependencyStep
            depsQuery={depsQuery}
            onOpenSettings={() => {
              dismissWizard();
              onClose();
              onNavigate("#/settings/tools");
            }}
          />
        );
      case "engine":
        return (
          <div className="wizard-body">
            <div className="wizard-hero">
              <span className={clsx("wizard-icon", engine ? "is-ok" : "is-warn")}>
                <Waypoints size={22} />
              </span>
              <div>
                <h3>{engine ? `tela ${engine.version} 已就绪` : "尚未安装引擎"}</h3>
                <p className="muted">
                  {engine
                    ? `${engine.abi ? `ABI ${engine.abi} · ` : ""}${engine.path}`
                    : "可以稍后在 设置 → 引擎 中在线安装或导入 Windows 发布包。"}
                </p>
              </div>
            </div>
            {engine ? (
              <>
                <div className="wizard-check-row">
                  <Button
                    variant="secondary"
                    size="sm"
                    icon={verify.isPending ? <Spinner size={13} /> : <ShieldCheck size={14} />}
                    onClick={() => verify.mutate()}
                    loading={verify.isPending}
                  >
                    验证引擎
                  </Button>
                  {verifyResult && (
                    <StatusPill tone={verifyResult.ok ? "ok" : "error"}>
                      {verifyResult.message}
                    </StatusPill>
                  )}
                </div>
                <InlineAlert tone="info">
                  安装包内置构建时的最新稳定版。可在设置中检查更新；更新时旧版本会保留为备份，支持一键回滚。
                </InlineAlert>
              </>
            ) : bootstrap.hardware.readiness.supported ? (
              <InlineAlert tone="warn" title="可以继续完成向导">
                {needsSm75Kernel(bootstrap.hardware.gpu)
                  ? "引擎缺失不影响路径设置与诊断。sm_75 无法一键安装官方包，进入主界面后在 设置 → 引擎 用「导入 zip」加载自编译引擎。"
                  : "引擎缺失不影响路径设置与诊断。进入主界面后可在 设置 → 引擎 安装。"}
              </InlineAlert>
            ) : (
              <InlineAlert tone="danger" title="当前硬件不支持 tela，安装引擎也无法出片">
                {bootstrap.hardware.readiness.reasons[0] || bootstrap.hardware.readiness.detail} 设置 → 引擎 的下载与导入已停用；
                更换到 RTX 20/30/40/50 或 GTX 16 系后可重新安装。
              </InlineAlert>
            )}
          </div>
        );
      case "paths":
        return (
          <div className="wizard-body">
            <div className="wizard-hero">
              <span className="wizard-icon is-ok">
                <FolderCog size={22} />
              </span>
              <div>
                <h3>配置模型与输出目录</h3>
                <p className="muted">模型根是唯一写入目标；输出目录用于存放生成结果（M1 起使用）。</p>
              </div>
            </div>
            <div className="form-stack">
              <label className="field">
                <span className="field-label">模型根目录（TELA_MODELS）</span>
                <PathPicker
                  value={models}
                  onChange={setModels}
                  title="选择模型根目录"
                  placeholder={bootstrap.settings.resolved.models}
                  hint="可留空使用默认 ~/.tela/models"
                />
              </label>
              <label className="field">
                <span className="field-label">输出目录（TELA_OUTPUT_DIR）</span>
                <PathPicker
                  value={output}
                  onChange={setOutput}
                  title="选择输出目录"
                  placeholder={bootstrap.settings.resolved.output}
                  hint="可留空使用默认 ~/tela-output"
                />
              </label>
            </div>
            <InlineAlert tone="info">
              已检测到 ComfyUI 模型目录时，应用会只读复用已有模型；不会修改该目录。
            </InlineAlert>
          </div>
        );
      case "access":
        return (
          <div className="wizard-body">
            <div className="wizard-hero">
              <span className="wizard-icon is-warn">
                <Globe2 size={22} />
              </span>
              <div>
                <h3>局域网访问</h3>
                <p className="muted">
                  本地 API 已绑在内网地址上，局域网里的其他设备可以打开同一套界面。它们第一次打开时
                  要先用带口令的链接打开一次，之后凭 cookie 访问；下面的地址与口令就是给那些设备用的。
                </p>
              </div>
            </div>
            <LanAccessCard />
          </div>
        );
      default:
        return (
          <div className="wizard-body">
            <div className="wizard-complete">
              <span className="wizard-complete-icon">
                <Rocket size={30} />
              </span>
              <h3>准备就绪</h3>
              <p className="muted">生成工作台、任务队列与作品库已可用；下一步可以到「资产」查看模型扫描结果。</p>
            </div>
            <div className="wizard-summary">
              <SummaryRow label="GPU" value={`${hardware.gpu.name || "未检测到"} · ${gb(hardware.gpu.memoryMb)}`} ok={hardware.readiness.supported} />
              <SummaryRow label="引擎" value={engine ? `tela ${engine.version}` : "未安装"} ok={Boolean(engine)} />
              <SummaryRow
                label="llama.cpp"
                value={depsQuery.data?.deps.llama.version || "未安装"}
                ok={depsQuery.data?.deps.llama.state === "ok"}
              />
              <SummaryRow
                label="audio.cpp"
                value={depsQuery.data?.deps.audio.version || "未安装"}
                ok={depsQuery.data?.deps.audio.state === "ok"}
              />
              <SummaryRow
                label="FFmpeg"
                value={depsQuery.data?.deps.ffmpeg.version || "未安装"}
                ok={depsQuery.data?.deps.ffmpeg.state === "ok"}
              />
              <SummaryRow label="模型根" value={models || bootstrap.settings.resolved.models} ok />
              <SummaryRow label="输出目录" value={output || bootstrap.settings.resolved.output} ok />
              <SummaryRow
                label="局域网访问"
                value={
                  access.isError
                    ? "读取失败"
                    : access.data
                      ? access.data.loopback
                        ? "仅本机（局域网里的设备打不开）"
                        : "局域网可访问，需访问口令"
                      : "读取中…"
                }
                ok={
                  access.isError
                    ? false
                    : access.data
                      ? access.data.loopback || !access.data.secretRequired || access.data.secretSet
                      : true
                }
              />
            </div>
            <InlineAlert tone="info">
              进入主界面后建议运行一次“环境体检”，并确认模型文件是否完整。
            </InlineAlert>
          </div>
        );
    }
  }, [access.data, bootstrap, current.key, depsQuery, dismissWizard, engine, hardware, models, onClose, onNavigate, output, verify, verifyResult]);

  return (
    <Modal
      open={open}
      onOpenChange={(next) => {
        if (!next) skip();
      }}
      title={
        <span className="wizard-title">
          <Sparkles size={18} /> 欢迎使用 Tela Desktop
        </span>
      }
      description="按步骤确认硬件、依赖、引擎、路径与访问方式。之后可随时在设置中重新运行。"
      size="lg"
      preventClose
      footer={
        <>
          <Button variant="ghost" onClick={skip}>
            稍后再说
          </Button>
          <span className="spacer" />
          {stepIndex > 0 && (
            <Button variant="secondary" icon={<ArrowLeft size={14} />} onClick={() => setStepKey(steps[stepIndex - 1].key)}>
              上一步
            </Button>
          )}
          {stepIndex < steps.length - 1 ? (
            <Button
              variant="primary"
              trailing={<ArrowRight size={14} />}
              // 访问信息还在取时先别放行，否则「访问」步骤可能被跳过。
              disabled={access.isLoading}
              onClick={() => setStepKey(steps[stepIndex + 1].key)}
            >
              下一步
            </Button>
          ) : (
            <Button variant="primary" icon={<Check size={15} />} onClick={() => save.mutate()} loading={save.isPending}>
              完成设置
            </Button>
          )}
        </>
      }
    >
      <div className="wizard-steps">
        {steps.map((item, index) => (
          <div key={item.key} className={clsx("wizard-step", index === stepIndex && "is-active", index < stepIndex && "is-done")}>
            <span className="wizard-step-dot">{index < stepIndex ? <Check size={11} /> : index + 1}</span>
            <span>{item.label}</span>
            {index < steps.length - 1 && <span className="wizard-step-line" />}
          </div>
        ))}
      </div>
      {stepBody}
    </Modal>
  );
}

function DependencyStep({
  depsQuery,
  onOpenSettings,
}: {
  depsQuery: ReturnType<typeof useDeps>;
  onOpenSettings: () => void;
}) {
  const data = depsQuery.data;
  return (
    <div className="wizard-body">
      <div className="wizard-hero">
        <span className="wizard-icon is-ok">
          <PackageCheck size={22} />
        </span>
        <div>
          <h3>检查运行时依赖</h3>
          <p className="muted">
            llama.cpp 用于本地提示词助手，audio.cpp 用于语音识别与音色克隆，FFmpeg 用于渲染、音频提取与素材探测。已全局安装会直接复用。
          </p>
        </div>
        <span className="spacer" />
        <Button
          variant="ghost"
          size="sm"
          icon={<RefreshCw size={13} />}
          onClick={() => void depsQuery.refetch()}
          loading={depsQuery.isFetching}
        >
          重新检测
        </Button>
      </div>

      {depsQuery.isError && (
        <InlineAlert tone="danger" title="依赖检测失败">
          {depsQuery.error instanceof ApiError ? depsQuery.error.message : String(depsQuery.error)}
        </InlineAlert>
      )}

      <div className="dep-wizard-grid">
        <DependencyRow
          label="llama.cpp"
          required={false}
          icon={<ServerCog size={16} />}
          info={data?.deps.llama}
        />
        <DependencyRow
          label="audio.cpp"
          required={false}
          icon={<AudioLines size={16} />}
          info={data?.deps.audio}
        />
        <DependencyRow
          label="FFmpeg"
          required
          icon={<Film size={16} />}
          info={data?.deps.ffmpeg}
        />
      </div>

      <InlineAlert tone="info" title="未安装也可以先继续">
        依赖缺失不会阻断向导。之后可在「设置 → 依赖」一键安装；FFmpeg 缺失时渲染会失败。
      </InlineAlert>

      <div className="row gap-2">
        <Button variant="secondary" size="sm" onClick={onOpenSettings}>
          前往设置安装
        </Button>
        <span className="muted small">安装到应用目录，不需要改系统 PATH。</span>
      </div>
    </div>
  );
}

function DependencyRow({
  label,
  required,
  icon,
  info,
}: {
  label: string;
  required: boolean;
  icon: ReactNode;
  info?: DepInfo;
}) {
  const tone = !info || info.state === "missing" ? "warn" : info.state === "broken" ? "error" : "ok";
  const text = !info
    ? "检测中…"
    : info.state === "ok"
      ? `${info.version || "已安装"} · ${info.source === "managed" ? "应用安装" : "全局"}`
      : info.state === "broken"
        ? "不可用"
        : "未安装";
  return (
    <div className="dep-wizard-row">
      <span className="dep-wizard-icon">{icon}</span>
      <div className="dep-wizard-text">
        <div className="row gap-2">
          <strong>{label}</strong>
          <Badge tone={required ? "accent" : "neutral"}>{required ? "渲染必需" : "可选"}</Badge>
        </div>
        <span className="muted small mono" title={info?.path}>
          {text}
          {info?.path ? ` · ${info.path}` : ""}
        </span>
      </div>
      <StatusPill tone={tone}>{tone === "ok" ? "就绪" : tone === "error" ? "异常" : "缺失"}</StatusPill>
    </div>
  );
}

function HardwareStep({ bootstrap }: { bootstrap: Bootstrap }) {
  const hardware = bootstrap.hardware;
  const readiness = hardware.readiness;
  return (
    <div className="wizard-body">
      <div className="wizard-hero">
        <span className={clsx("wizard-icon", readiness.supported ? "is-ok" : "is-error")}>
          <Cpu size={22} />
        </span>
        <div>
          <h3>{hardware.gpu.name || "未检测到 NVIDIA GPU"}</h3>
          <p className="muted">
            {hardware.gpu.smArch ? `${hardware.gpu.smArch} · 计算能力 ${hardware.gpu.computeCap} · ` : ""}
            {gb(hardware.gpu.memoryMb)} 显存 · 驱动 {hardware.gpu.driver || "—"}
          </p>
        </div>
        <span className="spacer" />
        <Badge tone={readiness.supported ? "success" : "danger"}>{readiness.level === "ok" ? "就绪" : readiness.level === "warn" ? "受限" : "不支持"}</Badge>
      </div>

      <div className="wizard-facts">
        <div className="wizard-fact">
          <span className="muted small">CUDA 上限</span>
          <strong>{hardware.driverCudaCeiling || "—"}</strong>
        </div>
        <div className="wizard-fact">
          <span className="muted small">主机内存</span>
          <strong>{gb(hardware.host.totalMb)}</strong>
        </div>
        <div className="wizard-fact">
          <span className="muted small">操作系统</span>
          <strong className="small">{hardware.platform.os}</strong>
        </div>
      </div>

      {readiness.supported ? (
        <InlineAlert tone="success" title="硬件满足 tela 要求">
          {readiness.detail}
        </InlineAlert>
      ) : (
        <InlineAlert tone="danger" title={readiness.title}>
          <ul className="plain-list">
            {readiness.reasons.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        </InlineAlert>
      )}

      <div className="wizard-note">
        <PackageCheck size={15} />
        <span>tela 需要 CUDA 12.8+ 驱动与受支持的 GPU（sm_75 / 86 / 89 / 120 / 121；sm_75 含 RTX 20 / GTX 16）。</span>
      </div>

      {readiness.supported && needsSm75Kernel(hardware.gpu) && (
        <InlineAlert tone="warn" title="Turing（sm_75）需要自编译引擎内核">
          tela 引擎虽已支持 sm_75，但官方发布包只带 sm_86 / 89 / 120 内核，直接安装会报
          no kernel image。若使用官方发布包，请用 tela 源码按 -DCMAKE_CUDA_ARCHITECTURES=75
          自行编译引擎，再在「设置 → 引擎」里导入该版本。RTX 20 / GTX 16 同属 sm_75。
        </InlineAlert>
      )}
    </div>
  );
}

function SummaryRow({ label, value, ok }: { label: string; value: string; ok: boolean }) {
  return (
    <div className="wizard-summary-row">
      <span className="wizard-summary-label">{label}</span>
      <span className="wizard-summary-value mono" title={value}>
        {value}
      </span>
      {ok ? <CheckCircle2 size={15} className="ok-text" /> : <CircleAlert size={15} className="warn-text" />}
    </div>
  );
}
