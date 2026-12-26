import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { Command, FlaskConical, Layers, ListChecks, Play, TriangleAlert } from "lucide-react";
import { api, ApiError } from "../lib/api";
import type { BatchRequest, Bootstrap, Spec, SpecIssue } from "../lib/types";
import { useCommandPreview, useModes, usePresets, useServe, useValidation } from "../lib/queries";
import {
  DEFAULT_MODE,
  MODE_EXAMPLE_ID,
  applyFix,
  isAutoFixable,
  isNormalizationOf,
  mergeServerFixes,
  specKey,
} from "../lib/spec";
import { inpaintHash, queueHash } from "../lib/router";
import { compareVersion } from "../lib/format";
import { useWorkbench } from "../stores/workbench";
import { toast } from "../stores/toasts";
import { Badge, Button, Card, CardBody, ConfirmDialog, Spinner, Tooltip, usePageMeta } from "../components/ui";
import { ModePicker } from "../components/workbench/ModePicker";
import { AssetSlots } from "../components/workbench/AssetSlots";
import { PromptEditor } from "../components/workbench/PromptEditor";
import { ParamsPanel } from "../components/workbench/ParamsPanel";
import { CommandModal, IssueModal, IssueSummary } from "../components/workbench/IssueList";
import { CommandPreviewPanel } from "../components/workbench/CommandPreview";
import { DraftBar } from "../components/workbench/DraftBar";
import { BatchModal } from "../components/workbench/BatchModal";
import { PresetMenu } from "../components/workbench/PresetMenu";

const DEBOUNCE_MS = 350;

