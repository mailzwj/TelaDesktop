import clsx from "clsx";
import {
  AlertTriangle,
  CheckCircle2,
  CircleSlash,
  Clock,
  Loader2,
  PauseCircle,
  RotateCcw,
  Trash2,
  XCircle,
} from "lucide-react";
import type { ReactNode } from "react";
import type { Job, JobStatus } from "../../lib/types";
import { Badge, Button, EmptyState, Progress } from "../ui";
import { dateTime } from "../../lib/format";

export const STATUS_LABEL: Record<JobStatus, string> = {
  queued: "排队中",
  running: "运行中",
  succeeded: "已完成",
  failed: "失败",
  cancelled: "已取消",
  interrupted: "已中断",
};

export const STATUS_TONE: Record<JobStatus, "neutral" | "accent" | "success" | "warn" | "danger" | "info"> = {
  queued: "neutral",
  running: "info",
  succeeded: "success",
  failed: "danger",
  cancelled: "neutral",
  interrupted: "warn",
};

const FILTERS: { value: string; label: string }[] = [
  { value: "", label: "全部" },
  { value: "running", label: "运行中" },
  { value: "queued", label: "排队中" },
  { value: "succeeded", label: "已完成" },
  { value: "failed", label: "失败" },
  { value: "cancelled", label: "已取消" },
  { value: "interrupted", label: "已中断" },
];

export function statusIcon(status: JobStatus) {
  if (status === "running") return <Loader2 size={13} className="spin" />;
  if (status === "succeeded") return <CheckCircle2 size={13} />;
  if (status === "failed") return <XCircle size={13} />;
  if (status === "interrupted") return <AlertTriangle size={13} />;
  if (status === "cancelled") return <CircleSlash size={13} />;
  return <Clock size={13} />;
}

/** Running / queued jobs must be cancelled before their records can be deleted. */
export function isDeletableJob(job: Job): boolean {
  return job.status !== "queued" && job.status !== "running";
}

export function formatDuration(seconds?: number | null): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return "—";
  const total = Math.max(0, Math.round(seconds));
  if (total < 60) return `${total}s`;
  const minutes = Math.floor(total / 60);
  const rest = total % 60;
  if (minutes < 60) return `${minutes}m ${rest}s`;
  const hours = Math.floor(minutes / 60);
  return `${hours}h ${minutes % 60}m`;
}

const PHASE_LABEL: Record<string, string> = {
  starting: "启动中",
  loading: "加载权重",
  encoding: "编码提示词",
  sampling: "采样中",
  rendering: "渲染中",
  decoding: "解码中",
  saving: "写入中",
  done: "已完成",
};

