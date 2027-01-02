export type ReadinessLevel = "ok" | "warn" | "block";

export interface GpuInfo {
  present: boolean;
  name: string;
  driver: string;
  memoryMb: number;
  computeCap: number | null;
  smArch: string | null;
  deviceCount: number;
  source: string;
  notes: string[];
}

export interface Hardware {
  gpu: GpuInfo;
  driverCudaCeiling: string;
  host: { totalMb: number; availableMb: number; loadPercent: number };
  readiness: {
    supported: boolean;
    level: ReadinessLevel;
    title: string;
    detail: string;
    reasons: string[];
  };
  platform: { os: string; python: string };
}

export type EngineSlot = "active" | "backup" | "installed";

export interface EngineVersion {
  version: string;
  slot: EngineSlot;
  exePath: string;
  path: string;
  sizeBytes: number;
  source: string;
  installedAt: string | null;
  verifiedAt: string | null;
  sha256: string | null;
  abi: number | null;
  exists: boolean;
}

export interface EngineState {
  root: string;
  external: boolean;
  installable: boolean;
  active: EngineVersion | null;
  backup: EngineVersion | null;
  installed: EngineVersion[];
  disk: { totalBytes: number; freeBytes: number; engineBytes: number };
  lastCheck: Partial<EngineCheck>;
  capabilitySummary: { version: string; flagCount: number; subcommands: string[] } | null;
  env: Record<string, string>;
}

export interface EngineAsset {
  name: string;
  size: number;
  digest: string;
  url: string;
}

export interface EngineCheck {
  latest: string;
  tag: string;
  name: string;
  publishedAt: string | null;
  notes: string;
  htmlUrl: string;
  prerelease: boolean;
  updateAvailable: boolean;
  current: string | null;
  assets: EngineAsset[];
  windowsAsset: EngineAsset | null;
  sumsAsset: EngineAsset | null;
  cached?: boolean;
}

export interface InstallError {
  code: string;
  message: string;
  detail: string;
}

export interface InstallState {
  state: "idle" | "running" | "succeeded" | "failed" | "cancelled";
  operation: string | null;
  phase: string | null;
  message: string;
  pct: number | null;
  version: string | null;
  startedAt: string | null;
  finishedAt: string | null;
  error: InstallError | null;
  warning: boolean;
  busy: boolean;
  active: string | null;
  receivedBytes?: number;
  totalBytes?: number;
  speedBps?: number;
  source?: string;
}

/* ------------------------------------------------------------------ */
/* desktop client self-update                                          */
/* ------------------------------------------------------------------ */
export interface AppUpdateAsset {
  name: string;
  size: number;
  sha256: string;
  url: string;
}

export interface AppUpdateCheck {
  current: string;
  latest: string;
  tag: string;
  name: string;
  notes: string;
  publishedAt: string | null;
  htmlUrl: string;
  prerelease: boolean;
  draft: boolean;
  updateAvailable: boolean;
  asset: AppUpdateAsset | null;
  checkedAt: string;
  checkedEpoch: number;
  cached: boolean;
  installable: boolean;
  installReason: string;
}

export interface AppUpdateState {
  state: "idle" | "running" | "succeeded" | "failed" | "cancelled" | "installing";
  phase: string | null;
  message: string;
  pct: number | null;
  version: string | null;
  startedAt: string | null;
  finishedAt: string | null;
  error: InstallError | null;
  downloadReady: boolean;
  setupPath: string;
  sizeBytes: number;
  receivedBytes: number;
  totalBytes: number;
  speedBps: number;
  verified: string;
  busy: boolean;
  installable: boolean;
  installReason: string;
  current: string;
}

export interface AppUpdateEnvelope {
  update: AppUpdateState;
  check: AppUpdateCheck | null;
}

export interface Capabilities {
  version: string;
  abi: number | null;
  flags: string[];
  flagCount: number;
  subcommands: string[];
  textQuant?: string[];
  /** Values accepted by ``--sampler``, probed from ``tela render --help``. */
  samplers?: string[];
  /** 0.5.20+: `--latent-upscaler` is accepted but omitted from `--help`. */
  latentUpscaler?: boolean;
  /** 0.5.21+: Comfy-Org unpruned H3 checkpoints load via rank-8 AdaLN projection. */
  unprunedCheckpoints?: boolean;
  /** The engine advertises the Ideogram 4.6 mode. */
  ideogram?: boolean;
  /** 0.5.19+: standalone `--upscaler` super-resolution. */
  upscaler?: boolean;
  /** Model families the engine can render (e.g. `h3`, `ideogram4`). */
  modelFamilies?: string[];
  /** Maximum shots per storyboard accepted by the engine. */
  storyboardMaxShots?: number;
  helpChars: number;
  probedAt: string;
}

export interface DoctorCheck {
  id: string;
  label: string;
  status: "ok" | "warn" | "error";
  detail: string;
}

export interface DoctorIssue {
  code: string;
  severity: "info" | "warn" | "error";
  message: string;
}

export interface DoctorModels {
  dir: string;
  /** Empty-object placeholders: only the count is meaningful (catalog sends one per DiT). */
  checkpoints: string[];
  textEncoder: boolean;
  videoVaeEnc?: boolean;
  videoVaeDec?: boolean;
  /** Catalog-derived: the model root the runner injects has a Video VAE. */
  videoVae?: boolean;
  /** Every scanned root, primary first (catalog-derived). */
  roots?: string[];
  /** Catalog-derived: the model root the runner actually injects has DiT + text encoder. */
  ready?: boolean;
  /** ``catalog`` when the verdict came from the asset scan rather than doctor. */
  source?: "catalog" | "doctor";
  /** Checkpoint name → detected model family (`h3` / `ideogram4`). */
  checkpointFamilies?: Record<string, string>;
  /** Model families present in the scanned roots. */
  families?: string[];
  /** H3 render path is ready (checkpoint + text encoder + VAE). */
  h3Ready?: boolean;
  /** Ideogram 4.6 render path is ready. */
  ideogramReady?: boolean;
  /** Ideogram text encoder present. */
  ideogramText?: boolean;
  /** Ideogram VAE present. */
  ideogramVae?: boolean;
}

export interface DoctorResult {
  available: boolean;
  ok: boolean;
  error?: InstallError;
  ranAt?: string;
  durationMs?: number;
  engineVersion?: string;
  gpu?: {
    name: string;
    cc: number;
    support: string;
    vramTotalMb: number;
    vramFreeMb: number;
    driverVersion: number;
    runtimeVersion: string;
    maxResidentBlocks: Record<string, number>;
    kernelImageOk?: boolean | null;
    kernelImageError?: string;
    cudaArchitectures?: string;
  };
  models?: DoctorModels;
  media?: { ffmpeg: boolean; ffprobe: boolean; version: string };
  host?: { ramTotalMb: number; ramAvailMb: number };
  cache?: { dir: string; writable: boolean };
  checks: DoctorCheck[];
  issues: DoctorIssue[];
  raw?: unknown;
}

