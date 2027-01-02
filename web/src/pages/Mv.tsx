import { useCallback, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import {
  AlignHorizontalSpaceAround,
  ArrowLeft,
  BookOpen,
  CheckCircle2,
  Clapperboard,
  Film,
  FolderOpen,
  ListChecks,
  Loader2,
  Music,
  Mic,
  Pencil,
  Play,
  RefreshCw,
  Save,
  Scissors,
  ScrollText,
  SlidersHorizontal,
  Square,
  Trash2,
  Wand2,
  X,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import type {
  LlmStatus,
  MinimalProfile,
  MvOptions,
  MvProjectSummary,
  MvPromptValidation,
  MvShot,
  MvSkillSummary,
  MvStoryboardShot,
} from "../lib/types";
import type { BadgeTone } from "../components/ui";
import { MV_HASH, mvHash } from "../lib/router";
import {
  Badge,
  Button,
  ConfirmDialog,
  CopyButton,
  EmptyState,
  Field,
  InlineAlert,
  Input,
  Progress,
  Select,
  Spinner,
  Switch,
  Tooltip,
  usePageMeta,
} from "../components/ui";
import {
  dependencyProblems,
  ModelDependencyChips,
  ModelDependencyWarning,
} from "../components/models/ModelDependencyStatus";
import { MvReadDialog } from "../components/mv/MvReadDialog";
import { MvSkillDialog } from "../components/mv/MvSkillDialog";
import { AudioTrimDialog } from "../components/audio/AudioTrimDialog";
import { MediaFilePreview } from "../components/audio/MediaFilePreview";
import { useMvStore } from "../stores/mv";
import { toast } from "../stores/toasts";

const AUDIO_FILTERS = [
  { label: "音频", pattern: "*.mp3;*.wav;*.flac;*.m4a;*.aac;*.ogg;*.opus" },
];
const IMAGE_FILTERS = [{ label: "图片", pattern: "*.png;*.jpg;*.jpeg;*.webp;*.bmp" }];

/** Languages the bundled ASR + forced aligner can time-stamp. */
const LYRICS_LANGS = [
  { value: "zh", label: "中文" },
  { value: "en", label: "English" },
  { value: "yue", label: "粤语" },
  { value: "ja", label: "日本語" },
  { value: "ko", label: "한국어" },
];

/** Statuses where the ASR job will not change anymore. */
const JOB_FINAL_STATES = new Set(["succeeded", "failed", "cancelled", "interrupted", "stopped"]);

const STATUS_LABEL: Record<string, string> = {
  confirmed: "已保存",
  rendering: "生成中",
  stopped: "已终止",
  done: "已完成",
  failed: "失败",
  pending: "待生成",
  queued: "排队中",
  succeeded: "已完成",
  cancelled: "已取消",
  interrupted: "已中断",
};

function statusTone(status: string): BadgeTone {
  if (status === "done" || status === "succeeded") return "success";
  if (status === "rendering" || status === "queued") return "info";
  if (status === "failed") return "danger";
  if (status === "stopped" || status === "cancelled" || status === "interrupted") return "warn";
  return "neutral";
}

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.detail ? `${error.message}（${error.detail}）` : error.message;
  return error instanceof Error ? error.message : "操作失败";
}

function fileStem(name: string): string {
  return name.replace(/\.[^.]+$/, "");
}

function shotNumber(key: string): number {
  return Number(key.replace(/[^0-9]/g, "")) || 0;
}

function usesSingerImage(prompt: string): boolean {
  return prompt.includes("<Picture 1>") || prompt.includes("<Subject 1>");
}

function timeLabel(value: string): string {
  return value.replace(/^00:/, "");
}

function msLabel(value: number): string {
  const total = Math.max(0, Math.round(Number(value) || 0));
  const minutes = Math.floor(total / 60_000);
  const seconds = Math.floor((total % 60_000) / 1000);
  const millis = total % 1000;
  return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}.${String(millis).padStart(3, "0")}`;
}

export function MvPage({
  projectId,
  onNavigate,
}: {
  projectId: string;
  onNavigate: (hash: string) => void;
}) {
  usePageMeta("MV 制作", "歌曲 → 分镜 → 逐镜生成 → 合成");

  // The step, inputs, draft and generation flag live in the MV store: navigating
  // away unmounts this page, and an in-flight storyboard request must survive
  // that so the task shows up again when the user comes back.
  const {
    stage,
    inputs,
    audioProbe,
    imageProbe,
    draft,
    settings,
    storyboardBusy,
    error,
    project,
    promptValidations,
    touchedShots,
    songNameTouched,
    setStage,
    setInputs,
    setAudioProbe,
    setImageProbe,
    setDraft,
    setSettings,
    setError,
    setProject,
    setPromptValidations,
    setTouchedShots,
    setSongNameTouched,
    generateStoryboard,
    clearDraft,
    startNew,
  } = useMvStore();
  /** Short-lived action flag for project-scoped requests (load/save/render/...). */
  const [busy, setBusy] = useState("");
  const [projects, setProjects] = useState<MvProjectSummary[]>([]);
  const [options, setOptions] = useState<MvOptions | null>(null);
  const [llm, setLlm] = useState<LlmStatus | null>(null);
  const [readOpen, setReadOpen] = useState(false);
  const [dependencyProfile, setDependencyProfile] = useState<MinimalProfile | null>(null);
  const [confirm, setConfirm] = useState<"reset" | "delete" | null>(null);
  const [skills, setSkills] = useState<MvSkillSummary[]>([]);
  const [skillDialogOpen, setSkillDialogOpen] = useState(false);
  const [trimOpen, setTrimOpen] = useState(false);
  const [lyricsLang, setLyricsLang] = useState("zh");
  const [lyricsBusy, setLyricsBusy] = useState<null | "extract" | "align">(null);

  const refreshSkills = useCallback(async () => {
    try {
      const result = await api.mvSkills();
      setSkills(result.skills);
    } catch {
      // The picker is optional; generation still works with the bundled guide.
    }
  }, []);

  useEffect(() => {
    void refreshSkills();
  }, [refreshSkills]);

  // A project hash always wins over the restored step (`#/generate/mv` shows the
  // step kept in the store, e.g. the storyboard draft or the in-flight
  // generation). A failed project load navigates back to `#/generate/mv`.
  const viewStage = projectId ? "project" : stage;

  const refreshProjects = useCallback(async () => {
    try {
      const result = await api.mvProjects();
      setProjects(result.projects);
    } catch {
      // The recent list is decorative; the main action still works.
    }
  }, []);

  useEffect(() => {
    void refreshProjects();
    void api
      .mvOptions()
      .then((result) => {
        setOptions(result);
        setSettings((current) => ({
          ...current,
          checkpoint: current.checkpoint || result.defaultCheckpoint,
        }));
      })
      .catch((err) => setError(errorText(err)));
  }, [refreshProjects]);

  useEffect(() => {
    // Every shot is a fixed ref2va-multi minimal spec, so the dependency state
    // is the same model probe 极简生成 uses, evaluated for the selected model.
    if (viewStage !== "storyboard" && viewStage !== "project") return;
    if (!options && !settings.checkpoint) return;
    let cancelled = false;
    api
      .minimalProfile("ref2va-multi", settings.checkpoint || "")
      .then((result) => {
        if (!cancelled) setDependencyProfile(result.profile);
      })
      .catch(() => {
        // Dependency chips are advisory; a failed probe must not break the page.
      });
    return () => {
      cancelled = true;
    };
  }, [options, settings.checkpoint, viewStage]);

  useEffect(() => {
    if (!projectId) return;
    let cancelled = false;
    setError("");
    // A different project hash must not flash the previously opened project.
    if (project?.id !== projectId) setProject(null);
    setBusy("load");
    api
      .mvProject(projectId)
      .then((result) => {
        if (cancelled) return;
        setProject(result.project);
        setSettings(result.project.render);
      })
      .catch((err) => {
        if (!cancelled) {
          setError(errorText(err));
          setStage("home");
          // Leave the dead project hash so the page is usable again.
          onNavigate(MV_HASH);
        }
      })
      .finally(() => {
        if (!cancelled) setBusy("");
      });
    return () => {
      cancelled = true;
    };
  }, [projectId]);

  useEffect(() => {
    if (viewStage !== "input" || llm) return;
    void api.llm().then(setLlm).catch(() => undefined);
  }, [viewStage, llm]);

  useEffect(() => {
    if (viewStage !== "project" || !project) return;
    if (project.status !== "rendering" && project.final.status !== "rendering") return;
    const timer = window.setInterval(async () => {
      try {
        const result = await api.mvProject(project.id);
        setProject(result.project);
      } catch {
        // Keep the last snapshot; the next poll retries.
      }
    }, 1500);
    return () => window.clearInterval(timer);
  }, [project?.id, project?.status, project?.final.status, viewStage]);

  const backToRecent = () => {
    // The header button lives on the same route as the input/storyboard steps
    // (#/generate/mv), so navigating to MV_HASH alone is a no-op there.  Switch
    // the local stage as well; only a project route needs a real navigation.
    setStage("home");
    setError("");
    void refreshProjects();
    if (projectId) onNavigate(MV_HASH);
  };

  const pickAudio = async () => {
    setError("");
    try {
      const picked = await api.pick({
        kind: "file",
        title: "选择歌曲音频",
        filters: AUDIO_FILTERS,
      });
      const path = picked.paths[0];
      if (!path) return;
      const probed = await api.probeAssets([path]);
      const asset = probed.assets[0];
      if (!asset || asset.kind !== "audio") {
        setError("请选择音频文件（mp3 / wav / flac / m4a / aac / ogg）");
        return;
      }
      if (!asset.durationS) {
        setError("无法读取音频时长，请确认 ffprobe 已安装");
      }
      setAudioProbe(asset);
      setInputs((current) => ({
        ...current,
        audioPath: path,
        durationS: asset.durationS ?? 0,
        songName: songNameTouched ? current.songName : fileStem(asset.name),
      }));
    } catch (err) {
      setError(errorText(err));
    }
  };

  const applyTrimmedAudio = async (path: string) => {
    setError("");
    try {
      const probed = await api.probeAssets([path]);
      const asset = probed.assets[0];
      if (!asset || asset.kind !== "audio") {
        setError("裁剪结果不是可用的音频文件");
        return;
      }
      // A trimmed song is shorter, so a storyboard generated from the old
      // duration would render against the wrong timeline: drop it instead.
      if (draft) {
        clearDraft();
        toast.info("已清空原分镜", "音频时长变了，请重新点“生成分镜”");
      }
      setAudioProbe(asset);
      setInputs((current) => ({
        ...current,
        audioPath: path,
        durationS: asset.durationS ?? 0,
      }));
      toast.success("已替换为裁剪后的音频", `${
        asset.durationS ? `${asset.durationS.toFixed(2)} 秒 · ` : ""
      }${asset.name}`);
    } catch (err) {
      setError(errorText(err));
    }
  };

  /**
   * Fill the lyrics field with a timed SRT, two ways:
   * ``extract`` transcribes the song with ASR + forced aligner (wrong words on
   * heavy mixes); ``align`` aligns the lyrics the user already pasted
   * (``--task align``), which almost never mishears a word.  Both run as normal
   * audio jobs, so progress is also visible on the queue page.
   */
  const runLyricsJob = async (mode: "extract" | "align") => {
    if (!inputs.audioPath) {
      setError("请先选择歌曲音频，再处理歌词时间轴");
      return;
    }
    if (lyricsBusy) return;
    const pasted = mode === "align" ? inputs.lyrics.trim() : "";
    if (mode === "align" && !pasted) {
      setError("请先把歌词文本贴进下面的输入框（每行一句），再点“按我给的歌词对齐时间”");
      return;
    }
    setError("");
    setLyricsBusy(mode);
    try {
      const created = await api.audioAsr({
        sourcePath: inputs.audioPath,
        language: lyricsLang,
        outputFormat: "srt",
        title:
          mode === "align"
            ? `MV 歌词对齐 · ${inputs.songName || audioProbe?.name || "歌曲"}`.trim()
            : `MV 歌词 · ${inputs.songName || audioProbe?.name || "歌曲"}`.trim(),
        lyricsText: mode === "align" ? pasted : undefined,
      });
      const jobId = created.job.id;
      let status = created.job.status;
      const deadline = Date.now() + 45 * 60_000;
      while (!JOB_FINAL_STATES.has(status)) {
        if (Date.now() > deadline) throw new Error("歌词处理超时，请到「队列」页查看这个任务");
        await new Promise((resolve) => setTimeout(resolve, 2500));
        status = (await api.job(jobId)).job.status;
      }
      if (status !== "succeeded") {
        throw new Error(`歌词处理未完成（${STATUS_LABEL[status] || status}）`);
      }
      const srt = (await api.audioFileText(jobId, "transcript.srt")).replace(/^\uFEFF/, "").trim();
      if (!srt.includes("-->")) throw new Error("对齐结果没有时间轴，请确认音频里有这段人声");
      // Lyrics drive the shot dialogue, so an existing storyboard is stale.
      if (draft) {
        clearDraft();
        toast.info("已清空原分镜", "歌词变了，请重新点“生成分镜”");
      }
      setInputs((current) => ({ ...current, lyrics: srt }));
      if (mode === "align") {
        toast.success("已按你给的歌词对齐时间", `${srt.split(/\n\s*\n/).length} 行 · 建议抽查首尾两句`);
      } else {
        toast.success("已填入时间轴歌词", `${srt.split(/\n\s*\n/).length} 段 · 请核对易错字与断句`);
      }
    } catch (err) {
      setError(errorText(err));
    } finally {
      setLyricsBusy(null);
    }
  };

  const pickImage = async () => {
    setError("");
    try {
      const picked = await api.pick({
        kind: "file",
        title: "选择歌手形象参考图",
        filters: IMAGE_FILTERS,
      });
      const path = picked.paths[0];
      if (!path) return;
      const probed = await api.probeAssets([path]);
      const asset = probed.assets[0];
      if (!asset || asset.kind !== "image") {
        setError("请选择图片文件");
        return;
      }
      setImageProbe(asset);
      setInputs((current) => ({ ...current, imagePath: path }));
    } catch (err) {
      setError(errorText(err));
    }
  };

  const cancelStoryboard = async () => {
    try {
      await api.mvCancelStoryboard();
    } catch {
      // The request may already have finished.
    }
  };

  const setSelfLiftEnabled = (enabled: boolean) => {
    setSettings((current) => ({
      ...current,
      selfLift: {
        enabled,
        stage1Steps: current.selfLift?.stage1Steps ?? 5,
        scale: current.selfLift?.scale ?? 2.0,
      },
    }));
  };

  const updateDraftPrompt = (key: string, prompt: string) => {
    setTouchedShots((current) => {
      if (current.has(key)) return current;
      const next = new Set(current);
      next.add(key);
      return next;
    });
    setPromptValidations((current) => ({ ...current, [key]: null }));
    setDraft((current) => {
      if (!current) return current;
      const shot = current.storyboard[key];
      if (!shot) return current;
      return {
        ...current,
        storyboard: { ...current.storyboard, [key]: { ...shot, prompt } },
      };
    });
  };

  const persistDraft = async () => {
    if (!draft) return;
    if (!settings.checkpoint) return setError("请选择基础模型");
    setBusy("save");
    setError("");
    try {
      const created = await api.mvCreateProject({
        inputs: { ...inputs, songName: inputs.songName.trim(), singerName: inputs.singerName.trim() || "网络歌手" },
        storyboard: draft.storyboard,
        render: settings,
      });
      setProject(created.project);
      setSettings(created.project.render);
      // The draft is now a saved project; the project route renders from the
      // server copy. Drop the draft so a later visit does not resurrect it.
      clearDraft();
      setStage("home");
      onNavigate(mvHash(created.project.id));
      void refreshProjects();
      toast.success("项目已保存", "确认好分镜后点“开始生成”");
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy("");
    }
  };

  const saveSettings = async () => {
    if (!project) return;
    setBusy("settings");
    setError("");
    try {
      const result = await api.mvUpdateSettings(project.id, settings);
      setProject(result.project);
      setSettings(result.project.render);
      toast.success("渲染设置已保存");
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy("");
    }
  };

  const startRender = async () => {
    if (!project) return;
    setBusy("render");
    setError("");
    try {
      if (canEditSettings) {
        // The panel edits are local until saved; apply them before the worker
        // freezes the project's render settings on the first successful shot.
        const saved = await api.mvUpdateSettings(project.id, settings);
        setProject(saved.project);
      }
      const result = await api.mvRender(project.id);
      setProject(result.project);
      toast.info("已开始逐镜生成", "可在本页查看进度或随时终止");
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy("");
    }
  };

  const stopRender = async () => {
    if (!project) return;
    setBusy("stop");
    try {
      const result = await api.mvStop(project.id);
      setProject(result.project);
      toast.warn("已请求终止", "当前分镜会被取消，已完成镜头保留");
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy("");
    }
  };

  const regenerateShot = async (index: number, prompt: string) => {
    if (!project) return;
    if (!prompt.trim()) {
      setError("分镜提示词不能为空");
      return;
    }
    if (!prompt.includes("<Audio 1>")) {
      setError("分镜提示词必须保留 <Audio 1> 引用");
      return;
    }
    setBusy(`shot-${index}`);
    setError("");
    try {
      const result = await api.mvRegenerateShot(project.id, index, prompt);
      setProject(result.project);
      toast.info(`镜头 ${index} 已重新开始生成`, "完成后会自动重新合成完整 MV");
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy("");
    }
  };

  const merge = async () => {
    if (!project) return;
    setBusy("merge");
    setError("");
    try {
      const result = await api.mvMerge(project.id);
      setProject(result.project);
      toast.success("成片已合成");
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy("");
    }
  };

  const revealFinal = async () => {
    if (!project?.final.path) return;
    try {
      await api.reveal(project.final.path);
    } catch (err) {
      toast.error("无法定位成片", errorText(err));
    }
  };

  const resetRender = async () => {
    if (!project) return;
    setBusy("reset");
    try {
      const result = await api.mvResetRender(project.id);
      setProject(result.project);
      setSettings(result.project.render);
      setConfirm(null);
      toast.info("已重置渲染", "分镜保留，可以重新选择参数");
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy("");
    }
  };

  const deleteProject = async () => {
    if (!project) return;
    setBusy("delete");
    try {
      await api.mvDeleteProject(project.id);
      setConfirm(null);
      setProject(null);
      setStage("home");
      onNavigate(MV_HASH);
      void refreshProjects();
      toast.success("项目已删除");
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy("");
    }
  };

  const openProject = (id: string) => {
    onNavigate(mvHash(id));
  };

  const canEditSettings =
    !project || !project.shots.some((shot) => shot.status === "succeeded");
  const finished = project?.shots.filter((shot) => shot.status === "succeeded").length ?? 0;
  const total = project?.shots.length ?? 0;
  const selfLiftEnabled = canEditSettings
    ? settings.selfLift?.enabled ?? true
    : project?.render.selfLift?.enabled !== false;
  const draftSelfLiftEnabled = settings.selfLift?.enabled ?? true;
  const dependencySelfLiftEnabled =
    viewStage === "project" ? selfLiftEnabled : draftSelfLiftEnabled;
  const mvDependencies = useMemo(
    () => (dependencyProfile?.dependencies ?? []).filter((dep) => dep.key !== "loraFl2va"),
    [dependencyProfile],
  );
  const dependencyIssues = useMemo(
    () =>
      dependencyProblems(mvDependencies, {
        audioRequired: true,
        selfLiftEnabled: dependencySelfLiftEnabled,
      }),
    [dependencySelfLiftEnabled, mvDependencies],
  );
  const visibleDependencies = useMemo(
    () =>
      mvDependencies.filter(
        (dep) => dep.key !== "latentUpscaler" || dependencySelfLiftEnabled,
      ),
    [dependencySelfLiftEnabled, mvDependencies],
  );
  const renderBlocked = dependencyIssues.length > 0;
  const currentJobId = project?.shots.find((shot) => shot.status === "rendering")?.jobId || "";
  const editedIssues = Object.values(promptValidations).flatMap((item) => item?.issues ?? []);
  const editedWarnings = Object.values(promptValidations).flatMap((item) => item?.warnings ?? []);
  const baselineWarnings = (draft?.warnings ?? []).filter((item) => {
    const match = /^shot[_-]?(\d+)/i.exec(item.field || "");
    if (!match) return true;
    return !touchedShots.has(`shot_${match[1]}`);
  });
  const headerIssues = editedIssues;
  // Collapse identical lines: per-shot warnings repeat the same sentence, so the
  // header shows one line with a count instead of N copies.
  const headerWarnings = (() => {
    const groups = new Map<string, { code: string; message: string; field: string; count: number }>();
    for (const item of [...baselineWarnings, ...editedWarnings]) {
      const key = `${item.code}|${item.message}`;
      const existing = groups.get(key);
      if (existing) existing.count += 1;
      else groups.set(key, { code: item.code, message: item.message, field: item.field, count: 1 });
    }
    return [...groups.values()];
  })();
  const draftSingerShots = draft
    ? Object.entries(draft.storyboard)
        .filter(([, shot]) => usesSingerImage(shot.prompt))
        .map(([key]) => key)
    : [];
  const projectSingerShots = project
    ? project.shots.filter((shot) => usesSingerImage(shot.prompt)).length
    : 0;
  const outputSizeLabel = (aspect: string, megapixels: number) => {
    const dims = options?.dimensions?.find(
      (item) => item.aspect === aspect && Math.abs(item.megapixels - megapixels) < 0.0001,
    );
    return dims ? `${dims.width}×${dims.height}` : "—";
  };

  return (
    <div className="page">
      <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: 16 }}>
        <div>
          <h1 style={{ margin: 0, display: "flex", alignItems: "center", gap: 8 }}>
            <Film size={22} /> MV 制作
          </h1>
          <p className="muted" style={{ margin: "6px 0 0" }}>
            输入歌曲与歌手参考图，生成结构化分镜，再逐镜渲染并合成完整 MV。
          </p>
        </div>
        <Button variant="ghost" icon={<ArrowLeft size={15} />} onClick={backToRecent}>
          最近项目
        </Button>
      </div>

      {error && (
        <InlineAlert tone="danger" title="操作失败">
          {error}
        </InlineAlert>
      )}

      {viewStage === "home" && (
        <div style={{ display: "grid", gap: 16 }}>
          {storyboardBusy && (
            <InlineAlert tone="info" title="分镜正在生成">
              切到其他页面也不会中断；完成后回到这里即可看到分镜预览。
              <button type="button" className="link-btn" onClick={() => setStage("input")}>
                查看进度
              </button>
            </InlineAlert>
          )}
          {draft && !storyboardBusy && (
            <InlineAlert tone="info" title="有未保存的分镜草稿">
              已生成 {draft.shotCount} 个镜头，尚未保存为项目。
              <button type="button" className="link-btn" onClick={() => setStage("storyboard")}>
                继续编辑
              </button>
            </InlineAlert>
          )}
          <MvCard
            title="新建 MV"
            icon={<Clapperboard size={15} />}
            hint="歌曲 → 分镜 → 逐镜生成 → 合成"
            actions={
              <Button variant="primary" icon={<Clapperboard size={16} />} onClick={startNew}>
                新建 MV
              </Button>
            }
          >
            <p className="muted" style={{ margin: 0 }}>
              一首歌会按歌词时间轴切成多个分镜，每个分镜独立渲染后合成。
            </p>
          </MvCard>

          <MvCard
            title="最近项目"
            icon={<Film size={15} />}
            hint={projects.length > 0 ? `${projects.length} 个项目` : undefined}
          >
            {projects.length === 0 ? (
              <EmptyState
                icon={<Film size={22} />}
                title="还没有 MV 项目"
                description="点“新建 MV”，从歌曲音频和歌手参考图开始。"
              />
            ) : (
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(240px, 1fr))", gap: 12 }}>
                {projects.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    className="card mv-recent-card"
                    style={{ textAlign: "left", padding: 14, cursor: "pointer" }}
                    onClick={() => openProject(item.id)}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                      <strong style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                        {item.title || item.songName || item.id}
                      </strong>
                      <Badge tone={statusTone(item.status)}>{STATUS_LABEL[item.status] || item.status}</Badge>
                    </div>
                    <div className="muted" style={{ marginTop: 8, fontSize: 12 }}>
                      {item.singerName || "网络歌手"} · {item.finishedShots}/{item.shotCount} 镜
                    </div>
                    <div className="muted" style={{ marginTop: 4, fontSize: 12 }}>
                      {item.updatedAt ? new Date(item.updatedAt).toLocaleString() : ""}
                    </div>
                  </button>
                ))}
              </div>
            )}
          </MvCard>
        </div>
      )}

      {viewStage === "input" && (
        <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1.26fr) minmax(280px, 0.66fr)", gap: 16 }}>
          <MvCard
            title="1 · 歌曲与歌手"
            icon={<Music size={15} />}
            hint="音频 / 参考图 / 歌词"
          >
            <div style={{ display: "grid", gap: 14 }}>
              <Field
                label="歌曲音频文件（必填）"
                hint={
                  audioProbe
                    ? `${audioProbe.name} · ${audioProbe.durationS ? `${audioProbe.durationS.toFixed(3)} 秒` : "时长未知"}`
                    : "mp3 / wav / flac / m4a / aac / ogg"
                }
              >
                <div style={{ display: "flex", gap: 8 }}>
                  <Input readOnly value={inputs.audioPath} placeholder="未选择音频" />
                  <Button variant="secondary" onClick={() => void pickAudio()}>
                    选择音频
                  </Button>
                  {inputs.audioPath && (
                    <Button
                      variant="ghost"
                      icon={<Scissors size={14} />}
                      onClick={() => setTrimOpen(true)}
                    >
                      裁剪音频
                    </Button>
                  )}
                </div>
                <MediaFilePreview path={inputs.audioPath} />
              </Field>

              <AudioTrimDialog
                open={trimOpen}
                sourcePath={inputs.audioPath}
                preserveQuality
                onClose={() => setTrimOpen(false)}
                onTrimmed={(path) => {
                  void applyTrimmedAudio(path);
                }}
              />

              <Field
                label="歌手形象参考图（必填）"
                hint={imageProbe ? `${imageProbe.name} · ${imageProbe.width}×${imageProbe.height}` : "PNG / JPEG / WebP / BMP"}
              >
                <div style={{ display: "flex", gap: 8 }}>
                  <Input readOnly value={inputs.imagePath} placeholder="未选择参考图" />
                  <Button variant="secondary" onClick={() => void pickImage()}>
                    选择图片
                  </Button>
                </div>
              </Field>

              {inputs.imagePath && (
                <img
                  src={api.mediaUrl(inputs.imagePath)}
                  alt="歌手参考图"
                  style={{ maxHeight: 180, width: "auto", borderRadius: 8, objectFit: "contain" }}
                />
              )}

              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
                <Field label="歌名（必填）">
                  <Input
                    value={inputs.songName}
                    onChange={(event) => {
                      setSongNameTouched(true);
                      setInputs((current) => ({ ...current, songName: event.target.value }));
                    }}
                    placeholder="默认取音频文件名"
                  />
                </Field>
                <Field label="歌手名（选填）" hint="默认“网络歌手”">
                  <Input
                    value={inputs.singerName}
                    onChange={(event) =>
                      setInputs((current) => ({ ...current, singerName: event.target.value }))
                    }
                    placeholder="网络歌手"
                  />
                </Field>
              </div>

              <Field label="歌曲风格（选填）" hint="留空时由模型按歌词自动匹配">
                <Input
                  value={inputs.style}
                  onChange={(event) => setInputs((current) => ({ ...current, style: event.target.value }))}
                  placeholder="如：国风史诗 / 都市冷调 / 摇滚"
                />
              </Field>

              <Field
                label="分镜规范"
                hint="内置规范始终生效；选中自定义规范后叠加在其后，冲突时以自定义为准。"
              >
                <div className="row gap-2">
                  <Select
                    value={inputs.skillId || ""}
                    onChange={(event) =>
                      setInputs((current) => ({ ...current, skillId: event.target.value }))
                    }
                    style={{ flex: 1 }}
                  >
                    <option value="">仅使用内置规范（h3-mv-spec-v2）</option>
                    {skills
                      .filter((item) => !item.builtin)
                      .map((item) => (
                        <option key={item.id} value={item.id}>
                          {item.title}
                        </option>
                      ))}
                  </Select>
                  <Button
                    variant="secondary"
                    icon={<SlidersHorizontal size={14} />}
                    onClick={() => setSkillDialogOpen(true)}
                  >
                    管理
                  </Button>
                </div>
              </Field>

              <Field
                label="歌词（选填）"
                hint="两种填法：点「从音频自动提取」由模型识别歌词并对齐；已贴好歌词（每行一句，或直接粘 SRT）时点「按我给的歌词对齐时间」，只算时间轴不改字。留空时按纯音乐/表演镜头处理。"
              >
                <div className="row gap-2" style={{ marginBottom: 8, flexWrap: "wrap" }}>
                  <Select
                    value={lyricsLang}
                    onChange={(event) => setLyricsLang(event.target.value)}
                    disabled={lyricsBusy !== null}
                    style={{ maxWidth: 132 }}
                  >
                    {LYRICS_LANGS.map((item) => (
                      <option key={item.value} value={item.value}>
                        {item.label}
                      </option>
                    ))}
                  </Select>
                  <Button
                    variant="secondary"
                    icon={
                      lyricsBusy === "extract" ? (
                        <Loader2 size={14} className="spin" />
                      ) : (
                        <Mic size={14} />
                      )
                    }
                    disabled={!inputs.audioPath || lyricsBusy !== null}
                    onClick={() => void runLyricsJob("extract")}
                  >
                    {lyricsBusy === "extract" ? "正在识别…" : "从音频自动提取"}
                  </Button>
                  <Button
                    variant="secondary"
                    icon={
                      lyricsBusy === "align" ? (
                        <Loader2 size={14} className="spin" />
                      ) : (
                        <AlignHorizontalSpaceAround size={14} />
                      )
                    }
                    disabled={!inputs.audioPath || lyricsBusy !== null}
                    onClick={() => void runLyricsJob("align")}
                  >
                    {lyricsBusy === "align" ? "正在对齐…" : "按我给的歌词对齐时间"}
                  </Button>
                  <span className="muted" style={{ fontSize: 12 }}>
                    {!inputs.audioPath
                      ? "先选歌曲音频"
                      : "自动提取＝识别＋对齐（重伴奏易错字）；已贴好歌词时用右侧对齐，词几乎不会错"}
                  </span>
                </div>
                <textarea
                  className="input textarea"
                  rows={10}
                  value={inputs.lyrics}
                  onChange={(event) => setInputs((current) => ({ ...current, lyrics: event.target.value }))}
                  placeholder={
                    "把歌词贴进来（每行一句），点“按我给的歌词对齐时间”即可生成时间轴：\n第一句歌词\n第二句歌词\n\n也可以直接粘贴现成 SRT：\n1\n00:00:14,990 --> 00:00:22,530\n第一句歌词"
                  }
                />
                <span className="muted" style={{ fontSize: 12 }}>
                  两件事分开看：<b>歌词文字</b>改不改（对齐模式只算时间轴、不改字，自动提取才会改字）；
                  <b>行数</b>要和音频长度匹配，多出来的行会被压到结尾几秒。
                </span>
              </Field>

              {llm && !llm.vision.ready && (
                <InlineAlert tone="warn" title="分镜生成需要图像输入">
                  {llm.vision.reason || "请配置云端视觉模型，或为本地 llama.cpp 加载 mmproj。"}{" "}
                  <button
                    type="button"
                    className="link-btn"
                    onClick={() => onNavigate("#/settings/prompt")}
                  >
                    去设置
                  </button>
                </InlineAlert>
              )}
            </div>
          </MvCard>

          <MvCard title="生成说明" icon={<ScrollText size={15} />} hint="先预览，再确认">
            <ul className="muted" style={{ paddingLeft: 18, lineHeight: 1.8, fontSize: 13 }}>
              <li>模型会读取歌曲时长、歌名、歌手、风格和歌词。</li>
              <li>歌手参考图作为 <code>&lt;Picture 1&gt;</code> 图像输入。</li>
              <li>返回结构化 <code>shot_1..shot_N</code> 分镜，先预览再确认。</li>
              <li>每镜复用对应时间段的原音频，不生成任何新音频。</li>
            </ul>
            <div style={{ display: "grid", gap: 8, marginTop: 16 }}>
              <Button
                variant="primary"
                icon={<Wand2 size={16} />}
                onClick={() => void generateStoryboard()}
                loading={storyboardBusy}
                disabled={Boolean(busy)}
              >
                生成分镜
              </Button>
              {storyboardBusy && (
                <Button variant="ghost" icon={<X size={15} />} onClick={() => void cancelStoryboard()}>
                  取消生成
                </Button>
              )}
              {draft && (
                <Button variant="ghost" onClick={() => setStage("storyboard")}>
                  返回分镜预览
                </Button>
              )}
              <Button variant="ghost" onClick={() => setStage("home")}>
                返回最近项目
              </Button>
            </div>
          </MvCard>
        </div>
      )}

      {viewStage === "storyboard" && draft && (
        <div style={{ display: "grid", gap: 16 }}>
          <MvCard
            title="2 · 分镜预览"
            icon={<ListChecks size={15} />}
            hint={`${inputs.songName} · ${draft.shotCount} 镜 · ${draft.durationS.toFixed(3)} 秒`}
            actions={
              <Badge tone={headerIssues.length > 0 ? "danger" : headerWarnings.length > 0 ? "warn" : "success"}>
                {headerIssues.length > 0
                  ? "提示词校验未通过"
                  : headerWarnings.length > 0
                    ? "有校验提示"
                    : "结构化 JSON 已校验"}
              </Badge>
            }
          >
            {headerIssues.length > 0 && (
              <InlineAlert tone="danger" title="提示词校验未通过">
                <ul style={{ margin: 0, paddingLeft: 18 }}>
                  {headerIssues.slice(0, 5).map((item, index) => (
                    <li key={`${item.code}-${item.field}-${index}`}>{item.message}</li>
                  ))}
                </ul>
              </InlineAlert>
            )}
            {headerWarnings.length > 0 && (
              <InlineAlert tone="warn" title="校验提示">
                <ul style={{ margin: 0, paddingLeft: 18 }}>
                  {headerWarnings.slice(0, 5).map((item, index) => (
                    <li key={`${item.code}-${item.field}-${index}`}>
                      {item.message}
                      {item.count > 1 ? `（${item.count} 处）` : ""}
                    </li>
                  ))}
                </ul>
              </InlineAlert>
            )}
            {draft.singerImage?.sent && (
              <p className="muted" style={{ margin: 0, fontSize: 12 }}>
                歌手参考图 <span className="mono">{draft.singerImage.name}</span> 已随分镜请求发送
                {draftSingerShots.length > 0
                  ? ` · ${draftSingerShots.length} 个分镜引用 <Picture 1>，逐镜渲染会携带歌手图`
                  : " · 当前没有分镜引用 <Picture 1>"}
              </p>
            )}
            {inputs.imagePath && draftSingerShots.length === 0 && (
              <InlineAlert tone="warn" title="分镜未引用歌手参考图">
                逐镜渲染只有在提示词引用 <code>&lt;Picture 1&gt;</code>（或{" "}
                <code>&lt;Subject 1&gt;</code>）时才会把歌手图传给引擎；请在至少一个分镜的{" "}
                <code>subject_definitions</code> 中补上引用，否则成片不会携带歌手形象。
              </InlineAlert>
            )}
          </MvCard>

          <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1.17fr) minmax(300px, 0.77fr)", gap: 16 }}>
            <div style={{ display: "grid", gap: 10 }}>
              {Object.entries(draft.storyboard)
                .sort(([a], [b]) => shotNumber(a) - shotNumber(b))
                .map(([key, shot]) => (
                  <StoryboardShotCard
                    key={key}
                    shotKey={key}
                    shot={shot}
                    songName={inputs.songName}
                    singerName={inputs.singerName}
                    lyrics={inputs.lyrics}
                    onChange={(prompt) => updateDraftPrompt(key, prompt)}
                    onValidationChange={(validation) =>
                      setPromptValidations((current) => ({ ...current, [key]: validation }))
                    }
                  />
                ))}
              <details>
                <summary className="muted" style={{ cursor: "pointer", fontSize: 12 }}>
                  查看原始 JSON
                </summary>
                <pre className="cmd-block" style={{ maxHeight: 320, overflow: "auto", marginTop: 8 }}>
                  {JSON.stringify(draft.storyboard, null, 2)}
                </pre>
              </details>
            </div>

            <div style={{ display: "grid", gap: 16, alignContent: "start" }}>
              <MvCard
                title="渲染设置"
                icon={<SlidersHorizontal size={15} />}
                hint="首镜成功后锁定"
                actions={
                  <Button
                    variant="ghost"
                    size="sm"
                    icon={<BookOpen size={14} />}
                    onClick={() => setReadOpen(true)}
                    disabled={!dependencyProfile}
                  >
                    必读
                  </Button>
                }
              >
                <div style={{ display: "grid", gap: 12 }}>
                  <div style={{ display: "grid", gap: 6 }}>
                    <span className="muted small">模型依赖</span>
                    <ModelDependencyChips dependencies={visibleDependencies} />
                  </div>
                  <ModelDependencyWarning
                    dependencies={dependencyIssues}
                    onRead={() => setReadOpen(true)}
                    onOpenAssets={() => onNavigate("#/assets")}
                  />
                  <Field label="基础模型" hint="只列出支持 Ref2VA 的模型">
                    <Select
                      value={settings.checkpoint || ""}
                      onChange={(event) => {
                        const selected = options?.models.find((item) => item.value === event.target.value);
                        setSettings((current) => ({
                          ...current,
                          checkpoint: event.target.value,
                          quantDit: selected?.quant || current.quantDit,
                        }));
                      }}
                    >
                      <option value="">请选择</option>
                      {settings.checkpoint &&
                        !options?.models.some((item) => item.value === settings.checkpoint) && (
                          <option value={settings.checkpoint}>
                            {settings.checkpoint}（旧值，请重新选择）
                          </option>
                        )}
                      {options?.models.map((model) => (
                        <option key={model.path} value={model.value}>
                          {model.name}
                          {model.external ? "（外部目录）" : ""}
                          {model.experimental ? "（实验）" : ""}
                        </option>
                      ))}
                    </Select>
                  </Field>
                  <Field label="视频比例">
                    <Select
                      value={settings.aspect || "16:9"}
                      onChange={(event) =>
                        setSettings((current) => ({ ...current, aspect: event.target.value }))
                      }
                    >
                      {(options?.aspects || ["16:9"]).map((aspect) => (
                        <option key={aspect} value={aspect}>
                          {aspect}
                        </option>
                      ))}
                    </Select>
                  </Field>
                  <Field label="分辨率">
                    <Select
                      value={String(settings.megapixels ?? 0.5)}
                      onChange={(event) =>
                        setSettings((current) => ({
                          ...current,
                          megapixels: Number(event.target.value),
                        }))
                      }
                    >
                      {(options?.resolutions || [{ megapixels: 0.5, label: "0.5 MP" }]).map((item) => (
                        <option key={item.megapixels} value={String(item.megapixels)}>
                          {item.label}
                        </option>
                      ))}
                    </Select>
                  </Field>
                  <div className="muted" style={{ fontSize: 12 }}>
                    实际输出分辨率：{outputSizeLabel(settings.aspect || "16:9", settings.megapixels ?? 0.5)}
                  </div>
                  <Switch
                    label="启用 SelfLift"
                    description="两段式潜空间放大 5+3 / 2×；关闭后按单段采样"
                    checked={draftSelfLiftEnabled}
                    onCheckedChange={setSelfLiftEnabled}
                  />
                  <div className="muted" style={{ fontSize: 12 }}>
                    固定：euler / 8 步 / SelfLift {draftSelfLiftEnabled ? "5+3 / 2×" : "已禁用"} /{" "}
                    {settings.quantDit || "int8"}
                  </div>
                </div>
              </MvCard>

              <MvCard
                title="确认"
                icon={<CheckCircle2 size={15} />}
                hint="保存后开始逐镜生成"
              >
                <div style={{ display: "grid", gap: 8 }}>
                  <Button
                    variant="primary"
                    icon={<Save size={16} />}
                    onClick={() => void persistDraft()}
                    loading={busy === "save"}
                    disabled={storyboardBusy}
                  >
                    确认并保存
                  </Button>
                  <Button
                    variant="warning"
                    icon={<RefreshCw size={16} />}
                    onClick={() => void generateStoryboard()}
                    loading={storyboardBusy}
                    disabled={Boolean(busy)}
                  >
                    重新生成覆盖
                  </Button>
                  <Button variant="ghost" onClick={() => setStage("input")}>
                    返回修改输入
                  </Button>
                </div>
              </MvCard>
            </div>
          </div>
        </div>
      )}

      {viewStage === "project" && project && (
        <div style={{ display: "grid", gap: 16 }}>
          <MvCard
            title={project.title}
            icon={<Clapperboard size={15} />}
            hint={
              <>
                {project.inputs.songName} · {project.inputs.singerName} · {finished}/{total} 镜
                {currentJobId ? ` · 当前任务 ${currentJobId}` : ""}
              </>
            }
            actions={<Badge tone={statusTone(project.status)}>{STATUS_LABEL[project.status] || project.status}</Badge>}
          >
            <div style={{ marginTop: 2 }}>
              <Progress value={total ? (finished / total) * 100 : 0} />
            </div>
            {project.status === "rendering" && (
              <p className="muted" style={{ margin: 0, fontSize: 12 }}>
                <Loader2 size={13} className="spin" /> 正在逐镜生成，每完成一镜就会落盘并出现在下方。
              </p>
            )}
            {projectSingerShots === 0 && (
              <InlineAlert tone="warn" title="所有分镜都未引用歌手参考图">
                逐镜渲染不会把 <code>{project.inputs.imagePath}</code> 传给引擎，成片不会携带歌手形象。
                可在下方任一镜头「编辑并重新生成」时把 <code>&lt;Picture 1&gt;</code> 写进{" "}
                <code>subject_definitions</code>。
              </InlineAlert>
            )}
          </MvCard>

          <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1.17fr) minmax(300px, 0.77fr)", gap: 16 }}>
            <div style={{ display: "grid", gap: 10 }}>
              {project.shots.map((shot) => (
                <ShotCard
                  key={shot.index}
                  shot={shot}
                  songName={project.inputs.songName}
                  singerName={project.inputs.singerName}
                  lyrics={project.inputs.lyrics}
                  disabled={Boolean(busy) || project.status !== "done"}
                  regenerating={busy === `shot-${shot.index}`}
                  onRegenerate={regenerateShot}
                />
              ))}
            </div>
            <div style={{ display: "grid", gap: 16, alignContent: "start" }}>
              <MvCard
                title="渲染设置"
                icon={<SlidersHorizontal size={15} />}
                hint="首镜成功后锁定"
                actions={
                  <Button
                    variant="ghost"
                    size="sm"
                    icon={<BookOpen size={14} />}
                    onClick={() => setReadOpen(true)}
                    disabled={!dependencyProfile}
                  >
                    必读
                  </Button>
                }
              >
                <div style={{ display: "grid", gap: 12 }}>
                    <div style={{ display: "grid", gap: 6 }}>
                      <span className="muted small">模型依赖</span>
                      <ModelDependencyChips dependencies={visibleDependencies} />
                    </div>
                    <ModelDependencyWarning
                      dependencies={dependencyIssues}
                      onRead={() => setReadOpen(true)}
                      onOpenAssets={() => onNavigate("#/assets")}
                    />
                    <Field label="基础模型">
                      {canEditSettings ? (
                        <Select
                          value={settings.checkpoint || ""}
                          onChange={(event) => {
                            const selected = options?.models.find((item) => item.value === event.target.value);
                            setSettings((current) => ({
                              ...current,
                              checkpoint: event.target.value,
                              quantDit: selected?.quant || current.quantDit,
                            }));
                          }}
                        >
                          <option value="">请选择</option>
                          {settings.checkpoint &&
                            !options?.models.some((item) => item.value === settings.checkpoint) && (
                              <option value={settings.checkpoint}>
                                {settings.checkpoint}（旧值，请重新选择）
                              </option>
                            )}
                          {options?.models.map((model) => (
                            <option key={model.path} value={model.value}>
                              {model.name}
                              {model.external ? "（外部目录）" : ""}
                              {model.experimental ? "（实验）" : ""}
                            </option>
                          ))}
                        </Select>
                      ) : (
                        <div>{project.render.checkpoint}</div>
                      )}
                    </Field>
                    <Field label="视频比例">
                      {canEditSettings ? (
                        <Select
                          value={settings.aspect || "16:9"}
                          onChange={(event) =>
                            setSettings((current) => ({ ...current, aspect: event.target.value }))
                          }
                        >
                          {(options?.aspects || ["16:9"]).map((aspect) => (
                            <option key={aspect} value={aspect}>
                              {aspect}
                            </option>
                          ))}
                        </Select>
                      ) : (
                        <div>{project.render.aspect}</div>
                      )}
                    </Field>
                    <Field label="分辨率">
                      {canEditSettings ? (
                        <Select
                          value={String(settings.megapixels ?? 0.5)}
                          onChange={(event) =>
                            setSettings((current) => ({
                              ...current,
                              megapixels: Number(event.target.value),
                            }))
                          }
                        >
                          {(options?.resolutions || [{ megapixels: 0.5, label: "0.5 MP" }]).map((item) => (
                            <option key={item.megapixels} value={String(item.megapixels)}>
                              {item.label}
                            </option>
                          ))}
                        </Select>
                      ) : (
                        <div>{project.render.megapixels} MP</div>
                      )}
                    </Field>
                    <div className="muted" style={{ fontSize: 12 }}>
                      实际输出分辨率：
                      {outputSizeLabel(
                        canEditSettings ? settings.aspect || "16:9" : project.render.aspect,
                        canEditSettings ? settings.megapixels ?? 0.5 : project.render.megapixels,
                      )}
                    </div>
                    {canEditSettings ? (
                      <Switch
                        label="启用 SelfLift"
                        description="两段式潜空间放大 5+3 / 2×；关闭后按单段采样"
                        checked={selfLiftEnabled}
                        onCheckedChange={setSelfLiftEnabled}
                      />
                    ) : (
                      <div className="muted" style={{ fontSize: 12 }}>
                        SelfLift：{project.render.selfLift?.enabled === false ? "已禁用" : "已启用（5+3 / 2×）"}
                      </div>
                    )}
                    <div className="muted" style={{ fontSize: 12 }}>
                      固定：euler / 8 步 / SelfLift {selfLiftEnabled ? "5+3 / 2×" : "已禁用"} /{" "}
                      {project.render.quantDit}
                    </div>
                    <div className="muted" style={{ fontSize: 12 }}>
                      分镜之间自动做约 0.5 秒交叉叠化（尾帧多渲 12 帧），成片总长仍等于歌曲长度；
                      旧项目没有尾帧记录时保持硬切。
                    </div>
                    {canEditSettings ? (
                      <Button
                        variant="secondary"
                        icon={<Save size={15} />}
                        onClick={() => void saveSettings()}
                        loading={busy === "settings"}
                      >
                        保存设置
                      </Button>
                    ) : (
                      <p className="muted" style={{ margin: 0, fontSize: 12 }}>
                        首镜已生成，参数已锁定；改参数请先“重置渲染”。
                      </p>
                    )}
                    <div
                      style={{
                        display: "grid",
                        gap: 8,
                        marginTop: 4,
                        paddingTop: 12,
                        borderTop: "1px solid var(--border)",
                      }}
                    >
                      {project.status === "rendering" ? (
                        <Button
                          variant="danger"
                          icon={<Square size={16} />}
                          onClick={() => void stopRender()}
                          loading={busy === "stop"}
                        >
                          终止生成
                        </Button>
                      ) : (
                        <Tooltip
                          content={renderBlocked ? "先补齐固定依赖模型" : "开始逐镜生成"}
                        >
                          <span style={{ display: "block", width: "100%" }}>
                            <Button
                              variant="primary"
                              icon={<Play size={16} />}
                              onClick={() => void startRender()}
                              loading={busy === "render"}
                              disabled={project.status === "done" || Boolean(busy) || renderBlocked}
                              style={{ width: "100%" }}
                            >
                              {finished > 0 && finished < total ? "继续生成" : "开始生成"}
                            </Button>
                          </span>
                        </Tooltip>
                      )}
                      <Button
                        variant="warning"
                        icon={<Film size={16} />}
                        onClick={() => void merge()}
                        loading={busy === "merge"}
                        disabled={finished !== total || total === 0 || Boolean(busy && busy !== "merge")}
                      >
                        重新合成
                      </Button>
                      <Button
                        variant="warning"
                        icon={<RefreshCw size={16} />}
                        onClick={() => setConfirm("reset")}
                        disabled={Boolean(busy) || project.status === "rendering"}
                      >
                        重置渲染
                      </Button>
                      <Button
                        variant="danger"
                        icon={<Trash2 size={16} />}
                        onClick={() => setConfirm("delete")}
                        disabled={Boolean(busy) || project.status === "rendering"}
                      >
                        删除项目
                      </Button>
                    </div>
                </div>
              </MvCard>

              {project.final.path && (
                <MvCard
                  title="完整 MV"
                  icon={<Film size={15} />}
                  hint="完整歌曲音轨"
                  actions={
                    <>
                      <CopyButton value={project.final.path} label="路径" size="sm" />
                      <Button
                        variant="ghost"
                        size="sm"
                        icon={<FolderOpen size={13} />}
                        onClick={() => void revealFinal()}
                      >
                        定位
                      </Button>
                    </>
                  }
                >
                  <video
                      key={`${project.final.path}-${project.updatedAt}`}
                      controls
                      controlsList="nodownload"
                      disablePictureInPicture
                      onContextMenu={(event) => event.preventDefault()}
                      preload="metadata"
                      src={api.mediaUrl(project.final.path, project.updatedAt)}
                      style={{ width: "100%", maxHeight: 360, background: "#000", borderRadius: 8 }}
                    />
                    <p className="muted" style={{ margin: "8px 0 0", fontSize: 12 }}>
                      成片 {project.final.videoDurationS.toFixed(2)}s · 歌曲 {project.final.audioDurationS.toFixed(2)}s
                      （以较短者为准）
                    </p>
                    <p
                      className="muted mono"
                      style={{ margin: "4px 0 0", fontSize: 12, wordBreak: "break-all" }}
                      title={project.final.path}
                    >
                      {project.final.path}
                    </p>
                </MvCard>
              )}
            </div>
          </div>
        </div>
      )}

      {viewStage === "project" && !project && (
        <MvCard title="正在读取项目" icon={<Loader2 size={15} className="spin" />}>
          <Spinner /> 正在读取项目…
        </MvCard>
      )}

      {dependencyProfile && (
        <MvReadDialog
          open={readOpen}
          onOpenChange={setReadOpen}
          profile={dependencyProfile}
          settings={settings}
          onOpenAssets={() => onNavigate("#/assets")}
        />
      )}

      <MvSkillDialog
        open={skillDialogOpen}
        onOpenChange={setSkillDialogOpen}
        skills={skills}
        selectedId={inputs.skillId || ""}
        onChanged={refreshSkills}
        onSelect={(id) => setInputs((current) => ({ ...current, skillId: id }))}
      />

      <ConfirmDialog
        open={confirm === "reset"}
        onOpenChange={(open) => !open && setConfirm(null)}
        title="重置渲染？"
        description="会清空已生成的分镜视频，保留分镜 JSON 和输入；重置后可更换模型/画幅/分辨率并重新生成全部镜头。"
        confirmLabel="重置"
        tone="danger"
        loading={busy === "reset"}
        onConfirm={() => void resetRender()}
      />
      <ConfirmDialog
        open={confirm === "delete"}
        onOpenChange={(open) => !open && setConfirm(null)}
        title="删除项目？"
        description="项目 JSON、音频切片、分镜视频和成片都会被删除，无法恢复。"
        confirmLabel="删除"
        tone="danger"
        loading={busy === "delete"}
        onConfirm={() => void deleteProject()}
      />
    </div>
  );
}

