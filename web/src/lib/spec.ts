import type { InpaintSpec, Spec, SpecIssue } from "./types";

/**
 * Mode a fresh workbench opens on. Must match ``app/spec.py``'s ``DEFAULT_MODE``:
 * the backend uses it when a request omits ``mode``, so the two drifting apart
 * would make the first render and the UI disagree about what is selected.
 */
export const DEFAULT_MODE = "ref2va-multi";

/** Must match DEFAULT_NAME_TEMPLATE in app/substitute.py. */
export const DEFAULT_NAME_TEMPLATE = "{mode}_{seed}";

/** Available <Field> values for the output name template (labels are UI only). */
export const NAME_TEMPLATE_FIELDS = ["mode", "seed", "steps", "frames", "size", "sampler"] as const;

/** Must match ``INPAINT_DEFAULTS`` in `app/inpaint.py`. */
export const INPAINT_DEFAULTS: InpaintSpec = {
  canvas: "",
  mask: "",
  invert: false,
  grow: 0,
  feather: 0,
  denoise: 1,
  diffDiffusion: "auto",
  facefix: false,
  followCanvas: true,
};

/** Fill the section so controls can bind to concrete values. */
export function inpaintOf(spec: Spec): InpaintSpec {
  return { ...INPAINT_DEFAULTS, ...(spec.inpaint ?? {}) };
}

/** mode -> built-in example preset id (ids also defined in app/presets.py). */
export const MODE_EXAMPLE_ID: Record<string, string> = {
  t2v: "example:t2v",
  i2v: "example:i2v",
  "fl2va-keyframes": "example:fl2va",
  "long-video": "example:long-video",
  "image-4-8mp": "example:image",
};

export const SIX_SECTIONS = [  "subject_definitions",
  "summary",
  "retention_analysis",
  "detailed_description",
  "overall_soundscape",
  "non_diegetic_music",
] as const;

export type SixSection = (typeof SIX_SECTIONS)[number];

export const BASE_SECTIONS = [
  "integrated_multimodal_description",
  "overall_soundscape",
  "non_diegetic_music",
] as const;

export type BaseSection = (typeof BASE_SECTIONS)[number];
export type H3Section = SixSection | BaseSection;
export type H3Format = "ref2va" | "base" | "unknown";

export const SECTION_LABELS: Record<SixSection, string> = {
  subject_definitions: "主体定义",
  summary: "一句话概述",
  retention_analysis: "保持分析",
  detailed_description: "详细描述",
  overall_soundscape: "整体声景",
  non_diegetic_music: "画外音乐",
};

export const BASE_SECTION_LABELS: Record<BaseSection, string> = {
  integrated_multimodal_description: "整合描述（镜头/动作/声音）",
  overall_soundscape: "整体声景",
  non_diegetic_music: "画外音乐",
};

const SECTION_HEAD_RE = new RegExp(`^\\s*(${SIX_SECTIONS.join("|")})\\s*[:：]`, "i");

export function getPath(source: unknown, path: string): unknown {
  if (!path) return source;
  let current: unknown = source;
  for (const key of path.split(".")) {
    if (current === null || current === undefined) return undefined;
    if (Array.isArray(current)) {
      const index = Number(key);
      if (!Number.isInteger(index)) return undefined;
      current = current[index];
    } else if (typeof current === "object") {
      current = (current as Record<string, unknown>)[key];
    } else {
      return undefined;
    }
  }
  return current;
}

export function setPath<T>(source: T, path: string, value: unknown): T {
  const keys = path.split(".").filter(Boolean);
  if (keys.length === 0) return source;
  const clone = JSON.parse(JSON.stringify(source)) as unknown as Record<string, unknown>;
  const root = clone;
  let cursor: Record<string, unknown> = clone;
  for (let index = 0; index < keys.length - 1; index += 1) {
    const key = keys[index];
    const next = cursor[key];
    if (next === null || typeof next !== "object") {
      cursor[key] = /^\d+$/.test(keys[index + 1]) ? [] : {};
    }
    cursor = cursor[key] as Record<string, unknown>;
  }
  cursor[keys[keys.length - 1]] = value;
  return root as unknown as T;
}

export function applyFix(spec: Spec, issue: SpecIssue): Spec {
  const fix = issue.fix;
  if (!fix || !issue.field) return spec;
  if (fix.kind === "set") return setPath(spec, issue.field, fix.value);
  if (fix.kind === "clear") {
    const current = getPath(spec, issue.field);
    return setPath(spec, issue.field, Array.isArray(current) ? [] : "");
  }
  return spec;
}

