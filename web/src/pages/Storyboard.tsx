import { useMutation, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ArrowLeft, Download, FolderOpen, Save, Upload } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError } from "../lib/api";
import {
  useEngine,
  useModels,
  useStoryboard,
  useStoryboardLimits,
  useStoryboardPreflight,
  useStoryboards,
} from "../lib/queries";
import { STORYBOARD_HOME_HASH, storyboardHash } from "../lib/router";
import { applyFix, formatFrames, isFrameGridValid, mergeServerFixes } from "../lib/spec";
import { bytes } from "../lib/format";
import type { Spec, SpecIssue, Storyboard, StoryboardShot } from "../lib/types";
import { toast } from "../stores/toasts";
import {
  Badge,
  Button,
  Card,
  CardBody,
  EmptyState,
  IconButton,
  Input,
  Spinner,
  usePageMeta,
} from "../components/ui";
import { IssueList } from "../components/workbench/IssueList";
import { AssetSlots } from "../components/workbench/AssetSlots";
import { diffusionOptions } from "../lib/modelOptions";
import { ModelCard } from "../components/storyboard/ModelCard";
import { AudioCard } from "../components/storyboard/AudioCard";
import { RenderCard } from "../components/storyboard/RenderCard";
import { MAX_SHOTS, ShotList } from "../components/storyboard/ShotList";
import { StoryboardBar } from "../components/storyboard/StoryboardBar";
import { compareVersion } from "../lib/format";
import { Timeline } from "../components/storyboard/Timeline";

const AUTOSAVE_MS = 800;
/** Shorter than the autosave so the footer reacts before the write lands. */
const PREFLIGHT_MS = 500;
const DEFAULT_TITLE = "新故事板";

/** What the save mutation writes; the payload is also the dirty baseline. */
interface SavePayload {
  id?: string;
  title: string;
  shots: StoryboardShot[];
  spec: Spec;
}

/** A brand-new board has no spec yet; the server fills every default in. */
function emptySpec(): Spec {
  return { mode: "storyboard" } as unknown as Spec;
}

/**
 * JSON with object keys sorted at every level.
 *
 * The autosave compares this against the last write. Plain `JSON.stringify`
 * would compare key *order* too, and the adopted spec comes back from
 * `mergeServerFixes`, which preserves the local key order instead of the
 * server's — the signature would then differ on every round-trip and the
 * debounce would re-save forever. Sorting removes that false positive.
 */
function stableKey(value: unknown): string {
  if (value === null || typeof value !== "object") return JSON.stringify(value) ?? "null";
  if (Array.isArray(value)) return `[${value.map(stableKey).join(",")}]`;
  const record = value as Record<string, unknown>;
  const body = Object.keys(record)
    .sort()
    .map((key) => `${JSON.stringify(key)}:${stableKey(record[key])}`)
    .join(",");
  return `{${body}}`;
}

/**
 * Deep-merge the server's defaults *under* the local spec: a value the user has
 * already set wins, a missing one is filled in.
 *
 * `mergeServerFixes` is the wrong tool here — it treats every field the server
 * changed (including the blank `model.checkpoint` its defaults carry) as
 * authoritative and would wipe a checkpoint picked while the request was in
 * flight, reproducing exactly the "new board has no checkpoint" defect this
 * seeding exists to fix.
 */
function mergeDefaults(defaults: Spec, current: Spec): Spec {
  const merge = (base: unknown, over: unknown): unknown => {
    if (over === undefined || over === null) return base;
    if (base === null || typeof base !== "object" || Array.isArray(base)) return over;
    if (typeof over !== "object" || Array.isArray(over)) return over;
    const baseObj = base as Record<string, unknown>;
    const overObj = over as Record<string, unknown>;
    const result: Record<string, unknown> = {};
    for (const key of new Set([...Object.keys(baseObj), ...Object.keys(overObj)])) {
      result[key] = merge(baseObj[key], overObj[key]);
    }
    return result;
  };
  return merge(defaults, current) as Spec;
}

/**
 * `#/tools/storyboard/<id>` — the storyboard editor.
 *
 * `shots` is the edit buffer: every keystroke updates it locally, an 800 ms
 * debounce persists it, and only the normalized `spec` that comes back is
 * adopted (never the returned shots, so a save round-trip cannot overwrite what
 * the user just typed). The server owns normalization (`storyboard_payload`), so
 * this page never re-implements the frame grid or the shot allow-list.
 */
