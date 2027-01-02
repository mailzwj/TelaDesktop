import type {
  AccessInfo,
  ApiErrorBody,
  AppUpdateEnvelope,
  AudioAsrRequest,
  AudioCloneRequest,
  AudioTrimRequest,
  AudioTrimResult,
  AudioStatusEnvelope,
  AssetProbe,
  AssetUnderstanding,
  AssetUnderstandRequest,
  BatchDeleteResult,
  BatchRequest,
  BatchResult,
  Bootstrap,
  CacheOverview,
  CacheStats,
  Capabilities,
  DepsEnvelope,
  DirectorOptions,
  DirectorProject,
  DirectorProjectSummary,
  DoctorResult,
  DownloadsState,
  Draft,
  DraftSummary,
  EngineCheck,
  EngineEnvelope,
  FailurePolicy,
  Hardware,
  Job,
  JobLogs,
  LibraryItem,
  LibraryList,
  LibraryQuery,
  LibraryScan,
  LlmStatus,
  MinimalProfileEnvelope,
  ModelCatalog,
  ModelDeleteResult,
  ModelImportResult,
  ModelMoveResult,
  ModelPrefs,
  MvOptions,
  MvProject,
  MvProjectSummary,
  MvPromptValidateRequest,
  MvPromptValidation,
  MvRenderSettings,
  MvSkill,
  MvSkillRequest,
  MvSkillSummary,
  MvStoryboardRequest,
  MvStoryboardResponse,
  Preset,
  PreviewResult,
  ProbeResult,
  PromptLibraryEnvelope,
  PromptOptimizeRequest,
  PromptOptimizeResult,
  PromptSnippet,
  QueueExport,
  QueueImportResult,
  RefModLimits,
  RefModBatchResult,
  RefModImportResult,
  RefModPreflight,
  RefModSummary,
  ServeEnvelope,
  ServeFree,
  ServeLog,
  ServeStartRequest,
  ServeStatus,
  SettingsPublic,
  Spec,
  SpecModeMeta,
  SpecValidation,
  Storyboard,
  StoryboardLimits,
  StoryboardPreflight,
  StoryboardShot,
  StoryboardSummary,
  Tutorial,
} from "./types";

export class ApiError extends Error {
  code: string;
  detail: string;
  status: number;
  /** Seconds the server asked us to wait (`Retry-After`), when it sent one. */
  retryAfter?: number;

  constructor(message: string, code = "INTERNAL", detail = "", status = 0, retryAfter?: number) {
    super(message);
    this.name = "ApiError";
    this.code = code;
    this.detail = detail;
    this.status = status;
    this.retryAfter = retryAfter;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  if (init?.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const response = await fetch(path, { ...init, headers, credentials: "same-origin" });
  const text = await response.text();
  let payload: unknown = null;
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      payload = text;
    }
  }
  if (!response.ok) {
    const body = payload as ApiErrorBody | null;
    const error = body && typeof body === "object" && "error" in body ? body.error : null;
    const retryAfterHeader = response.headers.get("retry-after");
    const retryAfter = retryAfterHeader ? Number.parseInt(retryAfterHeader, 10) : Number.NaN;
    throw new ApiError(
      error?.message || `请求失败（HTTP ${response.status}）`,
      error?.code || "HTTP_ERROR",
      error?.detail || (typeof payload === "string" ? payload : ""),
      response.status,
      Number.isFinite(retryAfter) ? Math.max(0, retryAfter) : undefined,
    );
  }
  return payload as T;
}

