import clsx from "clsx";
import { Clock, Cpu, FileText, Gauge, ScanEye } from "lucide-react";
import { useEffect, useRef, useState, type CSSProperties } from "react";
import type { Job } from "../../lib/types";
import { api } from "../../lib/api";
import { useBootstrap } from "../../lib/queries";
import { Badge, Button, KeyValue, Progress } from "../ui";
import { dateTime } from "../../lib/format";
import { selfLiftStageAt, selfLiftStageLabel, selfLiftStagePlan } from "../../lib/spec";
import { STATUS_LABEL, STATUS_TONE, formatDuration, statusIcon } from "./JobList";
import { ArtifactList, CommandBlock, ErrorCard, LogPanel } from "./LogPanel";
import type { JobLogLine } from "../../lib/types";

/** Human labels for the phases the runner reports from tela's log lines. */
const PHASE_LABEL: Record<string, string> = {
  starting: "启动引擎",
  loading: "加载权重",
  encoding: "编码提示词",
  sampling: "采样中",
  rendering: "渲染中",
  decoding: "解码 / 封装",
  saving: "写入文件",
  done: "已完成",
};

const PHASE_HINT: Record<string, string> = {
  starting: "引擎进程已启动，正在初始化。",
  loading: "正在把模型权重读入显存；这一步通常比采样更久。",
  encoding: "正在编码提示词与参考素材；出现 step n/m 后会切换为百分比。",
  decoding: "采样已完成，正在解码并封装输出。",
  saving: "正在写入输出文件。",
};

/**
 * Label for the progress card.
 *
 * A finished job must never keep describing the phase it was in when the engine
 * exited: the runner stops reporting the moment the process ends, so the last
 * live phase (usually `saving`) would stay on screen and read as "still writing
 * the output file" after the job already succeeded.
 */
function phaseLabel(status: Job["status"], phase: string | undefined): string {
  if (status === "succeeded") return PHASE_LABEL.done;
  return PHASE_LABEL[phase ?? ""] ?? "运行中";
}

/** Ticking "已运行 mm:ss" so a job without a percentage still looks alive. */
function Elapsed({ startedAt }: { startedAt: string | null }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  if (!startedAt) return null;
  const started = Date.parse(startedAt);
  if (!Number.isFinite(started)) return null;
  const seconds = Math.max(0, (now - started) / 1000);
  return <span className="mono small">已运行 {formatDuration(seconds)}</span>;
}

/** Give up on one frame request after this long; the pump then retries. */
const PREVIEW_FETCH_TIMEOUT_MS = 5_000;
/** Delay before re-fetching the same frame after a transient failure. */
const PREVIEW_RETRY_DELAY_MS = 300;
const PREVIEW_MAX_RETRIES = 2;

/**
 * Paint preview frames onto a canvas instead of swapping an <img> src.
 *
 * Every frame is a fresh 512x295 PNG (~300 kB, `no-store`), so swapping the
 * src made the element paint empty while the next frame was fetched/decoded —
 * a visible black flash at 4 fps. A canvas keeps the previous pixels until the
 * new bitmap has been decoded, so a slow or failed frame simply leaves the last
 * image on screen.
 *
 * Frames are fetched by one single-flight pump. It must NOT abort the request
 * in flight when the next `src` arrives: the engine emits at ~4 fps (250 ms),
 * so once a frame took longer than that (slow disk, busy GPU, expensive decode)
 * every new event cancelled the previous request before it could finish and
 * the canvas stayed frozen on the last drawn frame for the rest of the render.
 * Instead a newer URL only replaces the *next* fetch, so a slow machine simply
 * drops to a lower frame rate and recovers on its own. Only unmount aborts.
 */