function MvCard({
  title,
  hint,
  icon,
  actions,
  children,
}: {
  title: ReactNode;
  hint?: ReactNode;
  icon?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="wb-card">
      <header className="wb-card-head">
        {icon}
        <h3>{title}</h3>
        {hint && <span className="muted small">{hint}</span>}
        {actions && (
          <>
            <span className="spacer" />
            {actions}
          </>
        )}
      </header>
      <div className="wb-card-body">{children}</div>
    </section>
  );
}

function usePromptValidation({
  shotIndex,
  songName,
  singerName,
  lyrics,
  onResult,
}: {
  shotIndex: number;
  songName: string;
  singerName: string;
  lyrics: string;
  onResult?: (validation: MvPromptValidation) => void;
}) {
  const [validation, setValidation] = useState<MvPromptValidation | null>(null);
  const [checking, setChecking] = useState(false);

  const validate = async (prompt: string) => {
    setChecking(true);
    try {
      const result = await api.mvValidatePrompt({
        prompt,
        shotIndex,
        songName,
        singerName,
        lyrics,
      });
      setValidation(result);
      onResult?.(result);
    } catch (error) {
      const failed: MvPromptValidation = {
        issues: [{ code: "MV_PROMPT_VALIDATE_FAILED", message: errorText(error), field: "" }],
        warnings: [],
      };
      setValidation(failed);
      onResult?.(failed);
    } finally {
      setChecking(false);
    }
  };

  return { validation, setValidation, checking, validate };
}