/** True when a fix can be applied purely by editing the spec. */
export function isAutoFixable(issue: SpecIssue): boolean {
  return Boolean(issue.fix && issue.field && (issue.fix.kind === "set" || issue.fix.kind === "clear"));
}

export const FPS = 24;

export function framesToSeconds(frames: number): number {
  return Math.max(1, frames) / FPS;
}

export function formatFrames(frames: number): string {
  if (!Number.isFinite(frames)) return "—";
  if (frames <= 1) return "1 帧 · 静图";
  return `${frames} 帧 · ${framesToSeconds(frames).toFixed(2)}s @${FPS}fps`;
}

/** Mirrors app/spec.py snap_frames so the UI can preview the snap. */
export function nearestGrid(frames: number): number {
  if (!Number.isFinite(frames) || frames <= 1) return 1;
  if (frames < 5) return 5;
  const steps = Math.round((frames - 5) / 17);
  return Math.max(5, 17 * Math.max(0, steps) + 5);
}

/** Mirrors app/spec.py snap_dimension (round half up, minimum one step). */
export function nearest32(value: number): number {
  if (!Number.isFinite(value) || value <= 32) return 32;
  return Math.max(32, Math.round(value / 32) * 32);
}

export function isFrameGridValid(frames: number): boolean {
  return frames === 1 || (frames >= 5 && (frames - 5) % 17 === 0);
}

/* ------------------------------------------------------------------ */
/* output geometry: aspect ratio + megapixels, duration in seconds      */
/* ------------------------------------------------------------------ */

/** Same list and order as app/spec.py ASPECTS. */
export const ASPECTS = [
  "1:1",
  "4:3",
  "3:2",
  "16:9",
  "21:9",
  "32:9",
  "9:16",
  "3:4",
  "2:3",
  "4:5",
  "5:4",
] as const;

export const MEGAPIXEL_PRESETS = [0.25, 0.5, 0.75, 0.92, 1, 1.5, 2, 4, 6.23, 8, 12, 16.82] as const;

export const DURATION_MIN = 1;
export const DURATION_MAX = 15;
/** 长视频 is windowed, so it accepts much longer clips than the other modes. */
export const DURATION_MAX_LONG = 300;
export const LONG_DURATION_MODES = ["long-video"] as const;

/** Mirrors app/spec.py duration_bounds: which clip lengths a mode accepts. */
export function durationBoundsFor(mode: string | undefined): { min: number; max: number } {
  const max = mode && (LONG_DURATION_MODES as readonly string[]).includes(mode) ? DURATION_MAX_LONG : DURATION_MAX;
  return { min: DURATION_MIN, max };
}

/**
 * Mirrors app/spec.py frames_for_duration:
 * `round(a*24)` yields one frame when it comes out <= 1, otherwise the count is
 * raised to at least 5 and snapped to `5 + 17k`.
 *
 * `minSeconds` is the floor for the *conversion*, not the whole clip. Whole-clip
 * lengths keep the default 1 s; the per-shot conversions pass `1 / FPS` so a
 * 1 / 5 / 22-frame shot survives frames → seconds → frames instead of being
 * clamped up to 1 s (39 frames).
 *
 * `1` is deliberately off the 17k+5 grid (`isFrameGridValid` allows it as the
 * special still value), so it is returned as-is instead of snapped up to 5.
 */
export function framesForDuration(
  seconds: number,
  maxSeconds: number = DURATION_MAX,
  minSeconds: number = DURATION_MIN,
): number {
  // A floor above the ceiling must not win: clamp the floor to the ceiling.
  const floor = Math.min(minSeconds, maxSeconds);
  const value = Number.isFinite(seconds) ? seconds : DURATION_MIN;
  const clamped = Math.min(Math.max(value, floor), maxSeconds);
  const rounded = Math.round(clamped * FPS);
  if (rounded <= 1) return 1;
  const base = Math.max(5, rounded);
  return base + ((5 - (base % 17)) % 17 + 17) % 17;
}

/** Best-effort inverse for drafts that only stored frames. */
export function durationFromFrames(frames: number, maxSeconds: number = DURATION_MAX): number {
  if (!Number.isFinite(frames) || frames <= 1) return DURATION_MIN;
  return Math.min(maxSeconds, Math.max(DURATION_MIN, Math.round(frames / FPS)));
}