export interface SettingsFile {
  schema: number;
  paths: { models: string; comfyui: string; cache: string; output: string };
  engine: { keepZip: boolean };
  tools: { llamaPath: string; ffmpegPath: string; audioPath: string; preferManaged: boolean };
  promptAssistant: {
    provider: "off" | "cloud" | "local";
    cloud: {
      baseUrl: string;
      model: string;
      temperature: number;
      maxTokens: number;
      timeoutS: number;
    };
    local: {
      binaryPath: string;
      modelPath: string;
      mmprojPath: string;
      ctxSize: number;
      enableThinking: boolean;
      gpuLayers: number;
      idleMinutes: number;
      unloadBeforeRender: boolean;
      useMmproj: boolean;
      extraArgs: string[];
    };
    vision: {
      enabled: boolean;
      model: string;
      videoFrames: number;
      maxImageEdge: number;
      timeoutS: number;
    };
    defaults: {
      durationSeconds: number;
      shots: number;
      language: string;
      fullGuide: boolean;
    };
  };
  download: { mirror: string; proxy: string };
  serve: { port: number; allowLan: boolean };
  ui: { theme: "dark" | "light" | "cyber"; language: string; onboarded?: boolean; startPage?: string; reduceMotion?: boolean; logFontSize?: number; checkOnStart?: boolean; checkAppUpdate?: boolean; preventSleep?: boolean; notify?: boolean; samplingPreview?: boolean; samplingPreviewQuality?: string; samplingPreviewTransport?: string };
  library: { sidecar: boolean };
}

export type DepState = "ok" | "missing" | "broken";
export type DepSource = "override" | "path" | "managed" | "none";

export interface DepInfo {
  key: "llama" | "ffmpeg" | "audio";
  label: string;
  required: boolean;
  installed: boolean;
  state: DepState;
  source: DepSource;
  path: string;
  version: string;
  detail: string;
  managed: boolean;
  checkedAt: string;
  build?: number;
  compiler?: string;
  backend?: string;
  backends?: string[];
  devices?: string[];
  ffprobePath?: string;
  ffprobeVersion?: string;
  features?: string[];
}

export interface DepInstallState {
  state: "idle" | "running" | "succeeded" | "failed" | "cancelled";
  name: "llama" | "ffmpeg" | "audio" | null;
  phase: string | null;
  message: string;
  pct: number | null;
  version: string | null;
  startedAt: string | null;
  finishedAt: string | null;
  error: { code: string; message: string; detail: string } | null;
  busy: boolean;
}

export interface DepsEnvelope {
  deps: { llama: DepInfo; ffmpeg: DepInfo; audio: DepInfo };
  install: DepInstallState;
}

export interface AudioModelStatus {
  key: string;
  name: string;
  displayName: string;
  directory: string;
  path: string;
  installed: boolean;
  files: string[];
  /** audio.cpp model family read from the GGUF header (`index_tts2`, `cosyvoice3`, …). */
  family: string;
  tasks: string[];
  languages: string[];
  /** Request option names advertised by the checkpoint; null for old exports. */
  requestOptions: string[] | null;
  /** True when the checkpoint declares no options and the capability bits are inferred. */
  legacyModel?: boolean;
  /** Whether the model accepts `--language` / `--seed`. */
  supportsLanguage: boolean;
  supportsSeed: boolean;
  /** Text-driven emotion capability (IndexTTS2), gated on the checkpoint spec. */
  supportsEmoText: boolean;
  supportsEmoVector: boolean;
  supportsEmoAlpha: boolean;
  supportsRandom: boolean;
  supportsDurationFactor: boolean;
  supportsEmotion: boolean;
  /** Natural-language instruction accepted (CosyVoice3). */
  supportsInstruct: boolean;
  /** Style cue prepended to the synthesis text (VoxCPM2). */
  supportsStylePrefix: boolean;
  /** The checkpoint or its family requires a reference transcript (F5-TTS, CosyVoice3). */
  requiresReferenceText: boolean;
  cloneSupported: boolean;
}

export interface AudioStatusEnvelope {
  dependency: DepInfo;
  models: {
    root: string;
    rootExists: boolean;
    /** `audio_models/tts`: one subdirectory per voice-cloning model. */
    ttsRoot: string;
    ttsRootExists: boolean;
    asr: AudioModelStatus;
    aligner: AudioModelStatus;
    clone: AudioModelStatus;
    /** Installed clone-capable TTS checkpoints; empty when none are present. */
    clones: AudioModelStatus[];
  };
  renderBusy: boolean;
  serveRunning: boolean;
}

export interface AudioAsrRequest {
  sourcePath: string;
  language: string;
  outputFormat: "text" | "srt";
  title?: string;
  /** Known lyrics; when set the job aligns them to the audio (always returns SRT). */
  lyricsText?: string;
}

export interface AudioCloneRequest {
  referencePath: string;
  text: string;
  language: string;
  title?: string;
  seed?: number | null;
  /** Directory name under `audio_models/tts`; omitted selects the default. */
  model?: string;
  /** Transcript of the reference recording, used by some clone families. */
  referenceText?: string;
  /** Emotion description text (IndexTTS2); mutually exclusive with `emoVector`. */
  emoText?: string;
  /** Eight-dim emotion vector: happy, angry, sad, afraid, disgusted, melancholic, surprised, calm. */
  emoVector?: number[] | null;
  /** Emotion intensity 0.0–1.0. */
  emoAlpha?: number | null;
  /** Inject stochastic emotion; lowers cloning fidelity when on. */
  useRandom?: boolean;
  /** Speaking-rate multiplier 0.5–2.0. */
  durationFactor?: number | null;
  /** Natural-language instruction / style cue (CosyVoice3). */
  instruct?: string;
  /** Style prefix prepended to the synthesis text (VoxCPM2). */
  stylePrefix?: string;
}

export interface AudioTrimRequest {
  sourcePath: string;
  startSec: number;
  endSec: number;
  /** Keep the source sample rate / channels instead of 16 kHz mono (music). */
  preserveQuality?: boolean;
}

export interface AudioTrimResult {
  path: string;
  name: string;
  durationS: number | null;
  sizeBytes: number;
}


export interface SettingsPublic {
  settings: SettingsFile;
  resolved: {
    models: string;
    comfyui: string;
    comfyuiDetected: string;
    cache: string;
    output: string;
    dataRoot: string;
    settingsPath: string;
    logsPath: string;
    engineRoot: string;
  };
  env: Record<string, string>;
}

