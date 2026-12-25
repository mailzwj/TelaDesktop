import { useCallback, useEffect, useMemo, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ListVideo, RefreshCw, Trash2 } from "lucide-react";
import { api, ApiError } from "../lib/api";
import type { Job } from "../lib/types";
import { useJob, useJobLogs, useJobs } from "../lib/queries";
import { toast } from "../stores/toasts";
import { Button, ConfirmDialog, EmptyState, Spinner, Tooltip, usePageMeta } from "../components/ui";
import { JobList, isDeletableJob } from "../components/queue/JobList";
import { EmptyDetail, JobDetail } from "../components/queue/JobDetail";
import { QueueActions } from "../components/queue/JobList";
import { SelectionBar } from "../components/SelectionBar";

const SELECTED_KEY = "tela-queue-selected";

export function QueuePage({ initialJobId = "" }: { initialJobId?: string }) {
  usePageMeta("任务队列", "运行、取消与失败诊断");

  const queryClient = useQueryClient();
  const [statusFilter, setStatusFilter] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(() => initialJobId || localStorage.getItem(SELECTED_KEY));
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [batchMode, setBatchMode] = useState(false);
  const [picked, setPicked] = useState<Set<string>>(() => new Set());
  const [confirmBatchDelete, setConfirmBatchDelete] = useState(false);

  const jobsQuery = useJobs(statusFilter);
  const jobQuery = useJob(selectedId);
  const logsQuery = useJobLogs(selectedId);

  const jobs = jobsQuery.data?.jobs ?? [];
  const selectableJobs = useMemo(() => jobs.filter(isDeletableJob), [jobs]);
  const batchIds = useMemo(
    () => jobs.filter((job) => picked.has(job.id) && isDeletableJob(job)).map((job) => job.id),
    [jobs, picked],
  );
  const allSelectableSelected =
    selectableJobs.length > 0 && selectableJobs.every((job) => picked.has(job.id));

  // Auto-select the first job once the list loads, so the page is never blank.
  useEffect(() => {
    if (selectedId) return;
    const first = jobs[0];
    if (first) setSelectedId(first.id);
  }, [jobs, selectedId]);

  useEffect(() => {
    if (selectedId) localStorage.setItem(SELECTED_KEY, selectedId);
  }, [selectedId]);

  // Batch selection is scoped to the loaded rows: a filter change starts clean,
  // and a refreshed list only keeps ids that are still selectable.
  useEffect(() => {
    setPicked(new Set());
  }, [statusFilter]);

  useEffect(() => {
    setPicked((current) => {
      if (current.size === 0) return current;
      const allowed = new Set(selectableJobs.map((job) => job.id));
      const next = new Set([...current].filter((id) => allowed.has(id)));
      return next.size === current.size ? current : next;
    });
  }, [selectableJobs]);

  const enterBatch = () => {
    setPicked(new Set());
    setBatchMode(true);
  };

  const exitBatch = () => {
    setPicked(new Set());
    setBatchMode(false);
    setConfirmBatchDelete(false);
  };

  const togglePick = useCallback((job: Job) => {
    setPicked((current) => {
      const next = new Set(current);
      if (next.has(job.id)) next.delete(job.id);
      else next.add(job.id);
      return next;
    });
  }, []);

  const toggleAll = () => {
    setPicked(
      allSelectableSelected ? new Set() : new Set(selectableJobs.map((job) => job.id)),
    );
  };

  const remember = useCallback((job: Job) => {
    void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    void queryClient.invalidateQueries({ queryKey: ["job", job.id] });
    setSelectedId(job.id);
  }, [queryClient]);

  const cancel = useMutation({
    mutationFn: (id: string) => api.cancelJob(id),
    onSuccess: (result) => {
      toast.warn("已请求取消", result.job.title);
      remember(result.job);
    },
    onError: (error) => toast.error("取消失败", error instanceof ApiError ? error.message : String(error)),
  });

  const retry = useMutation({
    mutationFn: (id: string) => api.retryJob(id),
    onSuccess: (result) => {
      toast.success("已重新入队", result.job.id);
      remember(result.job);
    },
    onError: (error) => toast.error("重试失败", error instanceof ApiError ? error.message : String(error)),
  });

  const reveal = useMutation({
    mutationFn: (id: string) => api.revealJob(id),
    onError: (error) => toast.error("无法定位产物", error instanceof ApiError ? error.message : String(error)),
  });

  const remove = useMutation({
    mutationFn: (id: string) => api.deleteJob(id),
    onSuccess: (result) => {
      toast.success("任务已删除", result.jobId);
      // The dialog is controlled: closing it is our job, not the mutation's.
      setConfirmDelete(false);
      setSelectedId(null);
      queryClient.removeQueries({ queryKey: ["job", result.jobId] });
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    },
    onError: (error) => toast.error("删除失败", error instanceof ApiError ? error.message : String(error)),
  });

  const removeMany = useMutation({
    mutationFn: (ids: string[]) => api.batchDeleteJobs(ids),
    onSuccess: async (result) => {
      for (const id of result.deleted) {
        queryClient.removeQueries({ queryKey: ["job", id] });
      }
      // Refresh before clearing the detail selection so the auto-select effect
      // sees the new list instead of re-picking a just-deleted first row.
      await queryClient.invalidateQueries({ queryKey: ["jobs"] });
      setConfirmBatchDelete(false);
      if (selectedId && result.deleted.includes(selectedId)) setSelectedId(null);
      if (result.failed.length === 0) {
        setPicked(new Set());
        setBatchMode(false);
        toast.success(
          "已删除任务",
          `共 ${result.deletedCount} 个任务记录与日志已删除`,
        );
      } else {
        setPicked(new Set(result.failed.map((item) => item.id)));
        const reasons = [...new Set(result.failed.map((item) => item.message).filter(Boolean))]
          .slice(0, 2)
          .join("；");
        toast.warn(
          `已删除 ${result.deletedCount} 个任务，${result.failed.length} 个失败`,
          reasons || "未删除的项目已保留",
        );
      }
    },
    onError: (error) => {
      setConfirmBatchDelete(false);
      toast.error(
        "批量删除失败",
        error instanceof ApiError ? error.message : String(error),
      );
    },
  });

  const selected = jobQuery.data ?? jobs.find((item) => item.id === selectedId) ?? null;
  const busy = cancel.isPending || retry.isPending || removeMany.isPending;

  return (
    <div className="page queue-page">
      <div className="queue-head">
        <div>
          <h2>任务队列</h2>
          <p className="muted small">同一时刻只跑一个任务；取消会终止整棵进程树。</p>
        </div>
        <div className="row gap-2">
          {!batchMode && (
            <Button
              variant="secondary"
              size="sm"
              icon={<Trash2 size={13} />}
              onClick={enterBatch}
              disabled={jobs.length === 0}
            >
              批量删除
            </Button>
          )}
          <Tooltip content="重新读取队列">
            <span>
              <Button
                variant="ghost"
                size="sm"
                icon={<RefreshCw size={13} />}
                onClick={() => void jobsQuery.refetch()}
                loading={jobsQuery.isFetching}
              >
                刷新
              </Button>
            </span>
          </Tooltip>
        </div>
      </div>

      {jobsQuery.isError && (
        <EmptyState
          icon={<ListVideo size={20} />}
          title="无法读取队列"
          description={jobsQuery.error instanceof ApiError ? jobsQuery.error.message : "请检查本地服务是否仍在运行。"}
          actions={<Button onClick={() => void jobsQuery.refetch()}>重试</Button>}
        />
      )}

      <div className="queue-layout">
        <JobList
          jobs={jobs}
          selectedId={selectedId}
          statusFilter={statusFilter}
          onSelect={setSelectedId}
          onFilter={setStatusFilter}
          loading={jobsQuery.isLoading}
          batchMode={batchMode}
          pickedIds={picked}
          onTogglePick={togglePick}
          toolbar={
            batchMode ? (
              <SelectionBar
                count={batchIds.length}
                allSelected={allSelectableSelected}
                canSelectAll={selectableJobs.length > 0}
                onToggleAll={toggleAll}
                onDelete={() => setConfirmBatchDelete(true)}
                onExit={exitBatch}
                deleting={removeMany.isPending}
                hint={
                  jobs.some((job) => !isDeletableJob(job))
                    ? "运行中 / 排队中的任务不可选"
                    : undefined
                }
              />
            ) : undefined
          }
        />

        <div className="queue-detail-col">
          <div className="queue-detail-toolbar">
            <QueueActions
              job={selected}
              busy={busy}
              onCancel={() => selected && cancel.mutate(selected.id)}
              onRetry={() => selected && retry.mutate(selected.id)}
              onReveal={() => selected && reveal.mutate(selected.id)}
              onDelete={() => setConfirmDelete(true)}
            />
            {jobQuery.isFetching && <Spinner size={13} />}
          </div>

          {!selected ? (
            <EmptyDetail />
          ) : (
            <JobDetail
              job={selected}
              logs={logsQuery.data?.lines ?? []}
              logsLoading={logsQuery.isLoading}
              onReveal={() => selected && reveal.mutate(selected.id)}
              onOpenLibrary={() => {
                window.location.hash = "#/library";
              }}
            />
          )}
        </div>
      </div>

      <ConfirmDialog
        open={confirmDelete}
        onOpenChange={setConfirmDelete}
        title="删除任务记录"
        description={`将删除任务「${selected?.title ?? ""}」的记录与日志。已生成的文件不会被删除。`}
        confirmLabel="删除"
        tone="danger"
        loading={remove.isPending}
        onConfirm={() => selected && remove.mutate(selected.id)}
      />

      <ConfirmDialog
        open={confirmBatchDelete}
        onOpenChange={setConfirmBatchDelete}
        title="删除选中的任务记录"
        description={`将删除已选 ${batchIds.length} 个已结束任务的记录与日志；已生成的文件不会被删除。运行中 / 排队中的任务不可选中。`}
        confirmLabel={`删除 ${batchIds.length} 个任务`}
        tone="danger"
        loading={removeMany.isPending}
        onConfirm={() => {
          if (batchIds.length > 0) removeMany.mutate(batchIds);
        }}
      />
    </div>
  );
}
