import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import {
  ChevronDown,
  ChevronRight,
  Cpu,
  Dices,
  Gauge,
  HardDrive,
  Layers,
  Plus,
  RotateCcw,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  TriangleAlert,
  Zap,
} from "lucide-react";
import { useMemo, useState } from "react";
import { api, ApiError } from "../../lib/api";
import { compareVersion } from "../../lib/format";
import { roleOptions, withCurrent } from "../../lib/modelOptions";
import type { ModelEntry, Spec } from "../../lib/types";
import {
  ASPECTS,
  DURATION_MAX,
  DURATION_MIN,
  MEGAPIXEL_PRESETS,
  aspectLabel,
  dimensionsFor,
  durationBoundsFor,
  durationFromFrames,
  formatFrames,
  framesForDuration,
  isFrameGridValid,
} from "../../lib/spec";
import { useWorkbench } from "../../stores/workbench";
import { toast } from "../../stores/toasts";
import { ModelPickerButton } from "../models/ModelPickerButton";
import { ModelPickerDialog } from "../models/ModelPickerDialog";
import { PathPicker } from "../PathPicker";
import { Badge, Button, IconButton, Input, Select, Switch, Tooltip } from "../ui";

const QUANT_PARTS = ["dit", "attn", "attn-dense", "attn-sparse", "vae-video-enc", "vae-video-dec", "text"] as const;
// Each part takes a different value set; offering "w4a4" for a VAE (or "fp16"
// for the DiT) only produces an engine-side argument error.
const QUANT_OPTIONS: Record<(typeof QUANT_PARTS)[number], string[]> = {
  dit: ["", "int8", "w4a8", "w4a4", "nvfp4", "nvfp4a8", "bf16"],
  attn: ["", "fp8", "fp4", "int8"],
  "attn-dense": ["", "f16", "fp8", "fp4", "int8"],
  "attn-sparse": ["", "fp8", "fp4", "int8"],
  "vae-video-enc": ["", "int8", "fp16"],
  "vae-video-dec": ["", "int8", "int8:bf16", "int4", "fp16"],
  // `int4` is deliberately absent: 0.5.22 routes it to the prebuilt W4A8
  // checkpoint, so the explicit names are the only honest choices.
  text: ["", "auto", "int8", "w4a8", "w4a16", "nvfp4", "nvfp4a8", "bf16"],
};
// `text=w4a16` is new in 0.5.22; older engines reject it as an unknown type.
const W4A16_MIN_ENGINE = "0.5.22";
// Unpruned Comfy-Org H3 checkpoints need 0.5.21's load-time AdaLN projection.
const UNPRUNED_MIN_ENGINE = "0.5.21";
// Checkpoint family -> the `quant.dit` the engine expects. Presets hardcode
// w4a8 for the INT4 pack, so picking an INT8/BF16 file must realign it.
const DIT_FOR_PRECISION: Record<string, string> = {
  int4: "w4a8",
  w4a8: "w4a8",
  w4a4: "w4a4",
  int8: "int8",
  bf16: "bf16",
  nvfp4: "nvfp4",
  nvfp4a8: "nvfp4a8",
};
// `--latent-upscaler` is accepted from 0.5.20 but deliberately absent from
// `tela render --help`, so the flag set cannot be used as the capability gate.
const LATENT_MIN_ENGINE = "0.5.20";
const LATENT_SCALES = [2, 3, 4] as const;
const LATENT_WEIGHTS_URL =
  "https://huggingface.co/LBH-123-AI/Minimax_h3_latent_Upscaler/tree/main/minimax_h3_latent_upscaler_3d_conv_v1";
const LATENT_BLOCKED_MODES = new Set([
  "dub",
  "refmod",
  "quantize",
  "replay",
  "storyboard",
  "long-video",
]);
type LatentUpscale = NonNullable<Spec["latentUpscale"]>;
const EMPTY_LATENT: LatentUpscale = {
  enabled: false,
  model: "",
  stage1Steps: 0,
  scale: 2,
  targetWidth: 0,
  targetHeight: 0,
  splitSigma: null,
};
// Full 0.5.22 enum. Older rollback engines advertise fewer values, so the
// Select narrows to `caps.samplers` once the capability probe answers.
const SAMPLERS = [
  "lcm",
  "euler",
  "piflow",
  "res_multistep",
  "res_2s",
  "er_sde",
  "euler_ancestral",
  "dpmpp_2m",
  "dpmpp_2m_sde",
  "dpmpp_3m_sde",
];
const PIX_FMTS = ["yuv420p", "yuv444p", "rgb24"];
const AUDIO_MODES = [
  { value: "forced", label: "沿用 guide 音轨（forced）" },
  { value: "generate", label: "生成语音（generate）" },
  { value: "none", label: "无音频（none）" },
  { value: "file", label: "外部音频文件（file）" },
];
const VRAM_BUDGETS = ["auto", "6gb", "8gb", "12gb", "16gb", "24gb"];