export function GeneratePage({
  bootstrap,
  onNavigate,
}: {
  bootstrap: Bootstrap;
  onNavigate: (hash: string) => void;
}) {
  usePageMeta("生成工作台", "选素材 · 写提示词 · 校验 · 命令预览");

  const promptRefs = compareVersion(bootstrap.engine.active?.version, "0.5.20") >= 0;

  const modesQuery = useModes();
  const spec = useWorkbench((state) => state.spec);
  const ideogramMode = spec?.mode === "ideogram";
  const draftId = useWorkbench((state) => state.draftId);
  const dirty = useWorkbench((state) => state.dirty);
  const title = useWorkbench((state) => state.title);
  const setSpec = useWorkbench((state) => state.setSpec);
  const loadDraft = useWorkbench((state) => state.loadDraft);
  const startNew = useWorkbench((state) => state.startNew);
  const markSaved = useWorkbench((state) => state.markSaved);
  const setSaving = useWorkbench((state) => state.setSaving);
  const queryClient = useQueryClient();
  // `tela serve` owns the GPU while it runs; the workbench asks before stealing
  // it back instead of letting the two engines fight over VRAM.
  const serveQuery = useServe();
  const serveRunning = Boolean(serveQuery.data?.serve.running);
  const [serveConflictOpen, setServeConflictOpen] = useState(false);

  const [initError, setInitError] = useState("");
  const [issueOpen, setIssueOpen] = useState(false);
  const [commandOpen, setCommandOpen] = useState(false);
  const [debounced, setDebounced] = useState<Spec | null>(null);
  const [recommended, setRecommended] = useState<Spec | null>(null);
  const [switchingMode, setSwitchingMode] = useState<string | null>(null);
  const adoptedRef = useRef<string>("");

  // -- bootstrap: load "main" draft, else fall back to mode defaults ----
  useEffect(() => {
    if (spec || !modesQuery.data) return;
    let cancelled = false;
    api
      .draft("main")
      .then((result) => {
        if (!cancelled) loadDraft(result.draft);
      })
      .catch(async () => {
        try {
          const result = await api.defaults(DEFAULT_MODE);
          if (cancelled) return;
          startNew(result.spec);
          // Keep the recommended snapshot so "恢复推荐" works before any edit.
          const rec = await api.defaults(result.spec.mode);
          if (!cancelled) setRecommended(rec.spec);
        } catch (error) {
          if (!cancelled) setInitError(error instanceof ApiError ? error.message : "无法创建草稿");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [loadDraft, modesQuery.data, spec, startNew]);

  // -- debounce spec changes before hitting the backend ----------------
  useEffect(() => {
    if (!spec) return;
    const timer = window.setTimeout(() => setDebounced(spec), DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [spec]);

  const validation = useValidation(debounced);
  const preview = useCommandPreview(debounced, debounced !== null);
  const issues = validation.data?.issues ?? [];
  const summary = validation.data?.summary;

  // Validation answers about `debounced`; if the user just edited the spec, that
  // answer describes an older spec. Treat "stale" as "still checking" so the
  // Start button cannot act on a verdict that no longer applies.
  const validationStale = debounced === null || specKey(debounced) !== specKey(spec ?? null);
  const validating = validationStale || validation.isFetching;
  const effectiveSummary = validationStale ? undefined : summary;

  useEffect(() => {
    if (validation.data) useWorkbench.getState().setIssues(validation.data.issues);
  }, [validation.data]);

  // -- adopt server-side snapping exactly once per distinct result -----
  // The backend snaps frames/size and fills defaults. Only adopt a verdict that
  // actually describes the spec we sent.
  //
  // This must ignore placeholder data: `placeholderData: previous` keeps showing
  // the last verdict while the new key loads, so without this guard the previous
  // spec got adopted right after a change and the UI visibly reverted (the
  // "click once, it snaps back" bug).
  useEffect(() => {
    if (validation.isPlaceholderData) return;
    const normalized = validation.data?.spec;
    const current = useWorkbench.getState().spec;
    if (!normalized || !current || !debounced) return;
    if (specKey(debounced) !== specKey(current)) return;
    // The response must describe the spec we sent, not some earlier one.
    if (specKey(normalized) !== specKey(debounced) && !isNormalizationOf(normalized, debounced)) return;
    const incoming = specKey(normalized);
    if (incoming === specKey(current)) return;
    if (adoptedRef.current === incoming) return;
    adoptedRef.current = incoming;
    setSpec(mergeServerFixes(debounced, normalized, current));
  }, [debounced, setSpec, validation.data, validation.isPlaceholderData]);

  // -- autosave: 1.2s after the last edit ------------------------------
  const save = useMutation({
    mutationFn: (payload: { id: string; title: string; spec: Spec }) =>
      api.saveDraft(payload.id, payload.spec, payload.title),
    onMutate: () => setSaving(true),
    onSuccess: (result) => {
      markSaved(result.draft);
      void queryClient.invalidateQueries({ queryKey: ["drafts"] });
    },
    onError: (error) => {
      setSaving(false);
      toast.error("自动保存失败", error instanceof ApiError ? error.message : String(error));
    },
  });

  useEffect(() => {
    if (!spec || !dirty) return;
    const timer = window.setTimeout(() => {
      save.mutate({ id: draftId, title, spec });
    }, 1200);
    return () => window.clearTimeout(timer);
    // `save` is a stable mutation object; only spec/dirty/title should retrigger.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dirty, draftId, spec, title]);

  // -- mode switch: adopt the mode's recommended defaults --------------
  const switchingModeRef = useRef<string | null>(null);
  const switchMode = useCallback(
    async (mode: string) => {
      const base = useWorkbench.getState().spec ?? spec;
      if (!base || mode === base.mode) return;
      // Ref, not state: the guard must see concurrent clicks immediately.
      if (switchingModeRef.current) return;
      switchingModeRef.current = mode;
      setSwitchingMode(mode);
      try {
        const result = await api.defaults(mode);
        setRecommended(result.spec);
        // Re-read: the user may have edited while the request was in flight.
        const current = useWorkbench.getState().spec ?? base;
        // Ideogram hides the H3-only controls (`promptOnly` / ref sizes, frame
        // slots, negative prompt), so leaving their values behind would block
        // validation with no in-place fix; drop them when entering that mode.
        const enteringIdeogram = mode === "ideogram";
        const sameFamily = (current.mode === "ideogram") === enteringIdeogram;
        // Keep assets + prompt; take the mode's sampling/output/quant defaults.
        setSpec({
          ...result.spec,
          refs: enteringIdeogram
            ? current.refs.map((ref) => ({ id: ref.id, kind: ref.kind, path: ref.path }))
            : current.refs,
          firstFrame: enteringIdeogram ? "" : current.firstFrame,
          lastFrame: enteringIdeogram ? "" : current.lastFrame,
          prompt: enteringIdeogram
            ? { ...current.prompt, negative: "" }
            : current.prompt,
          model: {
            ...result.spec.model,
            checkpoint: current.model.checkpoint,
            loras: current.model.loras,
            // H3 modes share an encoder choice; Ideogram has its own 8B encoder,
            // so do not carry an H3 selection across the family boundary.
            textEncoder: sameFamily ? (current.model.textEncoder ?? "") : "",
          },
          output: { ...result.spec.output, dir: current.output.dir, name: current.output.name, seed: current.output.seed },
        });
      } catch (error) {
        toast.error("切换模式失败", error instanceof ApiError ? error.message : String(error));
      } finally {
        switchingModeRef.current = null;
        setSwitchingMode(null);
      }
    },
    [setSpec, spec],
  );

  const restoreRecommended = useCallback(() => {
    const base = useWorkbench.getState().spec ?? spec;
    if (!base) return;
    const recommendedBase = recommended;
    if (!recommendedBase) return;
    setSpec({ ...base, sampling: recommendedBase.sampling });
    toast.info("已恢复该模式推荐的采样参数");
  }, [recommended, setSpec, spec]);

  const fixIssue = useCallback(
    (issue: SpecIssue) => {
      const base = useWorkbench.getState().spec ?? spec;
      if (!base || !isAutoFixable(issue)) return;
      setSpec(applyFix(base, issue));
      toast.info("已应用修复", issue.fix?.label);
    },
    [setSpec, spec],
  );

  const loadById = useCallback(
    async (id: string) => {
      try {
        const result = await api.draft(id);
        loadDraft(result.draft);
      } catch (error) {
        toast.error("无法读取草稿", error instanceof ApiError ? error.message : String(error));
      }
    },
    [loadDraft],
  );

  const newDraft = useCallback(async () => {
    try {
      const result = await api.defaults(spec?.mode ?? DEFAULT_MODE);
      startNew(result.spec, "main", "主草稿");
      setRecommended(result.spec);
      void queryClient.invalidateQueries({ queryKey: ["drafts"] });
    } catch (error) {
      toast.error("无法新建草稿", error instanceof ApiError ? error.message : String(error));
    }
  }, [queryClient, spec?.mode, startNew]);

  // -- start a render --------------------------------------------------
  const startJob = useCallback(async (options?: { ignoreServe?: boolean }) => {
    if (!spec) return;
    if (serveRunning && !options?.ignoreServe) {
      setServeConflictOpen(true);
      return;
    }
    // Always validate the spec that is on screen right now. Relying on the
    // debounced verdict meant the first click did nothing after an edit (the
    // button still reflected the previous spec), which read as "needs two clicks".
    let verdict = effectiveSummary;
    if (!verdict) {
      try {
        const fresh = await api.validate(spec);
        verdict = fresh.summary;
        queryClient.setQueryData(["validate", specKey(spec)], fresh);
      } catch (error) {
        toast.error("无法完成校验", error instanceof ApiError ? error.message : String(error));
        return;
      }
    }
    if ((verdict.block ?? 0) > 0) {
      setIssueOpen(true);
      toast.warn("还有阻断项", "修掉阻断项后才能开始生成");
      return;
    }
    try {
      const result = await api.createJob(spec, title);
      toast.success("已加入队列", result.job.id);
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
      onNavigate(queueHash(result.job.id));
    } catch (error) {
      if (error instanceof ApiError) {
        toast.error("无法开始生成", error.detail ? `${error.message}：${error.detail}` : error.message);
      } else {
        toast.error("无法开始生成", String(error));
      }
    }
  }, [effectiveSummary, onNavigate, queryClient, serveRunning, spec, title]);

  const startPending = useRef(false);
  const startOnce = useCallback(() => {
    if (startPending.current) return;
    startPending.current = true;
    void startJob().finally(() => {
      startPending.current = false;
    });
  }, [startJob]);

  const stopServeAndStart = useMutation({
    mutationFn: () => api.stopServe(),
    onSuccess: () => {
      setServeConflictOpen(false);
      void queryClient.invalidateQueries({ queryKey: ["serve"] });
      void queryClient.invalidateQueries({ queryKey: ["validate"] });
      toast.info("tela serve 已停止", "继续入队本次渲染");
      void startJob({ ignoreServe: true });
    },
    onError: (error) =>
      toast.error("无法停止 tela serve", error instanceof ApiError ? error.message : String(error)),
  });

  // -- batch seed sweep ------------------------------------------------
  const [batchOpen, setBatchOpen] = useState(false);
  const batchPending = useRef(false);

  const runBatch = useCallback(
    async (payload: Omit<BatchRequest, "spec">) => {
      if (!spec || batchPending.current) return;
      if (serveRunning) {
        toast.warn("tela serve 正在运行", "批量生成会与 serve 争抢显存；请先在服务页停止");
        return;
      }
      if ((effectiveSummary?.block ?? 0) > 0) {
        setIssueOpen(true);
        toast.warn("还有阻断项", "修掉阻断项后才能批量生成");
        return;
      }
      batchPending.current = true;
      try {
        const seed = spec.output.seed;
        const result = await api.batchJobs({
          spec,
          title: title || "批量",
          ...payload,
          seed: seed >= 0 ? seed : undefined,
        });
        setBatchOpen(false);
        toast.success(
          `已入队 ${result.count} 个任务`,
          payload.failurePolicy === "stop" ? "失败即停" : "失败继续",
        );
        void queryClient.invalidateQueries({ queryKey: ["jobs"] });
        onNavigate(queueHash(result.jobs[0]?.id ?? ""));
      } catch (error) {
        toast.error("批量入队失败", error instanceof ApiError ? error.message : String(error));
      } finally {
        batchPending.current = false;
      }
    },
    [effectiveSummary, onNavigate, queryClient, serveRunning, spec, title],
  );

  // -- Ctrl+Enter starts the render ------------------------------------
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
        event.preventDefault();
        if (((effectiveSummary?.block) ?? 0) > 0) {
          setIssueOpen(true);
          toast.warn("还有阻断项", "修掉阻断项后才能开始生成");
          return;
        }
        startOnce();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [effectiveSummary, startOnce]);

  const modeMeta = modesQuery.data?.modes.find((mode) => mode.id === (spec?.mode ?? ""));
  const blockCount = effectiveSummary?.block ?? 0;
  const warnCount = effectiveSummary?.warn ?? 0;
  const infoCount = effectiveSummary?.info ?? 0;
  const valid = effectiveSummary?.ok ?? false;
  const checking = validating || preview.isFetching;

  const issueGroups = useMemo(() => summarizeLevels(issues), [issues]);
  if (initError) {
    return (
      <div className="page">
        <Card>
          <CardBody>
            <h2>工作台无法初始化</h2>
            <p className="muted">{initError}</p>
            <div className="row gap-2">
              <Button variant="primary" onClick={() => window.location.reload()}>
                重新加载
              </Button>
              <Button variant="ghost" onClick={() => onNavigate("#/settings/engine")}>
                检查引擎
              </Button>
            </div>
          </CardBody>
        </Card>
      </div>
    );
  }

  if (!spec || !modesQuery.data) {
    return (
      <div className="page workbench-loading">
        <Spinner size={18} /> 正在读取模式与草稿…
      </div>
    );
  }

  // 局部重绘 has a dedicated canvas/mask page; a draft that still carries the
  // mode must not render the workbench form (which cannot express it).
  if (spec.mode === "inpaint") {
    return (
      <div className="page">
        <Card>
          <CardBody>
            <div className="workbench-head">
              <div>
                <h2>局部重绘已迁移到工具页</h2>
                <p className="muted small">
                  局部重绘 / FaceFix 现在使用带画布、遮罩预览与结果对比的独立页面。
                </p>
              </div>
              <Button variant="primary" onClick={() => onNavigate(inpaintHash())}>
                打开局部重绘
              </Button>
            </div>
          </CardBody>
        </Card>
      </div>
    );
  }

  return (
    <div className="page workbench-page">
      <div className="workbench-head">
        <div>
          <h2>{modeMeta?.label ?? spec.mode}</h2>
          <p className="muted small">{modeMeta?.description ?? "未识别的模式"}</p>
        </div>
        <div className="row gap-2 wrap">
          <Badge tone="accent">{spec.mode}</Badge>
          <Badge tone="neutral">{modeMeta?.output ?? "mp4"}</Badge>
          {bootstrap.app.dev && <Badge tone="warn">DEV</Badge>}
          <ExampleButton mode={spec.mode} onLoad={setSpec} />
        </div>
      </div>

      <DraftBar spec={spec} onLoad={(id) => void loadById(id)} onNew={() => void newDraft()} />

      <PresetMenu spec={spec} title={title} />

      <div className="workbench-grid">
        <div className="workbench-col">
          <ModePicker
            modes={modesQuery.data.modes}
            current={spec.mode}
            pending={switchingMode}
            onSelect={(mode) => void switchMode(mode)}
          />
          <AssetSlots
            spec={spec}
            onChange={setSpec}
            inputs={modeMeta?.inputs ?? null}
            modeLabel={modeMeta?.label ?? ""}
            promptRefs={promptRefs}
            showPromptOnly={!ideogramMode}
            showSizeInput={!ideogramMode}
          />
          <PromptEditor
            spec={spec}
            onChange={setSpec}
            notice={issues.find((issue) => issue.code === "V28_WINDOW_PROMPT_BEATS") ?? null}
            windowPlan={validation.data?.windowPlan ?? null}
            showToolbar={!ideogramMode}
            showOptimize={!ideogramMode}
            showNegative={!ideogramMode}
            showMeta={!ideogramMode}
            mentions={!ideogramMode}
          />
        </div>
        <div className="workbench-col is-side">
          <ParamsPanel spec={spec} onChange={setSpec} recommended={recommended} onRestoreRecommended={restoreRecommended} />
        </div>
      </div>

      <div className={clsx("workbench-footer", blockCount > 0 && "has-block")}>
        <IssueSummary
          block={blockCount}
          warn={warnCount}
          info={infoCount}
          ok={valid}
          onOpen={() => setIssueOpen(true)}
        />
        {checking && <Spinner size={13} />}
        <span className="muted small">
          {validating
            ? "正在校验当前参数…"
            : issueGroups.block > 0
              ? `${issueGroups.block} 阻断项需要修复`
              : "阻断项为 0 时才允许出片"}
        </span>
        <span className="spacer" />
        <Button variant="ghost" icon={<ListChecks size={14} />} onClick={() => setIssueOpen(true)}>
          校验详情
        </Button>
        {validation.data?.estimate && (
          <Tooltip content={validation.data.estimate.notes.join(" · ")}>
            <span className={clsx("estimate-chip", `is-${validation.data.estimate.level}`)}>
              ≈ {(validation.data.estimate.vramPeakMb / 1024).toFixed(1)} GB ·{" "}
              {estLabel(validation.data.estimate.seconds)}
            </span>
          </Tooltip>
        )}
        <Button variant="secondary" icon={<Command size={14} />} onClick={() => setCommandOpen(true)}>
          命令预览
        </Button>
        <Button
          variant="ghost"
          icon={<Layers size={14} />}
          onClick={() => setBatchOpen(true)}
          disabled={blockCount > 0}
        >
          批量
        </Button>
        {/* Only a *known* block disables the button. While a fresh verdict is
            still arriving the click must work: startOnce validates the current
            spec itself, so no click is swallowed. */}
        <Tooltip
          content={
            blockCount > 0
              ? "先修掉阻断项"
              : checking
                ? "正在校验，点击会先确认最新结果"
                : "入队并跳到任务队列（Ctrl+Enter）"
          }
        >
          <span>
            <Button
              variant="primary"
              icon={checking && blockCount === 0 ? <Spinner size={14} /> : <Play size={15} />}
              onClick={startOnce}
              disabled={blockCount > 0}
            >
              开始生成
            </Button>
          </span>
        </Tooltip>
      </div>

      <p className="muted small row gap-1">
        <TriangleAlert size={12} />
        「开始生成」会用当前 Spec 入队并跳到队列页；取消、日志与失败诊断在队列页查看。
      </p>

      <BatchModal open={batchOpen} onOpenChange={setBatchOpen} spec={spec} onRun={runBatch} pending={batchPending.current} />

      <ConfirmDialog
        open={serveConflictOpen}
        onOpenChange={setServeConflictOpen}
        title="tela serve 正在运行"
        description="本地渲染和 serve 会争抢同一块显存。停止服务再入队本次任务？正在执行的 API 请求会中断。"
        confirmLabel="停止 serve 并继续"
        tone="danger"
        loading={stopServeAndStart.isPending}
        onConfirm={() => stopServeAndStart.mutate()}
      />

      <IssueModal open={issueOpen} onOpenChange={setIssueOpen} issues={issues} onFix={fixIssue} onNavigate={onNavigate} />
      <CommandModal open={commandOpen} onOpenChange={setCommandOpen}>
        <CommandPreviewPanel result={preview.data} loading={preview.isFetching} spec={spec ?? undefined} />
      </CommandModal>
    </div>
  );
}

/**
 * "载入示例" next to the mode title: restores the mode's built-in example preset.
 * The preset is looked up by `MODE_EXAMPLE_ID[mode]` from the same `usePresets()`
 * cache the recipe menu uses. It is disabled rather than hidden while the list
 * is loading or failing, so the affordance does not pop into place mid-session.
 * Only the spec is replaced (never the mode) — the current mode already matches.
 */
function ExampleButton({ mode, onLoad }: { mode: string; onLoad: (spec: Spec) => void }) {
  const presetsQuery = usePresets();
  const exampleId = MODE_EXAMPLE_ID[mode];
  if (!exampleId) return null;
  const preset = (presetsQuery.data ?? []).find((item) => item.id === exampleId);
  const reason = presetsQuery.isError
    ? "配方读取失败，无法载入示例"
    : !preset
      ? "示例尚未读取完成"
      : `载入「${preset.title}」，会覆盖当前参数`;
  return (
    <Tooltip content={reason}>
      <span>
        <Button
          variant="ghost"
          size="sm"
          icon={<FlaskConical size={13} />}
          disabled={!preset}
          onClick={() => {
            if (!preset) return;
            onLoad(preset.spec);
            toast.info("已载入示例参数", preset.title);
          }}
        >
          载入示例
        </Button>
      </span>
    </Tooltip>
  );
}

function summarizeLevels(issues: SpecIssue[]): { block: number; warn: number; info: number } {  const result = { block: 0, warn: 0, info: 0 };
  for (const issue of issues) {
    if (issue.level === "block") result.block += 1;
    else if (issue.level === "warn") result.warn += 1;
    else result.info += 1;
  }
  return result;
}

/** Compact duration for the estimate chip. */
function estLabel(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return "—";
  if (seconds < 60) return `${Math.round(seconds)}s`;
  const minutes = Math.floor(seconds / 60);
  const rest = Math.round(seconds % 60);
  if (minutes < 60) return `${minutes}m${String(rest).padStart(2, "0")}s`;
  const hours = Math.floor(minutes / 60);
  return `${hours}h${String(minutes % 60).padStart(2, "0")}m`;
}