export const api = {
  bootstrap: () => request<Bootstrap>("/api/bootstrap"),
  hardware: (refresh = false) => request<Hardware>(`/api/system/hardware${refresh ? "?refresh=1" : ""}`),
  doctor: (refresh = false) => request<DoctorResult>(`/api/system/doctor${refresh ? "?refresh=1" : ""}`),
  accessInfo: () => request<AccessInfo>("/api/system/access"),
  engine: () => request<EngineEnvelope>("/api/engine"),
  appUpdate: () => request<AppUpdateEnvelope>("/api/app/update"),
  checkAppUpdate: (force = true) =>
    request<{ check: AppUpdateEnvelope["check"] }>("/api/app/update/check", {
      method: "POST",
      body: JSON.stringify({ force }),
    }),
  downloadAppUpdate: () =>
    request<{ update: AppUpdateEnvelope["update"] }>("/api/app/update/download", { method: "POST" }),
  cancelAppUpdate: () =>
    request<{ update: AppUpdateEnvelope["update"] }>("/api/app/update/cancel", { method: "POST" }),
  installAppUpdate: () =>
    request<{ result: { ok: boolean; restarting: boolean; version?: string | null } }>(
      "/api/app/update/install",
      { method: "POST" },
    ),
  serve: () => request<ServeEnvelope>("/api/serve"),
  startServe: (payload: ServeStartRequest) =>
    request<{ serve: ServeStatus }>("/api/serve/start", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  stopServe: () =>
    request<{ serve: ServeStatus }>("/api/serve/stop", { method: "POST" }),
  freeServe: () =>
    request<{ free: ServeFree; serve: ServeStatus }>("/api/serve/free", { method: "POST" }),
  serveLog: (lines = 300) =>
    request<{ log: ServeLog }>(`/api/serve/log?lines=${lines}`),
  checkUpdate: (force = true) =>
    request<{ check: EngineCheck }>("/api/engine/check", {
      method: "POST",
      body: JSON.stringify({ force }),
    }),
  install: (payload: { version?: string; zipPath?: string; expectedVersion?: string }) =>
    request<{ install: EngineEnvelope["install"] }>("/api/engine/install", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  cancelInstall: () =>
    request<{ install: EngineEnvelope["install"] }>("/api/engine/install/cancel", { method: "POST" }),
  activate: (version: string) =>
    request<{ engine: EngineEnvelope["engine"] }>("/api/engine/activate", {
      method: "POST",
      body: JSON.stringify({ version }),
    }),
  rollback: () => request<{ engine: EngineEnvelope["engine"] }>("/api/engine/rollback", { method: "POST" }),
  verify: (version?: string) =>
    request<{ verify: { ok: boolean; version: string; expected: string; output: string }; engine: EngineEnvelope["engine"] }>(
      "/api/engine/verify",
      { method: "POST", body: JSON.stringify(version ? { version } : {}) },
    ),
  removeVersion: (version: string) =>
    request<{ engine: EngineEnvelope["engine"] }>(`/api/engine/versions/${encodeURIComponent(version)}`, {
      method: "DELETE",
    }),
  capabilities: (version?: string, refresh = false) =>
    request<{ capabilities: Capabilities }>(
      `/api/engine/capabilities?${new URLSearchParams({
        ...(version ? { version } : {}),
        ...(refresh ? { refresh: "1" } : {}),
      })}`,
    ),
  deps: (refresh = false, deep = false) =>
    request<DepsEnvelope>(
      `/api/deps?${new URLSearchParams({
        ...(refresh ? { refresh: "1" } : {}),
        ...(deep ? { deep: "1" } : {}),
      })}`,
    ),
  installDep: (name: "llama" | "ffmpeg" | "audio", force = false) =>
    request<{ install: DepsEnvelope["install"] }>("/api/deps/install", {
      method: "POST",
      body: JSON.stringify({ name, force }),
    }),
  cancelDepInstall: () =>
    request<{ install: DepsEnvelope["install"] }>("/api/deps/install/cancel", { method: "POST" }),
  removeDep: (name: "llama" | "ffmpeg" | "audio") =>
    request<DepsEnvelope>(`/api/deps/${name}`, { method: "DELETE" }),
  audioStatus: () => request<AudioStatusEnvelope>("/api/audio/status"),
  audioAsr: (payload: AudioAsrRequest) =>
    request<{ job: Job }>("/api/audio/asr", { method: "POST", body: JSON.stringify(payload) }),
  audioClone: (payload: AudioCloneRequest) =>
    request<{ job: Job }>("/api/audio/clone", { method: "POST", body: JSON.stringify(payload) }),
  audioTrim: (payload: AudioTrimRequest) =>
    request<AudioTrimResult>("/api/audio/trim", { method: "POST", body: JSON.stringify(payload) }),
  audioFileUrl: (jobId: string, name: string) =>
    `/api/audio/jobs/${encodeURIComponent(jobId)}/files/${encodeURIComponent(name)}`,
  /** Raw text of one audio product (transcript.txt / transcript.srt). */
  audioFileText: (jobId: string, name: string) =>
    request<string>(`/api/audio/jobs/${encodeURIComponent(jobId)}/files/${encodeURIComponent(name)}`),
  saveAudioFile: (jobId: string, name: string, path: string) =>
    request<{ ok: boolean; path: string; sizeBytes: number }>(
      `/api/audio/jobs/${encodeURIComponent(jobId)}/save`,
      { method: "POST", body: JSON.stringify({ name, path }) },
    ),
  llm: () => request<LlmStatus>("/api/llm"),
  startLlm: () => request<{ local: LlmStatus["local"] }>("/api/llm/start", { method: "POST" }),
  stopLlm: () => request<{ local: LlmStatus["local"] }>("/api/llm/stop", { method: "POST" }),
  testLlm: () => request<{ ok: boolean; reply: string; elapsedMs: number; model: string }>("/api/llm/test", { method: "POST" }),
  saveLlmKey: (apiKey: string) =>
    request<{ keySet: boolean }>("/api/llm/credentials", {
      method: "PUT",
      body: JSON.stringify({ apiKey }),
    }),
  clearLlmKey: () => request<{ keySet: boolean }>("/api/llm/credentials", { method: "DELETE" }),
  optimizePrompt: (payload: PromptOptimizeRequest) =>
    request<PromptOptimizeResult>("/api/prompt/optimize", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  cancelOptimize: (requestId: string) =>
    request<{ cancelled: boolean }>("/api/prompt/optimize/cancel", {
      method: "POST",
      body: JSON.stringify({ requestId }),
    }),
  understandAsset: (payload: AssetUnderstandRequest) =>
    request<{ asset: AssetUnderstanding }>("/api/prompt/assets/understand", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  settings: () => request<SettingsPublic>("/api/settings"),
  saveSettings: (patch: Record<string, unknown>) =>
    request<{ settings: SettingsPublic["settings"]; resolved: SettingsPublic["resolved"]; env: Record<string, string> }>(
      "/api/settings",
      { method: "PUT", body: JSON.stringify({ patch }) },
    ),
  pick: (payload: { kind: "file" | "dir" | "save"; title?: string; initialDir?: string; filters?: { label: string; pattern: string }[]; defaultName?: string }) =>
    request<{ paths: string[] }>("/api/fs/pick", { method: "POST", body: JSON.stringify(payload) }),
  probe: (path: string) => request<ProbeResult>("/api/fs/probe", { method: "POST", body: JSON.stringify({ path }) }),
  reveal: (path: string) => request<{ ok: boolean }>("/api/fs/reveal", { method: "POST", body: JSON.stringify({ path }) }),
  openPath: (path: string) => request<{ ok: boolean }>("/api/fs/open", { method: "POST", body: JSON.stringify({ path }) }),
  openExternal: (url: string) =>
    request<{ ok: boolean }>("/api/system/open-external", { method: "POST", body: JSON.stringify({ url }) }),
  diagnostics: (options?: { includeSettings?: boolean; includeLogs?: boolean }) =>
    request<{ path: string; sizeBytes: number; createdAt: string }>("/api/system/diagnostics", {
      method: "POST",
      body: JSON.stringify(options || {}),
    }),
  logs: (file = "", lines = 200) =>
    request<{ file: string; path?: string; lines: string[]; sizeBytes?: number }>(
      `/api/logs/tail?${new URLSearchParams({ file, lines: String(lines) })}`,
    ),

  // -- workbench (M1-B) ------------------------------------------------
  modes: () => request<{ version: number; modes: SpecModeMeta[] }>("/api/spec/modes"),
  defaults: (mode: string) =>
    request<{ spec: Spec }>(`/api/spec/defaults?mode=${encodeURIComponent(mode)}`),
  minimalProfile: (mode: string, checkpoint = "") =>
    request<MinimalProfileEnvelope>(
      `/api/minimal/profile?mode=${encodeURIComponent(mode)}${
        checkpoint ? `&checkpoint=${encodeURIComponent(checkpoint)}` : ""
      }`,
    ),

  // -- MV workbench -----------------------------------------------------
  mvOptions: () => request<MvOptions>("/api/mv/options"),
  mvStoryboard: (payload: MvStoryboardRequest) =>
    request<MvStoryboardResponse>("/api/mv/storyboard", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  mvCancelStoryboard: () =>
    request<{ cancelled: boolean }>("/api/mv/storyboard/cancel", { method: "POST" }),
  mvSkills: () => request<{ skills: MvSkillSummary[] }>("/api/mv/skills"),
  mvSkill: (id: string) =>
    request<{ skill: MvSkill }>(`/api/mv/skills/${encodeURIComponent(id)}`),
  mvSkillSave: (payload: MvSkillRequest) =>
    request<{ skill: MvSkill }>("/api/mv/skills", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  mvSkillDelete: (id: string) =>
    request<{ deleted: boolean }>(`/api/mv/skills/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),
  mvSkillImport: (path: string) =>
    request<{ skill: MvSkill }>("/api/mv/skills/import", {
      method: "POST",
      body: JSON.stringify({ path }),
    }),
  mvValidatePrompt: (payload: MvPromptValidateRequest) =>
    request<MvPromptValidation>("/api/mv/prompt/validate", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  mvProjects: () => request<{ projects: MvProjectSummary[] }>("/api/mv/projects"),
  mvCreateProject: (payload: {
    inputs: Record<string, unknown>;
    storyboard: Record<string, unknown>;
    render: Partial<MvRenderSettings>;
  }) =>
    request<{ project: MvProject }>("/api/mv/projects", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  mvProject: (id: string) =>
    request<{ project: MvProject }>(`/api/mv/projects/${encodeURIComponent(id)}`),
  mvDeleteProject: (id: string) =>
    request<{ deleted: boolean }>(`/api/mv/projects/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),
  mvUpdateSettings: (id: string, settings: Partial<MvRenderSettings>) =>
    request<{ project: MvProject }>(
      `/api/mv/projects/${encodeURIComponent(id)}/render-settings`,
      { method: "PATCH", body: JSON.stringify(settings) },
    ),
  mvRender: (id: string) =>
    request<{ project: MvProject }>(`/api/mv/projects/${encodeURIComponent(id)}/render`, {
      method: "POST",
    }),
  mvRegenerateShot: (id: string, index: number, prompt: string) =>
    request<{ project: MvProject }>(
      `/api/mv/projects/${encodeURIComponent(id)}/shots/${index}/regenerate`,
      { method: "POST", body: JSON.stringify({ prompt }) },
    ),
  mvStop: (id: string) =>
    request<{ project: MvProject }>(`/api/mv/projects/${encodeURIComponent(id)}/stop`, {
      method: "POST",
    }),
  mvMerge: (id: string) =>
    request<{ project: MvProject }>(`/api/mv/projects/${encodeURIComponent(id)}/merge`, {
      method: "POST",
    }),
  mvResetRender: (id: string) =>
    request<{ project: MvProject }>(
      `/api/mv/projects/${encodeURIComponent(id)}/reset-render`,
      { method: "POST" },
    ),

  // -- director workbench -----------------------------------------------
  directorOptions: () => request<DirectorOptions>("/api/director/options"),
  directorProjects: () => request<{ projects: DirectorProjectSummary[] }>("/api/director/projects"),
  directorCreate: (payload: {
    entry: "idea" | "script";
    title: string;
    idea?: string;
    script?: string;
    g0?: Record<string, unknown>;
  }) =>
    request<{ project: DirectorProject }>("/api/director/projects", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  directorProject: (id: string) =>
    request<{ project: DirectorProject }>(`/api/director/projects/${encodeURIComponent(id)}`),
  directorDelete: (id: string) =>
    request<{ deleted: boolean }>(`/api/director/projects/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),
  directorPatch: (id: string, payload: Record<string, unknown>) =>
    request<{ project: DirectorProject }>(`/api/director/projects/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  directorStage: (
    id: string,
    stage: "outline" | "script" | "assets/extract" | "shots/split",
    body: Record<string, unknown> = {},
  ) =>
    request<{ project: DirectorProject; stage: string }>(
      `/api/director/projects/${encodeURIComponent(id)}/${stage}`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  directorCancelLlm: (id: string) =>
    request<{ cancelled: boolean }>(`/api/director/projects/${encodeURIComponent(id)}/llm/cancel`, {
      method: "POST",
      body: "{}",
    }),
  directorCompile: (id: string, index: number, body: Record<string, unknown> = {}) =>
    request<{ project: DirectorProject; stage: string }>(
      `/api/director/projects/${encodeURIComponent(id)}/shots/${index}/compile`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  directorCompileAll: (id: string, body: Record<string, unknown> = {}) =>
    request<{ project: DirectorProject; stage: string }>(
      `/api/director/projects/${encodeURIComponent(id)}/shots/compile-all`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  directorScriptSkip: (id: string) =>
    request<{ project: DirectorProject }>(
      `/api/director/projects/${encodeURIComponent(id)}/script/skip`,
      { method: "POST" },
    ),
  directorAssetsGenerate: (id: string) =>
    request<{ project: DirectorProject }>(
      `/api/director/projects/${encodeURIComponent(id)}/assets/generate`,
      { method: "POST" },
    ),
  directorAssetRegenerate: (id: string, assetId: string, payload: { seed?: number; prompt?: string }) =>
    request<{ project: DirectorProject; started: boolean }>(
      `/api/director/projects/${encodeURIComponent(id)}/assets/${encodeURIComponent(assetId)}/regenerate`,
      { method: "POST", body: JSON.stringify(payload) },
    ),
  directorAssetVoice: (id: string, assetId: string, path: string) =>
    request<{ project: DirectorProject }>(
      `/api/director/projects/${encodeURIComponent(id)}/assets/${encodeURIComponent(assetId)}/voice`,
      { method: "PATCH", body: JSON.stringify({ path }) },
    ),
  directorPatchShot: (id: string, index: number, payload: Record<string, unknown>) =>
    request<{ project: DirectorProject }>(
      `/api/director/projects/${encodeURIComponent(id)}/shots/${index}`,
      { method: "PATCH", body: JSON.stringify(payload) },
    ),
  directorValidate: (id: string) =>
    request<{ issues: unknown[]; fails: unknown[]; warns: unknown[] }>(
      `/api/director/projects/${encodeURIComponent(id)}/validate`,
      { method: "POST" },
    ),
  directorConfirm: (id: string, stage: string) =>
    request<{ project: DirectorProject }>(
      `/api/director/projects/${encodeURIComponent(id)}/stages/${stage}/confirm`,
      { method: "POST" },
    ),
  directorReopen: (id: string, stage: string) =>
    request<{ project: DirectorProject }>(
      `/api/director/projects/${encodeURIComponent(id)}/stages/${stage}/reopen`,
      { method: "POST" },
    ),
  directorRenderSettings: (id: string, payload: Record<string, unknown>) =>
    request<{ project: DirectorProject }>(
      `/api/director/projects/${encodeURIComponent(id)}/render-settings`,
      { method: "PATCH", body: JSON.stringify(payload) },
    ),
  directorRender: (id: string) =>
    request<{ project: DirectorProject }>(
      `/api/director/projects/${encodeURIComponent(id)}/render`,
      { method: "POST" },
    ),
  directorStop: (id: string) =>
    request<{ project: DirectorProject }>(
      `/api/director/projects/${encodeURIComponent(id)}/stop`,
      { method: "POST" },
    ),
  directorRegenerate: (id: string, index: number) =>
    request<{ project: DirectorProject }>(
      `/api/director/projects/${encodeURIComponent(id)}/shots/${index}/regenerate`,
      { method: "POST" },
    ),
  directorMerge: (id: string) =>
    request<{ project: DirectorProject }>(
      `/api/director/projects/${encodeURIComponent(id)}/merge`,
      { method: "POST" },
    ),
  directorResetRender: (id: string) =>
    request<{ project: DirectorProject }>(
      `/api/director/projects/${encodeURIComponent(id)}/reset-render`,
      { method: "POST" },
    ),
  directorExportFeed: (id: string) =>
    request<{ files: { name: string }[]; dir: string }>(
      `/api/director/projects/${encodeURIComponent(id)}/export/feed`,
      { method: "POST" },
    ),
  batchJobs: (payload: BatchRequest) =>
    request<BatchResult>("/api/jobs/batch", { method: "POST", body: JSON.stringify(payload) }),
  exportQueue: (includeFinished = true) =>
    request<{ queue: QueueExport; count: number }>(
      `/api/queue/export?includeFinished=${includeFinished ? "true" : "false"}`,
    ),
  importQueue: (queue: QueueExport, failurePolicy: FailurePolicy = "continue") =>
    request<QueueImportResult>("/api/queue/import", {
      method: "POST",
      body: JSON.stringify({ queue, failurePolicy }),
    }),
  presets: () => request<{ presets: Preset[] }>("/api/presets"),
  // 视频教程：清单与二维码都来自内置 resources/tutorials，元数据不在前端硬编码。
  tutorials: () => request<{ tutorials: Tutorial[] }>("/api/tutorials"),
  savePreset: (payload: { id: string; title: string; spec: Spec }) =>
    request<{ preset: Preset }>("/api/presets", { method: "POST", body: JSON.stringify(payload) }),
  deletePreset: (id: string) =>
    request<{ ok: boolean; id: string }>(`/api/presets/${encodeURIComponent(id)}`, { method: "DELETE" }),
  prompts: () => request<PromptLibraryEnvelope>("/api/prompts"),
  savePrompt: (payload: { id?: string; title: string; text: string; tags: string[]; mode?: string }) =>
    request<{ prompt: PromptSnippet }>("/api/prompts", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deletePrompt: (id: string) =>
    request<{ ok: boolean; id: string }>(`/api/prompts/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),
  importPrompts: (path: string) =>
    request<{ imported: PromptSnippet[]; count: number; skipped: string[] }>("/api/prompts/import", {
      method: "POST",
      body: JSON.stringify({ path }),
    }),
  exportPrompts: (path: string) =>
    request<{ path: string; count: number }>("/api/prompts/export", {
      method: "POST",
      body: JSON.stringify({ path }),
    }),
  validate: (spec: Spec) =>
    request<SpecValidation>("/api/validate", { method: "POST", body: JSON.stringify({ spec }) }),
  preview: (spec: Spec, engineExe = "tela.exe") =>
    request<PreviewResult>("/api/command/preview", {
      method: "POST",
      body: JSON.stringify({ spec, engineExe }),
    }),
  exportCommand: (payload: { spec?: Spec; jobId?: string; format: "ps1" | "bat"; path: string }) =>
    request<{ path: string; format: string; sizeBytes: number; argvLength: number }>("/api/command/export", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  models: () => request<{ models: ModelCatalog }>("/api/models"),
  modelPrefs: () => request<ModelPrefs>("/api/models/prefs"),
  setModelFavorite: (payload: { path: string; favorite: boolean }) =>
    request<ModelPrefs>("/api/models/favorite", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  modelsScan: () => request<{ models: ModelCatalog }>("/api/models/scan", { method: "POST" }),
  importModels: (payload: { role: string; paths: string[] }) =>
    request<{ import: ModelImportResult; models: ModelCatalog }>("/api/models/import", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteModel: (path: string) =>
    request<{ deleted: ModelDeleteResult; models: ModelCatalog }>("/api/models/delete", {
      method: "POST",
      body: JSON.stringify({ path }),
    }),
  moveModel: (payload: { path: string; role: string }) =>
    request<{ moved: ModelMoveResult; models: ModelCatalog }>("/api/models/move", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  cache: () => request<CacheOverview>("/api/cache"),
  cleanCache: () =>
    request<{ clean: { path: string; files: number; bytes: number; freedBytes: number }; cache: CacheStats }>(
      "/api/cache/clean",
      { method: "POST" },
    ),
  downloads: () => request<{ downloads: DownloadsState }>("/api/models/downloads"),
  startDownloads: (payload: { modelIds?: string[]; pack?: string }) =>
    request<{ downloads: DownloadsState }>("/api/models/downloads", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  pauseDownload: (id: string) =>
    request<{ downloads: DownloadsState }>(`/api/models/downloads/${encodeURIComponent(id)}/pause`, {
      method: "POST",
    }),
  cancelDownload: (id: string) =>
    request<{ downloads: DownloadsState }>(`/api/models/downloads/${encodeURIComponent(id)}/cancel`, {
      method: "POST",
    }),
  cancelAllDownloads: () =>
    request<{ downloads: DownloadsState }>("/api/models/downloads/cancel-all", { method: "POST" }),
  drafts: () => request<{ drafts: DraftSummary[] }>("/api/specs"),
  draft: (id: string) => request<{ draft: Draft }>(`/api/specs/${encodeURIComponent(id)}`),
  saveDraft: (id: string, spec: Spec, title = "") =>
    request<{ draft: Draft }>(`/api/specs/${encodeURIComponent(id)}`, {
      method: "PUT",
      body: JSON.stringify({ spec, title }),
    }),
  deleteDraft: (id: string) =>
    request<{ ok: boolean }>(`/api/specs/${encodeURIComponent(id)}`, { method: "DELETE" }),
  probeAssets: (paths: string[]) =>
    request<{ assets: AssetProbe[] }>("/api/media/probe", {
      method: "POST",
      body: JSON.stringify({ paths }),
    }),
  saveInpaintMask: (png: string, session = "inpaint") =>
    request<{ path: string; width: number; height: number; bytes: number }>("/api/inpaint/mask", {
      method: "POST",
      body: JSON.stringify({ session, png }),
    }),
  mediaUrl: (path: string, version?: string | number) =>
    `/api/media/preview?path=${encodeURIComponent(path)}${
      version ? `&v=${encodeURIComponent(String(version))}` : ""
    }`,

  // -- jobs (M1-C) ------------------------------------------------------
  jobs: (status = "", limit = 200) =>
    request<{ jobs: Job[] }>(
      `/api/jobs?${new URLSearchParams({ ...(status ? { status } : {}), limit: String(limit) })}`,
    ),
  job: (id: string) => request<{ job: Job }>(`/api/jobs/${encodeURIComponent(id)}`),
  /** Latest sampling preview; ``v`` busts WebView2's image cache per frame. */
  jobPreviewUrl: (id: string, seq = 0) =>
    `/api/jobs/${encodeURIComponent(id)}/preview${seq > 0 ? `?v=${seq}` : ""}`,
  createJob: (spec: Spec, title = "") =>
    request<{ job: Job }>("/api/jobs", { method: "POST", body: JSON.stringify({ spec, title }) }),
  cancelJob: (id: string) =>
    request<{ job: Job }>(`/api/jobs/${encodeURIComponent(id)}/cancel`, { method: "POST" }),
  retryJob: (id: string) =>
    request<{ job: Job }>(`/api/jobs/${encodeURIComponent(id)}/retry`, { method: "POST" }),
  jobLogs: (id: string, after = 0, limit = 500) =>
    request<JobLogs>(
      `/api/jobs/${encodeURIComponent(id)}/logs?${new URLSearchParams({
        after: String(after),
        limit: String(limit),
      })}`,
    ),
  revealJob: (id: string) =>
    request<{ ok: boolean; path: string }>(`/api/jobs/${encodeURIComponent(id)}/reveal`, { method: "POST" }),
  deleteJob: (id: string) =>
    request<{ ok: boolean; jobId: string }>(`/api/jobs/${encodeURIComponent(id)}`, { method: "DELETE" }),
  batchDeleteJobs: (ids: string[]) =>
    request<BatchDeleteResult>("/api/jobs/batch-delete", {
      method: "POST",
      body: JSON.stringify({ ids }),
    }),
  thumbUrl: (path: string, size = 512) =>
    `/api/media/thumb?${new URLSearchParams({ path, size: String(size) })}`,
  // 作品库文件访问：只放行索引里的路径（后端校验）
  fileThumbUrl: (path: string, size = 512) =>
    `/api/files/thumb?${new URLSearchParams({ path, size: String(size) })}`,
  fileStreamUrl: (path: string) => `/api/files/stream?${new URLSearchParams({ path })}`,
  library: (params: LibraryQuery = {}) => {
    const search = new URLSearchParams();
    if (params.query) search.set("query", params.query);
    if (params.kind) search.set("kind", params.kind);
    if (params.mode) search.set("mode", params.mode);
    if (params.favorite !== undefined) search.set("favorite", params.favorite ? "1" : "0");
    if (params.sort) search.set("sort", params.sort);
    if (params.limit !== undefined) search.set("limit", String(params.limit));
    if (params.offset !== undefined) search.set("offset", String(params.offset));
    if (params.refresh) search.set("refresh", "1");
    return request<LibraryList>(`/api/library?${search.toString()}`);
  },
  libraryItem: (id: string) => request<{ item: LibraryItem }>(`/api/library/${encodeURIComponent(id)}`),
  libraryScan: () => request<{ scan: LibraryScan }>("/api/library/scan", { method: "POST" }),
  libraryUpdate: (id: string, patch: { favorite?: boolean; tags?: string[] }) =>
    request<{ item: LibraryItem }>(`/api/library/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),
  libraryDelete: (id: string, deleteFile = false) =>
    request<{ ok: boolean; fileDeleted: boolean }>(
      `/api/library/${encodeURIComponent(id)}${deleteFile ? "?delete_file=1" : ""}`,
      { method: "DELETE" },
    ),
  batchDeleteLibrary: (ids: string[]) =>
    request<BatchDeleteResult>("/api/library/batch-delete", {
      method: "POST",
      body: JSON.stringify({ ids }),
    }),
  libraryExport: (id: string, path: string) =>
    request<{ ok: boolean; path: string; sizeBytes: number }>(
      `/api/library/${encodeURIComponent(id)}/export`,
      { method: "POST", body: JSON.stringify({ path }) },
    ),
  librarySpec: (id: string) =>
    request<{ spec: Spec }>(`/api/library/${encodeURIComponent(id)}/spec`),
  libraryRenderspec: (id: string) =>
    request<{ spec: Spec; source: string; issues: { code: string; message: string }[] }>(
      `/api/library/${encodeURIComponent(id)}/renderspec`,
    ),
  libraryReplay: (id: string) =>
    request<{ job: { id: string } }>(`/api/library/${encodeURIComponent(id)}/replay`, {
      method: "POST",
    }),

  // -- storyboards (M5) ------------------------------------------------
  storyboards: () => request<{ storyboards: StoryboardSummary[] }>("/api/storyboards"),
  storyboardLimits: () => request<{ limits: StoryboardLimits }>("/api/storyboards/limits"),
  storyboard: (id: string) =>
    request<{ storyboard: Storyboard }>(`/api/storyboards/${encodeURIComponent(id)}`),
  saveStoryboard: (payload: { id?: string; title: string; shots: StoryboardShot[]; spec: Spec }) =>
    request<{ storyboard: Storyboard }>("/api/storyboards", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteStoryboard: (id: string) =>
    request<{ ok: boolean; id: string }>(`/api/storyboards/${encodeURIComponent(id)}`, { method: "DELETE" }),
  storyboardPreflight: (spec: Spec) =>
    request<StoryboardPreflight>("/api/storyboards/preflight", {
      method: "POST",
      body: JSON.stringify({ spec }),
    }),
  submitStoryboard: (id: string) =>
    request<{ job: Job }>(`/api/storyboards/${encodeURIComponent(id)}/submit`, { method: "POST" }),
  importStoryboard: (path: string) =>
    request<{ shots: StoryboardShot[] }>("/api/storyboards/import", {
      method: "POST",
      body: JSON.stringify({ path }),
    }),
  exportStoryboard: (path: string, shots: StoryboardShot[]) =>
    request<{ ok: boolean; path: string; sizeBytes: number; shots: number }>("/api/storyboards/export", {
      method: "POST",
      body: JSON.stringify({ path, shots }),
    }),

  // -- RefMod (M5) -----------------------------------------------------
  refmods: () =>
    request<{ refmods: RefModSummary[]; root: string; refmodDir: string; limits: RefModLimits }>(
      "/api/refmods",
    ),
  refmodLimits: () => request<{ limits: RefModLimits; root: string }>("/api/refmods/limits"),
  refmodPreflight: (spec: Spec, overwrite = false) =>
    request<RefModPreflight>("/api/refmods/preflight", {
      method: "POST",
      body: JSON.stringify({ spec, overwrite }),
    }),
  createRefMod: (spec: Spec, title: string, overwrite = false) =>
    request<{ job: Job; target: string }>("/api/refmods", {
      method: "POST",
      body: JSON.stringify({ spec, title, overwrite }),
    }),
  batchCreateRefMods: (payload: {
    spec: Spec;
    items: { path: string; outName: string }[];
    overwrite?: boolean;
  }) =>
    request<RefModBatchResult>("/api/refmods/batch", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  importRefMods: (paths: string[], overwrite = false) =>
    request<RefModImportResult>("/api/refmods/import", {
      method: "POST",
      body: JSON.stringify({ paths, overwrite }),
    }),
  renameRefMod: (id: string, name: string) =>
    request<{ refmod: RefModSummary }>(`/api/refmods/${encodeURIComponent(id)}/rename`, {
      method: "POST",
      body: JSON.stringify({ name }),
    }),
  deleteRefMod: (id: string) =>
    request<{ ok: boolean; id: string; path: string; recycle: boolean }>(
      `/api/refmods/${encodeURIComponent(id)}`,
      { method: "DELETE" },
    ),
};