export interface Bootstrap {
  app: {
    name: string;
    version: string;
    pid: number;
    port: number;
    dev: boolean;
    startedAt: number;
    dataRoot: string;
    externalEngine: boolean;
  };
  hardware: Hardware;
  engine: EngineState;
  /** TAEH3 preview decoder + transport facts for the settings card. */
  preview: PreviewInfo;
  engineInstall: InstallState;
  deps: { llama: DepInfo; ffmpeg: DepInfo; audio: DepInfo };
  depInstall: DepInstallState;
  settings: SettingsPublic;
  doctor: {
    available: boolean;
    ok: boolean;
    ranAt: string | null;
    issues: DoctorIssue[];
    checks: DoctorCheck[];
    models?: DoctorModels;
  };
  firstRun: boolean;
  /** LAN access summary — never carries the secret plaintext. */
  access: AccessSummary;
  features: Record<string, boolean>;
}

export interface EngineEnvelope {
  engine: EngineState;
  install: InstallState;
}

/** Sampling-preview capabilities reported by the backend at bootstrap. */
export interface PreviewInfo {
  enabled: boolean;
  /** ``ansi`` (half-block HUD) or ``kitty`` (RGB image APC). */
  transport: string;
  fps: number;
  engineVersion: string;
  /** ``null`` when the engine's capability cache has not been probed yet. */
  engineSupportsVae: boolean | null;
  engineSupportsKitty: boolean | null;
  taeh3: { available: boolean; path: string; sizeBytes: number };
  modelId: string;
}

/* ------------------------------------------------------------------ */
/* tela serve console (M6 platform)                                    */
/* ------------------------------------------------------------------ */
export type ServeState = "stopped" | "starting" | "ready" | "degraded" | "stopping" | "failed";

export interface ServeHealth {
  ok?: boolean;
  ready?: boolean;
  status?: string;
  version?: string;
  abi_version?: number;
  gpu?: string;
  vram_free_mb?: number;
  vram_total_mb?: number;
  jobs_queued?: number;
  jobs_in_progress?: number;
  renders?: number;
  preload_codecs?: boolean;
  [key: string]: unknown;
}

export interface ServeLora {
  path: string;
  strength?: number | null;
  mode?: string | null;
}

export interface ServeVram {
  freeMb: number | null;
  totalMb: number | null;
  usedMb: number | null;
}

export interface ServeStatus {
  state: ServeState;
  running: boolean;
  ready: boolean;
  pid: number | null;
  host: string;
  port: number;
  url: string;
  lan: boolean;
  lanUrls: string[];
  startedAt: string | null;
  uptimeS: number;
  engineVersion: string;
  checkpoint: string;
  preset: string;
  quant: string;
  loras: ServeLora[];
  crf: number;
  pixFmt: string;
  preloadCodecs: boolean;
  extraArgs: string[];
  health: ServeHealth | null;
  vram: ServeVram;
  error: { code: string; message: string; detail: string } | null;
  logPath: string;
  argv: string[];
  exitCode: number | null;
}

export interface ServeCheckpoint {
  name: string;
  path: string;
  quant: string;
  sizeBytes: number;
  /** `pruned` | `unpruned`; only checkpoints the active engine can load are listed. */
  layout?: string;
  loadable: boolean;
}

export interface ServePreset {
  name: string;
  path: string;
}

export interface ServeLoraOption {
  name: string;
  path: string;
  quant: string;
  sizeBytes: number;
}

export interface ServeOptions {
  checkpoints: ServeCheckpoint[];
  loras: ServeLoraOption[];
  presets: ServePreset[];
  defaults: {
    checkpoint: string;
    port: number;
    crf: number;
    pixFmt: string;
    preloadCodecs: boolean;
    allowLan: boolean;
  };
  engine: { version: string; exePath: string; supportsServe: boolean | null };
  modelsDir: string;
  lanAddresses: string[];
  renderBusy: boolean;
  queueBusy: boolean;
  engineBusy: boolean;
}

export interface ServeEnvelope {
  serve: ServeStatus;
  options: ServeOptions;
}

export interface ServeStartRequest {
  checkpoint?: string;
  preset?: string;
  port?: number;
  crf?: number;
  pixFmt?: string;
  preloadCodecs?: boolean;
  quant?: string;
  loras?: ServeLora[];
  extraArgs?: string[];
  lan?: boolean;
  lanConfirmed?: boolean;
}

export interface ServeFree {
  ok: boolean;
  before: ServeVram;
  after: ServeVram;
  freedMb: number | null;
  raw: unknown;
}

export interface ServeLog {
  path: string;
  lines: string[];
  sizeBytes: number;
}

export interface ProbeResult {
  path: string;
  exists: boolean;
  isDir: boolean;
  isFile: boolean;
  sizeBytes: number;
  sizeText: string;
  writable: boolean;
  disk: { totalBytes: number; freeBytes: number };
  name: string;
}

/* ------------------------------------------------------------------ */
/* local API access (LAN)                                              */
/* ------------------------------------------------------------------ */

/**
 * `GET /api/system/access` — how the local API is reachable right now.
 *
 * `secret` is only filled in for loopback callers or callers that already
 * passed the LAN access gate; an unauthorized remote caller gets `null`.
 */
export interface AccessInfo {
  /** Bound host of the local API (`127.0.0.1` for the default loopback bind). */
  bindHost: string;
  /** Port the local API listens on. */
  port: number;
  /** True when the API is only reachable from this machine. */
  loopback: boolean;
  /** True when bound to `0.0.0.0` (every interface). */
  wildcard: boolean;
  /** Reachable LAN URLs; empty for a loopback bind. */
  lanUrls: string[];
  /** URL reachable from this machine; empty when bound to a specific interface. */
  localUrl: string;
  /** True when a LAN access secret is enforced. */
  secretRequired: boolean;
  /** True when a secret is configured (env var or persisted secret store). */
  secretSet: boolean;
  /** True when the bind makes a secret mandatory (any non-loopback bind). */
  secretMandatory: boolean;
  /** Where the effective secret comes from. */
  secretSource: AccessSecretSource;
  /** True when this caller may see the secret plaintext. */
  secretVisible: boolean;
  /** The access secret itself, or `null` when this caller may not see it. */
  secret: string | null;
}

/**
 * Where the effective LAN access secret comes from.
 *
 * - `env`: `TELA_SHARED_SECRET`
 * - `store`: persisted `lanAccessSecret` in `config/secrets.json`
 *   (the one auto-generated on first non-loopback start counts as this too)
 * - `manual`: injected at startup, neither env nor persisted
 * - `none`: no secret in effect
 */
export type AccessSecretSource = "none" | "env" | "store" | "manual";

/**
 * The access summary carried by `GET /api/bootstrap` — same fields as
 * {@link AccessInfo} minus `secret`, which never appears in bootstrap.
 */
export type AccessSummary = Omit<AccessInfo, "secret">;

export interface ApiErrorBody {
  error: { code: string; message: string; detail?: string; actions?: { label: string; route: string }[] };
}

/* ------------------------------------------------------------------ */
/* spec / workbench (M1-B)                                            */
/* ------------------------------------------------------------------ */
export type AudioMode = "forced" | "generate" | "none" | "file";
export type LoraMode = "fold" | "branch" | "ref" | "none";