function usePreviewCanvas(src: string) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  // Newest frame URL; the pump reads it before each request.
  const srcRef = useRef(src);
  srcRef.current = src;
  const aliveRef = useRef(false);
  const pumpingRef = useRef(false);
  const generationRef = useRef(0);
  const controllerRef = useRef<AbortController | null>(null);

  const pump = async (generation: number) => {
    const current = () => aliveRef.current && generationRef.current === generation;
    const sleep = (ms: number) =>
      new Promise<void>((resolve) => {
        window.setTimeout(resolve, ms);
      });
    const draw = async (canvas: HTMLCanvasElement, blob: Blob): Promise<boolean> => {
      try {
        const bitmap = await createImageBitmap(blob);
        if (!current()) {
          bitmap.close();
          return false;
        }
        const context = canvas.getContext("2d");
        if (!context) {
          bitmap.close();
          return false;
        }
        // Resize only after the decode succeeded, so the canvas never shows
        // an empty frame while the next image is still in flight.
        canvas.width = bitmap.width;
        canvas.height = bitmap.height;
        context.drawImage(bitmap, 0, 0);
        bitmap.close();
        return true;
      } catch {
        // Old WebView2 without createImageBitmap: decode through a blob URL.
        const url = URL.createObjectURL(blob);
        try {
          const image = new Image();
          image.src = url;
          await image.decode();
          if (!current()) return false;
          const context = canvas.getContext("2d");
          if (!context) return false;
          canvas.width = image.naturalWidth || canvas.width;
          canvas.height = image.naturalHeight || canvas.height;
          context.drawImage(image, 0, 0);
          return true;
        } catch {
          return false;
        } finally {
          URL.revokeObjectURL(url);
        }
      }
    };

    try {
      let failures = 0;
      while (current() && srcRef.current) {
        const target = srcRef.current;
        const canvas = canvasRef.current;
        if (!canvas) break;
        const controller = new AbortController();
        controllerRef.current = controller;
        const timeout = window.setTimeout(() => controller.abort(), PREVIEW_FETCH_TIMEOUT_MS);
        let drawn = false;
        try {
          const response = await fetch(target, { cache: "no-store", signal: controller.signal });
          if (response.ok) {
            const blob = await response.blob();
            if (current()) drawn = await draw(canvas, blob);
          }
        } catch {
          // Timeouts and transient fetch failures keep the previous frame visible.
        } finally {
          window.clearTimeout(timeout);
          if (controllerRef.current === controller) controllerRef.current = null;
        }
        if (!current()) break;
        if (srcRef.current !== target) {
          // A newer frame landed while this request was in flight: fetch it
          // now, skipping every frame that was superseded in the meantime.
          failures = 0;
          continue;
        }
        if (drawn) break;
        // The URL did not change, so no new SSE event is coming to retry it.
        if (failures >= PREVIEW_MAX_RETRIES) break;
        failures += 1;
        await sleep(PREVIEW_RETRY_DELAY_MS);
      }
    } finally {
      if (generationRef.current === generation) pumpingRef.current = false;
    }
  };

  const startPump = () => {
    if (pumpingRef.current || !aliveRef.current || !srcRef.current) return;
    const generation = generationRef.current + 1;
    generationRef.current = generation;
    pumpingRef.current = true;
    void pump(generation);
  };

  // Unmount is the only thing that cancels a request in flight.
  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
      pumpingRef.current = false;
      controllerRef.current?.abort();
      controllerRef.current = null;
    };
  }, []);

  // A new frame URL wakes the pump when idle; a busy pump notices the change
  // itself as soon as its current request settles.
  useEffect(() => {
    startPump();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- startPump only touches refs
  }, [src]);

  return canvasRef;
}

/**
 * Live sampling preview.
 *
 * tela 0.5.22 decodes each sampling step through TAEH3 and animates up to eight
 * keyframes (~220 ms) on its HUD; the runner keeps one frame per ~240 ms.  The
 * card has to say which decoder produced the pixels: a linear projection is a
 * rough colour estimate, not a neural preview, and must not be labelled "实时".
 */