export function JobList({
  jobs,
  selectedId,
  statusFilter,
  onSelect,
  onFilter,
  loading,
  toolbar,
  batchMode = false,
  pickedIds,
  onTogglePick,
}: {
  jobs: Job[];
  selectedId: string | null;
  statusFilter: string;
  onSelect: (id: string) => void;
  onFilter: (status: string) => void;
  loading: boolean;
  /** Optional batch-selection toolbar rendered under the filter chips. */
  toolbar?: ReactNode;
  batchMode?: boolean;
  pickedIds?: Set<string>;
  onTogglePick?: (job: Job) => void;
}) {
  return (
    <div className="job-list-panel">
      <div className="job-filters" role="group" aria-label="按状态过滤">
        {FILTERS.map((filter) => (
          <button
            key={filter.value || "all"}
            type="button"
            className={clsx("chip", statusFilter === filter.value && "is-active")}
            onClick={() => onFilter(filter.value)}
            aria-pressed={statusFilter === filter.value}
          >
            {filter.label}
          </button>
        ))}
      </div>

      {toolbar}

      {jobs.length === 0 ? (
        <EmptyState
          compact
          icon={<Clock size={18} />}
          title={loading ? "正在读取队列…" : "队列是空的"}
          description={loading ? undefined : "在生成工作台点「开始生成」后，任务会出现在这里。"}
        />
      ) : (
        <ul className="job-list">
          {jobs.map((job) => {
            const progress = job.progress;
            const active = job.id === selectedId;
            const selectable = isDeletableJob(job);
            const picked = batchMode && Boolean(pickedIds?.has(job.id));
            const label = job.title || job.mode;
            return (
              <li
                key={job.id}
                className={clsx("job-entry", batchMode && "is-batch")}
                title={
                  batchMode && !selectable
                    ? "运行中 / 排队中的任务需先取消才能删除"
                    : undefined
                }
              >
                {batchMode && (
                  <label className="job-pick">
                    <input
                      type="checkbox"
                      checked={picked}
                      disabled={!selectable}
                      onChange={() => onTogglePick?.(job)}
                      aria-label={
                        selectable
                          ? `选择 ${label}`
                          : `${label} 不可选：运行中或排队中的任务需先取消`
                      }
                    />
                  </label>
                )}
                <button
                  type="button"
                  className={clsx(
                    "job-item",
                    !batchMode && active && "is-active",
                    batchMode && picked && "is-picked",
                  )}
                  onClick={() => {
                    if (batchMode) {
                      if (selectable) onTogglePick?.(job);
                    } else {
                      onSelect(job.id);
                    }
                  }}
                  disabled={batchMode && !selectable}
                  aria-current={!batchMode && active ? "true" : undefined}
                  aria-pressed={batchMode ? picked : undefined}
                >
                  <span className={clsx("job-item-status", `is-${job.status}`)}>{statusIcon(job.status)}</span>
                  <span className="job-item-main">
                    <span className="job-item-head">
                      <span className="job-item-title truncate">{job.title || job.mode}</span>
                      <Badge tone={STATUS_TONE[job.status]}>{STATUS_LABEL[job.status]}</Badge>
                    </span>
                    <span className="job-item-meta">
                      <span className="mono">{job.mode}</span>
                      <span>{formatDuration(job.durationS)}</span>
                      <span>{dateTime(job.createdAt)}</span>
                    </span>
                    {job.status === "running" && (
                      <span className="job-item-progress">
                        {progress?.pct !== null && progress?.pct !== undefined ? (
                          <Progress value={progress.pct} height={4} />
                        ) : (
                          <Progress indeterminate height={4} />
                        )}
                        <span className="muted small">
                          {progress?.pct !== null && progress?.pct !== undefined
                            ? `${progress.pct.toFixed(0)}%`
                            : PHASE_LABEL[progress?.phase ?? ""] || "运行中"}
                        </span>
                      </span>
                    )}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

export function QueueActions({
  job,
  onCancel,
  onRetry,
  onReveal,
  onDelete,
  busy,
}: {
  job: Job | null;
  onCancel: () => void;
  onRetry: () => void;
  onReveal: () => void;
  onDelete: () => void;
  busy: boolean;
}) {
  if (!job) return null;
  const cancellable = job.status === "queued" || job.status === "running";
  const retryable = job.status === "failed" || job.status === "cancelled" || job.status === "interrupted";
  const deletable = !cancellable;
  const hasArtifacts = job.artifacts.length > 0;
  return (
    <div className="row gap-2 wrap">
      {cancellable && (
        <Button variant="danger" size="sm" icon={<PauseCircle size={13} />} onClick={onCancel} loading={busy}>
          取消任务
        </Button>
      )}
      {retryable && (
        <Button variant="secondary" size="sm" icon={<RotateCcw size={13} />} onClick={onRetry} loading={busy}>
          重试
        </Button>
      )}
      {hasArtifacts && (
        <Button variant="ghost" size="sm" onClick={onReveal}>
          打开产物位置
        </Button>
      )}
      {deletable && (
        <Button variant="ghost" size="sm" icon={<Trash2 size={13} />} onClick={onDelete}>
          删除
        </Button>
      )}
    </div>
  );
}