export interface SpecRef {
  id: string;
  kind: "image" | "video" | "audio";
  path: string;
  sizeExpr?: string;
  pinnedIndex?: number;
  /** tela 0.5.20+: keep this ref in the prompt encoder only (no VAE latents). */
  promptOnly?: boolean;
}

export interface SpecLora {
  path: string;
  strength?: number;
  mode?: LoraMode;
}

export interface StoryboardShotRef {
  kind: "image" | "video" | "audio";
  path: string;
  sizeExpr?: string;
}

export interface StoryboardShotRefmod {
  ref: string;
  strength?: number;
  copies?: number;
}

export interface StoryboardShot {
  prompt: string;
  /** 1 or ≥5 on the 17k+5 grid; mutually exclusive with `seconds`. */
  frames?: number;
  seconds?: number;
  seed?: number;
  prompt_neg?: string;
  /** tela 0.5.22+: start this shot from the previous shot's last frame. */
  chain?: boolean;
  firstFrame?: "prev";
  lastFrame?: "prev";
  /** tela 0.5.22+: per-shot references override/extend the global ones. */
  refs?: StoryboardShotRef[];
  refmods?: StoryboardShotRefmod[];
  cfg?: number;
}

export interface StoryboardSummary {
  id: string;
  title: string;
  shotCount: number;
  createdAt: string;
  updatedAt: string;
}

export interface Storyboard extends StoryboardSummary {
  shots: StoryboardShot[];
  spec: Spec;
}

export interface StoryboardLimits {
  maxShots: number;
  defaultFrames: number;
  maxShotPrompt: number;
  maxBytes: number;
}

export interface StoryboardPreflight extends SpecValidation {
  shots: StoryboardShot[];
  shotFrames: number[];
  totalFrames: number;
  totalSeconds: number;
  /** `"sum"`: 总帧数是按镜头求和估出来的，不是引擎自报。 */
  frameMode: "sum";
}

/* ------------------------------------------------------------------ */
/* RefMod (M5 · 创作增强)                                              */
/* ------------------------------------------------------------------ */
export interface RefModBuild {
  outName: string;
  concept: string;
  description: string;
  retention: number;
  mask: string;
  maxSeconds: number;
  frames: number;
  size: string;
  dtype: "f32" | "f16" | "bf16" | string;
  overwrite: boolean;
}

export interface RefModSummary {
  id: string;
  name: string;
  fileName: string;
  path: string;
  sizeBytes: number;
  createdAt: string;
  title: string;
  concept: string;
  description: string;
  /** Engine metadata: `image` / `video` (the kind of reference encoded). */
  source: string;
  dtype: string;
  formatVersion: number | null;
  retention: number | null;
  latent: { height?: number | null; width?: number | null; length?: number | null };
  /** False for a safetensors file that has no `refmod_meta` block. */
  readable: boolean;
}

export interface RefModLimits {
  dtypes: string[];
  maxConcept: number;
  maxDescription: number;
  maxFrames: number;
  maxSeconds: number;
  suffix: string;
}

export interface RefModPreflight extends SpecValidation {
  target: string;
  exists: boolean;
  overwrite: boolean;
  /** Build-time size/time hint; separate from the render VRAM `estimate`. */
  buildEstimate: { sizeBytes: number; seconds: number; note: string; target: string };
  preview: CommandPreview;
}

export interface RefModBatchItem {
  path: string;
  outName: string;
}

export interface RefModBatchResult {
  jobs: Job[];
  count: number;
  targets: string[];
}

export interface RefModImportResult {
  imported: RefModSummary[];
  count: number;
  dir: string;
}

export interface PromptSnippet {
  id: string;
  title: string;
  tags: string[];
  text: string;
  mode: string;
  builtin: boolean;
  createdAt: string;
  updatedAt: string;
  sizeBytes?: number;
}

export interface PromptLibraryEnvelope {
  prompts: PromptSnippet[];
  tags: string[];
}


export interface InpaintSpec {
  canvas: string;
  mask: string;
  invert: boolean;
  grow: number;
  feather: number;
  denoise: number;
  diffDiffusion: "auto" | "on" | "off";
  facefix: boolean;
  followCanvas: boolean;
}

export interface Spec {
  specVersion: number;
  mode: string;
  engine: { version: string };
  model: { checkpoint: string; preset: string; loras: SpecLora[]; textEncoder?: string; dwdAdapter: string; imageVae: string };
  refs: SpecRef[];
  firstFrame: string;
  lastFrame: string;
  refmods: { ref: string; strength?: number; copies?: number }[];
  prompt: { text: string; negative: string; fileMode: boolean };
  /** Ideogram 4.6 prompt snapback and reference-size following. */
  ideogram?: { snapback: "auto" | "on" | "off"; followRefSize: boolean };
  output: {
    dir: string;
    name: string;
    /** Legacy size expression ("0.92mp" / "512x512"); derived when aspect is used. */
    size?: string;
    /** Output geometry: aspect ratio + megapixel budget. */
    aspect?: string;
    megapixels?: number;
    width?: number;
    height?: number;
    /**
     * Clip length in seconds; frames is derived from it. Preset 1–15 s for most
     * modes, free-form 1–300 s for 长视频 (`durationBoundsFor` in lib/spec.ts).
     */
    durationS?: number;
    frames: number;
    seed: number;
    crf: number;
    pixFmt: string;
    /** 0.5.22 metadata export; `embed` is the engine default. */
    metadata?: "embed" | "none";
    /** Dub output container (mp4 keeps video; wav/flac/mp3 are audio-only). */
    format?: "mp4" | "wav" | "flac" | "mp3";
    /**
     * Output file name template; `{mode}` / `{seed}` / `{steps}` / `{frames}` /
     * `{size}` / `{sampler}` are substituted by `app.substitute`. Empty falls back
     * to `DEFAULT_NAME_TEMPLATE` (`{mode}_{seed}`). An explicit `name` wins over it.
     */
    nameTemplate?: string;
    /** Batch matrix axes (M4); mirrors the keys the runner expands. */
    axes?: Record<string, string | number>;
  };
  sampling: {
    sampler: string;
    steps: number;
    cfg: number;
    shift: string;
    knots: string;
    /** 0.5.20+: comma-separated CFG stages; empty = engine default. */
    guidance?: string;
    /** 0.5.21+: skip-layer guidance block spec; empty = engine default. */
    slg?: string;
  };
  /** 0.5.20+: two-stage latent upscale (`--latent-upscaler`). */
  latentUpscale?: {
    enabled: boolean;
    model: string;
    /** Steps spent at `output.width/height`; stage 2 = sampling.steps - this. */
    stage1Steps: number;
    /** `:x<scale>` when targetWidth/targetHeight are 0. */
    scale: number;
    /** `:size=WxH` override; both must be 32-aligned and larger than the base. */
    targetWidth: number;
    targetHeight: number;
    /** Optional `:split=<sigma>` override. */
    splitSigma: number | null;
  };
  /** 0.5.20+: steering vectors (`name[:strength[:hold]]`). */
  dials?: { ref: string; strength?: number; hold?: boolean }[];
  quant: Record<string, string>;
  accel: Record<string, unknown>;
  memory: Record<string, unknown>;
  audio: { mode: AudioMode; path: string };
  /** Other modes still return `{}`, so every field is optional here. */
  inpaint: Partial<InpaintSpec>;
  refmod: RefModBuild;
  storyboard: { source: string; filePath: string; shots: StoryboardShot[] };
  /** Hidden replay mode: the source file whose embedded RenderSpec is loaded. */
  replay?: { from: string };
  /** ``--extend`` sources for continuing an existing clip. */
  extend?: { path: string; frames?: number; at?: number; noAudio?: boolean; soft?: boolean }[];
  /** Omit width/height/size when extending so the engine inherits the source. */
  extendFollowSource?: boolean;
  /** ``--dub`` source video; audio is regenerated, video is stream-copied. */
  dub?: { source: string };
  /** Hidden upscale mode: image/video super-resolution source and model. */
  upscale?: {
    source: string;
    model: string;
    vae: string;
    scale: number;
    quant: string;
    detail: number | null;
    colorFix: string;
    noise: number | null;
    seed: number | null;
    tile: number;
    tileOverlap: number;
    batch: number;
    overlap: number;
    interval: number;
  };
  viggle: { pins: string; keyframeUntil: number | null; remake: boolean };
  advanced: { extraArgs: string[] };
}