export function StoryboardPage({
  initialId,
  onNavigate,
}: {
  initialId: string;
  onNavigate: (hash: string) => void;
}) {
  usePageMeta("故事板", "多镜头卡片与时间轴，一次 --shots 渲染");
  const queryClient = useQueryClient();
  const boardsQuery = useStoryboards();
  const boardQuery = useStoryboard(initialId || null);
  const modelsQuery = useModels();
  const engineQuery = useEngine();
  // The active engine, not a hard-coded build: this page used to say "tela
  // 0.5.18" no matter what was installed, which is wrong as soon as the user
  // updates or links a different engine.
  const engineVersion = engineQuery.data?.engine.active?.version ?? "";
  const engineLabel = engineVersion ? `tela ${engineVersion}` : "引擎版本未知";
  // The `--shots` codepage defect was measured on 0.5.18. Keep the warning for
  // that build (and while the version is unknown) instead of claiming it about
  // a version it was never tested against.
  const showShotsCodepageNote = !engineVersion || engineVersion.startsWith("0.5.18");
  // Per-shot chain/refs and cfg arrived with 0.5.22's --shots schema. Keep the
  // controls hidden on older engines instead of offering fields that get
  // dropped before the engine sees them.
  const supportsChain = compareVersion(engineVersion, "0.5.22") >= 0;
  const supportsPromptRefs = compareVersion(engineVersion, "0.5.20") >= 0;

  const [boardId, setBoardId] = useState(initialId);
  const [title, setTitle] = useState(DEFAULT_TITLE);
  const [shots, setShots] = useState<StoryboardShot[]>([]);
  const [spec, setSpec] = useState<Spec>(emptySpec());
  const [saving, setSaving] = useState(false);
  const [rendering, setRendering] = useState(false);
  const [exporting, setExporting] = useState(false);
  /** Last save error, surfaced in the bar's live region (not just a toast). */
  const [saveError, setSaveError] = useState("");
  // A new board has nothing to fetch, so it counts as loaded immediately;
  // otherwise it would never autosave and could never get an id.
  const [loaded, setLoaded] = useState(!initialId);

  /**
   * Whether the mount that owns this state is still on screen. Maintained by the
   * unmount-flush effect below: it also needs to stay true across StrictMode's
   * simulated remount, which re-runs that effect.
   */
  const mountedRef = useRef(true);

  /**
   * One comparable string for everything this page can edit: title, shots, the
   * global frame count and the model card's checkpoint/preset. Deliberately
   * *not* the whole spec — the normalized copy the server returns carries every
   * default, and comparing all of it would make each adopted round-trip look
   * like a fresh edit, saving forever.
   */
  const saveSignature = (nextTitle: string, nextShots: StoryboardShot[], nextSpec: Spec): string =>
    stableKey({
      title: nextTitle,
      shots: nextShots,
      frames: nextSpec.output?.frames ?? null,
      checkpoint: nextSpec.model?.checkpoint ?? null,
      preset: nextSpec.model?.preset ?? null,
      // The other editable spec fields. Without these, changing a LoRA or the
      // step count left the board looking saved and the next save could drop it.
      loras: nextSpec.model?.loras ?? [],
      // Global references are part of the board's render spec: without them,
      // adding or removing one would not mark the page dirty and the autosave
      // would not write the change.
      refs: nextSpec.refs ?? [],
      audio: nextSpec.audio?.mode ?? null,
      audioPath: nextSpec.audio?.path ?? null,
      steps: nextSpec.sampling?.steps ?? null,
      aspect: nextSpec.output?.aspect ?? null,
      megapixels: nextSpec.output?.megapixels ?? null,
    });

  /** Signature of the last successful write (or of what was loaded). */
  const [savedSignature, setSavedSignature] = useState(() =>
    saveSignature(DEFAULT_TITLE, [], emptySpec()),
  );
  /**
   * Derived rather than assigned from several call sites: a `setDirty(false)` in
   * `onSuccess` cannot know whether the user typed while the request was in
   * flight, and would briefly claim "已保存" for a version never written.
   */
  const dirty = loaded && saveSignature(title, shots, spec) !== savedSignature;
  const boardIdRef = useRef(initialId);
  /** Serializes saves so two overlapping writes cannot create two boards. */
  const saveQueue = useRef<Promise<void>>(Promise.resolve());
  /** Pending autosave timer, so an unmount flush cannot race a debounce. */
  const autosaveTimer = useRef<number | null>(null);
  /** Set once the unmount flush has fired, so it can never run twice. */
  const flushedRef = useRef(false);
  /**
   * The last payload handed to `persist`, with its signature and promise.
   *
   * The autosave timer can fire a tick before unmount; without this the flush
   * would enqueue the same content a second time. If that queued write *fails*,
   * the flush retries it instead of assuming it landed — otherwise navigating
   * away during a failed save would silently drop the edit.
   */
  const lastQueuedRef = useRef<{ sig: string; done: Promise<void> } | null>(null);

  /**
   * Everything the unmount flush / seeding needs, read at the moment it runs
   * instead of from the closure of the render that scheduled it.
   */
  const latestRef = useRef({ title, shots, spec, dirty });
  useEffect(() => {
    latestRef.current = { title, shots, spec, dirty };
  }, [title, shots, spec, dirty]);

  // -- seed a brand-new board -------------------------------------------
  // `emptySpec()` only carries `mode`, so `model.checkpoint` is blank and
  // `MODE_META["storyboard"].requires` can never be satisfied: the preflight
  // reports `V22_MODEL_MISSING` and 渲染整板 is permanently disabled. Fetching
  // the mode's defaults gives the board real sampling/output values; the
  // checkpoint they carry is always empty (the backend does not guess a model),
  // so the second effect below adopts the first loadable diffusion model.
  //
  // This is guarded on "no `initialId`", never on a one-shot flag: a flag set
  // before the request would survive StrictMode's effect replay and its cleanup
  // would cancel the only fetch, leaving a new board unseeded in development.
  const seedAdoptedRef = useRef(false);
  const seedFallbackRef = useRef(false);
  const [seedSettled, setSeedSettled] = useState(false);

  const baselineSeed = useCallback((next: Spec) => {
    setSpec(next);
    // Keep an untouched new board out of the dirty state — otherwise merely
    // opening 新建故事板 would autosave an empty board. Any real edit made while
    // the request was in flight keeps `dirty` true and is written as usual.
    const latest = latestRef.current;
    if (latest.shots.length === 0 && latest.title === DEFAULT_TITLE) {
      setSavedSignature(saveSignature(DEFAULT_TITLE, [], next));
    }
  }, []);

  useEffect(() => {
    if (initialId || seedAdoptedRef.current) return;
    // A board already on disk is never re-seeded; only a blank checkpoint means
    // there is nothing worth preserving.
    if ((latestRef.current.spec.model?.checkpoint ?? "").trim()) return;
    let cancelled = false;
    api
      .defaults("storyboard")
      .then((result) => {
        if (cancelled) return;
        seedAdoptedRef.current = true;
        baselineSeed(mergeDefaults(result.spec, latestRef.current.spec));
      })
      .catch(() => undefined)
      .finally(() => {
        if (!cancelled) setSeedSettled(true);
      });
    return () => {
      cancelled = true;
    };
  }, [baselineSeed, initialId]);

  // If the defaults carried no checkpoint (they never do — that is why the
  // render button used to be dead on a brand-new board), adopt the first
  // diffusion model the catalog knows and can actually load. Runs once, after
  // the defaults request settled, and only while the checkpoint is still blank.
  useEffect(() => {
    if (initialId || !seedSettled || seedFallbackRef.current) return;
    const latest = latestRef.current;
    if ((latest.spec.model?.checkpoint ?? "").trim()) {
      seedFallbackRef.current = true;
      return;
    }
    if (!modelsQuery.isSuccess) return;
    seedFallbackRef.current = true;
    const first = diffusionOptions(modelsQuery.data?.models).find((option) => !option.broken);
    if (!first) return;
    const next: Spec = {
      ...latest.spec,
      model: { ...latest.spec.model, checkpoint: first.value },
    };
    baselineSeed(next);
  }, [baselineSeed, initialId, modelsQuery.data, modelsQuery.isSuccess, seedSettled]);

  useEffect(() => {
    boardIdRef.current = boardId;
  }, [boardId]);

  // Adopt the server copy once, then never overwrite local edits with a refetch.
  useEffect(() => {
    if (loaded || !boardQuery.data) return;
    const board: Storyboard = boardQuery.data;
    setBoardId(board.id);
    setTitle(board.title);
    setShots(board.shots);
    setSpec(board.spec);
    setSavedSignature(saveSignature(board.title, board.shots, board.spec));
    setLoaded(true);
  }, [boardQuery.data, loaded]);

  // The shot ceiling comes from the server when the endpoint is available and
  // falls back to the compiled-in constant otherwise (older backend). Import
  // must truncate on receipt — see `importJson`.
  const limitsQuery = useStoryboardLimits();
  const maxShots = limitsQuery.data?.maxShots ?? MAX_SHOTS;
  // Server-reported default; the `73` below is only the offline last resort.
  const defaultFrames = limitsQuery.data?.defaultFrames;

  const globalFrames = useMemo(() => {
    // The backend's own `defaultFrames` is the source of truth (`73` in
    // app/spec.py). The literal is kept as an explicit last resort for a
    // backend that predates `/api/storyboards/limits` or whose request failed,
    // so the editor still renders something instead of 0 frames.
    const fallback = defaultFrames ?? 73;
    const frames = Number(spec.output?.frames ?? fallback);
    return Number.isFinite(frames) && frames > 0 ? Math.round(frames) : fallback;
  }, [defaultFrames, spec]);

  // What the preflight is asked about: always mode "storyboard" with the local
  // inline shot list, whatever mode the stored spec happened to carry.
  const current = useMemo<Spec>(
    () => ({
      ...spec,
      mode: "storyboard",
      storyboard: { source: "inline", filePath: "", shots },
    }),
    [spec, shots],
  );
  // Debounce the preflight: `current` changes on every keystroke, and each new
  // key would be a fresh POST /api/storyboards/preflight.
  const [debounced, setDebounced] = useState<Spec | null>(null);
  useEffect(() => {
    if (!loaded) return;
    const timer = window.setTimeout(() => setDebounced(current), PREFLIGHT_MS);
    return () => window.clearTimeout(timer);
  }, [current, loaded]);
  const preflightQuery = useStoryboardPreflight(loaded ? debounced : null);
  // A verdict that describes an older spec must not gate the render button.
  // Identity is enough in the common case (`debounced` is one of our memoized
  // objects); the structural compare only runs when they differ.
  const preflightStale = useMemo(
    () => (debounced === null ? true : debounced !== current && stableKey(debounced) !== stableKey(current)),
    [debounced, current],
  );
  const preflight = !preflightStale && preflightQuery.isSuccess ? preflightQuery.data : null;
  // Blocking issues are counted in the footer badge AND shown as text; a bare
  // number with no code/route left the user unable to fix anything. A verdict
  // that does not describe what is on screen is withheld (same rule as the
  // footer) rather than shown against the wrong spec.
  const issues = preflight?.issues ?? [];
  const issueCounts = useMemo(() => {
    const counts = { block: 0, warn: 0, info: 0 };
    for (const issue of issues) {
      if (issue.level === "block") counts.block += 1;
      else if (issue.level === "warn") counts.warn += 1;
      else counts.info += 1;
    }
    return counts;
  }, [issues]);

  /**
   * Apply an IssueList auto-fix. The preflight's shot-level findings carry
   * `storyboard.shots.<i>.<key>` paths and live in the local `shots` buffer, not
   * in `spec` (the page always re-injects the buffer before preflighting), so
   * those are applied to the buffer and everything else to `spec`.
   */
  const fixIssue = useCallback((issue: SpecIssue) => {
    const match = /^storyboard\.shots\.(\d+)\.([A-Za-z_]+)$/.exec(issue.field ?? "");
    const fix = issue.fix;
    if (match && fix && (fix.kind === "set" || fix.kind === "clear")) {
      const index = Number(match[1]);
      const key = match[2];
      setShots((prev) => {
        if (index < 0 || index >= prev.length) return prev;
        const next = prev.slice();
        const shot: StoryboardShot = { ...next[index] };
        (shot as unknown as Record<string, unknown>)[key] =
          fix.kind === "set" ? fix.value : "";
        next[index] = shot;
        return next;
      });
    } else {
      setSpec((prev) => applyFix(prev, issue));
    }
    if (fix?.label) toast.info("已应用修复", fix.label);
  }, []);

  const save = useMutation({
    mutationFn: (payload: SavePayload) => api.saveStoryboard(payload),
    onMutate: () => {
      setSaving(true);
      setSaveError("");
    },
    onSuccess: (result, payload) => {
      setSaving(false);
      setSaveError("");
      setBoardId(result.storyboard.id);
      // Keep the ref in step immediately: `render()` awaits a save and then
      // needs the new id, before the state update has re-rendered.
      boardIdRef.current = result.storyboard.id;
      // Baseline what we *sent* for title/shots (the server sanitizes them, so
      // comparing against the returned copy would look like a fresh edit every
      // round-trip and re-save forever) but the *normalized* spec, because that
      // is what gets adopted locally. `dirty` is derived from this, so an edit
      // made while the request was in flight stays dirty as it should.
      setSavedSignature(saveSignature(payload.title, payload.shots, result.storyboard.spec));
      // Adopt the server's normalization, keeping any spec edit the user made
      // while the request was in flight (same helper the workbench uses). If
      // such an edit exists the derived `dirty` stays true and the debounce
      // writes it once more — that edit must not be lost.
      setSpec((current) => mergeServerFixes(payload.spec, result.storyboard.spec, current));
      void queryClient.invalidateQueries({ queryKey: ["storyboards"] });
      if (!payload.id) {
        // A save still in flight when the user navigates away must not rewrite
        // the URL of the page they moved to, nor toast over it.
        if (!mountedRef.current) return;
        // First save assigns the id; reflect it in the URL without remounting.
        window.history.replaceState(null, "", storyboardHash(result.storyboard.id));
        toast.success("故事板已保存", "现在可以在底部渲染整板");
      }
    },
    onError: (error) => {
      setSaving(false);
      const message = error instanceof ApiError ? error.message : String(error);
      // Keep the message in the bar: a transient toast is the only place a
      // failure used to appear, and it is easy to miss while typing.
      setSaveError(message);
      toast.error("保存失败", message);
    },
  });

  /**
   * Save, serialized. Two reasons this is a chain rather than a bare
   * `mutateAsync`:
   *
   * - the first write is what creates the id, so a second request fired before
   *   it lands must not carry `id: undefined` — it would create a *second*
   *   board. The id is therefore resolved from the ref when the queued request
   *   actually runs, not when it was enqueued;
   * - it keeps the autosave and an explicit 渲染整板 from writing twice.
   */
  const persist = (payload: SavePayload): Promise<void> => {
    const sig = saveSignature(payload.title, payload.shots, payload.spec);
    const run = saveQueue.current
      .then(() => save.mutateAsync({ ...payload, id: boardIdRef.current || undefined }))
      .then(() => undefined);
    lastQueuedRef.current = { sig, done: run };
    // A failed save must not wedge the queue for later attempts.
    saveQueue.current = run.catch(() => undefined);
    return run;
  };

  /** Latest `persist`, so the unmount cleanup never calls a stale closure. */
  const persistRef = useRef(persist);
  useEffect(() => {
    persistRef.current = persist;
  });

  // Debounced autosave. Re-runs only on real edits; `persist` and the mutation
  // object are deliberately left out of the deps — they change identity on every
  // render, which would reset the timer and starve the save.
  useEffect(() => {
    if (!loaded) return;
    if (saveSignature(title, shots, spec) === savedSignature) return;
    autosaveTimer.current = window.setTimeout(() => {
      autosaveTimer.current = null;
      void persist({ id: boardIdRef.current || undefined, title, shots, spec }).catch(() => undefined);
    }, AUTOSAVE_MS);
    return () => {
      if (autosaveTimer.current !== null) {
        window.clearTimeout(autosaveTimer.current);
        autosaveTimer.current = null;
      }
    };
  }, [title, shots, spec, loaded, savedSignature]);

  /**
   * Tracks whether this mount is on screen, and flushes a pending edit on
   * unmount.
   *
   * The autosave debounce is the only writer, so leaving the page (sidebar,
   * 返回工具页, 其他故事板, the render→queue jump) used to drop up to 800 ms of
   * typing. The autosave effect clears its own timer before this cleanup runs, so
   * the two cannot both write the same edit, and `saveQueue` still serializes
   * against a request that was already in flight; `flushedRef` makes the flush
   * idempotent and `lastQueuedRef` skips content the timer already queued.
   *
   * The write is deferred one macrotask because StrictMode mounts, unmounts and
   * immediately remounts effects: a synchronous flush would fire on that
   * simulated unmount, and the remount would then have to save a board nothing
   * asked it to. By the time the timeout runs, a remount has already set
   * `mountedRef` back to true and the flush is skipped.
   *
   * Restricted to the board this instance is editing: `App.tsx` keys
   * `StoryboardPage` by `route.id`, so navigating to a *different* board
   * unmounts this instance and mounts a fresh one rather than repointing
   * `boardIdRef`. This flush therefore only writes the board that was just on
   * screen (or creates a still-unsaved new board) — never the board the user
   * navigated to.
   */
  useEffect(() => {
    mountedRef.current = true;
    // Reset on (re)mount: StrictMode's simulated unmount sets this flag, and if
    // the remount did not clear it the *real* unmount later would never flush.
    flushedRef.current = false;
    return () => {
      mountedRef.current = false;
      const latest = latestRef.current;
      if (!latest.dirty || flushedRef.current) return;
      flushedRef.current = true;
      if (autosaveTimer.current !== null) {
        window.clearTimeout(autosaveTimer.current);
        autosaveTimer.current = null;
      }
      const sig = saveSignature(latest.title, latest.shots, latest.spec);
      const payload: SavePayload = {
        id: boardIdRef.current || undefined,
        title: latest.title,
        shots: latest.shots,
        spec: latest.spec,
      };
      window.setTimeout(() => {
        if (mountedRef.current) return;
        const previous = lastQueuedRef.current;
        if (previous && previous.sig === sig) {
          // The debounce already queued exactly this content. Only a failed write
          // needs the retry; a successful one must not be duplicated.
          void previous.done.then(
            () => undefined,
            () => {
              void persistRef.current(payload).catch(() => undefined);
            },
          );
          return;
        }
        void persistRef.current(payload).catch(() => undefined);
      }, 0);
    };
  }, []);

  // A real reload / window close must warn while there is unwritten work. F5 is
  // intercepted by App.tsx, but that does not cover close or Ctrl+R.
  useEffect(() => {
    if (!dirty && !saving) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      // Legacy field some browsers still require for the native prompt.
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty, saving]);

  const payloadNow = (): SavePayload => ({
    id: boardIdRef.current || undefined,
    title,
    shots,
    spec,
  });

  const saveNow = () => {
    if (saving) return;
    void persist(payloadNow()).catch(() => undefined);
  };

  const render = async () => {
    if (shots.length === 0) {
      toast.info("还没有镜头", "每个镜头写一段提示词，至少添加一个才能渲染整板。");
      return;
    }
    setRendering(true);
    try {
      // The render reads the board from disk, so a pending edit has to be
      // flushed first or the engine would render the previous version. A board
      // that was never saved has no id at all, so the same write is what creates
      // it — 渲染整板 used to just refuse with "先保存故事板".
      if (!boardIdRef.current || dirty) {
        try {
          await persist(payloadNow());
        } catch (error) {
          // A failed flush means the board on disk is stale (or missing).
          // Reporting this as 入队失败 (with a save message) sent the user
          // looking at the queue for a job that was never created.
          toast.error("保存失败，未加入队列", error instanceof ApiError ? error.message : String(error));
          return;
        }
      }
      if (!boardIdRef.current) {
        toast.error("保存失败，未加入队列", "故事板没有拿到 id");
        return;
      }
      const result = await api.submitStoryboard(boardIdRef.current);
      toast.success("已加入队列", `任务 ${result.job.id}`);
      onNavigate(`#/queue/${result.job.id}`);
    } catch (error) {
      toast.error("入队失败", error instanceof ApiError ? error.message : String(error));
    } finally {
      setRendering(false);
    }
  };

  const exportJson = async () => {
    if (exporting || shots.length === 0) return;
    // WebView2 does not surface an ``a.download`` click reliably, and revoking
    // the object URL on the next tick can cancel it outright. Use the native
    // save dialog and let the backend write the bare shots array instead.
    setExporting(true);
    try {
      const fallback =
        (title.trim() || boardId || "storyboard").replace(/[\\/:*?"<>|]+/g, "-") || "storyboard";
      const picked = await api.pick({
        kind: "save",
        title: "导出 storyboard.json",
        defaultName: `${fallback}.json`,
        filters: [{ label: "故事板 JSON", pattern: "*.json" }],
      });
      const path = picked.paths[0] ?? "";
      if (!path) return;
      const result = await api.exportStoryboard(path, shots);
      toast.success("已导出 storyboard.json", `${result.path} · ${bytes(result.sizeBytes)}`);
    } catch (error) {
      toast.error("导出失败", error instanceof ApiError ? error.message : String(error));
    } finally {
      setExporting(false);
    }
  };

  const importJson = async () => {
    let path = "";
    try {
      const picked = await api.pick({
        kind: "file",
        title: "导入 storyboard.json",
        filters: [{ label: "故事板 JSON", pattern: "*.json" }],
      });
      path = picked.paths[0] ?? "";
    } catch (error) {
      toast.error("无法打开选择框", error instanceof ApiError ? error.message : String(error));
      return;
    }
    if (!path) return;
    try {
      // The backend reads the picked `.json` and returns the sanitized shot
      // list (`storyboard_payload`), so both a bare array (`tela --shots`
      // format) and an exported board document with a `shots` array work here.
      const { shots: next } = await api.importStoryboard(path);
      // Truncate on receipt. `StoryboardStore.save` caps the list at
      // MAX_STORYBOARD_SHOTS, and the autosave baselines the signature on what
      // it sent: importing 150 shots and keeping all of them in the buffer made
      // the UI, the timeline and the totals disagree with the 100 on disk while
      // `dirty` stayed false, so nothing ever reconciled them.
      const accepted = next.slice(0, maxShots);
      setShots(accepted);
      const dropped = next.length - accepted.length;
      if (dropped > 0) {
        toast.warn("已导入镜头", `${accepted.length} 镜；故事板最多 ${maxShots} 镜，已丢弃超出的 ${dropped} 镜`);
      } else {
        toast.success("已导入镜头", `${accepted.length} 镜，稍后自动保存`);
      }
    } catch (error) {
      toast.error("导入失败", error instanceof ApiError ? error.message : String(error));
    }
  };

  if (initialId && boardQuery.isLoading) {
    return (
      <div className="page">
        <p className="muted row gap-1">
          <Spinner size={14} /> 正在读取故事板…
        </p>
      </div>
    );
  }

  if (initialId && boardQuery.isError) {
    return (
      <div className="page">
        <Card>
          <CardBody>
            <EmptyState
              icon={<FolderOpen size={24} />}
              title="故事板读取失败"
              description={boardQuery.error instanceof ApiError ? boardQuery.error.message : String(boardQuery.error)}
              actions={
                <>
                  <Button variant="secondary" onClick={() => void boardQuery.refetch()}>
                    重试
                  </Button>
                  <Button variant="ghost" onClick={() => onNavigate(STORYBOARD_HOME_HASH)}>
                    返回故事板
                  </Button>
                </>
              }
            />
          </CardBody>
        </Card>
      </div>
    );
  }

  return (
    <div className="page storyboard-page">
      <Card>
        <CardBody>
          <div className="workbench-head">
            <span className="row gap-2">
              <IconButton label="返回故事板" onClick={() => onNavigate(STORYBOARD_HOME_HASH)}>
                <ArrowLeft size={15} />
              </IconButton>
              <Input
                className="storyboard-title"
                value={title}
                onChange={(event) => setTitle(event.target.value)}
                aria-label="故事板标题"
                placeholder={DEFAULT_TITLE}
              />
              <Badge tone="accent">故事板</Badge>
            </span>
            <span className="row gap-1 wrap">
              <Button variant="ghost" size="sm" icon={<Upload size={13} />} onClick={() => void importJson()}>
                导入
              </Button>
              <Button
                variant="ghost"
                size="sm"
                icon={<Download size={13} />}
                onClick={() => void exportJson()}
                disabled={shots.length === 0 || exporting}
                loading={exporting}
              >
                导出 storyboard.json
              </Button>
              {dirty && (
                <Button variant="secondary" size="sm" icon={<Save size={13} />} onClick={saveNow} loading={saving}>
                  保存
                </Button>
              )}
            </span>
          </div>

          <Timeline shots={shots} globalFrames={globalFrames} />

          <p className="muted small">
            当前引擎（{engineLabel}）下每个镜头<strong>默认独立生成</strong>
            {supportsChain ? "；可在镜头卡片勾选「与上一镜衔接」，用上一镜末帧作为本镜首帧" : "，不做首尾帧串接"}；没有写自己时长的镜头使用全局{" "}
            <code className="mono">{globalFrames}</code> 帧，底部总帧是按镜头求和后的估算，不是引擎自报的总量。右侧的
            <strong>全局参考</strong>是可选的，添加后会作为 <code className="mono">--ref</code> 附加到整板命令，每个镜头共用同一组参考。导出的{" "}
            <code className="mono">storyboard.json</code> 是裸镜头数组，可直接用于{" "}
            <code className="mono">tela render --shots @storyboard.json</code>；导入既接受这种数组，也接受带{" "}
            <code className="mono">shots</code> 数组的导出文档。
          </p>

          {showShotsCodepageNote && (
            <p className="muted small">
              已知引擎缺陷：tela 0.5.18 在 <code className="mono">--shots</code> 下读取中文镜头提示词时，可能报
              Win32 1113 编码错误，而同一段文字在工作台（<code className="mono">#/generate</code>）里用{" "}
              <code className="mono">--prompt</code> 传是正常的。遇到时升级引擎，或把这块故事板拆成单镜、在工作台
              逐镜渲染；调整措辞重试也可能通过。
            </p>
          )}

          {preflightQuery.isError && (
            // Without this a failed preflight just leaves the footer with no
            // counts, and the render button silently looks available.
            <p className="warn-text small row gap-1" role="status">
              <AlertTriangle size={12} />
              <span>
                无法预检：{preflightQuery.error instanceof ApiError ? preflightQuery.error.message : String(preflightQuery.error)}
                。仍可渲染，问题会在入队时由后端报出。
              </span>
            </p>
          )}
        </CardBody>
      </Card>

      <div className="storyboard-body">
        <Card className="storyboard-main">
          <CardBody>
            <ShotList
              shots={shots}
              globalFrames={globalFrames}
              onChange={setShots}
              maxShots={maxShots}
              supportsChain={supportsChain}
            />
            {/* Blocking issues used to be a bare count in the footer: no text, no
                rule code and no route to the field that caused them. Kept absent
                (not just collapsed) when nothing is wrong, so an empty board is
                not noisy. */}
            {issues.length > 0 && (
              <div className="form-block storyboard-issues">
                <div className="form-block-head">
                  <h4>校验结果</h4>
                  <span className="muted small">
                    {issueCounts.block} 阻断 · {issueCounts.warn} 警告 · {issueCounts.info} 提示
                  </span>
                </div>
                <IssueList issues={issues} onFix={fixIssue} onNavigate={onNavigate} />
              </div>
            )}
          </CardBody>
        </Card>

        <Card className="storyboard-side">
          <CardBody>
            <ModelCard
              spec={spec}
              onChange={setSpec}
              onNavigate={onNavigate}
              supportsUnpruned={
                !engineVersion || compareVersion(engineVersion, "0.5.21") >= 0
              }
            />

            {/* Optional, board-wide references. The engine takes --ref next to
                --shots, so one set of pictures/videos applies to every shot;
                they are not copied into the shots JSON. */}
            <AssetSlots
              variant="block"
              title="全局参考（可选）"
              modeLabel="全板共用"
              inputs={["refs"]}
              spec={spec}
              onChange={setSpec}
              getLatestSpec={() => latestRef.current.spec}
              pickTitle="添加全局参考"
              emptyHint="可选：全板共用的人物 / 道具 / 场景参考。添加后每个镜头都会带上同一组 --ref。"
              note="图片顺序即 <Picture 1..N>（视频用 <Video 1..K>、音频用 <Audio 1..N>）；这些参考会作为全局 --ref 追加到整板渲染。"
              promptRefs={supportsPromptRefs}
            />

            <RenderCard spec={spec} onChange={setSpec} />

            <AudioCard spec={spec} onChange={setSpec} />

            <div className="form-block">
              <div className="form-block-head">
                <h4>全局帧数</h4>
                <span className="muted small">
                  {isFrameGridValid(globalFrames) ? "17k+5 网格上" : "不在 17k+5 网格上"}
                </span>
              </div>
              <label className="field">
                <span className="field-label">没写自己时长的镜头用多少帧</span>
                <Input
                  type="number"
                  min={1}
                  value={globalFrames}
                  onChange={(event) => {
                    const value = Number(event.target.value);
                    const next = Number.isFinite(value) && value > 0 ? Math.round(value) : 1;
                    setSpec((prev) => ({ ...prev, output: { ...prev.output, frames: next } }));
                  }}
                  aria-label="全局帧数"
                />
                <span className="field-hint">
                  引擎在 <code className="mono">--shots</code> 下<strong>不按镜头求和</strong>：这个值只是「没写自己时长的镜头」的默认帧数（
                  {formatFrames(globalFrames)}），时间轴与底部的总帧数是按镜头求和得到的估算。
                </span>
              </label>
            </div>

            <div className="form-block">
              <div className="form-block-head">
                <h4>其他故事板</h4>
                <span className="muted small">{boardsQuery.data?.length ?? 0}</span>
              </div>
              {boardsQuery.isLoading && (
                <p className="muted row gap-1 small">
                  <Spinner size={12} /> 正在读取…
                </p>
              )}
              {boardsQuery.isSuccess && (boardsQuery.data ?? []).length === 0 && (
                <p className="muted small">还没有其他故事板。</p>
              )}
              {(boardsQuery.data ?? []).length > 0 && (
                <ul className="checklist">
                  {(boardsQuery.data ?? []).map((item) => (
                    <li key={item.id} className={item.id === boardId ? "checklist-item is-done" : "checklist-item"}>
                      <button
                        type="button"
                        className="link-btn"
                        onClick={() => onNavigate(storyboardHash(item.id))}
                        aria-current={item.id === boardId ? "page" : undefined}
                      >
                        {item.title || item.id}
                      </button>
                      <span className="spacer" />
                      <span className="muted small">{item.shotCount} 镜</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </CardBody>
        </Card>
      </div>

      <StoryboardBar
        preflight={preflight}
        loading={preflightStale || preflightQuery.isLoading}
        saving={saving}
        dirty={dirty}
        saveError={saveError}
        shotCount={shots.length}
        onRender={() => void render()}
        rendering={rendering}
        onOpenQueue={() => onNavigate("#/queue")}
      />
    </div>
  );
}