function num(value: string, fallback: number): number {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

export function ParamsPanel({
  spec,
  onChange,
  recommended,
  onRestoreRecommended,
}: {
  spec: Spec;
  onChange: (spec: Spec) => void;
  recommended: Spec | null;
  onRestoreRecommended: () => void;
}) {
  const modelsQuery = useQuery({ queryKey: ["models"], queryFn: api.models, staleTime: 10_000 });
  const refmodsQuery = useQuery({ queryKey: ["refmods"], queryFn: api.refmods, staleTime: 5_000 });
  // Precision choices follow the active engine: `text=w4a16` only exists from
  // 0.5.22, and picking it on an older build fails at argument parsing.
  const capabilitiesQuery = useQuery({
    queryKey: ["capabilities", "active"],
    queryFn: () => api.capabilities(),
    staleTime: 60_000,
  });
  const caps = capabilitiesQuery.data?.capabilities;
  const isIdeogram = spec.mode === "ideogram";
  // Prefer the engine's own enum: a rolled-back 0.5.18 build rejects
  // `res_2s` / `dpmpp_*` at argument parsing.
  const samplerOptions = isIdeogram
    ? ["euler"]
    : caps?.samplers?.length
      ? caps.samplers
      : SAMPLERS;
  // Prefer the probed help text: a build can report 0.5.22 without listing
  // `text=w4a16` (custom/forked build), and older caches have no field yet.
  const supportsW4a16 = caps?.textQuant
    ? caps.textQuant.includes("w4a16")
    : compareVersion(caps?.version, W4A16_MIN_ENGINE) >= 0;
  const supportsUnpruned =
    !caps ||
    caps.unprunedCheckpoints === true ||
    (caps.unprunedCheckpoints === undefined &&
      compareVersion(caps.version, UNPRUNED_MIN_ENGINE) >= 0);
  // Unknown capabilities (still loading) show the controls; once the probe
  // lands, an older engine hides the ones it would reject.
  const supportsGuidance = !caps || (caps.flags ?? []).includes("--guidance");
  const supportsSlg = !caps || (caps.flags ?? []).includes("--slg");
  const supportsDials = !caps || (caps.flags ?? []).includes("--dial");
  // `--text-encoder` lets the user pick an encoder explicitly (including one
  // from a read-only ComfyUI root) instead of relying on auto-discovery.
  const supportsTextEncoder = !caps || (caps.flags ?? []).includes("--text-encoder");
  const supportsExtend = !caps || (caps.flags ?? []).includes("--extend");
  const supportsLatent =
    !caps ||
    caps.latentUpscaler === true ||
    (caps.latentUpscaler === undefined &&
      compareVersion(caps.version, LATENT_MIN_ENGINE) >= 0);
  const latentModeOk =
    !LATENT_BLOCKED_MODES.has(spec.mode) && !spec.mode.startsWith("image") && !isIdeogram;
  const dialOptions = modelsQuery.data?.models.dials ?? [];
  // "加速与显存" starts expanded: it holds the knobs users reach for first
  // (vram-budget, cuda-graph, ref-cache) plus audio and long-video window
  // settings. "专家模式" stays collapsed — it is raw key=value overrides.
  const [showAccel, setShowAccel] = useState(true);
  const [showExpert, setShowExpert] = useState(false);
  // One picker dialog serves every LoRA row (index) and the "add" action (null).
  const [checkpointOpen, setCheckpointOpen] = useState(false);
  const [loraPicker, setLoraPicker] = useState<{ index: number | null } | null>(null);

  const catalog = modelsQuery.data?.models;
  const diffusion = catalog?.roles.diffusion ?? [];
  const loras = catalog?.roles.lora ?? [];
  const vaes = catalog?.roles.vae ?? [];

  const frames = spec.output.frames;
  const framesValid = isFrameGridValid(frames);

  // -- output geometry -------------------------------------------------
  const isImageMode = spec.mode.startsWith("image") || isIdeogram;
  const aspect = spec.output.aspect ?? null;
  const megapixels = Number.isFinite(spec.output.megapixels) ? (spec.output.megapixels as number) : null;
  // The backend owns width/height; when a draft predates the aspect control we
  // fall back to a local preview so the read-only pair is still meaningful.
  const previewGeometry =
    aspect && megapixels ? dimensionsFor(aspect, megapixels) : null;
  const actualSize =
    spec.output.width && spec.output.height
      ? { width: spec.output.width, height: spec.output.height }
      : previewGeometry;
  const width = actualSize?.width;
  const height = actualSize?.height;
  const latent = spec.latentUpscale ?? EMPTY_LATENT;
  const latentStage2 = (spec.sampling.steps || 0) - latent.stage1Steps;
  const latentTarget =
    latent.targetWidth > 0 && latent.targetHeight > 0
      ? { width: latent.targetWidth, height: latent.targetHeight }
      : width && height
        ? {
            width: Math.max(32, Math.round((width * latent.scale) / 32) * 32),
            height: Math.max(32, Math.round((height * latent.scale) / 32) * 32),
          }
        : null;

  const mpOptions = useMemo(() => {
    const values: number[] = MEGAPIXEL_PRESETS.filter((value) => !isIdeogram || value <= 16);
    if (megapixels !== null && !values.includes(megapixels)) values.push(megapixels);
    return values.sort((a, b) => a - b);
  }, [isIdeogram, megapixels]);

  const durationOptions = useMemo(
    () => Array.from({ length: DURATION_MAX - DURATION_MIN + 1 }, (_, index) => DURATION_MIN + index),
    [],
  );
  // 长视频 accepts a typed clip length; every other mode keeps the short preset
  // list. Both bounds and the frame derivation come from one place so the value
  // shown here matches what the backend clamps to.
  const durationBounds = durationBoundsFor(spec.mode);
  const freeDuration = durationBounds.max > DURATION_MAX;
  // durationS is authoritative when present; older drafts only stored frames.
  const duration =
    spec.output.durationS !== undefined
      ? Math.round(spec.output.durationS)
      : durationFromFrames(frames, durationBounds.max);
  // Free-form entry keeps a local draft so clearing the field mid-typing does not
  // snap back to the last committed value. Committed on blur.
  const [durationDraft, setDurationDraft] = useState<string | null>(null);
  const shownDuration = durationDraft ?? String(duration);

  const setDuration = (seconds: number) => {
    const clamped = Math.min(Math.max(Math.round(seconds), durationBounds.min), durationBounds.max);
    patch((draft) => {
      draft.output.durationS = clamped;
      // The backend derives frames; mirror it so the preview and the queued
      // command agree before the round-trip lands.
      draft.output.frames = framesForDuration(clamped, durationBounds.max);
    });
  };
  const commitDurationDraft = () => {
    const parsed = Number(durationDraft);
    if (durationDraft !== null && Number.isFinite(parsed) && parsed >= durationBounds.min) {
      setDuration(parsed);
    }
    setDurationDraft(null);
  };

  const applyGeometry = (nextAspect: string, nextMegapixels: number | null) => {    if (!nextAspect || nextMegapixels === null) return;
    patch((draft) => {
      draft.output.aspect = nextAspect;
      draft.output.megapixels = nextMegapixels;
      // Drop the legacy expression so the backend derives from aspect+MP.
      delete draft.output.size;
      const dims = dimensionsFor(nextAspect, nextMegapixels);
      if (dims) {
        draft.output.width = dims.width;
        draft.output.height = dims.height;
      }
    });
  };

  const imageRefCount = (spec.refs ?? []).filter((ref) => ref.kind === "image").length;
  const followRefGeometry =
    isIdeogram &&
    spec.ideogram?.followRefSize !== false &&
    imageRefCount > 0;
  const snapbackOn = (spec.ideogram?.snapback ?? "auto") === "on";

  // Every edit must be applied to the *current* spec, not the one captured when
  // this render was created. Two controls changed in the same tick (or one edit
  // while a validation response is being adopted) used to overwrite each other,
  // which is why a control sometimes needed several clicks to stick.
  const patch = (mutate: (draft: Spec) => void) => {
    const base: Spec = useWorkbench.getState().spec ?? spec;
    const next = JSON.parse(JSON.stringify(base)) as Spec;
    mutate(next);
    onChange(next);
  };

  const setModel = (key: keyof Spec["model"], value: unknown) =>
    patch((draft) => {
      (draft.model as unknown as Record<string, unknown>)[key] = value;
    });

  // Selecting a checkpoint also realigns the DiT compute format: mode presets
  // ship `dit=w4a8` for the INT4 pack, which an INT8/BF16 file (the unpruned
  // Comfy-Org set) would otherwise inherit. The user can still edit it after;
  // any remaining mismatch is surfaced by validation.
  const chooseCheckpoint = (value: string) => {
    patch((draft) => {
      draft.model.checkpoint = value;
      if (!value) return;
      const entry = diffusion.find((item) => item.name === value || item.path === value);
      const expected = DIT_FOR_PRECISION[(entry?.precision || "").toLowerCase()];
      if (!expected) return;
      draft.quant = { ...(draft.quant ?? {}), dit: expected };
    });
  };

  const setOutput = (key: keyof Spec["output"], value: unknown) =>
    patch((draft) => {
      (draft.output as unknown as Record<string, unknown>)[key] = value;
    });

  const setSampling = (key: keyof Spec["sampling"], value: unknown) =>
    patch((draft) => {
      (draft.sampling as unknown as Record<string, unknown>)[key] = value;
    });

  const setAccel = (key: string, value: unknown) =>
    patch((draft) => {
      draft.accel = { ...draft.accel, [key]: value };
    });

  const EXTEND_FILTERS = [{ label: "视频 / 音频", pattern: "*.mp4;*.mov;*.mkv;*.webm;*.wav;*.mp3;*.flac" }];

  const chooseExtend = async (index: number) => {
    try {
      const result = await api.pick({ kind: "file", title: "选择续写源", filters: EXTEND_FILTERS });
      const path = result.paths[0];
      if (!path) return;
      patch((draft) => {
        draft.extend = [...(draft.extend ?? [])];
        draft.extend[index] = { ...draft.extend[index], path };
      });
    } catch (err) {
      toast.error("无法选择续写源", err instanceof ApiError ? err.message : String(err));
    }
  };

  const addExtend = async () => {
    try {
      const result = await api.pick({ kind: "file", title: "选择续写源", filters: EXTEND_FILTERS });
      const path = result.paths[0];
      if (!path) return;
      // Seed with the picked path, not an empty row: normalize drops entries
      // without a path, which made the row flash and disappear on first click.
      patch((draft) => {
        draft.extend = [...(draft.extend ?? []), { path }];
      });
    } catch (err) {
      toast.error("无法选择续写源", err instanceof ApiError ? err.message : String(err));
    }
  };

  const setMemory = (key: string, value: unknown) =>
    patch((draft) => {
      draft.memory = { ...draft.memory, [key]: value };
    });

  const setQuant = (part: string, value: string) =>
    patch((draft) => {
      const next = { ...draft.quant };
      if (value) next[part] = value;
      else delete next[part];
      draft.quant = next;
    });

  // The engine resolves a bare name only from the primary root's top-level role
  // directory; everything else is passed as an absolute path. That rule, and
  // the old/missing-value handling, live in `lib/modelOptions.ts` so the
  // workbench, storyboard and native selects cannot drift apart.
  const selectedDiffusion = diffusion.find(
    (item) => item.name === spec.model.checkpoint || item.path === spec.model.checkpoint,
  );
  const selectedUnpruned = selectedDiffusion?.ditLayout === "unpruned";
  const checkpointOptions = useMemo(
    () => roleOptions(catalog, "diffusion", { supportsUnpruned }),
    [catalog, supportsUnpruned],
  );
  const loraOptions = useMemo(() => roleOptions(catalog, "lora"), [catalog]);
  const vaeOptions = useMemo(() => roleOptions(catalog, "vae"), [catalog]);
  const textEncoderOptions = useMemo(() => roleOptions(catalog, "text_encoder"), [catalog]);
  const latentOptions = useMemo(
    () => roleOptions(catalog, "latent_upscaler"),
    [catalog],
  );
  const setLatent = (key: keyof LatentUpscale, value: unknown) =>
    patch((draft) => {
      draft.latentUpscale = {
        ...(draft.latentUpscale ?? EMPTY_LATENT),
        [key]: value,
      } as LatentUpscale;
    });

  const toggleLatent = (enabled: boolean) =>
    patch((draft) => {
      const current = draft.latentUpscale ?? EMPTY_LATENT;
      const steps = Math.max(1, draft.sampling.steps || 1);
      const defaultStage1 = Math.max(1, steps - Math.max(1, Math.round(steps * 0.25)));
      draft.latentUpscale = {
        ...current,
        enabled,
        model: current.model || latentOptions[0]?.value || "",
        stage1Steps:
          current.stage1Steps > 0
            ? current.stage1Steps
            : enabled
              ? defaultStage1
              : 0,
      };
    });
  const refmodOptions = useMemo(
    () =>
      (refmodsQuery.data?.refmods ?? []).map((item) => ({
        value: item.path,
        label: `${item.title || item.name}${item.dtype ? ` · ${item.dtype}` : ""}`,
      })),
    [refmodsQuery.data],
  );
  const showRefmods = spec.mode !== "refmod" && spec.mode !== "quantize" && !isIdeogram;
  const quantParts: readonly string[] = isIdeogram ? ["dit", "text"] : QUANT_PARTS;
  const ideogramQuant: Record<string, readonly string[]> = {
    dit: ["", "int8", "bf16"],
    text: ["", "auto", "int8", "bf16"],
  };

  const loraDialogValue =
    loraPicker?.index == null ? "" : (spec.model.loras[loraPicker.index]?.path ?? "");
  const loraDialogTitle = loraPicker?.index == null ? "添加 LoRA" : "选择 LoRA";

  return (
    <div className="wb-stack">
      <section className="wb-card">
        <header className="wb-card-head">
          <HardDrive size={15} />
          <h3>模型</h3>
          <span className="spacer" />
          <Tooltip content="重新扫描模型根">
            <IconButton label="刷新模型列表" onClick={() => void modelsQuery.refetch()}>
              <RotateCcw size={13} />
            </IconButton>
          </Tooltip>
        </header>
        <div className="wb-card-body">
          <div className="field" data-field="model.checkpoint">
            <span className="field-label">
              checkpoint
              {modelsQuery.data && !modelsQuery.data.models.exists && <Badge tone="warn">模型根不存在</Badge>}
            </span>
            <div className="row gap-1">
              <ModelPickerButton
                role="diffusion"
                options={checkpointOptions}
                value={spec.model.checkpoint}
                onClick={() => setCheckpointOpen(true)}
                placeholder={
                  checkpointOptions.length === 0
                    ? "（diffusion_models 里没有模型）"
                    : "（未选择）"
                }
                disabled={
                  !modelsQuery.isLoading &&
                  checkpointOptions.length === 0 &&
                  !spec.model.checkpoint.trim()
                }
                className="mono"
                ariaLabel="checkpoint"
              />
            </div>
            <span className="field-hint">
              {modelsQuery.data
                ? `diffusion_models · ${diffusion.length} 个 · 根目录 ${modelsQuery.data.models.root}` +
                  (modelsQuery.data.models.roots.length > 1
                    ? `（另含 ${modelsQuery.data.models.roots.length - 1} 个只读目录）`
                    : "")
                : "扫描中…"}
              {selectedUnpruned && (
                <Badge tone={supportsUnpruned ? "neutral" : "warn"}>
                  {supportsUnpruned ? "未剪枝 · 加载时投影 AdaLN" : "未剪枝需 tela 0.5.21+"}
                </Badge>
              )}
            </span>
          </div>
          <ModelPickerDialog
            open={checkpointOpen}
            onOpenChange={setCheckpointOpen}
            role="diffusion"
            title="选择 checkpoint"
            options={checkpointOptions}
            value={spec.model.checkpoint}
            onPick={chooseCheckpoint}
            supportsUnpruned={supportsUnpruned}
            allowClear
            loading={modelsQuery.isLoading}
            error={modelsQuery.isError ? "模型扫描失败，可到设置里确认模型根。" : null}
          />

          {supportsTextEncoder && (
            <label className="field" data-field="model.textEncoder">
              <span className="field-label">text-encoder</span>
              <Select
                className="mono"
                value={spec.model.textEncoder ?? ""}
                onChange={(event) => setModel("textEncoder", event.target.value)}
                aria-label="text-encoder"
              >
                <option value="">自动（引擎默认查找）</option>
                {withCurrent(textEncoderOptions, spec.model.textEncoder ?? "").map((item) => (
                  <option key={item.value} value={item.value}>
                    {item.label}
                  </option>
                ))}
              </Select>
              <span className="field-hint">
                {modelsQuery.data
                  ? `text_encoders · ${textEncoderOptions.length} 个` +
                    (modelsQuery.data.models.roots.length > 1
                      ? `（含 ${modelsQuery.data.models.roots.length - 1} 个只读目录，ComfyUI 可选）`
                      : "")
                  : "扫描中…"}
              </span>
            </label>
          )}

          {!isIdeogram && (
            <div className="form-grid-2">
              <label className="field" data-field="model.preset">
                <span className="field-label">preset</span>
                <Input value={spec.model.preset} onChange={(event) => setModel("preset", event.target.value)} placeholder="（可空）" spellCheck={false} />
              </label>
              <label className="field" data-field="model.imageVae">
                <span className="field-label">image-vae</span>
                <Select
                  className="mono"
                  value={spec.model.imageVae}
                  onChange={(event) => setModel("imageVae", event.target.value)}
                  aria-label="image-vae"
                >
                  <option value="">（未选择）</option>
                  <option value="auto">auto</option>
                  <option value="off">off</option>
                  {withCurrent(vaeOptions, spec.model.imageVae).map((item) => (
                    <option key={item.value} value={item.value}>
                      {item.label}
                    </option>
                  ))}
                </Select>
                <span className="field-hint">vae 目录 · {vaes.length} 个</span>
              </label>
            </div>
          )}

          <div className="field" data-field="model.loras">
            <div className="field-head">
              <span className="field-label">LoRA 与适配器</span>
              <Button
                variant="ghost"
                size="sm"
                icon={<Plus size={13} />}
                onClick={() => setLoraPicker({ index: null })}
                disabled={loraOptions.length === 0}
              >
                添加
              </Button>
            </div>
            {spec.model.loras.length === 0 ? (
              <p className="muted small">
                {loraOptions.length === 0
                  ? "loras 目录里没有可用模型，先在设置里确认模型根。"
                  : `未挂载 LoRA（loras 目录里 ${loras.length} 个）。INT4 / NVFP4 checkpoint 会自动加 :branch。`}
              </p>
            ) : (
              <div className="lora-list">
                {spec.model.loras.map((lora, index) => (
                  <div key={index} className="lora-row" data-field={`model.loras.${index}.path`}>
                    <ModelPickerButton
                      role="lora"
                      options={loraOptions}
                      value={lora.path}
                      onClick={() => setLoraPicker({ index })}
                      placeholder="选择 LoRA"
                      className="mono"
                      ariaLabel={`LoRA ${index + 1} 路径`}
                    />
                    <Input
                      className="input-sm"
                      type="number"
                      step="0.05"
                      value={lora.strength ?? 1}
                      onChange={(event) =>
                        patch((draft) => {
                          draft.model.loras[index].strength = num(event.target.value, 1);
                        })
                      }
                      aria-label={`LoRA ${index + 1} 强度`}
                    />
                    <Select
                      value={lora.mode ?? ""}
                      onChange={(event) =>
                        patch((draft) => {
                          const mode = event.target.value;
                          if (mode) draft.model.loras[index].mode = mode as NonNullable<typeof lora.mode>;
                          else delete draft.model.loras[index].mode;
                        })
                      }
                      aria-label={`LoRA ${index + 1} 模式`}
                    >
                      <option value="">默认</option>
                      <option value="fold">fold</option>
                      <option value="branch">branch</option>
                      <option value="ref">ref</option>
                      <option value="none">none</option>
                    </Select>
                    <IconButton
                      label="移除 LoRA"
                      tone="danger"
                      onClick={() => patch((draft) => void draft.model.loras.splice(index, 1))}
                    >
                      <Trash2 size={13} />
                    </IconButton>
                  </div>
                ))}
              </div>
            )}
            {!isIdeogram && (
              <label className="field mt-2" data-field="model.dwdAdapter">
                <span className="field-label">dwd-adapter</span>
                <Input value={spec.model.dwdAdapter} onChange={(event) => setModel("dwdAdapter", event.target.value)} placeholder="pi-H3 DWD 适配器（可空）" spellCheck={false} />
              </label>
            )}
          </div>
          <ModelPickerDialog
            open={loraPicker !== null}
            onOpenChange={(next) => {
              if (!next) setLoraPicker(null);
            }}
            role="lora"
            title={loraDialogTitle}
            options={loraOptions}
            value={loraDialogValue}
            onPick={(picked) => {
              if (!loraPicker || !picked) return;
              const index = loraPicker.index;
              patch((draft) => {
                if (index === null) {
                  draft.model.loras.push({ path: picked, strength: 1 });
                } else {
                  const row = draft.model.loras[index];
                  if (row) row.path = picked;
                }
              });
            }}
            supportsUnpruned={supportsUnpruned}
            loading={modelsQuery.isLoading}
            error={modelsQuery.isError ? "模型扫描失败，可到设置里确认模型根。" : null}
          />
        </div>
      </section>

      {isIdeogram && (
        <section className="wb-card" data-field="ideogram">
          <header className="wb-card-head">
            <Sparkles size={15} />
            <h3>Ideogram</h3>
          </header>
          <div className="wb-card-body">
            <div className="form-grid-2">
              <label className="field" data-field="ideogram.snapback">
                <span className="field-label">snapback</span>
                <Select
                  value={spec.ideogram?.snapback ?? "auto"}
                  onChange={(event) =>
                    patch((draft) => {
                      const next = event.target.value as "auto" | "on" | "off";
                      draft.ideogram = {
                        snapback: next,
                        followRefSize: next === "on" ? true : (draft.ideogram?.followRefSize ?? true),
                      };
                    })
                  }
                >
                  <option value="auto">auto（0–1 张跟随引擎默认，2–3 张关闭）</option>
                  <option value="on">on（锁背景，改主体）</option>
                  <option value="off">off（整体重绘，多图融合）</option>
                </Select>
                <span className="field-hint">
                  {imageRefCount === 0 && "当前没有参考图：on/off 不生效，建议 auto。"}
                  自动：0/1 张参考不传 --snapback（引擎默认 on）；2–3 张自动传 --snapback off。
                </span>
              </label>
              <div className="field" data-field="ideogram.followRefSize">
                <span className="field-label">跟随参考图尺寸</span>
                <Switch
                  checked={spec.ideogram?.followRefSize !== false}
                  onCheckedChange={(value) =>
                    patch((draft) => {
                      draft.ideogram = {
                        snapback: draft.ideogram?.snapback ?? "auto",
                        followRefSize: value,
                      };
                    })
                  }
                  label="followRefSize"
                  description={
                    imageRefCount === 0
                      ? "0 张参考图时没有可跟随的尺寸。"
                      : snapbackOn
                        ? "snapback on 要求输出尺寸与参考图 1 一致，已强制跟随。"
                        : "有参考图时省略 --width/--height，由引擎按参考图 1 定尺寸。"
                  }
                  disabled={snapbackOn || imageRefCount === 0}
                />
              </div>
            </div>
          </div>
        </section>
      )}

      {showRefmods && (
        <section className="wb-card" data-field="refmods">
          <header className="wb-card-head">
            <Layers size={15} />
            <h3>RefMod</h3>
            <span className="spacer" />
            {spec.refmods.length > 0 && (
              <Button
                variant="ghost"
                size="sm"
                onClick={() =>
                  patch((draft) => {
                    draft.refmods = [];
                  })
                }
              >
                清空
              </Button>
            )}
            <Tooltip
              content={
                refmodOptions.length === 0
                  ? "还没有可用的 RefMod，先到工具页构建一个"
                  : "把预先编码的参考潜变量挂到本次渲染"
              }
            >
              <span>
                <Button
                  variant="ghost"
                  size="sm"
                  icon={<Plus size={13} />}
                  disabled={refmodOptions.length === 0}
                  onClick={() =>
                    patch((draft) => {
                      draft.refmods.push({ ref: refmodOptions[0].value, strength: 1, copies: 1 });
                    })
                  }
                >
                  添加
                </Button>
              </span>
            </Tooltip>
          </header>
          <div className="wb-card-body">
            {spec.refmods.length === 0 ? (
              <p className="muted small">
                未挂载 RefMod。
                {refmodOptions.length === 0
                  ? " 还没有可用的 .safetensors；先到「工具 → RefMod 构建」生成一个。"
                  : ` refmods/ 里已有 ${refmodOptions.length} 个；挂载后按 --refmod <路径>:<strength>:<copies> 提交。`}
              </p>
            ) : (
              <div className="lora-list">
                {spec.refmods.map((item, index) => (
                  <div key={index} className="lora-row" data-field={`refmods.${index}.ref`}>
                    <Select
                      className="mono"
                      value={item.ref}
                      onChange={(event) =>
                        patch((draft) => {
                          draft.refmods[index].ref = event.target.value;
                        })
                      }
                      aria-label={`RefMod ${index + 1} 路径`}
                    >
                      <option value="">（未选择）</option>
                      {withCurrent(refmodOptions, item.ref).map((option) => (
                        <option key={option.value} value={option.value}>
                          {option.label}
                        </option>
                      ))}
                    </Select>
                    <Input
                      className="input-sm"
                      type="number"
                      min={0}
                      max={1}
                      step={0.05}
                      value={item.strength ?? 1}
                      onChange={(event) =>
                        patch((draft) => {
                          draft.refmods[index].strength = Math.min(1, Math.max(0, num(event.target.value, 1)));
                        })
                      }
                      aria-label={`RefMod ${index + 1} 强度`}
                      title="strength 0–1"
                    />
                    <Input
                      className="input-sm"
                      type="number"
                      min={1}
                      max={10}
                      step={1}
                      value={item.copies ?? 1}
                      onChange={(event) =>
                        patch((draft) => {
                          draft.refmods[index].copies = Math.min(
                            10,
                            Math.max(1, Math.round(num(event.target.value, 1))),
                          );
                        })
                      }
                      aria-label={`RefMod ${index + 1} 副本数`}
                      title="copies 1–10"
                    />
                    <IconButton
                      label="移除 RefMod"
                      tone="danger"
                      onClick={() => patch((draft) => void draft.refmods.splice(index, 1))}
                    >
                      <Trash2 size={13} />
                    </IconButton>
                  </div>
                ))}
                <p className="muted small">
                  strength 0–1 控制参考强度，copies 1–10 控制重复次数；多个 RefMod 会按顺序叠加。
                </p>
              </div>
            )}
          </div>
        </section>
      )}

      <section className="wb-card">
        <header className="wb-card-head">
          <SlidersHorizontal size={15} />
          <h3>采样</h3>
          <span className="spacer" />
          <Tooltip content={recommended ? "回到该模式的推荐采样参数" : "暂无推荐值"}>
            <span>
              <Button variant="ghost" size="sm" icon={<RotateCcw size={13} />} onClick={onRestoreRecommended} disabled={!recommended}>
                恢复推荐
              </Button>
            </span>
          </Tooltip>
        </header>
        <div className="wb-card-body">
          <div className="form-grid-2">
            <label className="field" data-field="sampling.sampler">
              <span className="field-label">sampler</span>
              <Select value={spec.sampling.sampler} onChange={(event) => setSampling("sampler", event.target.value)}>
                {samplerOptions.includes(spec.sampling.sampler) ? null : <option value={spec.sampling.sampler}>{spec.sampling.sampler}</option>}
                {samplerOptions.map((sampler) => (
                  <option key={sampler} value={sampler}>
                    {sampler}
                  </option>
                ))}
              </Select>
            </label>
            {!isIdeogram && (
              <label className="field" data-field="sampling.shift">
                <span className="field-label">shift（V/A）</span>
                <Input value={spec.sampling.shift} onChange={(event) => setSampling("shift", event.target.value)} placeholder="12/3" spellCheck={false} />
              </label>
            )}
            <label className="field" data-field="sampling.steps">
              <span className="field-label">steps</span>
              <Input
                type="number"
                min={1}
                value={spec.sampling.steps}
                onChange={(event) => setSampling("steps", num(event.target.value, 1))}
              />
            </label>
            <label className="field" data-field="sampling.cfg">
              <span className="field-label">cfg</span>
              <Input
                type="number"
                step="0.1"
                min={0}
                value={spec.sampling.cfg}
                onChange={(event) => setSampling("cfg", num(event.target.value, 1))}
                disabled={isIdeogram}
              />
              {isIdeogram && (
                <span className="field-hint">CFG-free，固定 1.0；负面提示词不生效。</span>
              )}
            </label>
          </div>
          {!isIdeogram && (
            <label className="field" data-field="sampling.knots">
              <span className="field-label">knots</span>
              <Input value={spec.sampling.knots} onChange={(event) => setSampling("knots", event.target.value)} placeholder="（可空）" spellCheck={false} />
            </label>
          )}
        </div>
      </section>

      <section className="wb-card">
        <header className="wb-card-head">
          <Gauge size={15} />
          <h3>输出</h3>
        </header>
        <div className="wb-card-body">
          <div className="form-grid-2">
            {/* Resolution: aspect ratio + megapixel budget, ComfyUI style. */}
            <label className="field" data-field="output.aspect">
              <span className="field-label">宽高比</span>
              <Select
                value={aspect ?? ""}
                onChange={(event) => applyGeometry(event.target.value, megapixels ?? 0.92)}
                aria-label="宽高比"
                disabled={followRefGeometry}
              >
                {!aspect && <option value="">（自定义 size）</option>}
                {ASPECTS.map((item) => (
                  <option key={item} value={item}>
                    {item} · {aspectLabel(item)}
                  </option>
                ))}
              </Select>
              <span className="field-hint">
                {followRefGeometry ? "跟随参考图 1，宽高比不生效。" : "换比例会按当前百万像素重算宽高。"}
              </span>
            </label>
            <label className="field" data-field="output.megapixels">
              <span className="field-label">像素预算</span>
              <Select
                value={megapixels !== null ? String(megapixels) : ""}
                onChange={(event) => applyGeometry(aspect ?? "16:9", Number(event.target.value))}
                aria-label="像素预算"
                disabled={followRefGeometry}
              >
                {megapixels === null && <option value="">（自定义 size）</option>}
                {mpOptions.map((value) => (
                  <option key={value} value={String(value)}>
                    {value} MP
                  </option>
                ))}
              </Select>
              <span className="field-hint">
                {followRefGeometry
                  ? "跟随参考图 1 的尺寸"
                  : actualSize
                    ? `实际 ${actualSize.width}×${actualSize.height} · ${((actualSize.width * actualSize.height) / 1_000_000).toFixed(2)} MP`
                    : "选择比例后计算"}
              </span>
            </label>
          </div>

          {followRefGeometry && (
            <span className="field-hint">跟随参考图 1 的尺寸（由引擎决定，宽高选择已禁用）。</span>
          )}

          <div className="form-grid-2">
            <label className="field" data-field="output.frames">
              <span className="field-label">时长</span>
              {freeDuration ? (
                <div className="row gap-1">
                  <Input
                    type="number"
                    className="input-sm mono"
                    min={durationBounds.min}
                    max={durationBounds.max}
                    step={1}
                    value={shownDuration}
                    placeholder="30"
                    onChange={(event) => setDurationDraft(event.target.value)}
                    onBlur={commitDurationDraft}
                    onKeyDown={(event) => {
                      if (event.key === "Enter") event.currentTarget.blur();
                    }}
                    aria-label="时长（秒）"
                    disabled={isImageMode}
                  />
                  <span className="muted small">秒</span>
                </div>
              ) : (
                <Select
                  value={String(duration)}
                  onChange={(event) => setDuration(num(event.target.value, 3))}
                  aria-label="时长（秒）"
                  disabled={isImageMode}
                >
                  {durationOptions.map((seconds) => (
                    <option key={seconds} value={String(seconds)}>
                      {seconds} 秒 · {framesForDuration(seconds, durationBounds.max)} 帧
                    </option>
                  ))}
                </Select>
              )}
              <span className={clsx("field-hint", !framesValid && "warn-text")}>
                {isImageMode
                  ? "图片模式固定 1 帧"
                  : freeDuration
                    ? `${formatFrames(frames)} · 可输入 ${durationBounds.min}–${durationBounds.max} 秒`
                    : formatFrames(frames)}
              </span>
            </label>
            <div className="field" data-field="output.dimensions">
              <span className="field-label">宽 × 高</span>
              <div className="row gap-1">
                <Input
                  className="input-sm mono"
                  value={width ?? ""}
                  placeholder="—"
                  readOnly
                  aria-label="宽度（只读）"
                  tabIndex={-1}
                />
                <Input
                  className="input-sm mono"
                  value={height ?? ""}
                  placeholder="—"
                  readOnly
                  aria-label="高度（只读）"
                  tabIndex={-1}
                />
              </div>
              <span className="field-hint">
                {followRefGeometry
                  ? "跟随参考图 1 的尺寸（由引擎决定）"
                  : width && height
                    ? `由宽高比与像素预算算出，均为 32 的倍数`
                    : "尚未确定尺寸"}
              </span>
            </div>
          </div>

          <div className="form-grid-2">
            <label className="field" data-field="output.seed">
              <span className="field-label">seed</span>
              <div className="row gap-1">
                <Input
                  type="number"
                  value={spec.output.seed}
                  onChange={(event) => setOutput("seed", num(event.target.value, -1))}
                />
                <Tooltip content="随机 seed">
                  <IconButton
                    label="随机 seed"
                    onClick={() => setOutput("seed", Math.floor(Math.random() * 2_147_483_647))}
                  >
                    <Dices size={14} />
                  </IconButton>
                </Tooltip>
              </div>
              <span className="field-hint">-1 随机；0 仅对静图有意义。</span>
            </label>
            {!isIdeogram && (
              <label className="field" data-field="output.crf">
                <span className="field-label">crf / pix-fmt</span>
                <div className="row gap-1">
                  <Input
                    type="number"
                    min={0}
                    max={51}
                    value={spec.output.crf}
                    onChange={(event) => setOutput("crf", num(event.target.value, 16))}
                  />
                  <Select value={spec.output.pixFmt} onChange={(event) => setOutput("pixFmt", event.target.value)}>
                    {PIX_FMTS.map((fmt) => (
                      <option key={fmt} value={fmt}>
                        {fmt}
                      </option>
                    ))}
                  </Select>
                </div>
              </label>
            )}
            <label className="field" data-field="output.metadata">
              <span className="field-label">渲染元数据</span>
              <Select
                value={spec.output.metadata ?? "embed"}
                onChange={(event) => setOutput("metadata", event.target.value)}
              >
                <option value="embed">写入（支持 1:1 复现）</option>
                <option value="none">不写入（干净输出）</option>
              </Select>
              <span className="field-hint">写入后可在作品库「载入内嵌参数」或「1:1 回放」。</span>
            </label>
          </div>

          <div className="field" data-field="output.dir">
            <span className="field-label">输出目录</span>
            <PathPicker value={spec.output.dir} onChange={(value) => setOutput("dir", value)} hint="留空使用设置里的默认输出目录" />
          </div>
          <label className="field" data-field="output.name">
            <span className="field-label">文件名</span>
            <Input value={spec.output.name} onChange={(event) => setOutput("name", event.target.value)} placeholder="留空自动命名" spellCheck={false} />
          </label>
        </div>
      </section>

      {spec.latentUpscale?.enabled && (!supportsLatent || !latentModeOk) && (
        <section className="wb-card">
          <div className="wb-card-body">
            <div className="asset-empty">
              <TriangleAlert size={16} />
              <span>
                {!supportsLatent
                  ? "当前引擎不支持 --latent-upscaler（需 0.5.20+）。已保留的两段式设置会阻断入队。"
                  : `${spec.mode} 模式不支持两段式潜空间放大。已保留的设置会阻断入队。`}
              </span>
              <Button
                variant="ghost"
                size="sm"
                icon={<Trash2 size={13} />}
                onClick={() =>
                  patch((draft) => {
                    draft.latentUpscale = {
                      ...(draft.latentUpscale ?? EMPTY_LATENT),
                      enabled: false,
                      stage1Steps: 0,
                    };
                  })
                }
              >
                关闭 SelfLift
              </Button>
            </div>
          </div>
        </section>
      )}

      {supportsLatent && latentModeOk && (
        <section className="wb-card">
          <header className="wb-card-head">
            <Layers size={15} />
            <h3>SelfLift 潜空间放大</h3>
            <span className="muted small">两段式 · 省时间不省显存</span>
          </header>
          <div className="wb-card-body">
            <div data-field="latentUpscale.enabled">
              <Switch
                checked={latent.enabled}
                onCheckedChange={toggleLatent}
                label="启用 --latent-upscaler"
                description="首段在 output 尺寸采样，提升 latent 后到目标尺寸收尾。"
              />
            </div>
            {latent.enabled && (
              <>
                <label className="field" data-field="latentUpscale.model">
                  <span className="field-label">潜空间放大模型</span>
                  <Select value={latent.model} onChange={(event) => setLatent("model", event.target.value)}>
                    <option value="">
                      {latentOptions.length === 0
                        ? "（未找到 latent_upscale_models 里的模型）"
                        : "（选择 latent_upscale_models 里的模型）"}
                    </option>
                    {latentOptions.map((item) => (
                      <option key={item.value} value={item.value}>
                        {item.label}
                      </option>
                    ))}
                    {latent.model && !latentOptions.some((item) => item.value === latent.model) && (
                      <option value={latent.model}>{latent.model}（当前）</option>
                    )}
                  </Select>
                </label>
                <span className="field-hint">
                  放在 &lt;模型根&gt;/latent_upscale_models/；
                  <button
                    type="button"
                    className="link-btn"
                    onClick={() => void api.openExternal(LATENT_WEIGHTS_URL)}
                  >
                    下载 BF16 权重（691 MB）
                  </button>
                </span>
                <div className="form-grid-2">
                  <label className="field" data-field="latentUpscale.stage1Steps">
                    <span className="field-label">首段步数（S1）</span>
                    <Input
                      type="number"
                      min={1}
                      max={Math.max(1, spec.sampling.steps - 1)}
                      value={latent.stage1Steps}
                      onChange={(event) => setLatent("stage1Steps", num(event.target.value, 0))}
                    />
                    <span className="field-hint">第二段 = 总步数 − S1 = {latentStage2} 步。</span>
                  </label>
                  <label className="field" data-field="latentUpscale.scale">
                    <span className="field-label">目标倍率</span>
                    <Select value={String(latent.scale)} onChange={(event) => setLatent("scale", Number(event.target.value))}>
                      {LATENT_SCALES.includes(latent.scale as (typeof LATENT_SCALES)[number]) ? null : (
                        <option value={String(latent.scale)}>{latent.scale}×（当前）</option>
                      )}
                      {LATENT_SCALES.map((scale) => (
                        <option key={scale} value={String(scale)}>
                          {scale}×
                        </option>
                      ))}
                    </Select>
                  </label>
                </div>
                <div className="form-grid-2">
                  <label className="field" data-field="latentUpscale.targetWidth">
                    <span className="field-label">目标宽（可空）</span>
                    <Input
                      type="number"
                      min={32}
                      step={32}
                      value={latent.targetWidth || ""}
                      placeholder="自动"
                      onChange={(event) => setLatent("targetWidth", num(event.target.value, 0))}
                    />
                  </label>
                  <label className="field" data-field="latentUpscale.targetHeight">
                    <span className="field-label">目标高（可空）</span>
                    <Input
                      type="number"
                      min={32}
                      step={32}
                      value={latent.targetHeight || ""}
                      placeholder="自动"
                      onChange={(event) => setLatent("targetHeight", num(event.target.value, 0))}
                    />
                  </label>
                </div>
                <span className="field-hint">
                  首段 {width ?? "—"}×{height ?? "—"} → 成片{" "}
                  {latentTarget ? `${latentTarget.width}×${latentTarget.height}` : "—"}；总步数{" "}
                  {spec.sampling.steps}（S1 必须小于总步数）。
                </span>
                {(latent.stage1Steps <= 0 || latentStage2 <= 0) && (
                  <span className="field-hint">
                    {latent.stage1Steps <= 0
                      ? "首段步数必须至少为 1，入队会被规则 33 阻断。"
                      : "当前 S1 不小于总步数，入队会被规则 33 阻断。"}
                  </span>
                )}
                {latent.splitSigma !== null && (
                  <span className="field-hint">
                    已恢复 split={latent.splitSigma}（覆盖引擎默认的分段 sigma）；
                    <button type="button" className="link-btn" onClick={() => setLatent("splitSigma", null)}>
                      清除
                    </button>
                  </span>
                )}
              </>
            )}
          </div>
        </section>
      )}

      <section className="wb-card">
        <header className="wb-card-head">
          <Cpu size={15} />
          <h3>精度</h3>
          <span className="muted small">按需分部件量化</span>
        </header>
        <div className="wb-card-body">
          <div className="quant-grid">
            {quantParts.map((part) => {
              const current = spec.quant[part] ?? "";
              const base =
                isIdeogram && ideogramQuant[part]
                  ? ideogramQuant[part]
                  : QUANT_OPTIONS[part as keyof typeof QUANT_OPTIONS];
              const options = base.filter((value) => value !== "w4a16" || supportsW4a16);
              // Keep a value from an old draft (or an older engine) visible
              // instead of rendering a blank select while still submitting it.
              const values = current && !options.includes(current) ? [...options, current] : options;
              return (
                <label key={part} className="field" data-field={`quant.${part}`}>
                  <span className="field-label mono">{part}</span>
                  <Select value={current} onChange={(event) => setQuant(part, event.target.value)}>
                    {values.map((value) => (
                      <option key={value || "default"} value={value}>
                        {value
                          ? options.includes(value)
                            ? value
                            : `${value}（当前）`
                          : "默认"}
                      </option>
                    ))}
                  </Select>
                </label>
              );
            })}
          </div>
        </div>
      </section>

      <section className="wb-card">
        <header className="wb-card-head">
          <Zap size={15} />
          <h3>加速与显存</h3>
          <span className="spacer" />
          <button type="button" className="wb-collapse" onClick={() => setShowAccel((value) => !value)} aria-expanded={showAccel}>
            {showAccel ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
            {showAccel ? "收起" : "展开"}
          </button>
        </header>
        {showAccel && (
          <div className="wb-card-body">
            <div className="form-grid-2">
              <label className="field" data-field="memory.vramBudget">
                <span className="field-label">vram-budget</span>
                <Select value={String(spec.memory.vramBudget ?? "auto")} onChange={(event) => setMemory("vramBudget", event.target.value)}>
                  {VRAM_BUDGETS.map((budget) => (
                    <option key={budget} value={budget}>
                      {budget}
                    </option>
                  ))}
                </Select>
              </label>
              {!isIdeogram && (
                <>
                  <label className="field" data-field="audio.mode">
                    <span className="field-label">audio</span>
                    <Select
                      value={spec.audio.mode}
                      onChange={(event) =>
                        patch((draft) => {
                          draft.audio.mode = event.target.value as Spec["audio"]["mode"];
                        })
                      }
                    >
                      {AUDIO_MODES.map((item) => (
                        <option key={item.value} value={item.value}>
                          {item.label}
                        </option>
                      ))}
                    </Select>
                  </label>
                  {spec.audio.mode === "file" && (
                    <label className="field" data-field="audio.path">
                      <span className="field-label">外部音频</span>
                      <PathPicker
                        kind="file"
                        value={spec.audio.path}
                        onChange={(value) =>
                          patch((draft) => {
                            draft.audio.path = value;
                          })
                        }
                        filters={[{ label: "音频", pattern: "*.wav;*.mp3;*.flac;*.m4a" }]}
                      />
                    </label>
                  )}
                </>
              )}
            </div>
            {!isIdeogram && (
              <div className="form-grid-2">
                {[
                  ["windowFrames", "window-frames"],
                  ["windowOverlap", "window-overlap"],
                  ["windowBlend", "window-blend"],
                  ["windowRope", "window-rope"],
                ].map(([key, label]) => (
                  <label key={key} className="field" data-field={`memory.${key}`}>
                    <span className="field-label mono">{label}</span>
                    <Input
                      value={String(spec.memory[key] ?? "")}
                      onChange={(event) => setMemory(key, event.target.value || undefined)}
                      placeholder="（可空）"
                      spellCheck={false}
                    />
                  </label>
                ))}
              </div>
            )}
            {!isIdeogram && (
              <div className="form-grid-2">
                {[
                  ["refTokens", "ref-tokens"],
                  ["qkvChunk", "qkv-chunk"],
                  ["refVlmDrop", "ref-vlm-drop"],
                  ["refMask", "ref-mask"],
                ].map(([key, label]) => (
                  <label key={key} className="field" data-field={`accel.${key}`}>
                    <span className="field-label mono">{label}</span>
                    <Input
                      value={String(spec.accel[key] ?? "")}
                      onChange={(event) => setAccel(key, event.target.value || undefined)}
                      placeholder="（可空）"
                      spellCheck={false}
                    />
                  </label>
                ))}
              </div>
            )}
            <Switch
              checked={spec.accel.cudaGraph === true}
              onCheckedChange={(value) => setAccel("cudaGraph", value ? true : undefined)}
              label="CUDA Graph"
              description="固定形状时更快，改尺寸或帧数后首次会重建。"
            />
            {!isIdeogram && (
              <Switch
                checked={spec.accel.refCache === true}
                onCheckedChange={(value) => setAccel("refCache", value ? true : undefined)}
                label="参考缓存（ref-cache）"
                description="多任务复用同一参考编码结果。"
              />
            )}
          </div>
        )}
      </section>

      <section className="wb-card">
        <header className="wb-card-head">
          <span className="wb-collapse-title">专家模式</span>
          <span className="spacer" />
          <button type="button" className="wb-collapse" onClick={() => setShowExpert((value) => !value)} aria-expanded={showExpert}>
            {showExpert ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
            {showExpert ? "收起" : "展开"}
          </button>
        </header>
        {showExpert && (
          <div className="wb-card-body">
            {supportsExtend && !isIdeogram && (
              <div className="field" data-field="extend">
                <span className="field-label">续写（--extend）</span>
                {(spec.extend ?? []).map((item, index) => (
                  <div className="row gap-2 wrap" key={`extend-${index}`}>
                    <Input
                      value={item.path}
                      placeholder="源视频 / 音频路径"
                      onChange={(event) =>
                        patch((draft) => {
                          draft.extend = [...(draft.extend ?? [])];
                          draft.extend[index] = { ...draft.extend[index], path: event.target.value };
                        })
                      }
                      spellCheck={false}
                    />
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => void chooseExtend(index)}
                    >
                      选择
                    </Button>
                    <Input
                      type="number"
                      min={1}
                      placeholder="帧数（可空）"
                      value={item.frames ?? ""}
                      onChange={(event) => {
                        const raw = event.target.value.trim();
                        patch((draft) => {
                          draft.extend = [...(draft.extend ?? [])];
                          draft.extend[index] = { ...draft.extend[index] };
                          if (!raw) delete draft.extend[index].frames;
                          else draft.extend[index].frames = Number(raw);
                        });
                      }}
                    />
                    <Input
                      type="number"
                      min={-1}
                      placeholder="at（0）"
                      value={item.at ?? ""}
                      onChange={(event) => {
                        const raw = event.target.value.trim();
                        patch((draft) => {
                          draft.extend = [...(draft.extend ?? [])];
                          draft.extend[index] = { ...draft.extend[index] };
                          if (!raw) delete draft.extend[index].at;
                          else draft.extend[index].at = Number(raw);
                        });
                      }}
                    />
                    <label className="row gap-1 small" title="不复制源片段音轨">
                      <input
                        type="checkbox"
                        checked={Boolean(item.noAudio)}
                        onChange={(event) =>
                          patch((draft) => {
                            draft.extend = [...(draft.extend ?? [])];
                            draft.extend[index] = {
                              ...draft.extend[index],
                              noAudio: event.target.checked || undefined,
                            };
                          })
                        }
                      />
                      no-audio
                    </label>
                    <label className="row gap-1 small" title="允许任意帧数，跳过锁定边界">
                      <input
                        type="checkbox"
                        checked={Boolean(item.soft)}
                        onChange={(event) =>
                          patch((draft) => {
                            draft.extend = [...(draft.extend ?? [])];
                            draft.extend[index] = {
                              ...draft.extend[index],
                              soft: event.target.checked || undefined,
                            };
                          })
                        }
                      />
                      soft
                    </label>
                    <IconButton
                      label="移除续写源"
                      onClick={() =>
                        patch((draft) => {
                          draft.extend = (draft.extend ?? []).filter((_item, at) => at !== index);
                        })
                      }
                    >
                      <Trash2 size={13} />
                    </IconButton>
                  </div>
                ))}
                <Button
                  size="sm"
                  variant="ghost"
                  icon={<Plus size={12} />}
                  onClick={() => void addExtend()}
                >
                  添加续写源
                </Button>
                <Switch
                  checked={spec.extendFollowSource === true}
                  onCheckedChange={(value) =>
                    patch((draft) => {
                      draft.extendFollowSource = value;
                    })
                  }
                  label="跟随源片段尺寸"
                  description="勾选后不写 --width / --height / --size，让引擎继承源片段。"
                />
              </div>
            )}
            {supportsGuidance && !isIdeogram && (
              <label className="field" data-field="sampling.guidance">
                <span className="field-label">guidance</span>
                <Input
                  value={spec.sampling.guidance ?? ""}
                  onChange={(event) => setSampling("guidance", event.target.value)}
                  placeholder="off / linear / zero-star,tcfg,norm=1.0"
                  spellCheck={false}
                />
                <span className="field-hint">非 off / linear 时要求 cfg &gt; 1.0。</span>
              </label>
            )}
            {supportsSlg && !isIdeogram && (
              <label className="field" data-field="sampling.slg">
                <span className="field-label">slg</span>
                <Input
                  value={spec.sampling.slg ?? ""}
                  onChange={(event) => setSampling("slg", event.target.value)}
                  placeholder="off / 7..9:scale=3.0"
                  spellCheck={false}
                />
                <span className="field-hint">块索引 0..49，可带 scale / range / rescale。</span>
              </label>
            )}
            {supportsDials && !isIdeogram && (
              <div className="field" data-field="dials">
                <span className="field-label">dials（steering vectors）</span>
                <datalist id="dial-options">
                  {dialOptions.map((dial) => (
                    <option key={dial.path} value={dial.name} />
                  ))}
                </datalist>
                {(spec.dials ?? []).map((dial, index) => (
                  <div className="row gap-2" key={`dial-${index}`}>
                    <Input
                      value={dial.ref}
                      list="dial-options"
                      placeholder="name / path"
                      onChange={(event) =>
                        patch((draft) => {
                          draft.dials = [...(draft.dials ?? [])];
                          draft.dials[index] = { ...draft.dials[index], ref: event.target.value };
                        })
                      }
                      spellCheck={false}
                    />
                    <Input
                      type="number"
                      step="0.1"
                      min={0}
                      max={10}
                      value={dial.strength ?? ""}
                      placeholder="1.0"
                      onChange={(event) => {
                        const raw = event.target.value.trim();
                        patch((draft) => {
                          draft.dials = [...(draft.dials ?? [])];
                          draft.dials[index] = { ...draft.dials[index] };
                          if (!raw || !Number.isFinite(Number(raw))) delete draft.dials[index].strength;
                          else draft.dials[index].strength = Number(raw);
                        });
                      }}
                    />
                    <label className="row gap-1 small" title="正交化其他 dial">
                      <input
                        type="checkbox"
                        checked={Boolean(dial.hold)}
                        onChange={(event) =>
                          patch((draft) => {
                            draft.dials = [...(draft.dials ?? [])];
                            draft.dials[index] = { ...draft.dials[index], hold: event.target.checked || undefined };
                          })
                        }
                      />
                      hold
                    </label>
                    <IconButton
                      label="移除 dial"
                      onClick={() =>
                        patch((draft) => {
                          draft.dials = (draft.dials ?? []).filter((_item, at) => at !== index);
                        })
                      }
                    >
                      <Trash2 size={13} />
                    </IconButton>
                  </div>
                ))}
                <Button
                  size="sm"
                  variant="ghost"
                  icon={<Plus size={12} />}
                  onClick={() =>
                    patch((draft) => {
                      draft.dials = [...(draft.dials ?? []), { ref: "" }];
                    })
                  }
                >
                  添加 dial
                </Button>
              </div>
            )}
            <label className="field" data-field="advanced.extraArgs">
              <span className="field-label">附加参数（每行一个）</span>
              <textarea
                className="input textarea mono"
                value={spec.advanced.extraArgs.join("\n")}
                onChange={(event) =>
                  patch((draft) => {
                    draft.advanced.extraArgs = event.target.value
                      .split(/\r?\n/)
                      .map((line) => line.trim())
                      .filter(Boolean);
                  })
                }
                placeholder="--spark on"
                spellCheck={false}
                rows={4}
              />
              <span className="field-hint">原样追加到 argv 末尾；未知 flag 会被校验规则 27 拦下。</span>
            </label>
          </div>
        )}
      </section>
    </div>
  );
}

export function modelName(entry: ModelEntry): string {
  return entry.relPath || entry.name;
}