export interface SpecIssue {
  code: string;
  /** Rule number from the backend validator; absent for page-local checks. */
  ruleId?: number;
  level: "block" | "warn" | "info";
  field?: string;
  message: string;
  hint?: string;
  fix?: {
    kind: "set" | "clear" | "download" | "openSettings" | "switchMode";
    label: string;
    value?: unknown;
    route?: string;
  };
}

export interface SpecSummary {
  block: number;
  warn: number;
  info: number;
  ok: boolean;
  total: number;
}

export interface SpecModeMeta {
  id: string;
  label: string;
  description: string;
  output: string;
  p0: boolean;
  requires: string[];
  /**
   * Material slots this mode consumes: `"refs"` (the ordered 添加素材 list) and
   * `"frames"` (first/last keyframe). Empty = prompt-only mode, so the workbench
   * hides the 素材槽 card entirely.
   */
  inputs: string[];
  /** Hidden modes (replay / dub / upscale) are not offered in the mode picker. */
  hidden?: boolean;
}

/* ------------------------------------------------------------------ */
/* 极简生成 fixed profile                                              */
/* ------------------------------------------------------------------ */

export type MinimalDependencyState =
  | "ok"
  | "missing"
  | "unsupported"
  | "unreachable"
  | "external";

export interface MinimalDependency {
  key: "checkpoint" | "lora" | "loraFl2va" | "latentUpscaler" | "textEncoder" | "videoVae" | "audioVae";
  label: string;
  role: string;
  dir: string;
  expected: string;
  required: boolean;
  state: MinimalDependencyState;
  found: boolean;
  name: string;
  value: string;
  relPath: string;
  path: string;
  sizeBytes: number;
  precision: string;
  ditLayout?: "pruned" | "unpruned" | "unsupported" | null;
  note: string;
}

export interface MinimalModeMeta {
  id: string;
  label: string;
  description: string;
  inputs: string[];
  frames?: ("firstFrame" | "lastFrame")[];
}

export interface MinimalFixed {
  checkpointMatch: string;
  checkpointExpected: string;
  /** LoRA selected for the current mode. */
  lora: string;
  loraRef2va: string;
  loraFl2va: string;
  loraMode: string;
  loraStrength: number;
  latentUpscaler: string;
  sampler: string;
  steps: number;
  stage1Steps: number;
  stage2Steps: number;
  scale: number;
  quantDit: string;
  refSizeExpr: string;
  aspect: string;
  megapixels: number;
  megapixelsMin: number;
  megapixelsMax: number;
  megapixelsStep: number;
  durationS: number;
}

export interface MinimalCheckpoint {
  name: string;
  value: string;
  path: string;
  quant: string;
  precision: string;
  ditLayout?: string | null;
  experimental: boolean;
  selected: boolean;
}

export interface MinimalProfile {
  version: number;
  defaultMode: string;
  modes: MinimalModeMeta[];
  checkpoints: MinimalCheckpoint[];
  defaultCheckpoint: string;
  fixed: MinimalFixed;
  modelsRoot: string;
  dependencies: MinimalDependency[];
}

export interface MinimalProfileEnvelope {
  profile: MinimalProfile;
  spec: Spec;
}


export interface SpecEstimate {
  vramPeakMb: number;
  seconds: number;
  level: "ok" | "tight" | "block";
  notes: string[];
  basis: {
    frames: number;
    megapixels: number;
    steps: number;
    precision: string;
    latentUpscale: boolean;
    stage1Steps: number;
    targetMegapixels: number;
  };
}

/**
 * Windowed-render geometry computed by the backend (`window_plan`), so the
 * per-window prompt editor shows the same window count and time spans the
 * engine will plan. Null when windowing is off (`windowFrames` 0).
 */
export interface WindowPlan {
  windows: number;
  windowFrames: number;
  overlap: number;
  stepFrames: number;
  frames: number;
  /** Prompt beats already written (engine counts them the same way). */
  beats: number;
}

export interface SpecValidation {
  spec: Spec;
  issues: SpecIssue[];
  summary: SpecSummary;
  estimate?: SpecEstimate;
  /** Manifest plan: which models this spec needs and which are absent (M3). */
  downloads?: DownloadPlan | null;
  windowPlan?: WindowPlan | null;
}

export interface DownloadPlanItem {
  id: string;
  label: string;
  role: string;
  fileName: string;
  sizeBytes: number;
  path: string;
  optional: boolean;
}

export interface DownloadPlan {
  modelIds: string[];
  missing: DownloadPlanItem[];
  missingBytes: number;
  missingRequired: DownloadPlanItem[];
}

export interface CommandPreview {
  argv: string[];
  display: string;
  ps1: string;
  bat: string;
  promptPath: string;
  outputPath: string | null;
}

export interface PreviewResult extends SpecValidation {
  preview: CommandPreview;
}

export interface ModelEntry {
  name: string;
  relPath: string;
  path: string;
  /** Root this entry was scanned from (the primary root is `ModelCatalog.root`). */
  root: string;
  isPrimary: boolean;
  /**
   * Whether the engine can actually open this file: it only ever looks at the
   * top level of the primary root's role directory, never recursing.
   */
  engineResolvable: boolean;
  /**
   * DiT only: whether the file's layout is one tela can open
   * (`adaln_t_table` or a complete unpruned checkpoint). `null` when the header
   * could not be read. Version-specific gating (unpruned needs tela 0.5.21+)
   * lives in validation, because this scan is shared across engine rollbacks.
   */
  engineLoadable?: boolean | null;
  /**
   * DiT only: `pruned` (all tela releases), `unpruned` (Comfy-Org shape,
   * tela 0.5.21+), `ideogram4`, or `unsupported`. Absent for other roles.
   */
  ditLayout?: "pruned" | "unpruned" | "ideogram4" | "unsupported" | null;
  /** Which model family the file belongs to (`h3` / `ideogram4`). */
  modelFamily?: "h3" | "ideogram4" | string;
  role: string;
  sizeBytes: number;
  precision: string;
  quant: string;
  modifiedAt: string;
}