/**
 * Mirrors app/spec.py dimensions_for: width/height for an aspect ratio at a
 * megapixel budget, snapped to 32. Preview only; the backend stays authoritative.
 */
export function dimensionsFor(aspect: string, megapixels: number): { width: number; height: number } | null {
  const [left, right] = aspect.split(":");
  const ratioW = Number(left);
  const ratioH = Number(right);
  if (!Number.isFinite(ratioW) || !Number.isFinite(ratioH) || ratioW <= 0 || ratioH <= 0) return null;
  if (!Number.isFinite(megapixels) || megapixels <= 0) return null;
  const total = megapixels * 1_000_000;
  const height = Math.sqrt((total * ratioH) / ratioW);
  const width = (height * ratioW) / ratioH;
  return { width: nearest32(Math.round(width)), height: nearest32(Math.round(height)) };
}

/** "16:9" -> "1.78:1" style hint for the field. */
export function aspectLabel(aspect: string): string {
  const [left, right] = aspect.split(":");
  const value = Number(left) / Number(right);
  return Number.isFinite(value) ? `${value.toFixed(2)}:1` : aspect;
}

export function parseSections(text: string): Record<SixSection, string> {
  const result = {} as Record<SixSection, string>;
  for (const section of SIX_SECTIONS) result[section] = "";
  const buffer: Partial<Record<SixSection, string[]>> = {};
  let current: SixSection | null = null;
  for (const line of (text || "").split(/\r?\n/)) {
    const match = SECTION_HEAD_RE.exec(line);
    if (match) {
      current = match[1].toLowerCase() as SixSection;
      buffer[current] = [line.slice(match[0].length).trim()];
      continue;
    }
    if (current) buffer[current]!.push(line);
  }
  for (const section of SIX_SECTIONS) {
    const lines = buffer[section];
    if (lines) result[section] = lines.join("\n").trim();
  }
  return result;
}

/**
 * Split a prompt into free text that sits before the first section header and
 * the six sections. Editing a section must never discard that preamble.
 */
export function splitPrompt(text: string): { preamble: string; sections: Record<SixSection, string> } {
  const lines = (text || "").split(/\r?\n/);
  let firstSection = -1;
  const body: Partial<Record<SixSection, string[]>> = {};
  let current: SixSection | null = null;
  lines.forEach((line, index) => {
    const match = SECTION_HEAD_RE.exec(line);
    if (match) {
      if (firstSection < 0) firstSection = index;
      current = match[1].toLowerCase() as SixSection;
      body[current] = [line.slice(match[0].length).trim()];
      return;
    }
    if (current) body[current]!.push(line);
  });
  const sections = {} as Record<SixSection, string>;
  for (const section of SIX_SECTIONS) {
    const collected = body[section];
    sections[section] = collected ? collected.join("\n").trim() : "";
  }
  const preamble = firstSection > 0 ? lines.slice(0, firstSection).join("\n").trim() : "";
  return { preamble, sections };
}

export function joinPrompt(preamble: string, sections: Record<SixSection, string>): string {
  const body = serializeSections(sections);
  const head = (preamble || "").trim();
  return head ? `${head}\n\n${body}` : body;
}

/** Mirror of app/validate.py: a `||`/`|` only splits when whitespace surrounds it. */
const BEAT_SEPARATOR = /\s+\|\|?\s+/;

/** Prompt beats as tela counts them (empty parts dropped). */
export function splitBeats(text: string): string[] {
  if (!text.trim()) return [];
  return text
    .split(BEAT_SEPARATOR)
    .map((part) => part.trim())
    .filter(Boolean);
}

/**
 * Join per-window beats back into one prompt for the engine.
 * Empty beats are dropped: tela treats an empty beat as absent, so writing it
 * out would only shift the remaining beats against the window count.
 */
export function joinBeats(beats: string[]): string {
  return beats.map((beat) => beat.trim()).filter(Boolean).join(" || ");
}

export function serializeSections(sections: Record<SixSection, string>): string {
  return SIX_SECTIONS.map((section) => `${section}: ${(sections[section] ?? "").trim()}`).join("\n\n");
}

export function sectionSkeleton(): string {
  const empty = Object.fromEntries(SIX_SECTIONS.map((section) => [section, ""])) as Record<SixSection, string>;
  return serializeSections(empty);
}

/** Insert only the sections that are missing, keeping any preamble text. */
export function mergeSkeleton(text: string): string {
  const parsed = splitPrompt(text);
  return joinPrompt(parsed.preamble, parsed.sections);
}