function PromptValidationAlert({ validation }: { validation: MvPromptValidation | null }) {
  if (!validation || (validation.issues.length === 0 && validation.warnings.length === 0)) {
    return null;
  }
  return (
    <div style={{ display: "grid", gap: 6, marginTop: 8 }}>
      {validation.issues.length > 0 && (
        <InlineAlert tone="danger" title="提示词校验未通过">
          <ul style={{ margin: 0, paddingLeft: 18 }}>
            {validation.issues.slice(0, 5).map((item) => (
              <li key={`${item.code}-${item.field}-${item.message}`}>{item.message}</li>
            ))}
          </ul>
        </InlineAlert>
      )}
      {validation.warnings.length > 0 && (
        <InlineAlert tone="warn" title="提示词提示">
          <ul style={{ margin: 0, paddingLeft: 18 }}>
            {validation.warnings.slice(0, 5).map((item) => (
              <li key={`${item.code}-${item.field}-${item.message}`}>{item.message}</li>
            ))}
          </ul>
        </InlineAlert>
      )}
    </div>
  );
}

function StoryboardShotCard({
  shotKey,
  shot,
  songName,
  singerName,
  lyrics,
  onChange,
  onValidationChange,
}: {
  shotKey: string;
  shot: MvStoryboardShot;
  songName: string;
  singerName: string;
  lyrics: string;
  onChange: (prompt: string) => void;
  onValidationChange: (validation: MvPromptValidation | null) => void;
}) {
  const shotIndex = shotNumber(shotKey);
  const { validation, setValidation, checking, validate } = usePromptValidation({
    shotIndex,
    songName,
    singerName,
    lyrics,
    onResult: onValidationChange,
  });

  return (
    <MvCard
      title={`镜头 ${shotIndex}`}
      icon={<Film size={15} />}
      hint={`${timeLabel(shot.start_time)} → ${timeLabel(shot.end_time)} · ${shot.duration.toFixed(3)}s`}
      actions={
        <Badge tone={usesSingerImage(shot.prompt) ? "info" : "neutral"}>
          {usesSingerImage(shot.prompt) ? "引用歌手图" : "不含歌手图"}
        </Badge>
      }
    >
      <details style={{ marginTop: 2 }}>
        <summary className="muted" style={{ cursor: "pointer", fontSize: 12 }}>
          编辑提示词
        </summary>
        <textarea
          className="input textarea mono"
          rows={10}
          value={shot.prompt}
          onChange={(event) => {
            onChange(event.target.value);
            setValidation(null);
          }}
          onBlur={(event) => void validate(event.currentTarget.value)}
          spellCheck={false}
          style={{ marginTop: 8 }}
        />
        <span className="field-hint">
          {checking ? "正在校验提示词…" : "失焦后自动校验；确认并保存前可直接修改。"}
        </span>
        <PromptValidationAlert validation={validation} />
      </details>
    </MvCard>
  );
}

