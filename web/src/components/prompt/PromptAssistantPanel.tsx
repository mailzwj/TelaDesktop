import { useMutation } from "@tanstack/react-query";
import {
  ArrowLeft,
  ArrowRight,
  Check,
  Clipboard,
  Copy,
  Download,
  Eye,
  Settings2,
  Sparkles,
  Wand2,
} from "lucide-react";
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError } from "../../lib/api";
import {
  normalizePromptLanguage,
  promptLanguageLabel,
} from "../../lib/promptLanguage";
import { useBootstrap, useLlmStatus } from "../../lib/queries";
import type {
  H3Mode,
  PromptAction,
  PromptAssetBrief,
  PromptLanguage,
  PromptOptimizeResult,
  Spec,
} from "../../lib/types";
import { toast } from "../../stores/toasts";
import { AssetSlots } from "../workbench/AssetSlots";
import { Badge, Button, InlineAlert, Spinner, Tooltip } from "../ui";
import { PromptLanguageSelect } from "./PromptLanguageField";

const TARGETS: H3Mode[] = ["T2VA", "I2VA", "FL2VA", "L2VA", "Ref2VA"];

const TARGET_LABELS: Record<H3Mode, string> = {
  T2VA: "文生视频",
  I2VA: "首帧",
  FL2VA: "首尾帧",
  L2VA: "尾帧",
  Ref2VA: "参考生视频",
};

const FIELD_LABELS: Record<string, string> = {
  integrated_multimodal_description: "integrated_multimodal_description",
  overall_soundscape: "overall_soundscape",
  non_diegetic_music: "non_diegetic_music",
  subject_definitions: "subject_definitions",
  summary: "summary",
  retention_analysis: "retention_analysis",
  detailed_description: "detailed_description",
};

const ACTIONS: { key: PromptAction; label: string }[] = [
  { key: "draft", label: "扩写" },
  { key: "rewrite", label: "改写" },
  { key: "polish", label: "润色" },
  { key: "translate", label: "中译英" },
];

type LabeledAsset = {
  label: string;
  note: string;
  path: string;
  kind: "image" | "video" | "audio";
};

type UnderstandingEntry = {
  text: string;
  cached?: boolean;
  warnings?: string[];
  error?: string;
  pending?: boolean;
};

type Step = 1 | 2 | 3;

const STEPS: { n: Step; title: string; hint: string }[] = [
  { n: 1, title: "素材理解", hint: "可跳过" },
  { n: 2, title: "参数编辑", hint: "描述与参数" },
  { n: 3, title: "生成结果", hint: "检查并应用" },
];

function baseName(path: string): string {
  return path.split(/[\\/]/).pop() || path;
}

function shortName(name: string, max = 30): string {
  if (name.length <= max) return name;
  const dot = name.lastIndexOf(".");
  const ext = dot > 0 && name.length - dot <= 8 ? name.slice(dot) : "";
  const keep = Math.max(10, max - ext.length - 1);
  return `${name.slice(0, keep)}…${ext}`;
}

function targetForSpec(spec: Spec | null): H3Mode {
  if (!spec) return "T2VA";
  const mode = spec.mode || "";
  if (mode.startsWith("ref2va") || mode === "viggle-remake") return "Ref2VA";
  if (mode === "i2v") {
    if (spec.lastFrame && !spec.firstFrame) return "L2VA";
    return "I2VA";
  }
  if (mode === "fl2va-keyframes") {
    if (spec.firstFrame && spec.lastFrame) return "FL2VA";
    if (spec.lastFrame) return "L2VA";
    return "I2VA";
  }
  return "T2VA";
}

function modeForTarget(target: H3Mode): string {
  switch (target) {
    case "Ref2VA":
      return "ref2va-multi";
    case "I2VA":
      return "i2v";
    case "FL2VA":
    case "L2VA":
      return "fl2va-keyframes";
    default:
      return "t2v";
  }
}