function PreviewCard({ job }: { job: Job }) {
  const preview = job.preview;
  // tela 0.6.1's Ideogram 4.6 pipeline emits step progress but no preview
  // pixels; hide the card for that family instead of showing a dead/blank
  // sampling preview. H3 previews (including stills) remain enabled.
  const unsupported = job.mode === "ideogram";
  // Hooks must run unconditionally: compute the URL before the early return.
  const src = !unsupported && preview ? api.jobPreviewUrl(job.id, preview.seq) : "";
  const canvasRef = usePreviewCanvas(src);
  if (unsupported || !preview) return null;
  if (job.status !== "running" && job.status !== "failed" && job.status !== "cancelled") return null;
  const live = preview.source === "taeh3";
  const linear = preview.source === "linear";
  const running = job.status === "running";
  // The preview PNG keeps the render's aspect (portrait stays portrait); drive
  // the frame from it instead of assuming 16:9, so a vertical clip is shown
  // whole instead of sitting in a wide letterbox.
  const aspect = preview.width > 0 && preview.height > 0 ? preview.width / preview.height : 16 / 9;
  const selfLift = selfLiftStagePlan(job.spec);
  const selfLiftStage = selfLift ? selfLiftStageAt(selfLift, preview.step) : null;
  const step =
    typeof preview.step === "number" && typeof preview.total === "number"
      ? `第 ${preview.step} / ${preview.total} 步${selfLiftStage ? `（${selfLiftStage === 1 ? "首段" : "目标段"}）` : ""}`
      : "采样预览";
  const size =
    preview.width && preview.height ? `${preview.width}×${preview.height}` : "等待首帧";
  const fps = live && preview.fps ? ` · ${preview.fps} fps` : "";
  const badge = live ? "TAEH3 实时" : linear ? "线性估算" : "引擎预览";
  return (
    <section className="wb-card job-preview-card">
      <header className="wb-card-head">
        <ScanEye size={15} />
        <h3>采样预览</h3>
        <Badge tone={live ? "success" : linear ? "warn" : "info"} dot={live && running}>
          {badge}
        </Badge>
        <span className="spacer" />
        <span className="muted small">{step}</span>
      </header>
      <div className="wb-card-body job-preview-body">
        <div
          className="job-preview-frame"
          style={{ "--preview-ar": aspect } as CSSProperties}
        >
          <canvas
            ref={canvasRef}
            className="job-preview-canvas"
            role="img"
            aria-label="采样过程预览"
          />
        </div>
        <div className="job-preview-meta">
          <p className="muted small">
            {!running
              ? "任务结束前的最后一帧，不是最终产物。"
              : live
                ? "TAEH3 神经解码的采样关键帧，会随每一步刷新，不是最终画质。"
                : linear
                  ? "当前是线性估算预览（未找到 TAEH3 解码器或未启用），不是神经解码画质。"
                  : "来自引擎终端 HUD 的采样预览，不是最终画质。"}
          </p>
          <p className="muted small mono">
            {size}
            {fps}
            {preview.at ? ` · ${dateTime(preview.at)}` : ""}
          </p>
        </div>
      </div>
    </section>
  );
}