export interface ModelCatalog {
  root: string;
  /** Every scanned root, primary (the engine's TELA_MODELS) first. */
  roots: string[];
  exists: boolean;
  scannedAt: string;
  roles: Record<string, ModelEntry[]>;
  roleLabels: Record<string, string>;
  /** ``--dial`` steering vectors (``dials/`` or ``loras/dials/``). */
  dials?: { name: string; path: string; root: string; isPrimary: boolean; sizeBytes: number }[];
  count: number;
  totalBytes: number;
}

/** User-persisted model picker state (currently only favourites). */
export interface ModelPrefs {
  favorites: string[];
}

export interface ModelImportResult {
  role: string;
  dir: string;
  imported: { name: string; path: string; sizeBytes: number }[];
  count: number;
}

export interface ModelDeleteResult {
  path: string;
  name: string;
  sizeBytes: number;
  recycle: boolean;
}

export interface ModelMoveResult {
  from: string;
  to: string;
  name: string;
  role: string;
}

export interface CacheStats {
  path: string;
  exists: boolean;
  files: number;
  bytes: number;
  modifiedAt: string;
}

export interface DiskUsage {
  totalBytes: number;
  freeBytes: number;
  usedBytes: number;
}

export interface CacheOverview {
  cache: CacheStats;
  disks: { cache: DiskUsage; models: DiskUsage; output: DiskUsage };
  protected: string;
}

export interface DraftSummary {
  id: string;
  title: string;
  mode: string;
  updatedAt: string;
  createdAt: string;
  sizeBytes: number;
}

/* ------------------------------------------------------------------ */
/* download centre (M3)                                               */
/* ------------------------------------------------------------------ */
export type DownloadState =
  | "missing"
  | "partial"
  | "queued"
  | "running"
  | "paused"
  | "failed"
  | "cancelled"
  | "complete";

export interface DownloadModel {
  id: string;
  role: string;
  label: string;
  repo: string;
  revision: string;
  file: string;
  fileName: string;
  /** Role directory under the model root the file lands in. */
  target: string;
  sizeBytes: number;
  precision: string;
  quantHint: Record<string, string>;
  arch: string[];
  modes: string[];
  packs: string[];
  optional: boolean;
  license: string;
  homepage: string;
  hasSha256: boolean;
  /** Absolute destination path (role dir + file name). */
  path: string;
  /** ``.part`` file when a transfer is resumable. */
  partialPath: string;
  state: DownloadState;
  pct: number | null;
  message: string;
  bytesDone: number;
  totalBytes: number;
  speedBps: number;
  /** ``sha256`` / ``md5`` / ``size`` once complete; empty otherwise. */
  verified: string;
  error:
    | { code: string; message: string; detail?: string }
    | null;
}

export interface DownloadPack {
  id: string;
  label: string;
  summary: string;
  requiresArch: string[];
  modelIds: string[];
  totalBytes: number;
  missingBytes: number;
  missingCount: number;
  complete: boolean;
}

/** One model the current spec needs (from ``/api/validate``'s ``downloads``). */
export type DownloadRequirement = DownloadPlanItem;

export interface DownloadsState {
  manifest: { schema: number; revision: string; note: string; error: { message: string; detail: string } | null };
  root: string;
  endpoint: string;
  concurrency: number;
  models: DownloadModel[];
  packs: DownloadPack[];
  recommended: {
    packId: string;
    label: string;
    summary: string;
    totalBytes: number;
    modelIds: string[];
    vramTotalMb: number | null;
    arch: string;
  };
  active: string[];
}

export interface Draft {
  id: string;
  title: string;
  spec: Spec;
  createdAt: string;
  updatedAt: string;
}

export interface AssetProbe {
  path: string;
  exists: boolean;
  kind: "image" | "video" | "audio" | "";
  name: string;
  sizeBytes: number;
  width: number | null;
  height: number | null;
  durationS: number | null;
  /** 视频是否有音轨；缺省表示未知（ffprobe 不可用），调用方应按无音轨保守处理。 */
  hasAudio?: boolean;
  error: string;
}

/* ------------------------------------------------------------------ */
/* jobs (M1-C)                                                        */
/* ------------------------------------------------------------------ */
export type JobStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled" | "interrupted";

export interface JobArtifact {
  path: string;
  sizeBytes: number;
  kind: string;
}

export interface JobError {
  code: string;
  message: string;
  detail: string;
  hint: string;
}

export interface JobProgress {
  phase: string;
  step: number | null;
  total: number | null;
  pct: number | null;
  activityAt: string | null;
}

/** Latest sampling preview decoded from tela's live HUD. */
export interface JobPreview {
  seq: number;
  step: number | null;
  total: number | null;
  width: number;
  height: number;
  /** ``taeh3`` (neural decoder), ``linear`` (cheap projection) or ``auto``. */
  source?: string;
  /** ``ansi`` half-blocks or ``kitty`` RGB image. */
  transport?: string;
  fps?: number;
  at: string | null;
}

export interface Job {
  id: string;
  status: JobStatus;
  mode: string;
  title: string;
  createdAt: string;
  createdEpoch: number;
  startedAt: string | null;
  finishedAt: string | null;
  durationS: number | null;
  exitCode: number | null;
  pid: number | null;
  engineVersion: string | null;
  outputPath: string | null;
  artifacts: JobArtifact[];
  error: JobError | null;
  progress: JobProgress | null;
  preview: JobPreview | null;
  spec?: Spec;
  argv?: string[];
  display?: string;
}

export interface JobLogLine {
  seq: number;
  stream: string;
  level: "error" | "warn" | "info" | "debug";
  line: string;
  ts: string;
}

export interface JobLogs {
  lines: JobLogLine[];
  nextSeq: number;
  total: number;
}

/* ------------------------------------------------------------------ */
/* batch / queue transfer / presets (M4)                              */
/* ------------------------------------------------------------------ */

/** What a batch does when one of its jobs fails. */
export type FailurePolicy = "continue" | "stop";

/** `POST /api/jobs/batch`: one spec expanded over seed / steps / sampler / size / cfg axes. */
export interface BatchRequest {
  spec: Spec;
  title?: string;
  count: number;
  seed?: number;
  seedStep?: number;
  steps?: number[];
  samplers?: string[];
  sizes?: string[];
  cfgs?: number[];
  failurePolicy?: FailurePolicy;
  nameTemplate?: string;
}