export function presentSections(text: string): SixSection[] {
  const source = text || "";
  return SIX_SECTIONS.filter((section) => new RegExp(`\\b${section}\\s*[:：]`, "i").test(source));
}

const H3_HEAD_RE = new RegExp(`^\\s*(?:\\*\\*)?(${[...SIX_SECTIONS, ...BASE_SECTIONS].join("|")})(?:\\*\\*)?\\s*[:：]`, "i");

export function detectFormat(text: string): H3Format {
  if (new RegExp(`\\b(${SIX_SECTIONS.join("|")})\\s*[:：]`, "i").test(text || "")) return "ref2va";
  if (new RegExp(`\\b(${BASE_SECTIONS.join("|")})\\s*[:：]`, "i").test(text || "")) return "base";
  return "unknown";
}

export function splitH3Prompt(text: string): {
  format: H3Format;
  preamble: string;
  sections: Record<H3Section, string>;
} {
  const format = detectFormat(text);
  const fields = format === "ref2va" ? SIX_SECTIONS : BASE_SECTIONS;
  const lines = (text || "").split(/\r?\n/);
  const headers: Array<{ index: number; name: H3Section; contentStart: number }> = [];
  lines.forEach((line, index) => {
    const match = H3_HEAD_RE.exec(line);
    if (!match) return;
    const name = match[1].toLowerCase() as H3Section;
    if (!(fields as readonly string[]).includes(name)) return;
    headers.push({ index, name, contentStart: match[0].length });
  });
  const sections = {} as Record<H3Section, string>;
  for (const field of fields) sections[field] = "";
  if (headers.length === 0) {
    // A prompt that has no section headers yet is free text; keep it as the
    // preamble so inserting a skeleton never discards what the user wrote.
    return { format, preamble: text || "", sections };
  }
  // The serializer joins sections (and the preamble) with exactly one blank
  // line. Strip that separator but keep the user's own leading/trailing spaces
  // and newlines: trimming here is what made those characters impossible to
  // type in the six-section editor.
  const separator = "\n\n";
  let preamble = lines.slice(0, headers[0].index).join("\n");
  // `split` consumes the newline that ends the last preamble line; restore it
  // before removing the serializer's blank-line separator.
  if (headers[0].index > 0) preamble += "\n";
  if (preamble.endsWith(separator)) preamble = preamble.slice(0, -separator.length);
  headers.forEach((header, position) => {
    const hasNext = position + 1 < headers.length;
    const endLine = hasNext ? headers[position + 1].index : lines.length;
    const first = lines[header.index].slice(header.contentStart);
    const rest = lines.slice(header.index + 1, endLine);
    let value = [first, ...rest].join("\n");
    // Same as the preamble: the newline before the next header is consumed by
    // `split`, so put it back before stripping the "\n\n" separator that
    // `joinH3Prompt` inserted.
    if (hasNext) value += "\n";
    // Canonical output is "field: value"; remove only that one separator space.
    if (value.startsWith(" ")) value = value.slice(1);
    if (hasNext && value.endsWith(separator)) value = value.slice(0, -separator.length);
    sections[header.name] = value;
  });
  return { format, preamble, sections };
}

export function joinH3Prompt(preamble: string, sections: Record<string, string>, format: H3Format): string {
  const fields = format === "ref2va" ? SIX_SECTIONS : BASE_SECTIONS;
  const body = fields.map((field) => `${field}: ${sections[field] ?? ""}`).join("\n\n");
  const head = preamble || "";
  return head ? `${head}\n\n${body}` : body;
}

export function h3Skeleton(format: H3Format): string {
  const fields = format === "ref2va" ? SIX_SECTIONS : BASE_SECTIONS;
  return fields.map((field) => `${field}: `).join("\n\n");
}

export function mergeH3Skeleton(text: string, format: H3Format): string {
  const parsed = splitH3Prompt(text);
  const next = { ...parsed.sections };
  for (const field of format === "ref2va" ? SIX_SECTIONS : BASE_SECTIONS) {
    if (!(field in next)) next[field] = "";
  }
  return joinH3Prompt(parsed.preamble, next, format);
}

export function countPictureRefs(text: string): number[] {
  const found: number[] = [];
  const re = /<Picture\s+(\d+)>/gi;
  let match: RegExpExecArray | null;
  while ((match = re.exec(text || "")) !== null) {
    const index = Number(match[1]);
    if (Number.isInteger(index) && !found.includes(index)) found.push(index);
  }
  return found.sort((a, b) => a - b);
}