export function JobDetail({
  job,
  logs,
  logsLoading,
  onReveal,
  onOpenLibrary,
  onUpscale,
}: {
  job: Job;
  logs: JobLogLine[];
  logsLoading: boolean;
  onReveal?: () => void;
  onOpenLibrary?: () => void;
  onUpscale?: (path: string) => void;
}) {
  const progress = job.progress;
  // ``outputPath`` is empty when the spec left the directory to the engine
  // (output.dir empty, e.g. 极简生成). Fall back to the produced artifact, then
  // to the resolved TELA_OUTPUT_DIR, instead of claiming nothing was set.
  const bootstrapQuery = useBootstrap();
  const artifactPath =
    (job.artifacts.find((item) => item.kind === "video") ?? job.artifacts[0])?.path ?? "";
  // A succeeded job is done by definition; trust the status over a progress block
  // that may still carry the phase the engine was in when it exited.
  const succeeded = job.status === "succeeded";
  const pct = succeeded ? 100 : progress?.pct;
  const selfLiftPlan = selfLiftStagePlan(job.spec);
  const selfLiftStage = selfLiftPlan ? selfLiftStageAt(selfLiftPlan, progress?.step) : null;
  return (
    <div className="job-detail">
      <header className="job-detail-head">
        <div className="job-detail-title">
          <h2>{job.title || job.mode}</h2>
          <p className="muted small mono">{job.id}</p>
        </div>
        <div className="row gap-2 wrap">
          <Badge tone={STATUS_TONE[job.status]} dot>
            {statusIcon(job.status)} {STATUS_LABEL[job.status]}
          </Badge>
          <Badge tone="neutral">{job.mode}</Badge>
          {job.engineVersion && <Badge tone="info">tela {job.engineVersion}</Badge>}
        </div>
      </header>

      {(job.status === "running" || job.status === "succeeded") && (
        <div className="job-progress-card">
          <div className="row gap-2">
            <Gauge size={14} />
            <span className="muted small">{phaseLabel(job.status, progress?.phase)}</span>
            {job.status === "running" && <Elapsed startedAt={job.startedAt} />}
            <span className="spacer" />
            <span className="mono small">
              {pct !== null && pct !== undefined ? `${pct.toFixed(1)}%` : "进行中（无百分比）"}
            </span>
          </div>
          {pct !== null && pct !== undefined ? (
            <Progress value={pct} height={6} />
          ) : (
            <Progress indeterminate height={6} />
          )}
          <p className="muted small">
            {succeeded
              ? typeof progress?.step === "number" && typeof progress?.total === "number"
                ? `已完成，共 ${progress.total} 步`
                : "已完成，产物已写入输出目录。"
              : pct === null || pct === undefined
                ? PHASE_HINT[progress?.phase ?? ""] ??
                  "引擎还没有输出可解析的进度，先显示已运行时长；出现 step n/m 后会切换为百分比。"
                : typeof progress?.step === "number" && typeof progress?.total === "number"
                  ? `第 ${progress.step} / ${progress.total} 步`
                  : "已解析到百分比"}
          </p>
          {selfLiftPlan && (
            <p className="muted small">
              SelfLift 两段式：首段 {selfLiftPlan.base.width}×{selfLiftPlan.base.height} ×{" "}
              {selfLiftPlan.stage1Steps} 步（低分辨率）→ 目标 {selfLiftPlan.target.width}×
              {selfLiftPlan.target.height} × {selfLiftPlan.stage2Steps} 步（高分辨率）
              {selfLiftStage ? `；当前 ${selfLiftStage === 1 ? "首段" : "目标段"} ${selfLiftStageLabel(selfLiftPlan, selfLiftStage)}` : ""}
              。引擎摘要与日志里的 MP 是最终输出尺寸。
            </p>
          )}
        </div>
      )}

      <PreviewCard job={job} />

      {job.error && (
        <ErrorCard error={job.error} exitCode={job.exitCode} rawTail={logs.slice(-30).map((item) => item.line).join("\n")} />
      )}

      <section className="wb-card">
        <header className="wb-card-head">
          <Clock size={15} />
          <h3>运行信息</h3>
        </header>
        <div className="wb-card-body">
          <div className="job-kv-grid">
            <KeyValue label="创建">{dateTime(job.createdAt)}</KeyValue>
            <KeyValue label="开始">{job.startedAt ? dateTime(job.startedAt) : "—"}</KeyValue>
            <KeyValue label="结束">{job.finishedAt ? dateTime(job.finishedAt) : "—"}</KeyValue>
            <KeyValue label="耗时">{formatDuration(job.durationS)}</KeyValue>
            <KeyValue label="退出码">{job.exitCode ?? "—"}</KeyValue>
            <KeyValue label="PID">{job.pid ?? "—"}</KeyValue>
          </div>
          <KeyValue label="输出" mono>
            {job.outputPath ||
              artifactPath ||
              (bootstrapQuery.data?.settings.resolved.output
                ? `${bootstrapQuery.data.settings.resolved.output}（由引擎自动命名）`
                : "未设置输出目录")}
          </KeyValue>
        </div>
      </section>

      <section className="wb-card">
        <header className="wb-card-head">
          <FileText size={15} />
          <h3>产物</h3>
          {job.artifacts.length > 0 && (
            <Button variant="ghost" size="sm" onClick={() => onOpenLibrary?.()}>
              在作品库查看
            </Button>
          )}
        </header>
        <div className="wb-card-body">
          <ArtifactList artifacts={job.artifacts} onReveal={onReveal} onUpscale={onUpscale} />
          <p className="muted small">图片显示缩略图，视频可直接播放，音频可点「试听」；完整参数与一键复现在作品库。</p>
        </div>
      </section>

      <section className="wb-card">
        <header className="wb-card-head">
          <Cpu size={15} />
          <h3>命令</h3>
        </header>
        <div className="wb-card-body">
          {job.display ? (
            <CommandBlock argv={job.argv ?? []} display={job.display} jobId={job.id} />
          ) : (
            <p className="muted small">没有命令记录。</p>
          )}
        </div>
      </section>

      <section className="wb-card">
        <header className="wb-card-head">
          <span className={clsx("status-dot", job.status === "running" ? "is-ok" : "")} />
          <h3>日志</h3>
          <span className="muted small">stdout + stderr 合并</span>
        </header>
        <div className="wb-card-body">
          <LogPanel lines={logs} loading={logsLoading} />
        </div>
      </section>
    </div>
  );
}

export function EmptyDetail() {
  return (
    <div className="job-detail-empty">
      <Clock size={22} />
      <h3>选择一个任务</h3>
      <p className="muted small">左侧列表里的任务会显示进度、诊断、产物与完整日志。</p>
    </div>
  );
}