function ShotCard({
  shot,
  songName,
  singerName,
  lyrics,
  disabled,
  regenerating,
  onRegenerate,
}: {
  shot: MvShot;
  songName: string;
  singerName: string;
  lyrics: string;
  disabled: boolean;
  regenerating: boolean;
  onRegenerate: (index: number, prompt: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [prompt, setPrompt] = useState(shot.prompt);
  const { validation, setValidation, checking, validate } = usePromptValidation({
    shotIndex: shot.index,
    songName,
    singerName,
    lyrics,
  });

  useEffect(() => {
    setPrompt(shot.prompt);
    if (shot.status === "rendering") setEditing(false);
  }, [shot.prompt, shot.status]);

  return (
    <MvCard
      title={`镜头 ${shot.index}`}
      icon={<Film size={15} />}
      hint={`${msLabel(shot.startMs)} · ${shot.durationS.toFixed(3)}s · ${shot.keepFrames}f`}
      actions={
        <>
          <Badge tone={usesSingerImage(shot.prompt) ? "info" : "neutral"}>
            {usesSingerImage(shot.prompt) ? "引用歌手图" : "不含歌手图"}
          </Badge>
          <Badge tone={statusTone(shot.status)}>{STATUS_LABEL[shot.status] || shot.status}</Badge>
        </>
      }
    >
      {shot.error && (
        <p style={{ color: "var(--danger-text)", fontSize: 12, margin: 0 }}>{shot.error}</p>
      )}

      {shot.videoPath && (
        <video
          controls
          controlsList="nodownload"
          disablePictureInPicture
          onContextMenu={(event) => event.preventDefault()}
          preload="metadata"
          src={api.mediaUrl(shot.videoPath, shot.finishedAt || shot.startedAt)}
          style={{ width: "100%", maxHeight: 300, background: "#000", borderRadius: 8 }}
        />
      )}

        <div style={{ display: "flex", alignItems: "center", gap: 8, marginTop: 10 }}>
          <span className="muted" style={{ fontSize: 12 }}>
            全部镜头完成后，可修改提示词只重跑这一镜，并自动重新合成成片
          </span>
          <span className="spacer" />
          {!editing && (
            <Button
              variant="secondary"
              size="sm"
              icon={<Pencil size={14} />}
              disabled={disabled}
              onClick={() => {
                setPrompt(shot.prompt);
                setEditing(true);
              }}
            >
              编辑并重新生成
            </Button>
          )}
        </div>

        {editing ? (
          <>
            <textarea
              className="input textarea mono"
              rows={10}
              value={prompt}
              onChange={(event) => {
                setPrompt(event.target.value);
                setValidation(null);
              }}
              onBlur={() => void validate(prompt)}
              disabled={regenerating}
              spellCheck={false}
              style={{ marginTop: 8 }}
            />
            <span className="field-hint">
              {checking ? "正在校验提示词…" : "失焦后自动校验；保存后会重跑该镜。"}
            </span>
            <PromptValidationAlert validation={validation} />
            <div style={{ display: "flex", gap: 8, marginTop: 8, justifyContent: "flex-end" }}>
              <Button
                variant="ghost"
                size="sm"
                disabled={regenerating}
                onClick={() => {
                  setPrompt(shot.prompt);
                  setValidation(null);
                  setEditing(false);
                }}
              >
                取消
              </Button>
              <Button
                variant="primary"
                size="sm"
                loading={regenerating}
                disabled={disabled || !prompt.trim()}
                onClick={() => onRegenerate(shot.index, prompt)}
              >
                保存并重新生成
              </Button>
            </div>
          </>
        ) : (
          <details style={{ marginTop: 8 }}>
            <summary className="muted" style={{ cursor: "pointer", fontSize: 12 }}>
              查看提示词
            </summary>
            <pre
              className="cmd-block"
              style={{ whiteSpace: "pre-wrap", maxHeight: 220, overflow: "auto", marginTop: 8 }}
            >
              {shot.prompt}
            </pre>
          </details>
        )}
    </MvCard>
  );
}