export interface BatchResult {
  jobs: Job[];
  count: number;
  policy: FailurePolicy;
}

export interface BatchDeleteFailure {
  id: string;
  code: string;
  message: string;
}

/** Result of a batch delete (jobs or library); failures are reported per id. */
export interface BatchDeleteResult {
  deleted: string[];
  deletedCount: number;
  failed: BatchDeleteFailure[];
}

/** Portable queue document (`GET /api/queue/export` and `POST /api/queue/import`). */
export interface QueueExport {
  schema: number;
  jobs: { title: string; mode: string; spec: Spec }[];
}

export interface QueueImportResult {
  jobs: Job[];
  count: number;
  skipped: { index: number; title: string; code: string; message: string }[];
}

export interface Preset {
  id: string;
  title: string;
  description: string;
  mode: string;
  spec: Spec;
  builtin: boolean;
  createdAt: string;
  updatedAt: string;
}

/* ------------------------------------------------------------------ */
/* library                                                             */
/* ------------------------------------------------------------------ */

export interface LibraryItem {
  id: string;
  path: string;
  name: string;
  kind: string;
  sizeBytes: number;
  width: number | null;
  height: number | null;
  durationS: number | null;
  createdAt: string;
  mode: string;
  seed: number | null;
  model: string;
  prompt: string;
  jobId: string;
  argv: string[];
  favorite: boolean;
  tags: string[];
  engine: string;
  elapsedS: number | null;
  exists: boolean;
}

export interface LibraryList {
  items: LibraryItem[];
  total: number;
  limit: number;
  offset: number;
  modes: string[];
}

export interface LibraryQuery {  query?: string;
  kind?: string;
  mode?: string;
  favorite?: boolean;
  sort?: string;
  limit?: number;
  offset?: number;
  refresh?: boolean;
}

export type LibrarySort = "newest" | "oldest" | "largest" | "name";

export interface LibraryScan {
  added: number;
  updated: number;
  skipped: number;
  removed: number;
}

export type PromptAction = "draft" | "rewrite" | "polish" | "translate";
export type PromptLanguage = "zh" | "en";
export type H3Mode = "T2VA" | "I2VA" | "FL2VA" | "L2VA" | "Ref2VA";

export interface PromptAssetBrief {
  label: string;
  kind?: string;
  name?: string;
  text: string;
}

export interface PromptRequestOptions {
  durationSeconds?: number;
  shots?: number;
  language?: string;
  /** Prose language of the generated prompt (`zh` / `en`); field names stay English. */
  outputLanguage?: PromptLanguage;
  fullGuide?: boolean;
  existingPrompt?: string;
  /** Standalone tool override; when set the backend uses it directly. */
  target?: H3Mode;
  /** Reference-asset observations, already edited by the user. */
  assetBriefs?: PromptAssetBrief[];
}

export interface PromptOptimizeRequest {
  spec: Spec;
  brief: string;
  action: PromptAction;
  options?: PromptRequestOptions;
}

export interface AssetUnderstandRequest {
  spec: Spec;
  label: string;
  note?: string;
  force?: boolean;
  /** Prose language of the generated asset description (`zh` / `en`). */
  outputLanguage?: PromptLanguage;
}

export interface AssetUnderstanding {
  label: string;
  kind: "image" | "video" | "audio";
  name: string;
  path: string;
  text: string;
  cached: boolean;
  frames: number;
  model: string;
  warnings: string[];
  meta?: {
    provider?: string;
    elapsedMs?: number;
    usage?: Record<string, number>;
    facts?: Record<string, unknown>;
    [key: string]: unknown;
  };
}

export interface PromptSectionResult {
  text: string;
  format: "base" | "ref2va" | "dub";
  h3Mode: H3Mode | "DUB";
  sections: Record<string, string>;
  missing: string[];
  warnings: string[];
  /** Missing sections plus warnings the backend would retry to fix. */
  defects?: string[];
  charCount: number;
}

export interface PromptOptimizeResult {
  requestId: string;
  prompt: PromptSectionResult;
  meta: {
    provider: "cloud" | "local";
    model: string;
    elapsedMs: number;
    usage?: { promptTokens?: number; completionTokens?: number };
    finishReason: string;
    repaired: boolean;
    outputLanguage?: PromptLanguage | string;
    assetsUsed?: number;
    assetBriefsTruncated?: boolean;
  };
}

export interface LocalModelInfo {
  path: string;
  name: string;
  sizeBytes: number;
  quant: string;
  mmproj: string;
}

export interface LlmLocalStatus {
  state: "stopped" | "starting" | "ready" | "stopping" | "failed";
  installed: boolean;
  model: string;
  modelLabel?: string;
  /** Model the running llama-server was started with (empty when stopped). */
  runningModel?: string;
  runningModelLabel?: string;
  /** True when settings select a different model than the running server. */
  modelPendingRestart?: boolean;
  quant?: string;
  sizeBytes?: number;
  models: LocalModelInfo[];
  ctxSize?: number;
  actualCtx?: number;
  gpuLayers?: number;
  port?: number;
  pid?: number;
  logPath?: string;
  visionReady?: boolean;
  mmproj?: string;
  mmprojPath?: string;
  useMmproj?: boolean;
  mmprojAvailable?: boolean;
  error?: { code: string; message: string; detail: string } | null;
}

export interface LlmStatus {
  provider: "off" | "cloud" | "local";
  cloud: { baseUrl: string; model: string; keySet: boolean; endpoint: string; envKey: boolean };
  local: LlmLocalStatus;
  renderBusy: boolean;
  canOptimize: boolean;
  reason: string;
  vision: {
    enabled: boolean;
    ready: boolean;
    reason: string;
    model: string;
  };
}

/* ------------------------------------------------------------------ */
/* MV workbench                                                       */
/* ------------------------------------------------------------------ */
export type MvShotStatus =
  | "pending"
  | "queued"
  | "rendering"
  | "succeeded"
  | "failed"
  | "cancelled"
  | "interrupted";

export type MvProjectStatus = "confirmed" | "rendering" | "stopped" | "done" | "failed";

export interface MvInputs {
  audioPath: string;
  imagePath: string;
  songName: string;
  singerName: string;
  style: string;
  lyrics: string;
  durationS: number;
  /** Selected MV storyboard spec; empty = bundled guide only. */
  skillId?: string;
}

export interface MvSelfLift {
  enabled: boolean;
  stage1Steps: number;
  scale: number;
}

export interface MvRenderSettings {
  checkpoint: string;
  quantDit: string;
  aspect: string;
  megapixels: number;
  lora: string;
  sampler: string;
  steps: number;
  selfLift: MvSelfLift;
  locked: boolean;
}

export interface MvShot {
  index: number;
  startMs: number;
  endMs: number;
  durationS: number;
  genFrames: number;
  keepFrames: number;
  prompt: string;
  status: MvShotStatus;
  jobId: string;
  audioPath: string;
  rawPath: string;
  videoPath: string;
  error: string;
  attempts: number;
  startedAt: string;
  finishedAt: string;
}