function labelsForSpec(spec: Spec | null, target: H3Mode): LabeledAsset[] {
  if (!spec) return [];
  if (target === "Ref2VA") {
    const counts = { image: 0, video: 0, audio: 0 };
    const labels: LabeledAsset[] = [];
    for (const ref of spec.refs || []) {
      const path = ref.path || "";
      if (!path) continue;
      const kind = ref.kind === "video" || ref.kind === "audio" ? ref.kind : "image";
      counts[kind] += 1;
      const prefix = kind === "video" ? "Video" : kind === "audio" ? "Audio" : "Picture";
      labels.push({
        label: `<${prefix} ${counts[kind]}>`,
        note: baseName(path),
        path,
        kind,
      });
    }
    return labels;
  }
  const labels: LabeledAsset[] = [];
  if (spec.firstFrame) {
    labels.push({
      label: `<Picture ${labels.length + 1}>`,
      note: baseName(spec.firstFrame),
      path: spec.firstFrame,
      kind: "image",
    });
  }
  if (spec.lastFrame) {
    labels.push({
      label: `<Picture ${labels.length + 1}>`,
      note: baseName(spec.lastFrame),
      path: spec.lastFrame,
      kind: "image",
    });
  }
  return labels;
}

function assetKey(item: LabeledAsset): string {
  return `${item.label}|${item.path}`;
}

function createLocalSpec(target: H3Mode, text: string, frames: number): Spec {
  return {
    mode: modeForTarget(target),
    output: { frames },
    refs: [],
    firstFrame: "",
    lastFrame: "",
    prompt: { text, negative: "", fileMode: false },
  } as unknown as Spec;
}

