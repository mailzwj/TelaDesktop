import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  BookOpen,
  CheckCircle2,
  Clapperboard,
  Cloud,
  Cpu,
  FileDown,
  Film,
  Images,
  Mic,
  Layers,
  ListTree,
  LockKeyhole,
  Play,
  RefreshCw,
  ScrollText,
  Square,
  Wand2,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import type { DirectorAsset, DirectorOptions, DirectorProject, DirectorShot, DirectorThinkingLevel, MinimalProfile } from "../lib/types";
import { DIRECTOR_HASH } from "../lib/router";
import {
  Badge,
  Button,
  Card,
  CardBody,
  CopyButton,
  EmptyState,
  Field,
  ImageLightbox,
  Input,
  InlineAlert,
  Modal,
  Progress,
  Select,
  Spinner,
  Switch,
  usePageMeta,
} from "../components/ui";
import { useDirectorStream } from "../stores/director";
import { selfLiftStageAt, selfLiftStageLabel, selfLiftStagePlan } from "../lib/spec";
import { OutlineView } from "../components/director/OutlineView";
import { ScriptView } from "../components/director/ScriptView";
import { ModelReadDialog } from "../components/models/ModelReadDialog";
import { toast } from "../stores/toasts";

const STAGE_KEYS = ["g0", "outline", "script", "assets", "shots", "compile", "render"] as const;
type StageKey = (typeof STAGE_KEYS)[number];
const STAGE_LABELS: Record<StageKey, string> = {

  g0: "锁卡",
  outline: "大纲",
  script: "剧本",
  assets: "资产",
  shots: "分镜",
  compile: "提示词",
  render: "渲染",
};
const NEXT_STAGE: Partial<Record<StageKey, StageKey>> = {
  g0: "outline",
  outline: "script",
  script: "assets",
  assets: "shots",
  shots: "compile",
  compile: "render",
};
const STATUS_LABEL: Record<string, string> = {
  idle: "未开始",
  ready: "可编辑",
  running: "生成中",
  done: "已完成",
  confirmed: "已确认",
  failed: "失败",
  stale: "已过期",
};
const ROLE_LABEL: Record<string, string> = {
  character: "角色",
  scene: "场景",
  prop: "道具",
  frame: "帧锚",
};

// The bundled forest-laoli-h3 skill defines exactly these four style bases; the
// labels spell out its wording (真人 / 3D·半写实 / 手绘 / 水墨) and the hint
// records the shot-grammar consequence each base has.
const STYLE_BASES = [
  {
    value: "BASE_LIVE",
    label: "真人 / 写实",
    hint: "电影级实拍质感；脸部特写可正面平视（不超过特写总数的 1/3）。",
  },
  {
    value: "BASE_ANIME",
    label: "3D / 半写实",
    hint: "三维 / 半写实渲染；脸部特写默认禁用平视正面，须带角度（正面对峙须写明理由）。",
  },
  {
    value: "BASE_2D",
    label: "手绘 2D",
    hint: "二维手绘动画风格；脸部特写以风格化为准，同场连用不超过 2 次。",
  },
  {
    value: "BASE_INK",
    label: "水墨",
    hint: "水墨 / 国风笔触；规则同手绘 2D，脸部特写不是主力景别。",
  },
] as const;

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.detail ? `${error.message}（${error.detail}）` : error.message;
  return error instanceof Error ? error.message : "操作失败";
}

function isCancelled(error: unknown): boolean {
  return error instanceof ApiError && error.code === "LLM_CANCELLED";
}