export function countDialogueTags(text: string): number {
  const matches = (text || "").match(/<d>[\s\S]*?<\/d>/gi);
  return matches ? matches.length : 0;
}

export function hasDialogueIntent(text: string): boolean {
  return /(说话|唱歌|开口|台词|says|sings|dialogue)/i.test(text || "");
}

export function parseAdvancedArgs(text: string): string[] {
  return text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
}

export function formatArgsText(args: string[]): string {
  return (args || []).join("\n");
}

/**
 * True when `normalized` is the server's normal form of `sent` (same mode and
 * same user-facing inputs), i.e. adopting it is safe. Used to reject a stale or
 * placeholder verdict that belongs to a different spec.
 */
export function isNormalizationOf(normalized: Spec, sent: Spec): boolean {
  if (!normalized || !sent) return false;
  if (normalized.mode !== sent.mode) return false;
  // The identity fields the user actually edits must match.
  if (normalized.prompt?.text !== sent.prompt?.text) return false;
  if (normalized.prompt?.negative !== sent.prompt?.negative) return false;
  if ((normalized.model?.checkpoint ?? "") !== (sent.model?.checkpoint ?? "")) return false;
  if ((normalized.firstFrame ?? "") !== (sent.firstFrame ?? "")) return false;
  if ((normalized.lastFrame ?? "") !== (sent.lastFrame ?? "")) return false;
  const refKey = (spec: Spec) => JSON.stringify((spec.refs ?? []).map((ref) => [ref.kind, ref.path, ref.sizeExpr ?? ""]));
  if (refKey(normalized) !== refKey(sent)) return false;
  return true;
}

export function specKey(spec: Spec | null): string {
  return spec ? JSON.stringify(spec) : "none";
}

/**
 * Apply the server's normalization to the user's current spec.
 *
 * `sent` is what we validated, `normalized` is what came back, and `current` may
 * contain edits made while the request was in flight. Anything the server
 * changed (snapped frames/size, filled defaults, dropped conflicting fields) is
 * copied over; fields only the user changed are left alone.
 */
export function mergeServerFixes(sent: Spec | null, normalized: Spec, current: Spec): Spec {
  if (!sent) return normalized;
  const result = JSON.parse(JSON.stringify(current)) as Record<string, unknown>;
  const sentObj = sent as unknown as Record<string, unknown>;
  const normalizedObj = normalized as unknown as Record<string, unknown>;

  const walk = (path: string, serverVal: unknown, sentVal: unknown): void => {
    if (serverVal === null || typeof serverVal !== "object" || Array.isArray(serverVal)) {
      // Scalar: adopt when the server changed it.
      if (JSON.stringify(serverVal) !== JSON.stringify(sentVal)) {
        if (path) writePath(result, path, serverVal);
      }
      return;
    }
    const serverKeys = Object.keys(serverVal as Record<string, unknown>);
    const sentKeys = sentVal && typeof sentVal === "object" ? Object.keys(sentVal as object) : [];
    for (const key of serverKeys) {
      walk(path ? `${path}.${key}` : key, (serverVal as Record<string, unknown>)[key], sentVal ? (sentVal as Record<string, unknown>)[key] : undefined);
    }
    // Fields the server *removed* (e.g. width/height replaced by size) follow the server.
    for (const key of sentKeys) {
      if (serverKeys.includes(key)) continue;
      const dotted = path ? `${path}.${key}` : key;
      deletePath(result, dotted);
    }
  };

  walk("", normalizedObj, sentObj);
  return result as unknown as Spec;
}

function writePath(target: Record<string, unknown>, path: string, value: unknown): void {
  const keys = path.split(".");
  let cursor: Record<string, unknown> = target;
  for (let i = 0; i < keys.length - 1; i += 1) {
    const next = cursor[keys[i]];
    if (next === null || typeof next !== "object") {
      cursor[keys[i]] = /^\d+$/.test(keys[i + 1]) ? [] : {};
    }
    cursor = cursor[keys[i]] as Record<string, unknown>;
  }
  cursor[keys[keys.length - 1]] = value;
}

function deletePath(target: Record<string, unknown>, path: string): void {
  const keys = path.split(".");
  let cursor: Record<string, unknown> = target;
  for (let i = 0; i < keys.length - 1; i += 1) {
    const next = cursor[keys[i]];
    if (next === null || typeof next !== "object") return;
    cursor = next as Record<string, unknown>;
  }
  delete cursor[keys[keys.length - 1]];
}