export interface MvStoryboardShot {
  start_time: string;
  end_time: string;
  duration: number;
  prompt: string;
}

export interface MvFinal {
  status: string;
  path: string;
  concatPath: string;
  videoDurationS: number;
  audioDurationS: number;
  error: string;
}

export interface MvProject {
  schema: number;
  id: string;
  title: string;
  inputs: MvInputs;
  storyboard: Record<string, MvStoryboardShot>;
  render: MvRenderSettings;
  shots: MvShot[];
  final: MvFinal;
  status: MvProjectStatus;
  createdAt: string;
  updatedAt: string;
}

export interface MvProjectSummary {
  id: string;
  title: string;
  songName: string;
  singerName: string;
  status: MvProjectStatus;
  shotCount: number;
  finishedShots: number;
  updatedAt: string;
  createdAt: string;
}

export interface MvModelOption {
  name: string;
  /** Engine-facing value: bare name in the primary root, absolute path elsewhere. */
  value: string;
  path: string;
  /** True when the file is outside the primary root's top-level role directory. */
  external: boolean;
  quant: string;
  precision: string;
  ditLayout?: string | null;
  experimental: boolean;
}

export interface MvOptions {
  models: MvModelOption[];
  defaultCheckpoint: string;
  aspects: string[];
  resolutions: { megapixels: number; label: string }[];
  dimensions: { aspect: string; megapixels: number; width: number; height: number }[];
}

export interface MvStoryboardRequest {
  audioPath: string;
  imagePath: string;
  songName: string;
  singerName: string;
  style: string;
  lyrics: string;
  skillId?: string;
}

export interface MvSkillSummary {
  id: string;
  title: string;
  description?: string;
  builtin: boolean;
  sizeBytes: number;
  updatedAt: number;
}

export interface MvSkill extends MvSkillSummary {
  text: string;
}

export interface MvSkillRequest {
  id?: string | null;
  title: string;
  description?: string;
  text: string;
}

export interface MvSingerImageInfo {
  name: string;
  sent: boolean;
  bytes: number;
  mime: string;
  referencedShots: string[];
}

export interface MvStoryboardResponse {
  requestId: string;
  storyboard: Record<string, MvStoryboardShot>;
  warnings: { code: string; message: string; field: string }[];
  meta: Record<string, unknown>;
  durationS: number;
  shotCount: number;
  singerImage: MvSingerImageInfo;
}

export interface MvPromptIssue {
  code: string;
  message: string;
  field: string;
}

export interface MvPromptValidation {
  issues: MvPromptIssue[];
  warnings: MvPromptIssue[];
}

export interface MvPromptValidateRequest {
  prompt: string;
  shotIndex: number;
  songName: string;
  singerName: string;
  lyrics: string;
}

/* ------------------------------------------------------------------ */
/* video tutorials                                                     */
/* ------------------------------------------------------------------ */

/** One bundled tutorial episode (`GET /api/tutorials`). */
export interface Tutorial {
  id: string;
  title: string;
  /** Douyin link, opened in the system browser. */
  url: string;
  /** Authenticated same-origin QR image URL (`/api/tutorials/<id>/qr`). */
  imageUrl: string;
}

/* ------------------------------------------------------------------ */
/* director workbench                                                 */
/* ------------------------------------------------------------------ */

export type DirectorEntry = "idea" | "script";
export type DirectorStageStatus =
  | "idle"
  | "ready"
  | "running"
  | "done"
  | "confirmed"
  | "failed"
  | "stale";

export interface DirectorG0 {
  mode: string;
  modelTier: string;
  aspect: string;
  durationTier: number;
  styleBase: string;
  assetMode: string;
  seam: string;
  language: string;
}

export interface DirectorSpace {
  furniture: string[];
  positions: { who: string; where: string }[];
  directions: string[];
  doors: { name: string; state: string }[];
}

export interface DirectorLayer {
  raw: string;
  path: string;
  width: number;
  height: number;
  scale: number;
}

export interface DirectorAsset {
  id: string;
  slot: number | null;
  role: "character" | "scene" | "prop" | "frame";
  name: string;
  seed: number | null;
  aspect: string;
  megapixels: number;
  prompt: string;
  definition: string;
  usage: string;
  anchor: string;
  voice: { path: string; name: string };
  textOnly: boolean;
  status: string;
  error: string;
  image: DirectorLayer;
}

export interface DirectorCut {
  n: number;
  at: number;
  framing: string;
  angle: string;
  camera: string;
  action: string;
  dialogue: { speaker: string; text: string }[];
}

export interface DirectorShot {
  index: number;
  title: string;
  durationS: number;
  subjectIds: string[];
  anchorIds: string[];
  cuts: DirectorCut[];
  ambient: string;
  music: string;
  seam: string;
  status: string;
  prompt: { text: string; defects: unknown[]; warnings: unknown[]; charCount: number; stale: boolean };
  attempts: number;
  jobId: string;
  rawPath: string;
  videoPath: string;
  keepFrames: number;
  generationFrames: number;
  error: string;
}

export interface DirectorRender {
  checkpoint: string;
  quantDit: string;
  aspect: string;
  megapixels: number;
  lora: string;
  sampler: string;
  steps: number;
  selfLift: { enabled: boolean; stage1Steps: number; scale: number };
  locked: boolean;
}

export type DirectorThinkingLevel = "off" | "low" | "medium" | "high";

export interface DirectorProject {
  schema: number;
  id: string;
  title: string;
  entry: DirectorEntry;
  g0: DirectorG0;
  space: DirectorSpace;
  inputs: { idea: string; script: string };
  outline: Record<string, unknown> | null;
  script: Record<string, unknown> | null;
  scriptCheck: { status: string; at: string; by: string; issues: unknown[] };
  assets: { items: DirectorAsset[]; budget: number; warnings: string[] };
  shots: DirectorShot[];
  render: DirectorRender;
  llm: { thinking: DirectorThinkingLevel };
  final: { status: string; path: string; concatPath: string; error?: string };
  feed: { status: string; dir: string; files: { name: string }[] };
  stages: Record<string, DirectorStageStatus>;
  updatedAt?: string;
}

export interface DirectorProjectSummary {
  id: string;
  title: string;
  entry: DirectorEntry;
  shotCount: number;
  assetCount: number;
  updatedAt: string;
  createdAt: string;
}

export interface DirectorOptions {
  aspects: string[];
  resolutions: { megapixels: number; label: string }[];
  dimensions: {
    aspect: string;
    megapixels: number;
    width: number;
    height: number;
    width2x: number;
    height2x: number;
  }[];
  ideogram: { ready: boolean; name: string; reason: string };
  upscale: { ready: boolean; model: string; vae: string; reason: string };
  selfLift: { enabled: boolean; stage1Steps: number; scale: number };
}