function serviceHost(url: string): string {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

function selectedRenderModel(project: DirectorProject, profile: MinimalProfile | undefined) {
  const checkpoints = profile?.checkpoints ?? [];
  const value =
    project.render.checkpoint ||
    checkpoints.find((item) => item.selected)?.value ||
    profile?.defaultCheckpoint ||
    "";
  const item = checkpoints.find((entry) => entry.value === value);
  return { value, name: item?.name || value || "默认主模型", item };
}

function shortModelName(value: string, max = 28) {
  const name = value.replace(/\.safetensors$/i, "");
  return name.length > max ? `${name.slice(0, max - 1)}…` : name;
}

const SHOT_STATUS_LABEL: Record<string, string> = {
  pending: "等待中",
  queued: "排队中",
  rendering: "渲染中",
  succeeded: "已完成",
  failed: "失败",
  cancelled: "已取消",
  interrupted: "已中断",
};

const SHOT_STATUS_TONE: Record<string, "success" | "info" | "danger" | "warn" | "neutral"> = {
  pending: "neutral",
  queued: "info",
  rendering: "info",
  succeeded: "success",
  failed: "danger",
  cancelled: "warn",
  interrupted: "warn",
};

const LOCAL_STATE_LABEL: Record<string, string> = {
  stopped: "未启动",
  starting: "启动中",
  ready: "运行中",
  stopping: "停止中",
  failed: "启动失败",
};

function statusTone(status: string): "success" | "info" | "danger" | "warn" | "neutral" {
  if (status === "done" || status === "confirmed") return "success";
  if (status === "running") return "info";
  if (status === "failed") return "danger";
  if (status === "stale") return "warn";
  return "neutral";
}

export function DirectorPage({
  projectId,
  onNavigate,
}: {
  projectId: string;
  onNavigate: (hash: string) => void;
}) {
  usePageMeta("导演台", "锁卡 → 大纲 → 剧本 → 资产 → 分镜 → 提示词 → 渲染");
  const queryClient = useQueryClient();
  const [stage, setStage] = useState<StageKey>("g0");
  const projectQuery = useQuery({
    queryKey: ["director-project", projectId],
    queryFn: () => api.directorProject(projectId),
    refetchInterval: (query) => {
      const data = query.state.data?.project;
      const running = Boolean(data && Object.values(data.stages || {}).some((value) => value === "running"));
      return running ? 1500 : false;
    },
  });
  const optionsQuery = useQuery({ queryKey: ["director-options"], queryFn: () => api.directorOptions() });
  const renderCheckpoint = projectQuery.data?.project?.render?.checkpoint ?? "";
  const renderProfileQuery = useQuery({
    queryKey: ["director-render-profile", projectId, renderCheckpoint],
    queryFn: () => api.minimalProfile("ref2va-multi", renderCheckpoint),
    enabled: stage === "render" && Boolean(projectQuery.data?.project),
    staleTime: 30_000,
  });
  const renderJobId =
    projectQuery.data?.project?.shots?.find((shot) => shot.status === "rendering" && shot.jobId)?.jobId ?? "";
  const renderJobQuery = useQuery({
    queryKey: ["director-render-job", renderJobId],
    queryFn: () => api.job(renderJobId),
    enabled: stage === "render" && Boolean(renderJobId),
    refetchInterval: renderJobId ? 1000 : false,
  });
  const llmStatusQuery = useQuery({
    queryKey: ["llm"],
    queryFn: api.llm,
    staleTime: 0,
    refetchInterval: 4000,
  });
  const llmStatus = llmStatusQuery.data;
  const project = projectQuery.data?.project;
  const options = optionsQuery.data;
  const renderProfile = renderProfileQuery.data?.profile;
  const selectedRenderCheckpoint = project ? selectedRenderModel(project, renderProfile) : null;
  const stream = useDirectorStream();
  const streamHere = stream.projectId === projectId && stream.stage === stage;

  const act = useMutation({
    mutationFn: (fn: () => Promise<unknown>) => fn(),
    onError: (error) => {
      if (isCancelled(error)) return;
      toast.error("操作失败", errorText(error));
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: ["director-project", projectId] });
    },
  });
  const call = useCallback((fn: () => Promise<unknown>) => act.mutate(fn), [act]);
  const exportFeed = useMutation({
    mutationFn: () => api.directorExportFeed(projectId),
    onSuccess: (data) => {
      toast.success("投喂包已导出", `${data.files.length} 个文件 · ${data.dir}`);
      void queryClient.invalidateQueries({ queryKey: ["director-project", projectId] });
      void api.reveal(data.dir).catch(() => undefined);
    },
    onError: (error) => toast.error("导出失败", errorText(error)),
  });
  const cancelLlm = useMutation({
    mutationFn: () => api.directorCancelLlm(projectId),
    onSuccess: (data) => {
      if (data.cancelled) {
        toast.success("正在终止生成");
        useDirectorStream.getState().reset();
      }
    },
    onError: (error) => toast.error("终止失败", errorText(error)),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: ["director-project", projectId] });
    },
  });

  const [anchorOpen, setAnchorOpen] = useState(false);
  const [renderReadOpen, setRenderReadOpen] = useState(false);
  const [previewAsset, setPreviewAsset] = useState<DirectorAsset | null>(null);
  const [anchorName, setAnchorName] = useState("");
  const [anchorPrompt, setAnchorPrompt] = useState("");
  const [edit, setEdit] = useState<Record<string, { seed: string; prompt: string }>>({});
  const [voiceBusy, setVoiceBusy] = useState<string>("");
  const [compileAllBusy, setCompileAllBusy] = useState(false);

  useEffect(() => {
    if (!project) return;
    setEdit((current) => {
      const next: Record<string, { seed: string; prompt: string }> = {};
      for (const item of project.assets.items) {
        next[item.id] = {
          seed: current[item.id]?.seed ?? String(item.seed ?? ""),
          prompt: current[item.id]?.prompt ?? item.prompt,
        };
      }
      return next;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [project?.id]);

  const running = useMemo(
    () => Boolean(project && Object.values(project.stages || {}).some((value) => value === "running")),
    [project],
  );
  const llmRunning = useMemo(
    () =>
      Boolean(
        project &&
          ["outline", "script", "shots", "compile"].some(
            (name) => (project.stages || {})[name] === "running",
          ),
      ),
    [project],
  );
  const canCancelLlm = llmRunning || (streamHere && stream.status === "streaming");

  if (projectQuery.isLoading) {
    return (
      <div className="page">
        <Spinner />
      </div>
    );
  }
  if (projectQuery.isError || !project) {
    return (
      <div className="page director-page">
        <Card>
          <CardBody>
            <EmptyState
              title="导演项目不存在"
              description={errorText(projectQuery.error)}
              actions={
                <Button onClick={() => onNavigate(DIRECTOR_HASH)} icon={<ArrowLeft size={14} />}>
                  返回列表
                </Button>
              }
            />
          </CardBody>
        </Card>
      </div>
    );
  }

  const stages = project.stages || {};
  const renderFixed = renderProfile?.fixed;
  const selfLift = project.render.selfLift;
  const renderSelfLift = selfLiftStagePlan({
    sampling: { steps: project.render.steps },
    latentUpscale: {
      enabled: selfLift.enabled,
      stage1Steps: selfLift.stage1Steps,
      scale: selfLift.scale,
      targetWidth: 0,
      targetHeight: 0,
    },
    output: { aspect: project.g0.aspect, megapixels: project.render.megapixels },
  });
  const renderReadItems = [
    { label: "主模型", value: selectedRenderCheckpoint?.name || "默认主模型" },
    {
      label: "LoRA",
      value: renderFixed ? `${renderFixed.lora} · ${renderFixed.loraMode} · ${renderFixed.loraStrength}` : project.render.lora || "按默认模型组合",
    },
    { label: "采样器", value: project.render.sampler || renderFixed?.sampler || "euler" },
    { label: "步数", value: String(project.render.steps || renderFixed?.steps || 8) },
    {
      label: "SelfLift",
      value: renderSelfLift
        ? `启用 · ${renderSelfLift.stage1Steps}+${renderSelfLift.stage2Steps} · ${renderSelfLift.scale}× · 首段 ${renderSelfLift.base.width}×${renderSelfLift.base.height} ${renderSelfLift.stage1Steps} 步 → 目标 ${renderSelfLift.target.width}×${renderSelfLift.target.height} ${renderSelfLift.stage2Steps} 步`
        : `${selfLift.enabled ? "启用" : "关闭"} · ${renderFixed?.stage1Steps ?? 5}+${renderFixed?.stage2Steps ?? 3} · ${selfLift.scale}×（默认 ${renderFixed?.scale ?? 2}×）`,
    },
    { label: "DiT 精度", value: project.render.quantDit || renderFixed?.quantDit || "int8" },
    {
      label: "画幅 / 分辨率",
      value: `当前 ${project.g0.aspect} / ${project.render.megapixels} MP；默认 ${renderFixed?.aspect ?? "9:16"} / ${renderFixed?.megapixels ?? 0.5} MP`,
    },
    { label: "时长", value: `按分镜段 4–15 s；默认 ${renderFixed?.durationS ?? 5} s` },
    { label: "音频", value: "generate（逐段生成后合成保留）" },
    { label: "帧数", value: "导演帧网格：6 s=158 帧，8 s=192 帧" },
    { label: "seed / 元数据", value: "-1 / none" },
  ];
  const renderShots = [...project.shots].sort((a, b) => a.index - b.index);
  const renderTotal = renderShots.length;
  const renderDone = renderShots.filter((shot) => shot.status === "succeeded").length;
  const activeRenderShot = renderShots.find((shot) => shot.status === "rendering" || shot.status === "queued");
  const renderJob = renderJobQuery.data?.job;
  const activePct =
    typeof renderJob?.progress?.pct === "number"
      ? Math.max(0, Math.min(100, renderJob.progress.pct))
      : null;
  const overallPct = renderTotal
    ? Math.min(100, ((renderDone + (activePct ?? 0) / 100) / renderTotal) * 100)
    : 0;
  const renderFailedShot = renderShots.find((shot) => shot.status === "failed");
  const renderStopped = renderShots.some((shot) => shot.status === "cancelled" || shot.status === "interrupted");
  const allShotsDone = renderTotal > 0 && renderDone === renderTotal;
  const renderStatus = stages.render || "idle";
  let renderState = "尚未开始";
  let renderDetail = renderTotal ? `共 ${renderTotal} 段` : "";
  if (renderStatus === "running") {
    if (allShotsDone) {
      renderState = "正在合成成片";
      renderDetail = "各分镜已完成，正在拼接成片并保留音轨";
    } else if (activeRenderShot) {
      renderState = `正在渲染第 ${activeRenderShot.index} 段`;
      renderDetail = `已完成 ${renderDone} / ${renderTotal} 段`;
    } else {
      renderState = "正在准备渲染";
      renderDetail = `已完成 ${renderDone} / ${renderTotal} 段`;
    }
  } else if (renderStatus === "failed" || renderFailedShot) {
    renderState = "渲染失败";
    renderDetail = renderFailedShot?.error || "请查看分镜错误并重跑";
  } else if (renderStopped && !allShotsDone) {
    renderState = "渲染已停止";
    renderDetail = `已完成 ${renderDone} / ${renderTotal} 段`;
  } else if (allShotsDone) {
    renderState = "渲染完成";
    renderDetail = `共 ${renderTotal} 段`;
  } else if (renderDone > 0) {
    renderState = "已渲染部分片段";
    renderDetail = `已完成 ${renderDone} / ${renderTotal} 段`;
  }
  const activeProgress =
    activePct !== null && activeRenderShot
      ? `第 ${activeRenderShot.index} 段 ${renderJob?.progress?.phase || "生成中"} ${activePct}%${
          typeof renderJob?.progress?.step === "number" && typeof renderJob?.progress?.total === "number"
            ? ` · 第 ${renderJob.progress.step} / ${renderJob.progress.total} 步`
            : ""
        }`
      : "";
  const activeSelfLift = selfLiftStagePlan(renderJob?.spec);
  const activeSelfLiftStage = activeSelfLift
    ? selfLiftStageAt(activeSelfLift, renderJob?.progress?.step)
    : null;
  const activeSelfLiftPhase = activeSelfLift
    ? activeSelfLiftStage === 1
      ? `首段 ${selfLiftStageLabel(activeSelfLift, 1)}`
      : activeSelfLiftStage === 2
        ? `目标段 ${selfLiftStageLabel(activeSelfLift, 2)}`
        : ""
    : "";
  const canStage = (name: StageKey) => stages[name] !== "running" && !running;
  const thinkingLevel: DirectorThinkingLevel = project.llm?.thinking ?? "off";
  const saveThinking = (value: DirectorThinkingLevel) => {
    void queryClient.setQueryData(
      ["director-project", projectId],
      (old: { project?: DirectorProject } | undefined) => {
        if (!old?.project) return old;
        return { ...old, project: { ...old.project, llm: { thinking: value } } };
      },
    );
    call(() => api.directorPatch(projectId, { llm: { thinking: value } }));
  };

  const saveG0 = (patch: Record<string, unknown>) => call(() => api.directorPatch(projectId, patch));

  const pickVoice = async (asset: DirectorAsset) => {
    if (voiceBusy) return;
    try {
      const picked = await api.pick({
        kind: "file",
        title: `选择角色音色参考：${asset.name}`,
        filters: [{ label: "音频", pattern: "*.wav;*.mp3;*.flac;*.m4a;*.aac;*.ogg;*.opus" }],
      });
      const path = picked.paths[0] || "";
      if (!path) return;
      setVoiceBusy(asset.id);
      await api.directorAssetVoice(projectId, asset.id, path);
      toast.success("已绑定音色参考", asset.name);
      void queryClient.invalidateQueries({ queryKey: ["director-project", projectId] });
    } catch (error) {
      toast.error("绑定音色失败", errorText(error));
    } finally {
      setVoiceBusy("");
    }
  };

  const clearVoice = async (asset: DirectorAsset) => {
    if (voiceBusy) return;
    setVoiceBusy(asset.id);
    try {
      await api.directorAssetVoice(projectId, asset.id, "");
      toast.success("已移除音色参考", asset.name);
      void queryClient.invalidateQueries({ queryKey: ["director-project", projectId] });
    } catch (error) {
      toast.error("移除音色失败", errorText(error));
    } finally {
      setVoiceBusy("");
    }
  };

  const compileAll = async () => {
    if (compileAllBusy || !canStage("compile")) return;
    setCompileAllBusy(true);
    try {
      await api.directorCompileAll(projectId, { thinking: thinkingLevel });
      toast.success("全部提示词已生成");
    } catch (error) {
      if (!isCancelled(error)) toast.error("一键生成失败", errorText(error));
    } finally {
      setCompileAllBusy(false);
      void queryClient.invalidateQueries({ queryKey: ["director-project", projectId] });
    }
  };
  const confirm = (name: StageKey) =>
    act.mutate(() => api.directorConfirm(projectId, name), {
      onSuccess: () => {
        const next = NEXT_STAGE[name];
        if (next) setStage(next);
      },
    });
  const reopen = (name: StageKey) => call(() => api.directorReopen(projectId, name));
  const generateOutline = () => {
    useDirectorStream.getState().begin(projectId, "outline", thinkingLevel);
    act.mutate(() => api.directorStage(projectId, "outline", { thinking: thinkingLevel }), {
      onSuccess: () => useDirectorStream.getState().finish(),
      onError: (error) => {
        if (isCancelled(error)) useDirectorStream.getState().reset();
        else useDirectorStream.getState().finish(errorText(error));
      },
    });
  };
  const generateScript = () => {
    useDirectorStream.getState().begin(projectId, "script", thinkingLevel);
    act.mutate(() => api.directorStage(projectId, "script", { thinking: thinkingLevel }), {
      onSuccess: () => useDirectorStream.getState().finish(),
      onError: (error) => {
        if (isCancelled(error)) useDirectorStream.getState().reset();
        else useDirectorStream.getState().finish(errorText(error));
      },
    });
  };
  const generateAssets = () => {
    useDirectorStream.getState().begin(projectId, "assets", thinkingLevel);
    act.mutate(() => api.directorStage(projectId, "assets/extract", { thinking: thinkingLevel }), {
      onSuccess: () => useDirectorStream.getState().finish(),
      onError: (error) => {
        if (isCancelled(error)) useDirectorStream.getState().reset();
        else useDirectorStream.getState().finish(errorText(error));
      },
    });
  };
  const generateShots = () => {
    useDirectorStream.getState().begin(projectId, "shots", thinkingLevel);
    act.mutate(() => api.directorStage(projectId, "shots/split", { thinking: thinkingLevel }), {
      onSuccess: () => useDirectorStream.getState().finish(),
      onError: (error) => {
        if (isCancelled(error)) useDirectorStream.getState().reset();
        else useDirectorStream.getState().finish(errorText(error));
      },
    });
  };
  const streamShowsReasoning = (stream.thinkingLevel || thinkingLevel) !== "off";
  let modelService: {
    kind: "local" | "cloud" | "off";
    label: string;
    model: string;
    state: string;
    endpoint: string;
  } | null = null;
  if (llmStatus) {
    if (llmStatus.provider === "local") {
      const local = llmStatus.local;
      const state = !local.installed ? "未安装" : LOCAL_STATE_LABEL[local.state] || local.state;
      modelService = {
        kind: "local",
        label: "本地 llama.cpp",
        model: local.modelLabel || local.runningModelLabel || "未选择模型",
        state: local.modelPendingRestart ? `${state} · 切换模型需重启` : state,
        endpoint: local.port ? `127.0.0.1:${local.port}` : "",
      };
    } else if (llmStatus.provider === "cloud") {
      modelService = {
        kind: "cloud",
        label: "云端 OpenAI 兼容",
        model: llmStatus.cloud.model || "未填写模型",
        state: llmStatus.cloud.keySet ? "已配置" : "缺少 API Key",
        endpoint: serviceHost(llmStatus.cloud.baseUrl || llmStatus.cloud.endpoint),
      };
    } else {
      modelService = {
        kind: "off",
        label: "未启用模型服务",
        model: "",
        state: "未配置",
        endpoint: "",
      };
    }
  }

  const streamNoun =
    stage === "shots" ? "分镜" : stage === "assets" ? "资产" : stage === "script" ? "剧本" : "大纲";
  const pendingAssetCount = project.assets.items.filter(
    (item) => Boolean(item.slot) && !item.textOnly && ["pending", "failed"].includes(item.status),
  ).length;
  const scriptCheckStreaming = stage === "script" && project.entry === "script";
  const assetStreaming = stage === "assets";
  const shotsStreaming = stage === "shots";
  const streamRunningLabel = scriptCheckStreaming
    ? "正在体检剧本"
    : assetStreaming
      ? "正在抽取资产"
      : shotsStreaming
        ? "正在切分镜"
        : `正在生成${streamNoun}`;
  const streamDoneLabel = scriptCheckStreaming
    ? "剧本体检完成"
    : assetStreaming
      ? "资产已抽取"
      : shotsStreaming
        ? "分镜已切分"
        : `${streamNoun}已生成`;
  const streamFailedLabel = scriptCheckStreaming
    ? "剧本体检失败"
    : assetStreaming
      ? "资产抽取失败"
      : shotsStreaming
        ? "分镜切分失败"
        : `${streamNoun}生成失败`;
  const streamIdleLabel = scriptCheckStreaming
    ? "剧本体检"
    : assetStreaming
      ? "资产抽取"
      : shotsStreaming
        ? "分镜切分"
        : streamNoun;
  const streamRetryLabel = scriptCheckStreaming
    ? "剧本体检"
    : assetStreaming
      ? "抽取资产"
      : shotsStreaming
        ? "切分镜"
        : `生成${streamNoun}`;
  const streamWaitingLabel = scriptCheckStreaming
    ? "等待模型输出体检 JSON…"
    : assetStreaming
      ? "等待模型输出资产 JSON…"
      : shotsStreaming
        ? "等待模型输出分镜 JSON…"
        : `等待模型输出${streamNoun} JSON…`;
  const streamPanel =
    streamHere && stream.status !== "idle" ? (
      <section
        className={`director-stream is-${stream.status}`}
        aria-live="polite"
        aria-busy={stream.status === "streaming"}
      >
        <header className="director-stream-head">
          <div className="row gap-2">
            {stream.status === "streaming" ? (
              <Spinner size={14} />
            ) : (
              <span className={`director-stream-dot is-${stream.status}`} aria-hidden />
            )}
            <strong>
              {stream.status === "streaming"
                ? streamRunningLabel
                : stream.status === "done"
                  ? streamDoneLabel
                  : stream.status === "failed"
                    ? streamFailedLabel
                    : streamIdleLabel}
            </strong>
            {stream.elapsedMs > 0 && (
              <span className="muted small tabular">{Math.round(stream.elapsedMs / 100) / 10} s</span>
            )}
          </div>
          {stream.phase && (
            <span className="muted small" role="status">
              {stream.phase}
            </span>
          )}
        </header>
        <div className="director-stream-grid">
          <div className="director-stream-pane">
            <div className="director-stream-pane-head">
              <strong>{streamShowsReasoning ? "思考过程" : "阶段进度"}</strong>
              <span className="muted small">
                {streamShowsReasoning ? (stream.thinking ? "模型推理" : "阶段进度") : "关闭思考"}
              </span>
            </div>
            <StreamText
              text={
                streamShowsReasoning
                  ? stream.thinking || stream.phases.join("\n") || stream.phase
                  : stream.phases.join("\n") || stream.phase
              }
              placeholder="等待模型推理或阶段进度…"
            />
          </div>
          <div className="director-stream-pane">
            <div className="director-stream-pane-head">
              <strong>生成结果</strong>
              <span className="muted small">实时输出</span>
            </div>
            <StreamText
              text={stream.content}
              placeholder={stream.status === "streaming" ? streamWaitingLabel : "暂无输出"}
            />
          </div>
        </div>
        {!streamShowsReasoning && stream.thinking && (
          <InlineAlert tone="warn" title="模型仍返回了推理内容">
            {llmStatus?.provider === "local" && modelService
              ? `本次已选择「关闭思考」，并向本地模型 ${modelService.model} 发送了预算 0，但模型仍返回了推理内容；该模型的对话模板可能不支持关闭思考。`
              : llmStatus?.provider === "cloud" && modelService
                ? `本次已选择「关闭思考」，云端端点（${modelService.model}）仍返回了推理内容；该端点可能不支持关闭思考或忽略了该参数。`
                : "本次已选择「关闭思考」，但模型仍返回了推理内容；当前模型服务可能不支持关闭思考。"}{" "}
            推理内容已折叠，仅显示阶段进度。
          </InlineAlert>
        )}
        {stream.status === "failed" && (
          <InlineAlert tone="danger" title="生成失败">
            {stream.error || `模型没有返回可用的${streamNoun}。`} 可修改输入或点击「{streamRetryLabel}」重试。
          </InlineAlert>
        )}
      </section>
    ) : null;

  return (
    <div className="page director-page">
      <header className="director-head">
        <div className="director-head-main">
          <div className="director-title-row">
            <Button variant="ghost" size="sm" icon={<ArrowLeft size={14} />} onClick={() => onNavigate(DIRECTOR_HASH)}>
              返回
            </Button>
            <h2>{project.title}</h2>
            <Badge tone="accent">{project.entry === "idea" ? "链 1 · 一句话创意" : "链 2 · 已有剧本"}</Badge>
            {running && <Spinner size={14} />}
          </div>
          <p className="muted small">
            当前阶段：{STAGE_LABELS[stage]} · 共 {STAGE_KEYS.length} 步
          </p>
        </div>
        <div className="director-head-actions">
          {canCancelLlm && (
            <Button
              variant="danger"
              size="sm"
              icon={<Square size={12} />}
              loading={cancelLlm.isPending}
              onClick={() => cancelLlm.mutate()}
            >
              终止生成
            </Button>
          )}
          <label
            className="director-thinking"
            title="作用于导演台所有大模型阶段（大纲 / 剧本 / 资产抽取 / 分镜 / 编译）。本地模型按思维预算映射；云端按 reasoning_effort 映射，端点不支持该字段时会自动回退。"
          >
            <span>思考强度</span>
            <Select
              className="director-thinking-select"
              aria-label="思考强度"
              value={thinkingLevel}
              disabled={running || act.isPending}
              onChange={(event) => saveThinking(event.target.value as DirectorThinkingLevel)}
            >
              <option value="off">关闭思考</option>
              <option value="low">低</option>
              <option value="medium">中</option>
              <option value="high">高</option>
            </Select>
          </label>
        </div>
      </header>

      <div className="director-model-bar" aria-label="当前模型服务">
        <span className="director-model-bar-title">当前模型服务</span>
        {modelService ? (
          <>
            <span className={`director-model-kind is-${modelService.kind}`}>
              {modelService.kind === "local" ? <Cpu size={13} /> : <Cloud size={13} />}
              {modelService.label}
            </span>
            {modelService.model && <strong className="director-model-name">{modelService.model}</strong>}
            <span
              className={`director-model-state ${
                modelService.state.startsWith("运行中") || modelService.state === "已配置"
                  ? "is-ready"
                  : modelService.state.startsWith("启动中")
                    ? "is-pending"
                    : modelService.state === "启动失败"
                      ? "is-failed"
                      : ""
              }`}
            >
              {modelService.state}
            </span>
            {modelService.endpoint && <span className="director-model-endpoint">{modelService.endpoint}</span>}
          </>
        ) : (
          <Spinner size={12} />
        )}
        <button type="button" className="director-model-change" onClick={() => onNavigate("#/settings/prompt")}>
          更换模型
        </button>
      </div>

      <nav aria-label="导演流程" className="wb-card director-steps-card">
        <header className="wb-card-head">
          <Layers size={15} />
          <h3>导演流程</h3>
          <span className="muted small">
            当前阶段：{STAGE_LABELS[stage]} · 共 {STAGE_KEYS.length} 步
          </span>
        </header>
        <div className="wb-card-body director-steps-body">
          <ol className="director-steps">
            {STAGE_KEYS.map((name, index) => {
              const status = stages[name] || "idle";
              const complete = status === "confirmed" || status === "done";
              return (
                <li
                  key={name}
                  className={`director-step ${stage === name ? "is-current" : ""} ${complete ? "is-complete" : ""}`}
                >
                  <button
                    type="button"
                    className="director-step-button"
                    aria-current={stage === name ? "step" : undefined}
                    aria-label={`${STAGE_LABELS[name]}（${STATUS_LABEL[status] || status}）`}
                    onClick={() => setStage(name)}
                  >
                    <span className="director-step-index" aria-hidden>
                      {complete ? "✓" : index + 1}
                    </span>
                    <span className="director-step-body">
                      <span className="director-step-label">{STAGE_LABELS[name]}</span>
                      <span className={`director-step-status tone-${statusTone(status)}`}>
                        <span className="director-step-dot" aria-hidden />
                        {STATUS_LABEL[status] || status}
                      </span>
                    </span>
                  </button>
                </li>
              );
            })}
          </ol>
        </div>
      </nav>

      {stage === "g0" && (
        <StageCard icon={<LockKeyhole size={15} />} title="G0 锁卡" hint="画幅 · 时长档 · 画风基底 · 段缝 · 空间锚点">
          <div className="director-field-grid">
            <Field label="画幅">
              <Select
                value={project.g0.aspect}
                onChange={(event) => saveG0({ g0: { ...project.g0, aspect: event.target.value } })}
              >
                <option value="9:16">9:16</option>
                <option value="16:9">16:9</option>
              </Select>
            </Field>
            <Field label="时长档（秒）">
              <Select
                value={String(project.g0.durationTier)}
                onChange={(event) => saveG0({ g0: { ...project.g0, durationTier: Number(event.target.value) } })}
              >
                {[4, 5, 8, 12, 15].map((value) => (
                  <option key={value} value={value}>
                    {value}
                  </option>
                ))}
              </Select>
            </Field>
            <Field
              label="画风基底"
              hint={
                STYLE_BASES.find((item) => item.value === project.g0.styleBase)?.hint ||
                "决定后续机位规则：真人 / 写实、3D / 半写实、手绘 2D、水墨。"
              }
            >
              <Select
                aria-label="画风基底"
                value={project.g0.styleBase}
                onChange={(event) => saveG0({ g0: { ...project.g0, styleBase: event.target.value } })}
              >
                <option value="">请选择</option>
                {STYLE_BASES.map((item) => (
                  <option key={item.value} value={item.value}>
                    {item.label}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="段缝">
              <Select
                value={project.g0.seam}
                onChange={(event) => saveG0({ g0: { ...project.g0, seam: event.target.value } })}
              >
                <option value="hard-cut">硬切</option>
                <option value="tail-anchor">尾帧锚</option>
                <option value="empty-transition">空镜过渡</option>
              </Select>
            </Field>
          </div>
          <h3 className="director-subhead">空间锚点</h3>
          <div className="director-field-grid">
            <Field label="固定物（逗号分隔）">
              <Input
                defaultValue={project.space.furniture.join("，")}
                onBlur={(event) =>
                  saveG0({
                    space: {
                      ...project.space,
                      furniture: event.target.value
                        .split(/[，,]/)
                        .map((value) => value.trim())
                        .filter(Boolean),
                    },
                  })
                }
              />
            </Field>
            <Field label="方位词（逗号分隔）">
              <Input
                defaultValue={project.space.directions.join("，")}
                onBlur={(event) =>
                  saveG0({
                    space: {
                      ...project.space,
                      directions: event.target.value
                        .split(/[，,]/)
                        .map((value) => value.trim())
                        .filter(Boolean),
                    },
                  })
                }
              />
            </Field>
          </div>
          <StageFooter>
            <Button
              variant="primary"
              loading={act.isPending}
              disabled={!canStage("g0")}
              icon={<CheckCircle2 size={14} />}
              onClick={() => confirm("g0")}
            >
              确认锁卡
            </Button>
            <Button variant="ghost" onClick={() => reopen("g0")} disabled={!canStage("g0")}>
              打回重开
            </Button>
          </StageFooter>
        </StageCard>
      )}

      {stage === "outline" && (
        <StageCard icon={<ListTree size={15} />} title="大纲" hint="一句话故事 · 分集卡片 · 空间锚点建议">
          {streamPanel}
          {project.outline ? (
            <OutlineView outline={project.outline} />
          ) : (
            <EmptyState title="还没有大纲" description="点击「生成大纲」调用现有提示词助手。" />
          )}
          <StageFooter>
            <Button
              variant="primary"
              loading={act.isPending}
              disabled={!canStage("outline")}
              onClick={generateOutline}
            >
              生成大纲
            </Button>
            <Button onClick={() => confirm("outline")} disabled={!canStage("outline")}>
              确认并继续
            </Button>
            <Button variant="ghost" onClick={() => reopen("outline")} disabled={!canStage("outline")}>
              打回重开
            </Button>
          </StageFooter>
        </StageCard>
      )}

      {stage === "script" && (
        <StageCard icon={<ScrollText size={15} />} title="剧本" hint="分集场次卡片 · 分镜段卡片 · 剧本体检">
          {streamPanel}
          {project.entry === "script" && (
            <InlineAlert tone={project.scriptCheck.status === "skipped" ? "warn" : "info"} title="剧本体检">
              {project.scriptCheck.status === "skipped"
                ? `已跳过（${project.scriptCheck.at}）`
                : project.scriptCheck.status === "done"
                  ? `已完成，${project.scriptCheck.issues.length} 条问题`
                  : "尚未体检"}
            </InlineAlert>
          )}
          {project.script ? (
            <ScriptView script={project.script} />
          ) : (
            <EmptyState title="还没有剧本" description="点击「生成剧本 / 体检」。" />
          )}
          <StageFooter>
            <Button
              variant="primary"
              loading={act.isPending}
              disabled={!canStage("script")}
              onClick={generateScript}
            >
              {project.entry === "script" ? "剧本体检" : "生成剧本"}
            </Button>
            {project.entry === "script" && (
              <Button
                variant="ghost"
                disabled={!canStage("script")}
                onClick={() => call(() => api.directorScriptSkip(projectId))}
              >
                跳过体检
              </Button>
            )}
            <Button onClick={() => confirm("script")} disabled={!canStage("script")}>
              确认并继续
            </Button>
            <Button variant="ghost" onClick={() => reopen("script")} disabled={!canStage("script")}>
              打回重开
            </Button>
          </StageFooter>
        </StageCard>
      )}

      {stage === "assets" && (
        <StageCard
          icon={<Images size={15} />}
          title={`资产（${project.assets.budget} 图预算）`}
          hint="图槽 · Ideogram 纯文生图 → RelayVSR ×2"
        >
          {streamPanel}
            <p className="muted small">
              已用 {project.assets.items.filter((item) => item.slot).length} / {project.assets.budget} 个图槽。
              资产图 = Ideogram 纯文生图 → RelayVSR ×2。
            </p>
            <p className="muted small">
              第一步「抽取资产」只生成资产清单与出图提示词；第二步用行内「生成」单图出图，或点「生成全部图」。
              当前待生成 {pendingAssetCount} 张。
            </p>
            {options && (!options.ideogram.ready || !options.upscale.ready) && (
              <InlineAlert tone="danger" title="出图依赖缺失">
                {[options.ideogram.reason, options.upscale.reason].filter(Boolean).join("；")}
              </InlineAlert>
            )}
            {project.assets.items.length === 0 ? (
              <EmptyState title="还没有资产清单" description="先「抽取资产」。" />
            ) : (
              <table className="director-table director-asset-table">
                <thead>
                  <tr>
                    <th>槽位</th>
                    <th>角色</th>
                    <th>名称</th>
                    <th>seed</th>
                    <th>状态</th>
                    <th>预览</th>
                    <th>音色参考</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {project.assets.items.map((item: DirectorAsset) => (
                    <tr key={item.id}>
                      <td>{item.slot ?? "文字档"}</td>
                      <td>{ROLE_LABEL[item.role] || item.role}</td>
                      <td>{item.name}</td>
                      <td>
                        <Input
                          value={edit[item.id]?.seed ?? ""}
                          onChange={(event) =>
                            setEdit((current) => ({
                              ...current,
                              [item.id]: { ...(current[item.id] || { prompt: item.prompt }), seed: event.target.value },
                            }))
                          }
                        />
                      </td>
                      <td>
                        <Badge tone={statusTone(item.status)}>{item.status}</Badge>
                      </td>
                      <td>
                        {item.image.path ? (
                          <button
                            type="button"
                            className="asset-thumb-btn"
                            onClick={() => setPreviewAsset(item)}
                            aria-label={`查看大图：${item.name}`}
                            title="点击查看大图"
                          >
                            <img
                              src={api.mediaUrl(item.image.path)}
                              alt={item.name}
                              style={{ width: 72, height: 72, objectFit: "cover" }}
                            />
                          </button>
                        ) : (
                          <span className="muted small">—</span>
                        )}
                      </td>
                      <td className="director-voice-cell">
                        {item.role === "character" ? (
                          item.voice?.path ? (
                            <div className="director-voice">
                              <span className="director-voice-name" title={item.voice.path}>
                                {item.voice.name || "音色参考"}
                              </span>
                              <audio
                                className="director-voice-player"
                                controls
                                controlsList="nodownload"
                                preload="metadata"
                                src={api.mediaUrl(item.voice.path)}
                              />
                              <div className="row gap-1">
                                <Button
                                  size="sm"
                                  variant="ghost"
                                  loading={voiceBusy === item.id}
                                  onClick={() => void pickVoice(item)}
                                >
                                  更换
                                </Button>
                                <Button
                                  size="sm"
                                  variant="ghost"
                                  disabled={voiceBusy === item.id}
                                  onClick={() => void clearVoice(item)}
                                >
                                  移除
                                </Button>
                              </div>
                            </div>
                          ) : (
                            <Button
                              size="sm"
                              icon={<Mic size={13} />}
                              loading={voiceBusy === item.id}
                              onClick={() => void pickVoice(item)}
                            >
                              添加音色
                            </Button>
                          )
                        ) : (
                          <span className="muted small">仅角色可绑定</span>
                        )}
                      </td>
                      <td>
                        <Button
                          size="sm"
                          disabled={!item.slot || item.textOnly}
                          onClick={() =>
                            call(() =>
                              api.directorAssetRegenerate(projectId, item.id, {
                                seed: edit[item.id]?.seed ? Number(edit[item.id].seed) : undefined,
                                prompt: edit[item.id]?.prompt,
                              }),
                            )
                          }
                        >
                          {item.image.path ? "重出" : "生成"}
                        </Button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            <StageFooter>
              <Button
                variant="primary"
                loading={act.isPending}
                disabled={!canStage("assets")}
                onClick={generateAssets}
              >
                抽取资产
              </Button>
              <Button
                loading={act.isPending}
                disabled={!canStage("assets") || pendingAssetCount === 0}
                onClick={() => call(() => api.directorAssetsGenerate(projectId))}
              >
                生成全部图
              </Button>
              <Button onClick={() => setAnchorOpen(true)}>新增帧锚图</Button>
              <Button onClick={() => confirm("assets")} disabled={!canStage("assets")}>
                确认并继续
              </Button>
              <Button variant="ghost" onClick={() => reopen("assets")} disabled={!canStage("assets")}>
                打回重开
              </Button>
            </StageFooter>
          </StageCard>
      )}

      <Modal
        open={anchorOpen}
        onOpenChange={setAnchorOpen}
        title="新增帧锚图"
        description="帧锚图用于锁定首帧或构图；会占用一个 9 图预算槽。"
        size="md"
        footer={
          <>
            <Button variant="ghost" onClick={() => setAnchorOpen(false)}>
              取消
            </Button>
            <Button
              disabled={!anchorName.trim() || !anchorPrompt.trim()}
              onClick={() => {
                const next = {
                  items: [
                    ...project.assets.items,
                    {
                      role: "frame",
                      name: anchorName,
                      anchor: "first",
                      prompt: anchorPrompt,
                      definition: anchorPrompt,
                      seed: null,
                    },
                  ],
                  budget: project.assets.budget,
                  warnings: [],
                };
                setAnchorName("");
                setAnchorPrompt("");
                setAnchorOpen(false);
                saveG0({ assets: next });
              }}
            >
              添加帧锚
            </Button>
          </>
        }
      >
        <Field label="名称">
          <Input value={anchorName} onChange={(event) => setAnchorName(event.target.value)} />
        </Field>
        <Field label="出图提示词" hint="可多行填写主体、构图、光线、风格与禁止项。">
          <textarea
            className="input textarea"
            rows={6}
            value={anchorPrompt}
            onChange={(event) => setAnchorPrompt(event.target.value)}
            placeholder="例如：稻田水边，小孩蹲着，手指伸进泥水，水面浮起铜扣和半湿信件…"
          />
        </Field>
      </Modal>

      <ImageLightbox
        open={previewAsset !== null}
        onOpenChange={(open) => {
          if (!open) setPreviewAsset(null);
        }}
        src={previewAsset ? api.mediaUrl(previewAsset.image.path) : ""}
        alt={previewAsset?.name || ""}
        title="资产预览"
        caption={previewAsset ? `${ROLE_LABEL[previewAsset.role] || previewAsset.role} · ${previewAsset.name}` : ""}
      />

      <ModelReadDialog
        open={renderReadOpen}
        onOpenChange={setRenderReadOpen}
        title={
          <span className="row gap-2">
            <BookOpen size={18} /> 渲染 · 必读
          </span>
        }
        description="生成视频的模型组合、默认参数、依赖模型与目录结构。"
        items={renderReadItems}
        dependencies={renderProfile?.dependencies ?? []}
        modelsRoot={renderProfile?.modelsRoot ?? ""}
        selectedCheckpointName={selectedRenderCheckpoint?.name}
        onOpenAssets={() => onNavigate("#/assets")}
      />

      {stage === "shots" && (
        <StageCard icon={<Film size={15} />} title="分镜段" hint="段卡 · 镜头切分 · 环境声 / 音乐">
          {streamPanel}
          {project.shots.length === 0 ? (
            <EmptyState title="还没有分镜段" description="点击「切分镜」。" />
          ) : (
              <div className="director-stack">
                {project.shots.map((shot: DirectorShot) => (
                  <div key={shot.index} className="wb-card">
                    <header className="wb-card-head">
                      <strong>
                        段 {shot.index} · {shot.title}
                      </strong>
                      <Badge>{shot.durationS}s</Badge>
                      <Badge>{shot.cuts.length} 镜</Badge>
                    </header>
                    <div className="wb-card-body">
                      {shot.cuts.map((cut) => (
                        <p key={cut.n} className="small">
                          [{cut.n}] {cut.at.toFixed(2)}s · {cut.framing} · {cut.angle} · {cut.camera} — {cut.action}
                        </p>
                      ))}
                      <p className="muted small">环境声：{shot.ambient || "—"} · 音乐：{shot.music}</p>
                    </div>
                  </div>
                ))}
              </div>
            )}
            <StageFooter>
              <Button
                variant="primary"
                loading={act.isPending}
                disabled={!canStage("shots")}
                onClick={generateShots}
              >
                切分镜
              </Button>
              <Button onClick={() => confirm("shots")} disabled={!canStage("shots")}>
                确认并继续
              </Button>
              <Button variant="ghost" onClick={() => reopen("shots")} disabled={!canStage("shots")}>
                打回重开
              </Button>
            </StageFooter>
          </StageCard>
      )}

      {stage === "compile" && (
        <StageCard
          icon={<Wand2 size={15} />}
          title="H3 提示词"
          hint="逐段生成 · 可手改正文 · 过期后需重新生成"
          headExtra={
            <Button
              size="sm"
              variant="primary"
              icon={<Wand2 size={14} />}
              loading={compileAllBusy}
              disabled={!canStage("compile") || project.shots.length === 0 || compileAllBusy}
              onClick={() => void compileAll()}
            >
              一键生成全部
            </Button>
          }
        >
          {project.shots.length === 0 ? (
              <EmptyState title="没有分镜段" description="先完成分镜。" />
            ) : (
              <div className="director-stack">
                {project.shots.map((shot) => (
                  <div key={shot.index} className="wb-card director-shot-card">
                    <header className="wb-card-head">
                      <strong>
                        段 {shot.index} · {shot.title}
                      </strong>
                      {shot.prompt.stale && <Badge tone="warn">过期</Badge>}
                      {shot.prompt.defects.length > 0 && <Badge tone="danger">{shot.prompt.defects.length} 缺陷</Badge>}
                      <Button
                        size="sm"
                        className="director-shot-generate"
                        icon={<Wand2 size={13} />}
                        loading={act.isPending && !compileAllBusy}
                        disabled={!canStage("compile") || compileAllBusy}
                        onClick={() => call(() => api.directorCompile(projectId, shot.index, { thinking: thinkingLevel }))}
                      >
                        生成
                      </Button>
                    </header>
                    <div className="wb-card-body">
                      <textarea
                        className="input textarea mono"
                        rows={12}
                        value={shot.prompt.text}
                        onChange={(event) => {
                          const value = event.target.value;
                          void queryClient.setQueryData(
                            ["director-project", projectId],
                            (old: { project?: DirectorProject } | undefined) => {
                              if (!old?.project) return old;
                              return {
                                project: {
                                  ...old.project,
                                  shots: old.project.shots.map((item) =>
                                    item.index === shot.index
                                      ? { ...item, prompt: { ...item.prompt, text: value } }
                                      : item,
                                  ),
                                },
                              };
                            },
                          );
                        }}
                        onBlur={(event) =>
                          call(() => api.directorPatchShot(projectId, shot.index, { promptText: event.target.value }))
                        }
                      />
                    </div>
                  </div>
                ))}
              </div>
            )}
            <StageFooter>
              <Button variant="primary" onClick={() => confirm("compile")} disabled={!canStage("compile")}>
                确认提示词
              </Button>
              <Button variant="ghost" onClick={() => reopen("compile")} disabled={!canStage("compile")}>
                打回重开
              </Button>
            </StageFooter>
          </StageCard>
      )}

      {stage === "render" && (
        <StageCard
          icon={<Clapperboard size={15} />}
          title="渲染"
          hint="基础模型 · 分辨率 · SelfLift · 逐段状态"
        >
            <div className="render-combo render-combo-row">
              <span className="render-combo-title">生成模型组合</span>
              <span title={selectedRenderCheckpoint?.name || "默认主模型"}>
                <Badge tone="accent" className="render-combo-badge">
                  {shortModelName(selectedRenderCheckpoint?.name || "默认主模型")}
                </Badge>
              </span>
              {(project.render.lora || renderFixed?.lora) && (
                <span title={project.render.lora || renderFixed?.lora}>
                  <Badge tone="neutral" className="render-combo-badge">
                    LoRA {shortModelName(project.render.lora || renderFixed?.lora || "")}
                  </Badge>
                </span>
              )}
              <Badge tone="neutral">
                {project.render.sampler || renderFixed?.sampler || "euler"} · {project.render.steps || renderFixed?.steps || 8} 步
              </Badge>
              <Badge tone="neutral">SelfLift {selfLift.enabled ? `${selfLift.scale}×` : "关闭"}</Badge>
              <Badge tone="neutral">DiT {project.render.quantDit || renderFixed?.quantDit || "int8"}</Badge>
              <Button
                size="sm"
                variant="primary"
                className="render-read-btn"
                icon={<BookOpen size={15} />}
                disabled={renderProfileQuery.isLoading}
                onClick={() => setRenderReadOpen(true)}
              >
                必读
              </Button>
            </div>
            <div className="render-settings-row">
              <RenderSettings
                project={project}
                options={options}
                profile={renderProfile}
                onSave={(patch) => call(() => api.directorRenderSettings(projectId, patch))}
              />
            </div>
            <div className="render-settings-actions">
                <Button
                  variant="primary"
                  icon={<Play size={14} />}
                  loading={act.isPending}
                  disabled={running || stages.compile !== "confirmed"}
                  onClick={() => call(() => api.directorRender(projectId))}
                >
                  开始生成
                </Button>
                <Button icon={<Square size={14} />} disabled={!running} onClick={() => call(() => api.directorStop(projectId))}>
                  停止
                </Button>
                <Button
                  icon={<RefreshCw size={14} />}
                  disabled={running || renderShots.length === 0}
                  onClick={() => {
                    const first = [...renderShots].sort((a, b) => a.index - b.index)[0];
                    if (first) call(() => api.directorRegenerate(projectId, first.index));
                  }}
                >
                  重跑首段
                </Button>
                <Button onClick={() => call(() => api.directorMerge(projectId))}>重新合成</Button>
                <Button variant="ghost" onClick={() => call(() => api.directorResetRender(projectId))}>
                  重置渲染
                </Button>
                <Button
                  icon={<FileDown size={14} />}
                  loading={exportFeed.isPending}
                  onClick={() => exportFeed.mutate()}
                >
                  导出投喂包
                </Button>
            </div>
            <div className="render-progress" aria-live="polite">
              <div className="render-progress-head">
                <div className="render-progress-title">
                  <strong>{renderState}</strong>
                  <span className="muted small">{renderDetail}</span>
                </div>
                <span className="muted small">
                  {renderDone} / {renderTotal} 段
                  {activeProgress ? ` · ${activeProgress}` : ""}
                </span>
              </div>
              <Progress
                value={overallPct}
                tone={renderStatus === "failed" ? "danger" : allShotsDone ? "success" : "accent"}
              />
              {activeSelfLift && (
                <p className="muted small">
                  SelfLift 两段式：首段 {activeSelfLift.base.width}×{activeSelfLift.base.height} ×{" "}
                  {activeSelfLift.stage1Steps} 步（低分辨率）→ 目标 {activeSelfLift.target.width}×
                  {activeSelfLift.target.height} × {activeSelfLift.stage2Steps} 步（高分辨率）
                  {activeSelfLiftPhase ? `；当前 ${activeSelfLiftPhase}` : ""}
                  。摘要里的 MP 是最终尺寸。
                </p>
              )}
              {renderShots.length > 0 && (
                <div className="render-shot-list">
                  {renderShots.map((shot) => (
                    <div key={shot.index} className="render-shot-row">
                      <span className="render-shot-index">第 {shot.index} 段</span>
                      <Badge tone={SHOT_STATUS_TONE[shot.status] || "neutral"}>
                        {SHOT_STATUS_LABEL[shot.status] || shot.status}
                      </Badge>
                      {shot.error && <span className="render-shot-error small">{shot.error}</span>}
                    </div>
                  ))}
                </div>
              )}
            </div>
            {project.final.path && (
              <div className="render-preview">
                <div className="render-preview-head">
                  <h3>渲染结果</h3>
                  <span className="muted small">成片预览</span>
                </div>
                <video
                  key={`${project.final.path}-${project.updatedAt || ""}`}
                  controls
                  controlsList="nodownload"
                  disablePictureInPicture
                  onContextMenu={(event) => event.preventDefault()}
                  preload="metadata"
                  src={api.mediaUrl(project.final.path, project.updatedAt)}
                />
                <ul className="artifact-list">
                  <li className="artifact-row">
                    <Badge tone="neutral">成片</Badge>
                    <span className="mono truncate artifact-path" title={project.final.path}>
                      {project.final.path}
                    </span>
                    <CopyButton value={project.final.path} label="路径" />
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => void api.reveal(project.final.path).catch(() => undefined)}
                    >
                      定位
                    </Button>
                  </li>
                </ul>
              </div>
            )}
            {project.feed.dir && (
              <ul className="artifact-list">
                <li className="artifact-row">
                  <Badge tone="neutral">投喂包</Badge>
                  <span className="mono truncate artifact-path" title={project.feed.dir}>
                    {project.feed.dir}
                  </span>
                  <CopyButton value={project.feed.dir} label="路径" />
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => void api.reveal(project.feed.dir).catch(() => undefined)}
                  >
                    定位
                  </Button>
                </li>
              </ul>
            )}
          </StageCard>
      )}
    </div>
  );
}

function StageCard({
  icon,
  title,
  hint,
  headExtra,
  children,
}: {
  icon?: ReactNode;
  title: ReactNode;
  hint?: ReactNode;
  headExtra?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="wb-card director-stage-card">
      <header className="wb-card-head">
        {icon}
        <h3>{title}</h3>
        {hint && <span className="muted small">{hint}</span>}
        {headExtra && <span className="director-stage-head-extra">{headExtra}</span>}
      </header>
      <div className="wb-card-body">{children}</div>
    </section>
  );
}

function StageFooter({ children }: { children: ReactNode }) {
  return <div className="director-stage-footer">{children}</div>;
}

function StreamText({ text, placeholder }: { text: string; placeholder: string }) {
  const ref = useRef<HTMLPreElement>(null);
  useEffect(() => {
    const node = ref.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [text]);
  return (
    <pre ref={ref} className={`director-stream-text ${text ? "" : "is-empty"}`}>
      {text || placeholder}
    </pre>
  );
}

function RenderSettings({
  project,
  options,
  profile,
  onSave,
}: {
  project: DirectorProject;
  options: DirectorOptions | undefined;
  profile?: MinimalProfile;
  onSave: (patch: Record<string, unknown>) => void;
}) {
  const dims = options?.dimensions.find(
    (item) => item.aspect === project.g0.aspect && Math.abs(item.megapixels - project.render.megapixels) < 1e-6,
  );
  const model = selectedRenderModel(project, profile);
  const checkpoints = profile?.checkpoints ?? [];
  const plan = selfLiftStagePlan({
    sampling: { steps: project.render.steps },
    latentUpscale: {
      enabled: project.render.selfLift.enabled,
      stage1Steps: project.render.selfLift.stage1Steps,
      scale: project.render.selfLift.scale,
      targetWidth: 0,
      targetHeight: 0,
    },
    output: { aspect: project.g0.aspect, megapixels: project.render.megapixels },
  });
  return (
    <div className="render-settings-main">
      <label className="render-inline-field render-model-field">
        <span className="field-label">基础模型</span>
        <Select
          aria-label="基础模型"
          value={model.value}
          disabled={checkpoints.length === 0}
          onChange={(event) => onSave({ checkpoint: event.target.value })}
        >
          {checkpoints.length === 0 && (
            <option value={model.value}>{profile ? "没有可用基础模型" : "正在读取模型…"}</option>
          )}
          {checkpoints.length > 0 && !model.item && <option value={model.value}>{model.value}</option>}
          {checkpoints.map((item) => (
            <option key={item.value || item.name} value={item.value}>
              {item.name}
              {item.experimental ? "（实验）" : ""}
            </option>
          ))}
        </Select>
      </label>
      <label className="render-inline-field">
        <span className="field-label">分辨率</span>
        <Select
          aria-label="分辨率"
          value={String(project.render.megapixels)}
          onChange={(event) => onSave({ megapixels: Number(event.target.value) })}
        >
          {[0.3, 0.4, 0.5, 0.6, 0.8, 1.0].map((value) => (
            <option key={value} value={value}>
              {value} MP
            </option>
          ))}
        </Select>
      </label>
      <Switch
        checked={project.render.selfLift.enabled}
        onCheckedChange={(value) => onSave({ selfLift: { ...project.render.selfLift, enabled: value } })}
        label="SelfLift ×2"
      />
      <span className="muted small">
        {plan
          ? `首段 ${plan.base.width}×${plan.base.height} × ${plan.stage1Steps} 步 → 目标 ${plan.target.width}×${plan.target.height} × ${plan.stage2Steps} 步`
          : dims
            ? `${dims.width}×${dims.height}`
            : ""}
      </span>
    </div>
  );
}