export const DRAFT_ID_RE = /^[a-z0-9][a-z0-9._-]{0,63}$/;

/**
 * Two-stage SelfLift plan derived from a prepared spec.
 *
 * Mirrors `app.command.format_latent_upscaler` + `effective_output_size`: stage 1
 * samples at `output.width/height` for `stage1Steps`, the 3D latent is then
 * upscaled to the target size and stage 2 spends the remaining steps there.
 * The engine's final summary ("at 1.93 MP") and the HUD's per-segment counters
 * only describe the target stage, so the UI needs this plan to show both halves.
 * Returns null when SelfLift is off or the split is unusable.
 */
export interface SelfLiftStagePlan {
  stage1Steps: number;
  stage2Steps: number;
  totalSteps: number;
  scale: number;
  /** Size sampled during stage 1 (the pre-upscale render size). */
  base: { width: number; height: number };
  /** Size sampled during stage 2 and the finished file's resolution. */
  target: { width: number; height: number };
}

/** The subset of a spec the SelfLift plan needs; also satisfied by a raw render block. */
export interface SelfLiftStageInput {
  sampling?: { steps?: number };
  latentUpscale?: {
    enabled?: boolean;
    stage1Steps?: number;
    scale?: number;
    targetWidth?: number;
    targetHeight?: number;
  };
  output?: { width?: number; height?: number; aspect?: string; megapixels?: number };
}

export function selfLiftStagePlan(spec: SelfLiftStageInput | null | undefined): SelfLiftStagePlan | null {
  const latent = spec?.latentUpscale;
  if (!spec || !latent?.enabled) return null;
  const totalSteps = Number(spec.sampling?.steps ?? 0);
  const stage1Steps = Number(latent.stage1Steps ?? 0);
  if (!Number.isFinite(totalSteps) || !Number.isFinite(stage1Steps)) return null;
  if (totalSteps <= 1 || stage1Steps <= 0 || stage1Steps >= totalSteps) return null;
  const output = spec.output;
  let base: { width: number; height: number } | null = null;
  if (output?.width && output?.height) {
    base = { width: output.width, height: output.height };
  } else if (output?.aspect && output?.megapixels) {
    base = dimensionsFor(output.aspect, output.megapixels);
  }
  if (!base || base.width <= 0 || base.height <= 0) return null;
  const rawScale = Number(latent.scale);
  const scale = Number.isFinite(rawScale) && rawScale > 0 ? rawScale : 2;
  const explicitWidth = Number(latent.targetWidth ?? 0);
  const explicitHeight = Number(latent.targetHeight ?? 0);
  const target =
    explicitWidth > 0 && explicitHeight > 0
      ? { width: explicitWidth, height: explicitHeight }
      : { width: nearest32(base.width * scale), height: nearest32(base.height * scale) };
  return {
    stage1Steps,
    stage2Steps: totalSteps - stage1Steps,
    totalSteps,
    scale,
    base,
    target,
  };
}

/** Which half of the plan a normalized (global) sampling step belongs to. */
export function selfLiftStageAt(
  plan: SelfLiftStagePlan | null,
  globalStep: number | null | undefined,
): 1 | 2 | null {
  if (!plan || typeof globalStep !== "number" || !Number.isFinite(globalStep)) return null;
  return globalStep <= plan.stage1Steps ? 1 : 2;
}

/** Render one half of the plan: `544×928 · 5 步`. */
export function selfLiftStageLabel(
  plan: SelfLiftStagePlan,
  stage: 1 | 2,
): string {
  const size = stage === 1 ? plan.base : plan.target;
  const steps = stage === 1 ? plan.stage1Steps : plan.stage2Steps;
  return `${size.width}×${size.height} · ${steps} 步`;
}

/** Normalize a possibly-partial SelfLift block when toggling the switch. */
export function withSelfLift(
  spec: Spec,
  enabled: boolean,
): NonNullable<Spec["latentUpscale"]> {
  const latent = spec.latentUpscale;
  return {
    enabled,
    model: latent?.model ?? "",
    stage1Steps: latent?.stage1Steps ?? 5,
    scale: latent?.scale ?? 2,
    targetWidth: latent?.targetWidth ?? 0,
    targetHeight: latent?.targetHeight ?? 0,
    splitSigma: latent?.splitSigma ?? null,
  };
}