export function PromptAssistantPanel({
  spec = null,
  onApply,
  onOpenSettings,
  onBusyChange,
  variant = "page",
}: {
  spec?: Spec | null;
  onApply?: (text: string) => void;
  onOpenSettings: () => void;
  /** Lets a host dialog block close actions while generation is running. */
  onBusyChange?: (busy: boolean) => void;
  variant?: "page" | "dialog";
}) {
  const isDialog = variant === "dialog";
  const statusQuery = useLlmStatus();
  const bootstrapQuery = useBootstrap();
  const initialTarget = targetForSpec(spec);
  const initialText = (spec?.prompt.text || "").trim();
  const initialFrames = spec?.output.frames ?? 121;
  const [target, setTarget] = useState<H3Mode>(initialTarget);
  const [action, setAction] = useState<PromptAction>("draft");
  const [language, setLanguage] = useState<PromptLanguage>(() =>
    normalizePromptLanguage(
      bootstrapQuery.data?.settings.settings.promptAssistant.defaults.language,
    ),
  );
  const [understandingLanguage, setUnderstandingLanguage] = useState<PromptLanguage>(() =>
    normalizePromptLanguage(
      bootstrapQuery.data?.settings.settings.promptAssistant.defaults.language,
    ),
  );
  // Opening the assistant from the workbench carries the current prompt into
  // the short-brief field, so the user can trim it instead of retyping.
  const [brief, setBrief] = useState(initialText);
  const [existing, setExisting] = useState(initialText);
  const [duration, setDuration] = useState(() => Number((initialFrames / 24).toFixed(2)));
  const [shots, setShots] = useState(1);
  const [localSpec, setLocalSpec] = useState<Spec>(() =>
    createLocalSpec(initialTarget, initialText, initialFrames),
  );
  const localSpecRef = useRef(localSpec);
  const [step, setStep] = useState<Step>(1);
  const [result, setResult] = useState<PromptOptimizeResult | null>(null);
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const [understanding, setUnderstanding] = useState<Record<string, UnderstandingEntry>>({});
  const [understandingAll, setUnderstandingAll] = useState(false);
  const [useUnderstanding, setUseUnderstanding] = useState(true);
  const [summaryOpen, setSummaryOpen] = useState(false);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  // The tool page has no workbench spec; keep a local one so the same
  // AssetSlots card (and therefore the same pickers) can be reused.
  useEffect(() => {
    if (spec) return;
    setLocalSpec((current) => {
      const mode = modeForTarget(target);
      let next: Spec = { ...current, mode };
      if (target === "I2VA" || target === "Ref2VA") next = { ...next, lastFrame: "" };
      if (target === "L2VA" || target === "Ref2VA") next = { ...next, firstFrame: "" };
      localSpecRef.current = next;
      return next;
    });
  }, [target, spec]);

  const updateLocalSpec = (next: Spec) => {
    localSpecRef.current = next;
    setLocalSpec(next);
  };

  const activeSpec = spec ?? localSpec;
  const derivedLabels = useMemo(
    () => labelsForSpec(activeSpec, target),
    [activeSpec, target],
  );

  const status = statusQuery.data;
  const unsupported = Boolean(
    spec &&
      ["image-16mp", "image-4-8mp", "ideogram", "long-video", "storyboard", "inpaint", "refmod", "quantize"].includes(
        spec.mode,
      ),
  );
  const providerLabel =
    status?.provider === "local"
      ? `本地 · ${status.local.modelLabel || status.local.state}`
      : status?.provider === "cloud"
        ? `云端 · ${status.cloud.model || "未配置"}`
        : "未启用";

  const buildSpec = (): Spec => {
    if (spec) return spec;
    const current = localSpecRef.current;
    return {
      ...current,
      mode: modeForTarget(target),
      output: { ...current.output, frames: Math.max(1, Math.round(duration * 24)) },
      prompt: {
        ...current.prompt,
        text: existing,
        negative: current.prompt?.negative ?? "",
        fileMode: false,
      },
    } as unknown as Spec;
  };

  const understandingBusy =
    understandingAll ||
    derivedLabels.some((item) => Boolean(understanding[assetKey(item)]?.pending));

  // The workbench renders this panel inside a dialog. Report the busy state so
  // the dialog can hide close affordances instead of letting a stray click
  // abort a generation request mid-flight.
  useEffect(() => {
    onBusyChange?.(pending || understandingBusy);
  }, [pending, understandingBusy, onBusyChange]);

  const readyCount = derivedLabels.filter((item) =>
    (understanding[assetKey(item)]?.text || "").trim(),
  ).length;
  const canUnderstand = Boolean(status?.vision?.ready) && !understandingBusy;
  const step1Ready =
    derivedLabels.length === 0 || readyCount === derivedLabels.length;

  const patchUnderstanding = (key: string, patch: Partial<UnderstandingEntry>) => {
    setUnderstanding((current) => ({
      ...current,
      [key]: { ...(current[key] ?? { text: "" }), ...patch },
    }));
  };

  const understandOne = async (item: LabeledAsset, force = false) => {
    const key = assetKey(item);
    patchUnderstanding(key, { pending: true, error: "" });
    try {
      const data = await api.understandAsset({
        spec: buildSpec(),
        label: item.label,
        // Audio has no automatic analysis; keep a hand-written note instead of
        // replacing it with the metadata-only fallback.
        note: item.kind === "audio" ? understanding[key]?.text || "" : "",
        force,
        outputLanguage: understandingLanguage,
      });
      if (!mountedRef.current) return;
      patchUnderstanding(key, {
        text: data.asset.text,
        cached: data.asset.cached,
        warnings: data.asset.warnings,
        pending: false,
        error: "",
      });
    } catch (err) {
      if (!mountedRef.current) return;
      const message =
        err instanceof ApiError
          ? `${err.message}${err.detail ? ` · ${err.detail}` : ""}`
          : String(err);
      patchUnderstanding(key, { pending: false, error: message });
    }
  };

  const understandAll = async () => {
    const missing = derivedLabels.filter(
      (item) => !(understanding[assetKey(item)]?.text || "").trim(),
    );
    if (missing.length === 0) {
      toast.info("素材理解已就绪", "可对单项点「重新理解」刷新描述。");
      return;
    }
    setUnderstandingAll(true);
    try {
      for (const item of missing) {
        if (!mountedRef.current) break;
        await understandOne(item, false);
      }
    } finally {
      if (mountedRef.current) setUnderstandingAll(false);
    }
  };

  const assetBriefs = useMemo<PromptAssetBrief[]>(() => {
    if (!useUnderstanding || target === "T2VA") return [];
    return derivedLabels.flatMap((item) => {
      const text = (understanding[assetKey(item)]?.text || "").trim();
      return text ? [{ label: item.label, kind: item.kind, name: item.note, text }] : [];
    });
  }, [derivedLabels, understanding, target, useUnderstanding]);

  const optimize = useMutation({
    mutationFn: () =>
      api.optimizePrompt({
        spec: buildSpec(),
        brief,
        action,
        options: {
          durationSeconds: duration,
          shots,
          existingPrompt: action === "draft" ? "" : existing,
          outputLanguage: language,
          target,
          assetBriefs,
        },
      }),
    onMutate: () => {
      setPending(true);
      setError("");
      setResult(null);
    },
    onSuccess: (data) => {
      setResult(data);
      if (isDialog) setStep(3);
    },
    onError: (err) => {
      setError(
        err instanceof ApiError
          ? `${err.message}${err.detail ? ` · ${err.detail}` : ""}`
          : String(err),
      );
    },
    onSettled: () => setPending(false),
  });

  const cancel = async () => {
    try {
      await api.cancelOptimize("");
      toast.info("已请求取消", "当前请求会尽快停止");
    } catch (err) {
      toast.error("无法取消", err instanceof ApiError ? err.message : String(err));
    }
  };

  const copy = async () => {
    if (!result) return;
    try {
      await navigator.clipboard.writeText(result.prompt.text);
      toast.success("已复制提示词");
    } catch {
      toast.error("复制失败", "请手动选择文本复制");
    }
  };

  const download = () => {
    if (!result) return;
    const blob = new Blob([result.prompt.text], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `h3-${result.prompt.h3Mode.toLowerCase()}.txt`;
    link.click();
    URL.revokeObjectURL(url);
  };

  const changeDuration = (value: number) => {
    setDuration(value);
    if (spec) return;
    setLocalSpec((current) => {
      const next = {
        ...current,
        output: { ...current.output, frames: Math.max(1, Math.round(value * 24)) },
      };
      localSpecRef.current = next;
      return next;
    });
  };

  const goStep = (next: Step) => {
    if (next === 3 && !result) return;
    setStep(next);
  };

  const frameSlots: ("firstFrame" | "lastFrame")[] =
    target === "I2VA"
      ? ["firstFrame"]
      : target === "L2VA"
        ? ["lastFrame"]
        : ["firstFrame", "lastFrame"];

  const renderStatus = () => (
    <div className="pa-status">
      <Badge tone={status?.canOptimize ? "success" : "warn"}>{providerLabel}</Badge>
      {status?.provider === "local" && status.local.modelPendingRestart && (
        <>
          <Badge tone="warn">重启后生效</Badge>
          <span className="muted small">
            运行中：{status.local.runningModelLabel || "旧模型"}
          </span>
        </>
      )}
      {status?.reason && <span className="muted small">{status.reason}</span>}
      <span className="spacer" />
      <Button variant="ghost" size="sm" icon={<Settings2 size={13} />} onClick={onOpenSettings}>
        设置
      </Button>
    </div>
  );

  const renderSteps = () => (
    <div className="pa-steps" aria-label="提示词助手步骤">
      {STEPS.map((item, index) => {
        const active = step === item.n;
        const done = step > item.n || (item.n === 3 && Boolean(result));
        const enabled = !pending && (item.n <= 2 || Boolean(result));
        return (
          <Fragment key={item.n}>
            <button
              type="button"
              className={`pa-step${active ? " is-active" : ""}${done && !active ? " is-done" : ""}`}
              onClick={() => enabled && goStep(item.n)}
              disabled={!enabled}
              aria-current={active ? "step" : undefined}
            >
              <span className="pa-step-index">
                {done && !active ? <Check size={12} /> : item.n}
              </span>
              <span className="pa-step-text">
                <strong>{item.title}</strong>
                <span>{item.hint}</span>
              </span>
            </button>
            {index < STEPS.length - 1 && (
              <span className="pa-step-sep" aria-hidden="true">
                ›
              </span>
            )}
          </Fragment>
        );
      })}
    </div>
  );

  const renderParameters = () => (
    <>
      <div className="form-grid-2">
        <label className="field">
          <span className="field-label">目标格式</span>
          <select
            className="input"
            value={target}
            disabled={Boolean(spec) || understandingBusy}
            onChange={(event) => setTarget(event.target.value as H3Mode)}
          >
            {TARGETS.map((item) => (
              <option key={item} value={item}>
                {item} · {TARGET_LABELS[item]}
              </option>
            ))}
          </select>
          {spec && <span className="field-hint">跟随当前工作台模式</span>}
        </label>
        <label className="field">
          <span className="field-label">扩写方式</span>
          <div className="segmented pa-actions">
            {ACTIONS.map((item) => (
              <button
                key={item.key}
                type="button"
                className={action === item.key ? "is-active" : ""}
                onClick={() => setAction(item.key)}
              >
                {item.key === "translate" && language === "zh" ? "英译中" : item.label}
              </button>
            ))}
          </div>
        </label>
      </div>

      <div className="form-grid-2">
        <label className="field">
          <span className="field-label">时长（秒）</span>
          <input
            className="input"
            type="number"
            min={1}
            max={15}
            step={0.1}
            value={duration}
            onChange={(event) => changeDuration(Number(event.target.value) || 5)}
          />
        </label>
        <label className="field">
          <span className="field-label">镜头数</span>
          <input
            className="input"
            type="number"
            min={1}
            max={8}
            value={shots}
            onChange={(event) => setShots(Math.max(1, Number(event.target.value) || 1))}
          />
        </label>
      </div>

    </>
  );

  const renderBrief = () => (
    <>
      <label className="field">
        <span className="field-label">
          {action === "draft" ? "简短描述" : "现有提示词"}
        </span>
        <textarea
          className="input textarea mono"
          rows={variant === "dialog" ? 5 : 8}
          value={action === "draft" ? brief : existing}
          onChange={(event) =>
            action === "draft" ? setBrief(event.target.value) : setExisting(event.target.value)
          }
          placeholder={
            action === "draft"
              ? "一句话描述镜头、主体、动作与声音…"
              : "粘贴已有提示词，按目标格式重写…"
          }
          spellCheck={false}
        />
      </label>
      {action === "draft" && initialText && brief === initialText && (
        <span className="field-hint">
          已带入当前提示词，可以删减成一句简短描述后再生成。
        </span>
      )}
      {target !== "T2VA" && (
        <span className="field-hint">
          {spec
            ? "参考素材取自工作台素材槽；素材理解会作为 subject_definitions / 首尾帧描述的输入。"
            : "参考素材在上方；素材理解会作为 subject_definitions / 首尾帧描述的输入。"}
        </span>
      )}
    </>
  );

  const renderUnderstandingHeader = () => {
    if (derivedLabels.length === 0) return null;
    return (
      <>
        <span className="muted small">
          {readyCount}/{derivedLabels.length}
        </span>
        <span className="spacer" />
        <label className="row gap-1 small">
          <input
            type="checkbox"
            checked={useUnderstanding}
            onChange={(event) => setUseUnderstanding(event.target.checked)}
          />
          生成时使用
        </label>
        <PromptLanguageSelect
          value={understandingLanguage}
          onChange={setUnderstandingLanguage}
          disabled={understandingBusy}
          label="素材理解输出语言"
          title="素材理解的输出语言；切换后需重新理解已有素材"
        />
        <Button
          variant="secondary"
          size="sm"
          icon={understandingAll ? <Spinner size={13} /> : <Sparkles size={13} />}
          onClick={() => void understandAll()}
          disabled={!canUnderstand}
          loading={understandingAll}
        >
          理解全部素材
        </Button>
      </>
    );
  };

  const renderUnderstandingBody = () => {
    if (derivedLabels.length === 0) {
      return (
        <p className="muted small">
          当前草稿没有参考素材，可直接进入下一步。
        </p>
      );
    }
    return (
      <>
        {!status?.vision?.ready && (
          <InlineAlert tone="warn" title="素材理解不可用">
            {status?.vision?.reason || "请先在设置中配置视觉模型或加载 mmproj。"}
          </InlineAlert>
        )}
        <div className="pa-asset-list">
          {derivedLabels.map((item) => {
            const key = assetKey(item);
            const entry = understanding[key] ?? { text: "" };
            return (
              <div className="pa-asset-row" key={key}>
                <div className="pa-asset-head">
                  <code className="mono">{item.label}</code>
                  <Badge tone="neutral">{item.kind}</Badge>
                  <span className="truncate small muted" title={item.note}>
                    {shortName(item.note)}
                  </span>
                  <span className="spacer" />
                  {entry.pending ? (
                    <Spinner size={12} />
                  ) : entry.text.trim() ? (
                    <Badge tone="success">{entry.cached ? "缓存" : "已就绪"}</Badge>
                  ) : (
                    <Badge tone="neutral">未理解</Badge>
                  )}
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => void understandOne(item, Boolean(entry.text.trim()))}
                    disabled={!canUnderstand || entry.pending}
                    loading={entry.pending}
                  >
                    {entry.text.trim() ? "重新理解" : "理解"}
                  </Button>
                </div>
                <textarea
                  className="input textarea mono pa-asset-text"
                  rows={3}
                  value={entry.text}
                  placeholder={
                    item.kind === "audio"
                      ? "音频无法自动理解内容；请手写音色、台词、节奏或用途。"
                      : "点击「理解」自动生成，或直接手写这张图 / 视频里的事实。"
                  }
                  onChange={(event) =>
                    patchUnderstanding(key, {
                      text: event.target.value,
                      error: "",
                      cached: false,
                    })
                  }
                  spellCheck={false}
                />
                {entry.error && <span className="warn-text small">{entry.error}</span>}
                {entry.warnings && entry.warnings.length > 0 && (
                  <span className="muted small">{entry.warnings.join(" · ")}</span>
                )}
              </div>
            );
          })}
        </div>
      </>
    );
  };

  const renderUnderstandingSummary = () => {
    const total = derivedLabels.length;
    const hasEntries = assetBriefs.length > 0;
    const canExpand = total > 0 || hasEntries;
    return (
      <div className="pa-understanding-summary">
        <div className="pa-summary-head">
          <span className="field-label">素材理解内容</span>
          <span className="muted small">
            {useUnderstanding
              ? `${assetBriefs.length}/${total} 条将参与生成`
              : "已关闭"}
          </span>
          <span className="spacer" />
          {total > 0 && (
            <Button variant="ghost" size="sm" onClick={() => goStep(1)}>
              返回修改
            </Button>
          )}
          {canExpand && (
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setSummaryOpen((open) => !open)}
            >
              {summaryOpen ? "收起" : "展开"}
            </Button>
          )}
        </div>
        {!canExpand && (
          <p className="muted small">
            {target === "T2VA"
              ? "当前目标格式不使用参考素材。"
              : "当前草稿没有参考素材。"}
          </p>
        )}
        {summaryOpen && (
          <>
            {hasEntries ? (
              <div className="pa-summary-list">
                {assetBriefs.map((item) => (
                  <div className="pa-summary-row" key={`${item.label}|${item.name || ""}`}>
                    <div className="pa-summary-label">
                      <code className="mono">{item.label}</code>
                      <span className="truncate muted small" title={item.name || ""}>
                        {shortName(item.name || "")}
                      </span>
                    </div>
                    <p className="small">{item.text}</p>
                  </div>
                ))}
              </div>
            ) : (
              <p className="muted small">
                {!useUnderstanding
                  ? "第一步关闭了「生成时使用」，本次生成不会注入素材理解。"
                  : target === "T2VA"
                    ? "当前目标格式不使用参考素材。"
                    : total === 0
                      ? "当前草稿没有参考素材。"
                      : "还没有可用的素材理解；可返回第一步补充，或直接生成。"}
              </p>
            )}
          </>
        )}
        {!summaryOpen && canExpand && (
          <span className="field-hint">默认折叠，点击「展开」查看将注入的完整素材理解。</span>
        )}
      </div>
    );
  };

  const resultBadge = result ? (
    <Badge tone="success">
      {result.prompt.h3Mode} · {result.prompt.charCount} 字符
    </Badge>
  ) : null;

  const renderResultBody = () => (
    <>
      {error && (
        <InlineAlert tone="danger" title="生成失败">
          {error}
        </InlineAlert>
      )}
      {!result && !error && (
        <p className="muted small">
          生成结果会显示在这里。字段完整度、警告与参考标签都会在应用前标出。
        </p>
      )}
      {result && (
        <>
          <div className="pa-meta muted small">
            <span>{result.meta.model || result.meta.provider}</span>
            <span>{result.meta.elapsedMs} ms</span>
            <span>
              字段 {Object.keys(result.prompt.sections).length}/
              {result.prompt.format === "ref2va" ? 6 : 3}
            </span>
            <span>
              输出语言{" "}
              {promptLanguageLabel(normalizePromptLanguage(result.meta.outputLanguage))}
            </span>
            {typeof result.meta.assetsUsed === "number" && result.meta.assetsUsed > 0 && (
              <span>素材理解 {result.meta.assetsUsed} 条</span>
            )}
            {result.meta.repaired && <Badge tone="warn">已补齐</Badge>}
            {result.meta.assetBriefsTruncated && (
              <Badge tone="warn">素材理解已截断</Badge>
            )}
          </div>
          <div className="pa-sections">
            {Object.entries(result.prompt.sections).map(([field, value]) => (
              <div className="pa-section" key={field}>
                <code className="pa-section-label">{FIELD_LABELS[field] || field}</code>
                <pre className="preformatted small">{value}</pre>
              </div>
            ))}
          </div>
          {result.prompt.missing.length > 0 && (
            <InlineAlert tone="warn" title={`缺少 ${result.prompt.missing.length} 个字段`}>
              {result.prompt.missing.join("、")}
            </InlineAlert>
          )}
          {result.prompt.warnings.length > 0 && (
            <ul className="plain-list small warn-text">
              {result.prompt.warnings.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          )}
          <div className="row gap-2">
            <Tooltip content="复制完整提示词">
              <span>
                <Button variant="secondary" size="sm" icon={<Copy size={13} />} onClick={() => void copy()}>
                  复制
                </Button>
              </span>
            </Tooltip>
            <Button variant="ghost" size="sm" icon={<Download size={13} />} onClick={download}>
              下载 .txt
            </Button>
            <span className="spacer" />
            {onApply && (
              <Button variant="primary" size="sm" onClick={() => onApply(result.prompt.text)}>
                应用
              </Button>
            )}
          </div>
        </>
      )}
    </>
  );

  const renderGenerateButton = () => (
    <Button
      variant="primary"
      icon={pending ? <Spinner size={14} /> : <Sparkles size={14} />}
      onClick={() => optimize.mutate()}
      disabled={pending || !status?.canOptimize || unsupported || understandingBusy}
      loading={pending}
    >
      {pending ? "生成中…" : "生成提示词"}
    </Button>
  );

  const renderGenerateControls = () => (
    <div className="pa-generate-controls">
      <PromptLanguageSelect
        value={language}
        onChange={setLanguage}
        disabled={pending}
        title="提示词输出语言；H3 字段名与参考标签保持英文，台词保留原文"
      />
      {renderGenerateButton()}
    </div>
  );

  if (isDialog) {
    return (
      <div className="prompt-assistant is-dialog">
        {renderStatus()}
        {renderSteps()}

        {step === 1 && (
          <section className="pa-card" aria-label="第一步 素材理解">
            <header className="pa-card-head">
              <Eye size={15} />
              <h3>第 1 步 · 素材理解</h3>
              {renderUnderstandingHeader()}
            </header>
            <div className="pa-card-body">
              <p className="muted small">
                先确认参考素材的事实描述，它会带入第二步作为素材定义与首尾帧描述的输入；没有素材或暂时不想理解可以直接跳过。
              </p>
              {renderUnderstandingBody()}
              <div className="pa-step-actions">
                {derivedLabels.length > 0 && (
                  <Button variant="ghost" onClick={() => setStep(2)}>
                    跳过素材理解
                  </Button>
                )}
                <span className="spacer" />
                {!step1Ready && (
                  <span className="field-hint">
                    还有 {derivedLabels.length - readyCount} 项未理解
                  </span>
                )}
                <Button
                  variant="primary"
                  icon={<ArrowRight size={14} />}
                  onClick={() => setStep(2)}
                  disabled={!step1Ready || understandingBusy}
                >
                  下一步
                </Button>
              </div>
            </div>
          </section>
        )}

        {step === 2 && (
          <section className="pa-card" aria-label="第二步 参数编辑">
            <header className="pa-card-head">
              <Wand2 size={15} />
              <h3>第 2 步 · 参数编辑</h3>
            </header>
            <div className="pa-card-body">
              {renderParameters()}
              {renderUnderstandingSummary()}
              {renderBrief()}
              {error && (
                <InlineAlert tone="danger" title="生成失败">
                  {error}
                </InlineAlert>
              )}
              {understandingBusy && (
                <span className="field-hint">素材理解仍在进行，完成后即可生成。</span>
              )}
              {unsupported && (
                <InlineAlert tone="warn" title="当前模式暂不支持">
                  长视频分窗、故事板逐镜、静图（含 Ideogram 4.6）与局部重绘不在本版范围；
                  Ideogram 4.6 请直接手写英文自然语言提示词；其余模式可在工具中心{" "}
                  <code className="mono">#/tools/prompt</code> 单独生成 H3 提示词后手动拆分。
                </InlineAlert>
              )}
              <div className="pa-step-actions">
                <Button
                  variant="ghost"
                  icon={<ArrowLeft size={14} />}
                  onClick={() => setStep(1)}
                  disabled={pending}
                >
                  上一步
                </Button>
                <span className="spacer" />
                {pending && (
                  <Button variant="secondary" onClick={() => void cancel()}>
                    取消
                  </Button>
                )}
                {!status?.canOptimize && (
                  <Button variant="ghost" size="sm" onClick={onOpenSettings}>
                    去配置
                  </Button>
                )}
                {renderGenerateControls()}
              </div>
            </div>
          </section>
        )}

        {step === 3 && (
          <section className="pa-card" aria-label="第三步 生成结果">
            <header className="pa-card-head">
              <Clipboard size={15} />
              <h3>第 3 步 · 生成结果</h3>
              {resultBadge && (
                <>
                  <span className="spacer" />
                  {resultBadge}
                </>
              )}
            </header>
            <div className="pa-card-body">
              {renderResultBody()}
              <div className="pa-step-actions">
                <Button variant="ghost" icon={<ArrowLeft size={14} />} onClick={() => setStep(2)}>
                  返回修改
                </Button>
              </div>
            </div>
          </section>
        )}
      </div>
    );
  }

  return (
    <div className="prompt-assistant">
      {renderStatus()}

      <div className="pa-grid">
        <section className="pa-card">
          <header className="pa-card-head">
            <Wand2 size={15} />
            <h3>输入</h3>
          </header>
          <div className="pa-card-body">
            {renderParameters()}

            {!spec && target !== "T2VA" && (
              <section className="pa-ref-block" aria-label="参考素材">
                <AssetSlots
                  spec={localSpec}
                  onChange={updateLocalSpec}
                  inputs={target === "Ref2VA" ? ["refs"] : ["frames"]}
                  frames={frameSlots}
                  getLatestSpec={() => localSpecRef.current}
                  variant="block"
                  title="参考素材"
                  modeLabel={target}
                  disabled={understandingBusy}
                  emptyHint={
                    target === "Ref2VA"
                      ? "添加人物、道具或场景参考图；顺序即 <Picture N> / <Video N> / <Audio N> 的编号顺序。"
                      : target === "I2VA"
                        ? "选择首帧图片；它会被当作 <Picture 1> 参考。"
                        : target === "L2VA"
                          ? "选择尾帧图片；它会被当作 <Picture 1> 参考。"
                          : "选择首帧与尾帧图片；它们会作为 <Picture 1> / <Picture 2> 参考。"
                  }
                />
                {derivedLabels.length > 0 && (
                  <div className="pa-ref-understanding">
                    <div className="pa-ref-understanding-head">
                      <Eye size={13} />
                      <span className="field-label">素材理解</span>
                      {renderUnderstandingHeader()}
                    </div>
                    {renderUnderstandingBody()}
                  </div>
                )}
                <span className="field-hint">
                  素材会随提示词一起用于参考描述；不会写入工作台草稿。
                </span>
              </section>
            )}

            {renderBrief()}

            <div className="row gap-2 wrap">
              {renderGenerateControls()}
              {pending && (
                <Button variant="secondary" onClick={() => void cancel()}>
                  取消
                </Button>
              )}
              {!status?.canOptimize && (
                <Button variant="ghost" size="sm" onClick={onOpenSettings}>
                  去配置
                </Button>
              )}
            </div>
            {unsupported && (
              <InlineAlert tone="warn" title="当前模式暂不支持">
                长视频分窗、故事板逐镜、静图（含 Ideogram 4.6）与局部重绘不在本版范围；
                Ideogram 4.6 请直接手写英文自然语言提示词；其余模式可在工具中心{" "}
                <code className="mono">#/tools/prompt</code> 单独生成 H3 提示词后手动拆分。
              </InlineAlert>
            )}
          </div>
        </section>

        <section className="pa-card">
          <header className="pa-card-head">
            <Clipboard size={15} />
            <h3>结果</h3>
            {resultBadge && (
              <>
                <span className="spacer" />
                {resultBadge}
              </>
            )}
          </header>
          <div className="pa-card-body">{renderResultBody()}</div>
        </section>
      </div>
    </div>
  );
}
