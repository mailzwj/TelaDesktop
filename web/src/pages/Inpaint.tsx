import { useMutation, useQuery } from "@tanstack/react-query";
import {
  ArrowLeft,
  ImageIcon,
  LibraryBig,
  ListVideo,
  Paintbrush,
  PenLine,
  Play,
  Plus,
  Trash2,
  TriangleAlert,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "../lib/api";
import { LibraryPickerDialog } from "../components/library/LibraryPickerDialog";
import { PathPicker } from "../components/PathPicker";
import { diffusionOptions, roleOptions } from "../lib/modelOptions";
import { AssetSlots } from "../components/workbench/AssetSlots";
import { CommandPreviewPanel } from "../components/workbench/CommandPreview";
import {
  CommandModal,
  IssueModal,
  IssueSummary,
} from "../components/workbench/IssueList";
import { PromptEditor } from "../components/workbench/PromptEditor";
import { BeforeAfterCompare } from "../components/inpaint/BeforeAfterCompare";
import { FaceFixPromptDialog } from "../components/inpaint/FaceFixPromptDialog";
import { InpaintCanvas } from "../components/inpaint/InpaintCanvas";
import { MaskControls } from "../components/inpaint/MaskControls";
import { MaskPaintDialog } from "../components/inpaint/MaskPaintDialog";
import {
  Badge,
  Button,
  Card,
  CardBody,
  InlineAlert,
  Input,
  IconButton,
  Modal,
  Select,
  Spinner,
  Switch,
  Tooltip,
  usePageMeta,
} from "../components/ui";
import { imageToLuminancePng, kindFromPath } from "../lib/mask";
import { useCommandPreview, useJob, useModels, useValidation } from "../lib/queries";
import { queueHash } from "../lib/router";
import { applyFix, inpaintOf, specKey } from "../lib/spec";
import { toast } from "../stores/toasts";
import type { AssetProbe, Spec } from "../lib/types";

/** Last path segment for display / job titles; never used as a file API. */
function basename(path: string): string {
  const parts = (path || "").split(/[\\/]/);
  return parts[parts.length - 1] || path;
}

function errorText(error: unknown): string {
  return error instanceof ApiError
    ? [error.message, error.detail].filter(Boolean).join("：")
    : String(error);
}

/** Debounce backend round-trips; keep the last verdict on screen meanwhile. */
const PREVIEW_DEBOUNCE_MS = 300;
/** Matches the workbench draft autosave cadence. */
const AUTOSAVE_DEBOUNCE_MS = 700;

const CANVAS_FILTERS = [
  {
    label: "图片 / 视频",
    pattern: "*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.mp4;*.mov;*.mkv;*.webm",
  },
];
const MASK_FILTERS = [{ label: "遮罩", pattern: "*.png;*.jpg;*.jpeg;*.webp;*.mp4" }];

/**
 * `#/tools/inpaint` — localized inpainting and FaceFix.
 *
 * The canvas decides geometry: selecting an image pins `output.frames = 1` and
 * drops `durationS`; a video keeps its frames — except when switching from an
 * image, where a 1-frame "video" gets the default 73 frames / 3 s restored — and
 * either reuses the picture's audio track (`audio.mode = "file"`) or — when the
 * probe says there is none — disables audio input (`audio.mode = "none"`), which
 * means the output has no audio track either (nothing is generated). The mask is
 * normalized in the browser (luminance grayscale PNG) and saved server-side, so
 * the spec only carries the returned path.
 */
export function InpaintPage({ onNavigate }: { onNavigate: (hash: string) => void }) {
  usePageMeta("局部重绘", "遮罩重绘与 FaceFix");

  const [spec, setSpec] = useState<Spec | null>(null);
  const [initError, setInitError] = useState("");
  const [draftLoaded, setDraftLoaded] = useState(false);
  const [saveState, setSaveState] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [submittedCanvas, setSubmittedCanvas] = useState("");
  const [canvasProbe, setCanvasProbe] = useState<AssetProbe | null>(null);
  const [maskProbe, setMaskProbe] = useState<{ width: number; height: number } | null>(null);
  const [issueOpen, setIssueOpen] = useState(false);
  const [commandOpen, setCommandOpen] = useState(false);
  const [libraryOpen, setLibraryOpen] = useState(false);
  const [libraryMaskOpen, setLibraryMaskOpen] = useState(false);
  const [compareOpen, setCompareOpen] = useState(false);
  const [facefixAiOpen, setFacefixAiOpen] = useState(false);
  const [paintOpen, setPaintOpen] = useState(false);
  const [debounced, setDebounced] = useState<Spec | null>(null);
  /** Ticks the footer elapsed clock while a job is queued / running. */
  const [clock, setClock] = useState(() => Date.now());
  /** Guards the one-shot terminal toast; reset when a new job is submitted. */
  const toastedJob = useRef<string | null>(null);

  const specRef = useRef<Spec | null>(null);
  const baseline = useRef("");
  /** Monotonic autosave order; a slow older write must not win or toast. */
  const saveSeq = useRef(0);
  const mountedRef = useRef(true);
  useEffect(() => {
    specRef.current = spec;
  }, [spec]);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const modelsQuery = useModels();
  const capabilitiesQuery = useQuery({
    queryKey: ["capabilities", "active"],
    queryFn: () => api.capabilities(),
    staleTime: 60_000,
  });
  const caps = capabilitiesQuery.data?.capabilities;
  // No capability data (or an engine that advertises no flags at all) must not
  // disable the page: rule 27 still blocks on submit when the flag is missing.
  const canCanvas = !caps || !caps.flags?.length ? true : caps.flags.includes("--canvas");
  const canFacefix = !caps || !caps.flags?.length ? true : caps.flags.includes("--facefix");

  const validation = useValidation(debounced, { keepPrevious: true });
  const preview = useCommandPreview(debounced, Boolean(debounced), { keepPrevious: true });
  const jobQuery = useJob(activeJobId);

  const liveJob = jobQuery.data;
  const jobActive =
    Boolean(activeJobId) &&
    (!liveJob || liveJob.status === "queued" || liveJob.status === "running");

  // 1 s tick for the footer's mm:ss elapsed clock (queued counts from createdAt,
  // running from startedAt). Stops as soon as the job reaches a terminal state.
  useEffect(() => {
    if (!jobActive) return;
    setClock(Date.now());
    const timer = window.setInterval(() => setClock(Date.now()), 1_000);
    return () => window.clearInterval(timer);
  }, [jobActive]);

  // Toast exactly once per submitted job reaching a terminal status. The ref is
  // keyed by job id so SSE/poll updates cannot repeat the toast.
  useEffect(() => {
    const current = jobQuery.data;
    if (!activeJobId || !current || current.id !== activeJobId) return;
    const terminal =
      current.status === "succeeded" ||
      current.status === "failed" ||
      current.status === "cancelled" ||
      current.status === "interrupted";
    if (!terminal || toastedJob.current === current.id) return;
    toastedJob.current = current.id;
    if (current.status === "succeeded") {
      toast.success("局部重绘完成", "可以打开结果对比查看原画与成品。");
    } else if (current.status === "failed") {
      toast.error("局部重绘失败", current.error?.message || "引擎返回失败，请查看日志。");
    } else if (current.status === "cancelled") {
      toast.info("局部重绘已取消");
    } else {
      toast.warn("局部重绘中断", "任务被中断，可到队列中重试。");
    }
  }, [activeJobId, jobQuery.data]);

  // Load the saved draft, falling back to the mode defaults on a fresh install.
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        let next: Spec;
        try {
          const result = await api.draft("inpaint");
          next = result.draft.spec;
        } catch (error) {
          if (error instanceof ApiError && error.status === 404) {
            const result = await api.defaults("inpaint");
            next = result.spec;
          } else {
            throw error;
          }
        }
        if (cancelled) return;
        const normalized: Spec = {
          ...next,
          // A stale `specs/inpaint.json` may still carry another mode; this page
          // always renders and validates as inpaint.
          mode: "inpaint",
          inpaint: inpaintOf(next),
        };
        setSpec(normalized);
        setDraftLoaded(true);
        const savedInpaint = inpaintOf(normalized);
        const paths = [savedInpaint.canvas, savedInpaint.mask].filter(Boolean);
        if (paths.length === 0) return;
        try {
          const probed = await api.probeAssets(paths);
          if (cancelled) return;
          const canvasAsset = probed.assets.find(
            (asset) => asset.path === savedInpaint.canvas,
          );
          if (canvasAsset) setCanvasProbe(canvasAsset);
          // The saved mask is already a grayscale PNG; probing restores the
          // dimension hint (and the canvas/mask mismatch warning) after reload.
          const maskAsset = probed.assets.find((asset) => asset.path === savedInpaint.mask);
          if (maskAsset?.width && maskAsset.height) {
            setMaskProbe({ width: maskAsset.width, height: maskAsset.height });
          }
        } catch {
          // A missing / unreadable canvas is not fatal: the spec still opens and
          // the validation panel explains what is wrong.
        }
      } catch (error) {
        if (!cancelled) setInitError(errorText(error));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  // Debounced autosave. Skip the load itself so opening the page is not a write.
  useEffect(() => {
    if (!draftLoaded || !spec) return;
    const key = JSON.stringify(spec);
    if (!baseline.current) {
      baseline.current = key;
      setSaveState("saved");
      return;
    }
    if (key === baseline.current) {
      // Back to the last saved content: invalidate any in-flight older write so
      // it cannot claim this state as its own.
      saveSeq.current += 1;
      setSaveState("saved");
      return;
    }
    setSaveState("saving");
    const seq = ++saveSeq.current;
    const timer = window.setTimeout(() => {
      api
        .saveDraft("inpaint", spec, "局部重绘")
        .then(() => {
          // A newer edit superseded this write: its response must not mark the
          // new content as saved, nor touch the badge.
          if (!mountedRef.current || seq !== saveSeq.current) return;
          baseline.current = key;
          setSaveState("saved");
        })
        .catch((error) => {
          if (!mountedRef.current || seq !== saveSeq.current) return;
          setSaveState("error");
          toast.error("草稿保存失败", errorText(error));
        });
    }, AUTOSAVE_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [spec, draftLoaded]);

  // Debounced validation + command preview (same pattern as the dub page).
  useEffect(() => {
    if (!spec) {
      setDebounced(null);
      return;
    }
    const timer = window.setTimeout(() => setDebounced(spec), PREVIEW_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [spec]);

  const submit = useMutation({
    mutationFn: (snapshot: Spec) =>
      api.createJob(snapshot, `局部重绘 · ${basename(inpaintOf(snapshot).canvas)}`),
    onSuccess: (result, snapshot) => {
      // Record the submitted snapshot first: the compare card must show the
      // canvas that was actually rendered, not whatever the spec says later.
      setActiveJobId(result.job.id);
      setSubmittedCanvas(inpaintOf(snapshot).canvas);
      toastedJob.current = null;
      toast.success("局部重绘已入队", "完成后可用结果对比查看原画与成品。");
    },
    onError: (error) => toast.error("无法开始局部重绘", errorText(error)),
  });

  const patch = (fn: (draft: Spec) => void) => {
    setSpec((current) => {
      if (!current) return current;
      const draft = structuredClone(current);
      fn(draft);
      return draft;
    });
  };

  /**
   * `PromptEditor` edits against the workbench store's spec (it is written for
   * `#/generate` and falls back to the prop only when that store is empty), so
   * adopting its whole result would drag the workbench mode/refs onto this
   * page. It only ever writes `prompt`, so merge exactly that.
   */
  const onPromptChange = (next: Spec) => {
    patch((draft) => {
      draft.prompt = next.prompt;
    });
  };

  const applyCanvas = async (path: string) => {
    let probe: AssetProbe | undefined;
    try {
      const probed = await api.probeAssets([path]);
      probe = probed.assets[0];
    } catch (error) {
      toast.error("无法读取画布", errorText(error));
      return;
    }
    if (!probe || (probe.kind !== "image" && probe.kind !== "video")) {
      toast.warn("不支持的文件", probe?.error || "请选择图片或视频作为画布。");
      return;
    }
    const kind = probe.kind;
    const hasAudio = probe.hasAudio === true;
    setCanvasProbe(probe);
    patch((draft) => {
      draft.inpaint = { ...inpaintOf(draft), canvas: path, followCanvas: true };
      if (kind === "image") {
        draft.output.frames = 1;
        delete draft.output.durationS;
        draft.audio = { mode: "none", path: "" };
      } else {
        if (hasAudio) {
          draft.audio = { mode: "file", path };
        } else {
          // A silent picture must not keep "keep original audio": the engine
          // rejects `--audio <silent>`, and omitting it generates a new track.
          draft.audio = { mode: "none", path: "" };
        }
        // Coming from an image canvas the spec is pinned to a single frame;
        // rendering that as a "video" would silently produce one frame. Only
        // fill in the default — never overwrite a real video length.
        if (draft.output.frames <= 1) {
          draft.output.frames = 73;
          draft.output.durationS = 3;
        }
      }
    });
    if (kind === "video" && !hasAudio) {
      toast.warn(
        "该视频没有音轨",
        "已关闭“保留原音轨”；关闭后输出无音轨（不会保留也不会生成）。",
      );
    }
  };

  const pickCanvas = async () => {
    try {
      const result = await api.pick({
        kind: "file",
        title: "选择重绘画布",
        filters: CANVAS_FILTERS,
      });
      const path = result.paths[0];
      if (path) await applyCanvas(path);
    } catch (error) {
      toast.error("无法选择画布", errorText(error));
    }
  };

  const clearCanvas = () => {
    patch((draft) => {
      // Disabling FaceFix here avoids a switch that stays on but is disabled
      // once the canvas (and therefore the mask pairing) is gone.
      draft.inpaint = { ...inpaintOf(draft), canvas: "", facefix: false };
      draft.audio = { mode: "none", path: "" };
    });
    setCanvasProbe(null);
  };

  const applyMask = async (path: string) => {
    const kind = kindFromPath(path);
    if (kind === "video") {
      // Rule 34 only accepts an MP4 mask video; MOV / MKV / WebM would be
      // rejected at submit time, so refuse them before touching the spec.
      const suffix = (path.split(/[?#]/)[0].split(/[\\/]/).pop() ?? "").split(".").pop()?.toLowerCase();
      if (suffix !== "mp4") {
        toast.warn("遮罩视频仅支持 mp4", "MOV / MKV / WebM 遮罩会被校验阻断。");
        return;
      }
      patch((draft) => {
        draft.inpaint = { ...inpaintOf(draft), mask: path };
      });
      setMaskProbe(null);
      toast.success("已使用视频遮罩", basename(path));
      return;
    }
    if (kind !== "image") {
      toast.warn("不支持的遮罩格式", "支持 PNG / JPG / JPEG / WebP / MP4。");
      return;
    }
    try {
      const { png } = await imageToLuminancePng(api.mediaUrl(path));
      const saved = await api.saveInpaintMask(png);
      patch((draft) => {
        draft.inpaint = { ...inpaintOf(draft), mask: saved.path };
      });
      setMaskProbe({ width: saved.width, height: saved.height });
      toast.success(
        "遮罩已转换并保存",
        `${basename(path)} · ${saved.width}×${saved.height}`,
      );
    } catch (error) {
      // Keep the previous mask: a failed conversion must not clear a good one.
      toast.error("无法处理遮罩", errorText(error));
    }
  };

  const pickMask = async () => {
    try {
      const result = await api.pick({
        kind: "file",
        title: "选择遮罩",
        filters: MASK_FILTERS,
      });
      const path = result.paths[0];
      if (path) await applyMask(path);
    } catch (error) {
      toast.error("无法选择遮罩", errorText(error));
    }
  };

  const clearMask = () => {
    patch((draft) => {
      draft.inpaint = { ...inpaintOf(draft), mask: "", facefix: false };
    });
    setMaskProbe(null);
  };

  if (initError) {
    return (
      <div className="page inpaint-page">
        <Card>
          <CardBody>
            <InlineAlert
              tone="danger"
              title="无法打开局部重绘"
              actions={
                <Button variant="secondary" onClick={() => window.location.reload()}>
                  重新加载
                </Button>
              }
            >
              {initError}
            </InlineAlert>
          </CardBody>
        </Card>
      </div>
    );
  }

  if (!spec) {
    return (
      <div className="page page-loading">
        <Spinner />
        <span className="muted">正在准备画布与遮罩…</span>
      </div>
    );
  }

  const np = inpaintOf(spec);
  const canvas = np.canvas;
  const mask = np.mask;
  const options = diffusionOptions(modelsQuery.data?.models);
  const loraOptions = roleOptions(modelsQuery.data?.models, "lora");
  const summary = validation.data?.summary;
  const blocks = summary?.block ?? 0;
  const issues = validation.data?.issues ?? [];
  // The verdict belongs to `debounced`; submitting before it catches up would
  // bypass the newest spec's blocks.
  const stale = !debounced || specKey(debounced) !== specKey(spec) || validation.isPlaceholderData;
  const job = jobQuery.data;
  const artifact =
    job && job.status === "succeeded"
      ? job.artifacts.find((item) => item.kind === "video" || item.kind === "image")
      : undefined;
  // Footer progress: mm:ss from createdAt while queued, from startedAt once
  // running. A job that never reported a step falls back to its pct only.
  const elapsedFrom = job ? (job.status === "queued" ? job.createdAt : job.startedAt ?? job.createdAt) : null;
  const elapsedSeconds = elapsedFrom
    ? Math.max(0, Math.floor((clock - Date.parse(elapsedFrom)) / 1000))
    : 0;
  const elapsedLabel = `${String(Math.floor(elapsedSeconds / 60)).padStart(2, "0")}:${String(
    elapsedSeconds % 60,
  ).padStart(2, "0")}`;
  const progressText =
    job?.progress?.step != null && job.progress.total != null
      ? `step ${job.progress.step}/${job.progress.total}`
      : job?.progress?.pct != null
        ? `${Math.round(job.progress.pct)}%`
        : "";
  const canCompare = Boolean(job && job.status === "succeeded" && artifact && submittedCanvas);
  const canvasKind: "image" | "video" | "" =
    canvasProbe?.kind === "image" || canvasProbe?.kind === "video"
      ? canvasProbe.kind
      : kindFromPath(canvas);
  const maskKind = kindFromPath(mask);
  // Paint-mask v1 is image-canvas only: video canvases must import an MP4 mask
  // (rule 34 pairs video canvases with MP4 masks), and an MP4 mask itself is not
  // editable in the browser. Explain the exact block instead of only disabling.
  const paintBlockReason = !canvas
    ? "先选择图片画布"
    : !canCanvas
      ? "当前引擎不支持 --canvas，请先更新引擎"
      : canvasProbe?.kind === "video"
        ? "视频画布请导入 MP4 遮罩；绘制遮罩目前只支持图片画布"
        : maskKind === "video"
          ? "MP4 遮罩无法编辑，请先清除或换一个图片遮罩"
          : canvasProbe?.kind !== "image"
            ? "画布信息不可用，暂时无法绘制遮罩"
            : undefined;
  const paintDisabled = Boolean(paintBlockReason);
  const sizeMismatch = Boolean(
    canvasProbe?.width &&
      canvasProbe.height &&
      maskProbe &&
      (canvasProbe.width !== maskProbe.width || canvasProbe.height !== maskProbe.height),
  );
  const facefixConflict = Boolean(
    spec.viggle.remake || spec.viggle.pins || spec.firstFrame || spec.lastFrame,
  );
  const facefixBlockReason = !canFacefix
    ? "当前引擎不支持 --facefix，请先更新引擎。"
    : !canvas
      ? "需要先选择画布。"
      : !mask
        ? "需要先选择遮罩。"
        : "";
  const submitDisabled = blocks > 0 || !canvas || !mask || stale || submit.isPending || jobActive;
  const submitReason = jobActive
    ? "当前任务仍在生成，请等待完成"
    : !canvas
      ? "先选择画布"
      : !mask
        ? "先选择遮罩"
        : blocks > 0
          ? `还有 ${blocks} 个阻断项，打开校验详情处理`
          : stale
            ? "正在校验最新改动"
            : "";
  const saveLabel =
    saveState === "saving"
      ? "保存中…"
      : saveState === "error"
        ? "保存失败"
        : saveState === "saved"
          ? "已自动保存"
          : "草稿";
  const saveTone: "success" | "danger" | "neutral" =
    saveState === "error" ? "danger" : saveState === "saved" ? "success" : "neutral";

  return (
    <div className="page inpaint-page">
      <div className="dub-head">
        <div className="dub-head-title">
          <h2>
            <Paintbrush size={18} /> 局部重绘 · FaceFix
          </h2>
          <p className="muted small">
            用遮罩圈出要重绘的区域：白 = 重绘、黑 = 保留；视频画布会逐帧重绘，
            开启 FaceFix 后按所有帧的遮罩并集包围盒裁剪放大再贴回。
          </p>
        </div>
        <div className="dub-head-actions">
          {draftLoaded && <Badge tone={saveTone}>{saveLabel}</Badge>}
          <Button variant="ghost" icon={<ArrowLeft size={14} />} onClick={() => onNavigate("#/tools")}>
            返回工具
          </Button>
          <Button
            variant="secondary"
            icon={<ListVideo size={14} />}
            onClick={() => onNavigate(queueHash())}
          >
            打开队列
          </Button>
          <Tooltip content={submitReason || "提交到串行队列"}>
            <Button
              variant="primary"
              icon={<Play size={14} />}
              loading={submit.isPending || jobActive}
              disabled={submitDisabled}
              title={submitReason || undefined}
              onClick={() => submit.mutate(spec)}
            >
              {jobActive ? "生成中…" : "开始生成"}
            </Button>
          </Tooltip>
        </div>
      </div>

      {!canCanvas && (
        <InlineAlert tone="warn" title="当前引擎不支持 --canvas">
          画布与遮罩入口已禁用；更新引擎后重新打开本页即可使用局部重绘。
        </InlineAlert>
      )}

      <div className="inpaint-grid">
        <div className="wb-stack">
          <Card>
            <CardBody>
              <section className="form-block" data-field="inpaint.canvas" aria-label="画布">
                <div className="form-block-head">
                  <h4>画布</h4>
                  {canvasProbe && (
                    <Badge tone="neutral">{canvasProbe.kind === "video" ? "视频" : "图片"}</Badge>
                  )}
                </div>
                <div className="row gap-2 wrap">
                  <Button
                    variant="secondary"
                    size="sm"
                    icon={<ImageIcon size={13} />}
                    disabled={!canCanvas}
                    onClick={() => void pickCanvas()}
                  >
                    {canvas ? "更换" : "选择画布"}
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    icon={<LibraryBig size={13} />}
                    disabled={!canCanvas}
                    onClick={() => setLibraryOpen(true)}
                  >
                    从作品库选
                  </Button>
                  {canvas && (
                    <Button
                      variant="ghost"
                      size="sm"
                      icon={<Trash2 size={13} />}
                      onClick={clearCanvas}
                    >
                      清除
                    </Button>
                  )}
                </div>

                {canvas ? (
                  <>
                    <div className="inpaint-meta muted small">
                      <span className="mono truncate" title={canvas}>
                        {basename(canvas)}
                      </span>
                      <span>·</span>
                      <span>{canvasKind === "video" ? "视频" : canvasKind === "image" ? "图片" : "媒体"}</span>
                      {canvasProbe?.width && canvasProbe.height ? (
                        <span>
                          · {canvasProbe.width}×{canvasProbe.height}
                        </span>
                      ) : null}
                      {canvasProbe?.durationS ? (
                        <span>· {canvasProbe.durationS.toFixed(2)} s</span>
                      ) : null}
                    </div>
                    <InpaintCanvas
                      canvasPath={canvas}
                      canvasKind={canvasKind}
                      maskPath={mask}
                      maskKind={maskKind}
                      modifiers={{ invert: np.invert, grow: np.grow, feather: np.feather }}
                    />
                  </>
                ) : (
                  <p className="muted small">
                    选择一张图片或一段视频作为重绘底图。静图只渲染 1 帧，视频按帧重绘并沿用画布尺寸与时长。
                  </p>
                )}
              </section>
            </CardBody>
          </Card>

          <Card>
            <CardBody>
              <section className="form-block" data-field="inpaint.mask" aria-label="遮罩">
                <div className="form-block-head">
                  <h4>遮罩</h4>
                  <span className="muted small">
                    {mask ? (maskKind === "video" ? "视频遮罩" : maskKind === "image" ? "图片遮罩" : "未知") : "未选择"}
                  </span>
                </div>
                <div className="row gap-2 wrap">
                  <Button
                    variant="secondary"
                    size="sm"
                    icon={<ImageIcon size={13} />}
                    disabled={!canCanvas}
                    onClick={() => void pickMask()}
                  >
                    选择遮罩
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    icon={<LibraryBig size={13} />}
                    disabled={!canCanvas}
                    onClick={() => setLibraryMaskOpen(true)}
                  >
                    从作品库选
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    icon={<PenLine size={13} />}
                    disabled={paintDisabled}
                    title={paintBlockReason}
                    onClick={() => setPaintOpen(true)}
                  >
                    {mask && maskKind === "image" ? "编辑遮罩" : "绘制遮罩"}
                  </Button>
                  {mask && (
                    <Button
                      variant="ghost"
                      size="sm"
                      icon={<Trash2 size={13} />}
                      onClick={clearMask}
                    >
                      清除
                    </Button>
                  )}
                </div>

                {mask ? (
                  <div className="inpaint-meta muted small">
                    <span className="mono truncate" title={mask}>
                      {basename(mask)}
                    </span>
                    <span>·</span>
                    <span>
                      {maskKind === "video" ? "视频遮罩" : maskKind === "image" ? "灰度 PNG" : "未知"}
                    </span>
                    {maskProbe && (
                      <span>
                        · {maskProbe.width}×{maskProbe.height}
                      </span>
                    )}
                  </div>
                ) : (
                  <p className="muted small">
                    导入 PNG / JPG / WebP 会先在浏览器里转成灰度 PNG 再保存；MP4 遮罩直接随画布逐帧生效。
                  </p>
                )}

                <p className="muted small inpaint-contract">
                  白 = 重绘，黑 = 保留，灰 = 羽化；透明通道会被忽略，按 RGB 亮度计算。
                </p>

                {sizeMismatch && (
                  <p className="warn-text small row gap-1">
                    <TriangleAlert size={12} />
                    遮罩尺寸与画布不同，通常需要一致；以引擎结果为准。
                  </p>
                )}
              </section>

              <MaskControls
                value={np}
                onChange={(p) =>
                  patch((draft) => {
                    draft.inpaint = { ...inpaintOf(draft), ...p };
                  })
                }
              />
            </CardBody>
          </Card>

          <Card>
            <CardBody>
              <section className="form-block" data-field="inpaint.facefix" aria-label="FaceFix">
                <div className="form-block-head">
                  <h4>FaceFix</h4>
                  {!canFacefix && <Badge tone="warn">引擎不支持</Badge>}
                </div>
                <Switch
                  checked={np.facefix}
                  onCheckedChange={(facefix) =>
                    patch((draft) => {
                      draft.inpaint = { ...inpaintOf(draft), facefix };
                    })
                  }
                  disabled={!canFacefix || !canvas || !mask}
                  label="FaceFix：只重绘人脸区域"
                  description={facefixBlockReason || "按遮罩并集包围盒裁剪放大后重绘并羽化贴回。"}
                />
                <p className="muted small">
                  按遮罩在所有帧上的并集包围盒裁剪放大后重绘并羽化贴回；建议 denoise 0.55–0.75。
                </p>
                {facefixConflict && (
                  <InlineAlert tone="warn" title="FaceFix 与当前输入冲突">
                    FaceFix 不能与 Viggle Remake、pins 或首帧 / 尾帧同时使用；规则 34
                    会在入队前阻断，请先清除冲突输入。
                  </InlineAlert>
                )}
              </section>
            </CardBody>
          </Card>
        </div>

        <div className="wb-stack">
          <Card>
            <CardBody>
              <label className="field" data-field="model.checkpoint">
                <span className="field-label">checkpoint</span>
                <Select
                  value={spec.model.checkpoint}
                  onChange={(event) =>
                    patch((draft) => {
                      draft.model.checkpoint = event.target.value;
                      draft.model.preset = "";
                    })
                  }
                >
                  <option value="">
                    {options.length === 0 ? "（diffusion_models 里没有模型）" : "选择扩散模型…"}
                  </option>
                  {options.map((option) => (
                    <option key={option.value} value={option.value} disabled={option.broken}>
                      {option.label}
                    </option>
                  ))}
                  {spec.model.checkpoint &&
                    !options.some((option) => option.value === spec.model.checkpoint) && (
                      <option value={spec.model.checkpoint}>
                        {spec.model.checkpoint}（未在模型目录中）
                      </option>
                    )}
                </Select>
              </label>
            </CardBody>
          </Card>

          <Card>
            <CardBody>
              <div className="field" data-field="model.loras">
                <div className="field-head">
                  <span className="field-label">LoRA 与加速适配器</span>
                  <Button
                    variant="ghost"
                    size="sm"
                    icon={<Plus size={12} />}
                    disabled={loraOptions.length === 0}
                    onClick={() =>
                      patch((draft) => {
                        draft.model.loras.push({
                          path: loraOptions[0]?.value ?? "",
                          strength: 1,
                        });
                      })
                    }
                  >
                    添加 LoRA
                  </Button>
                </div>
                {spec.model.loras.length === 0 ? (
                  <p className="muted small">
                    {loraOptions.length === 0
                      ? "loras 目录里没有可用模型，先在设置里确认模型根。"
                      : "未挂载 LoRA。加速 LoRA（如 4-step AnyFlow2、8-step LightX2V）可明显缩短重绘耗时，挂载后记得把采样步数一起调低。"}
                  </p>
                ) : (
                  <div className="lora-list">
                    {spec.model.loras.map((lora, index) => (
                      <div key={index} className="lora-row">
                        <Select
                          className="mono"
                          value={lora.path}
                          onChange={(event) =>
                            patch((draft) => {
                              draft.model.loras[index].path = event.target.value;
                            })
                          }
                          aria-label={`LoRA ${index + 1} 路径`}
                        >
                          <option value="">（未选择）</option>
                          {loraOptions.map((option) => (
                            <option key={option.value} value={option.value}>
                              {option.label}
                            </option>
                          ))}
                          {lora.path && !loraOptions.some((option) => option.value === lora.path) && (
                            <option value={lora.path}>{lora.path}（未在模型目录中）</option>
                          )}
                        </Select>
                        <Input
                          className="input-sm"
                          type="number"
                          step="0.05"
                          value={lora.strength ?? 1}
                          onChange={(event) =>
                            patch((draft) => {
                              draft.model.loras[index].strength = Number(event.target.value);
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
                          onClick={() =>
                            patch((draft) => {
                              draft.model.loras.splice(index, 1);
                            })
                          }
                        >
                          <Trash2 size={13} />
                        </IconButton>
                      </div>
                    ))}
                  </div>
                )}
                <span className="field-hint">
                  INT8 / BF16 基底用 fold；INT4 / NVFP4 基底用 branch。组合不匹配会被校验规则 13 拦下。
                </span>
              </div>
            </CardBody>
          </Card>

          <AssetSlots
            spec={spec}
            onChange={setSpec}
            inputs={["refs"]}
            modeLabel="局部重绘 / FaceFix"
            getLatestSpec={() => specRef.current ?? undefined}
          />

          <PromptEditor
            spec={spec}
            onChange={onPromptChange}
            getLatestSpec={() => specRef.current ?? undefined}
            showToolbar={false}
            rows={9}
            showOptimize={false}
            onOptimize={() => setFacefixAiOpen(true)}
            notice={issues.find((issue) => issue.code === "V35_PROMPT_REQUIRED") ?? null}
          />

          {canvasProbe?.kind === "video" && (
            <Card>
              <CardBody>
                <section className="form-block" aria-label="音轨">
                  <div className="form-block-head">
                    <h4>音轨</h4>
                    <span className="muted small">
                      {canvasProbe.hasAudio === true
                        ? "已检测到音轨"
                        : canvasProbe.hasAudio === false
                          ? "未检测到音轨"
                          : "无法确认音轨"}
                    </span>
                  </div>
                  <Switch
                    checked={spec.audio.mode === "file" && spec.audio.path === np.canvas}
                    onCheckedChange={(keep) =>
                      patch((draft) => {
                        draft.audio = keep
                          ? { mode: "file", path: inpaintOf(draft).canvas }
                          : { mode: "none", path: "" };
                      })
                    }
                    disabled={canvasProbe.hasAudio !== true}
                    label="保留原音轨"
                    description={
                      canvasProbe.hasAudio === true
                        ? "开启后把画布视频作为 --audio 输入；关闭后输出无音轨（不会保留也不会生成）。"
                        : canvasProbe.hasAudio === false
                          ? "该视频没有音轨；保留会被引擎拒绝。关闭后输出无音轨（不会保留也不会生成）。"
                          : "探测不到音轨信息（ffprobe 不可用）；默认关闭，开启前请确认源视频确实有音轨。"
                    }
                  />
                </section>
              </CardBody>
            </Card>
          )}

          <Card>
            <CardBody>
              <details className="form-block inpaint-output" open>
                <summary className="inpaint-summary">输出与采样</summary>

                <Switch
                  checked={np.followCanvas}
                  onCheckedChange={(followCanvas) =>
                    patch((draft) => {
                      draft.inpaint = { ...inpaintOf(draft), followCanvas };
                    })
                  }
                  label="跟随画布尺寸与时长"
                  description="跟随画布时不发送 --size / --frames。"
                />

                {!np.followCanvas && (
                  <>
                    <div className="form-grid-2">
                      <label className="field" data-field="output.width">
                        <span className="field-label">宽度</span>
                        <Input
                          type="number"
                          min={0}
                          step={32}
                          value={spec.output.width ?? 0}
                          onChange={(event) =>
                            patch((draft) => {
                              draft.output.width = Number(event.target.value);
                            })
                          }
                        />
                      </label>
                      <label className="field" data-field="output.height">
                        <span className="field-label">高度</span>
                        <Input
                          type="number"
                          min={0}
                          step={32}
                          value={spec.output.height ?? 0}
                          onChange={(event) =>
                            patch((draft) => {
                              draft.output.height = Number(event.target.value);
                            })
                          }
                        />
                      </label>
                    </div>
                    <label className="field" data-field="output.frames">
                      <span className="field-label">帧数</span>
                      <Input
                        type="number"
                        min={1}
                        value={spec.output.frames}
                        disabled={canvasKind === "image"}
                        onChange={(event) =>
                          patch((draft) => {
                            draft.output.frames = Number(event.target.value);
                          })
                        }
                      />
                      <span className="field-hint">
                        {canvasKind === "image"
                          ? "图片画布固定单帧"
                          : "必须是 1 或 17k+5（5、22、39…）；这里只做提示，权威值仍由后端吸附。"}
                      </span>
                    </label>
                  </>
                )}

                <div className="form-grid-2">
                  <label className="field" data-field="sampling.steps">
                    <span className="field-label">采样步数</span>
                    <Input
                      type="number"
                      min={1}
                      max={100}
                      value={spec.sampling.steps}
                      onChange={(event) =>
                        patch((draft) => {
                          draft.sampling.steps = Number(event.target.value);
                        })
                      }
                    />
                  </label>
                  <label className="field" data-field="output.seed">
                    <span className="field-label">seed</span>
                    <Input
                      type="number"
                      value={spec.output.seed}
                      onChange={(event) =>
                        patch((draft) => {
                          draft.output.seed = Number(event.target.value);
                        })
                      }
                    />
                  </label>
                </div>

                <div className="field" data-field="output.dir">
                  <span className="field-label">输出目录</span>
                  <PathPicker
                    value={spec.output.dir}
                    onChange={(value) =>
                      patch((draft) => {
                        draft.output.dir = value;
                      })
                    }
                    hint="留空使用设置里的默认输出目录"
                  />
                </div>

                <label className="field" data-field="output.name">
                  <span className="field-label">文件名</span>
                  <Input
                    value={spec.output.name}
                    onChange={(event) =>
                      patch((draft) => {
                        draft.output.name = event.target.value;
                      })
                    }
                    placeholder="留空自动命名"
                    spellCheck={false}
                  />
                </label>
              </details>
            </CardBody>
          </Card>
        </div>
      </div>

      <Card>
        <CardBody>
          <div className="row gap-2 wrap">
            {summary ? (
              <IssueSummary
                block={summary.block}
                warn={summary.warn}
                info={summary.info}
                ok={summary.ok}
                onOpen={() => setIssueOpen(true)}
              />
            ) : (
              <span className="muted small row gap-1">
                <Spinner size={12} /> 校验中…
              </span>
            )}
            <Button variant="ghost" size="sm" onClick={() => setIssueOpen(true)}>
              校验详情
            </Button>
            <Button variant="ghost" size="sm" onClick={() => setCommandOpen(true)}>
              命令预览
            </Button>
            <span className="spacer" />
            {jobActive && (
              <span className="row gap-1 muted small" aria-live="polite" data-field="job.progress">
                {job?.status === "running" ? (
                  <>
                    <Spinner size={12} />
                    {progressText && <span>{progressText}</span>}
                  </>
                ) : (
                  <span>排队中</span>
                )}
                <span className="mono">· {elapsedLabel}</span>
              </span>
            )}
            {canCompare && (
              <Button variant="secondary" size="sm" onClick={() => setCompareOpen(true)}>
                结果对比
              </Button>
            )}
            {job?.status === "failed" && activeJobId && (
              <Button
                variant="ghost"
                size="sm"
                onClick={() => onNavigate(queueHash(activeJobId))}
              >
                查看日志
              </Button>
            )}
            {submitReason && <span className="muted small">{submitReason}</span>}
            <Button
              variant="primary"
              icon={<Play size={14} />}
              loading={submit.isPending || jobActive}
              disabled={submitDisabled}
              title={submitReason || undefined}
              onClick={() => submit.mutate(spec)}
            >
              {jobActive ? "生成中…" : "开始生成"}
            </Button>
          </div>
        </CardBody>
      </Card>

      {canCompare && artifact && submittedCanvas && (
        <Modal
          open={compareOpen}
          onOpenChange={setCompareOpen}
          title="结果对比"
          description="左侧为提交时的画布，右侧为本次生成的成品。"
          size="lg"
        >
          <BeforeAfterCompare
            before={api.mediaUrl(submittedCanvas)}
            after={api.mediaUrl(artifact.path)}
            kind={artifact.kind === "video" ? "video" : "image"}
          />
          <div className="row gap-2 wrap muted small">
            <span className="mono truncate" title={artifact.path}>
              {basename(artifact.path)}
            </span>
            <span className="spacer" />
            <button
              type="button"
              className="link-btn"
              onClick={() => activeJobId && onNavigate(queueHash(activeJobId))}
            >
              在队列中打开
            </button>
          </div>
        </Modal>
      )}

      {facefixAiOpen && (
        <FaceFixPromptDialog
          spec={spec}
          onClose={() => setFacefixAiOpen(false)}
          onApply={(text) => {
            patch((draft) => {
              draft.prompt.text = text;
            });
            setFacefixAiOpen(false);
          }}
        />
      )}

      <IssueModal
        open={issueOpen}
        onOpenChange={setIssueOpen}
        issues={issues}
        onFix={(issue) => {
          const next = applyFix(spec, issue);
          setSpec(next);
          if (issue.fix?.label) toast.info("已应用修复", issue.fix.label);
        }}
        onNavigate={onNavigate}
      />

      <CommandModal open={commandOpen} onOpenChange={setCommandOpen}>
        <CommandPreviewPanel
          result={preview.data}
          loading={preview.isFetching}
          spec={spec}
        />
      </CommandModal>

      <LibraryPickerDialog
        open={libraryOpen}
        onOpenChange={setLibraryOpen}
        existingPaths={canvas ? [canvas] : []}
        onPick={(items) => {
          if (items.length > 1) toast.info("一次只能选择一个（已取第一个）");
          const item = items[0];
          if (item) void applyCanvas(item.path);
        }}
      />

      <LibraryPickerDialog
        open={libraryMaskOpen}
        onOpenChange={setLibraryMaskOpen}
        existingPaths={mask ? [mask] : []}
        onPick={(items) => {
          if (items.length > 1) toast.info("一次只能选择一个（已取第一个）");
          const item = items[0];
          if (item) void applyMask(item.path);
        }}
      />

      {/* Mount only for a probed image canvas with real dimensions: the editor
          allocates two natural-resolution canvases, so never open it at 0×0. */}
      {paintOpen &&
        canvasProbe?.kind === "image" &&
        canvasProbe.width != null &&
        canvasProbe.height != null &&
        canvasProbe.width > 0 &&
        canvasProbe.height > 0 && (
          <MaskPaintDialog
            open={paintOpen}
            canvasPath={np.canvas}
            canvasWidth={canvasProbe?.width ?? 0}
            canvasHeight={canvasProbe?.height ?? 0}
            initialMaskPath={maskKind === "image" ? mask : ""}
            onClose={() => setPaintOpen(false)}
            onSaved={(saved) => {
              patch((draft) => {
                draft.inpaint = { ...inpaintOf(draft), mask: saved.path };
              });
              setMaskProbe({ width: saved.width, height: saved.height });
              toast.success("遮罩已保存", `${saved.width}×${saved.height}`);
              setPaintOpen(false);
            }}
          />
        )}
    </div>
  );
}
