import clsx from "clsx";
import {
  ArrowDown,
  ArrowUp,
  AtSign,
  FileAudio,
  Film,
  ImageIcon,
  ImagePlus,
  LibraryBig,
  Plus,
  Trash2,
  TriangleAlert,
  UploadCloud,
  X,
} from "lucide-react";
import { useCallback, useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { api, ApiError } from "../../lib/api";
import type { AssetProbe, LibraryItem, Spec } from "../../lib/types";
import { countPictureRefs } from "../../lib/spec";
import { fullFrameLabel, fullLabel, refKindClass, refLabel } from "../../lib/assetRefs";
import { useDropZone, useDropState } from "../../lib/nativeDrop";
import {
  insertIntoActivePrompt,
  useActivePromptLabel,
  usePromptTargetsAvailable,
} from "../../lib/promptInsertion";
import { bytes } from "../../lib/format";
import { toast } from "../../stores/toasts";
import { useWorkbench } from "../../stores/workbench";
import { Button, IconButton, Input, Tooltip } from "../ui";
import { LibraryPickerDialog } from "../library/LibraryPickerDialog";

const IMAGE_FILTERS = [{ label: "图片", pattern: "*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.tif;*.tiff" }];
const VIDEO_FILTERS = [{ label: "视频", pattern: "*.mp4;*.mov;*.mkv;*.webm;*.avi;*.m4v" }];
const AUDIO_FILTERS = [{ label: "音频", pattern: "*.wav;*.mp3;*.flac;*.m4a;*.aac;*.ogg;*.opus" }];
/**
 * Default filter for the material slot: every supported kind at once.
 *
 * The common dialog lists the filters in a dropdown in its bottom-right corner,
 * so switching to a specific kind is one click away — but it must not *start*
 * on "图片", which hid every video and audio file the user meant to add. The
 * combined entry comes first because the dialog opens on filter #1.
 */
const ANY_MEDIA = [
  {
    label: "全部素材",
    pattern: [IMAGE_FILTERS, VIDEO_FILTERS, AUDIO_FILTERS].map((group) => group[0].pattern).join(";"),
  },
  ...IMAGE_FILTERS,
  ...VIDEO_FILTERS,
  ...AUDIO_FILTERS,
];

/**
 * What each mode expects in its slots, shown only when the slots are empty.
 * Prompt-only modes (`inputs: []`) are absent on purpose: their card is not
 * rendered at all, so a hint there would never appear.
 */
const MODE_EMPTY_HINT: Record<string, string> = {
  "ref2va-swap": "放入 guide 视频与被替换人物的参考图；动作与音频取自视频。",
  "ref2va-multi": "人物、道具、场景各一张，顺序即 <Picture N> 的编号顺序。",
  i2v: "只需要一张首帧图；尾帧留空即自由生成。",
  "fl2va-keyframes": "首帧与尾帧都要给；中间过程由引擎插值。",
  "viggle-remake": "放入源视频与 sheet / RefMod，重制时保留动作节奏。",
  "long-video": "参考图可选；长视频的分镜靠提示词按窗口分段。",
  "image-16mp": "参考图可选；高分辨率静图渲染更久、更容易 OOM。",
  "image-4-8mp": "参考图可选；适合快速迭代构图。",
  ideogram: "0 张参考图 = 文生图；1–3 张 = 编辑。多图融合建议关闭 snapback。",
};

type DropTarget =
  | { kind: "refs" }
  | { kind: "frame"; which: "firstFrame" | "lastFrame" }
  | { kind: "frames" };

export function AssetSlots({
  spec,
  onChange,
  inputs = null,
  modeLabel = "",
  disabled = false,
  getLatestSpec,
  variant = "card",
  title = "素材槽",
  pickTitle,
  emptyHint,
  note,
  frames = ["firstFrame", "lastFrame"],
  promptRefs = false,
  layout = "rows",
  defaultSizeExpr = "",
  showPromptOnly = true,
  showSizeInput = true,
}: {
  spec: Spec;
  onChange: (spec: Spec) => void;
  /**
   * Slots the current mode consumes (`refs` / `frames`), from the mode metadata.
   * `null` means the metadata has not loaded yet - show everything rather than
   * flashing an empty card and then re-filling it.
   */
  inputs?: string[] | null;
  modeLabel?: string;
  disabled?: boolean;
  /**
   * A fresh read of the spec while the native file dialog is open. The
   * workbench keeps its spec in a Zustand store; the storyboard editor passes
   * its own ref so adding material cannot overwrite edits made in the meantime
   * (or write the wrong page's spec).
   */
  getLatestSpec?: () => Spec | undefined;
  /**
   * `card` is the workbench's standalone 素材槽; `block` is a `form-block`
   * section for the storyboard side column, without the outer card chrome.
   */
  variant?: "card" | "block";
  title?: string;
  pickTitle?: string;
  /** Replaces the mode-derived empty-state line (e.g. optional global refs). */
  emptyHint?: ReactNode;
  /** Extra explanatory line under the slot list. */
  note?: ReactNode;
  /**
   * Which keyframe slots to show. The prompt assistant's I2VA / L2VA targets
   * only accept one of them; the workbench keeps the default (both).
   */
  frames?: ("firstFrame" | "lastFrame")[];
  /** tela 0.5.20+: show the per-ref `:prompt` (prompt-encoder only) toggle. */
  promptRefs?: boolean;
  /**
   * `rows` is the workbench's compact list. `cards` is the 极简生成 layout:
   * horizontal 3:2 cards without the prompt-only checkbox or size modifier.
   */
  layout?: "rows" | "cards";
  /** Size modifier written to newly added image refs (e.g. `"max"`). */
  defaultSizeExpr?: string;
  /** Force-hide the per-ref prompt-only toggle (cards mode always hides it). */
  showPromptOnly?: boolean;
  /** Force-hide the per-ref size modifier input (cards mode always hides it). */
  showSizeInput?: boolean;
}) {
  const [probes, setProbes] = useState<Record<string, AssetProbe>>({});
  const [busy, setBusy] = useState(false);
  const [libraryOpen, setLibraryOpen] = useState(false);
  const [insertedKey, setInsertedKey] = useState<string | null>(null);
  const busyRef = useRef(false);
  const mountedRef = useRef(true);
  const insertedTimer = useRef<number | undefined>(undefined);
  const uid = useId().replace(/:/g, "");
  const refsZone = `${uid}:refs`;
  const firstZone = `${uid}:frame:first`;
  const lastZone = `${uid}:frame:last`;
  const framesZone = `${uid}:frames`;
  const dropState = useDropState();
  const canInsert = usePromptTargetsAvailable();
  const activePromptLabel = useActivePromptLabel();
  const getLatest =
    getLatestSpec ?? (() => useWorkbench.getState().spec ?? undefined);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (insertedTimer.current !== undefined) window.clearTimeout(insertedTimer.current);
    };
  }, []);

  const refs = spec.refs ?? [];
  const cards = layout === "cards";
  const promptOnlyVisible = showPromptOnly && !cards;
  const sizeInputVisible = showSizeInput && !cards;
  const showRefs = inputs === null || inputs.includes("refs");
  const showFirst = (inputs === null || inputs.includes("frames")) && frames.includes("firstFrame");
  const showLast = (inputs === null || inputs.includes("frames")) && frames.includes("lastFrame");
  const showFrames = showFirst || showLast;
  // Engine labels: images are <Picture N>, videos <Video K>, audio <Audio N>.
  // Keep the slot badges and the reference-range warning on the same numbering.
  const pictureCount = refs.filter((ref) => ref.kind === "image").length;
  const videoCount = refs.filter((ref) => ref.kind === "video").length;
  const visualCount = pictureCount + videoCount;
  const referenced = countPictureRefs(spec.prompt?.text ?? "");
  // Values survive a mode switch (the picker promises that), so a mode can hold
  // material it no longer displays. build_args still emits those flags, so warn
  // instead of letting them travel invisibly.
  const hiddenRefs = !showRefs ? refs.length : 0;
  const hiddenFrames =
    (showFirst || !spec.firstFrame ? 0 : 1) + (showLast || !spec.lastFrame ? 0 : 1);

  // Probe every path we do not have a result for yet (survives draft reloads).
  // Depend on a stable string key instead of `probes` itself: including the
  // state we write here made the effect re-run on its own results.
  const probeKey = useMemo(
    () =>
      JSON.stringify(
        refs
          .map((ref) => ref.path)
          .concat([spec.firstFrame, spec.lastFrame].filter(Boolean))
          .filter((path) => path && !probes[path]),
      ),
    [probes, refs, spec.firstFrame, spec.lastFrame],
  );

  useEffect(() => {
    let missing: string[] = [];
    try {
      missing = JSON.parse(probeKey) as string[];
    } catch {
      missing = [];
    }
    if (missing.length === 0) return;
    let cancelled = false;
    api
      .probeAssets(missing)
      .then((result) => {
        if (cancelled) return;
        setProbes((current) => {
          const next = { ...current };
          for (const asset of result.assets) next[asset.path] = asset;
          return next;
        });
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [probeKey]);

  const insertPaths = useCallback(
    async (paths: string[], target: DropTarget): Promise<boolean> => {
      if (disabled) {
        toast.info("当前状态下不能修改素材");
        return false;
      }
      if (busyRef.current) {
        toast.info("正在读取上一批素材，请稍候");
        return false;
      }
      const unique: string[] = [];
      const seen = new Set<string>();
      for (const raw of paths) {
        const path = String(raw ?? "").trim();
        const key = path.toLowerCase();
        if (!path || seen.has(key)) continue;
        seen.add(key);
        unique.push(path);
        if (unique.length >= 64) break;
      }
      if (paths.length > 64) {
        toast.info("一次最多添加 64 个素材", `已忽略 ${paths.length - 64} 个。`);
      }
      if (unique.length === 0) return false;

      busyRef.current = true;
      setBusy(true);
      try {
        const probed = await api.probeAssets(unique);
        if (!mountedRef.current) return false;
        setProbes((current) => {
          const next = { ...current };
          for (const asset of probed.assets) next[asset.path] = asset;
          return next;
        });

        if (target.kind === "refs") {
          const latest = getLatest() ?? spec;
          const nextRefs = [...(latest.refs ?? [])];
          const existing = new Set(nextRefs.map((ref) => ref.path.toLowerCase()));
          let duplicates = 0;
          let invalid = 0;
          let overflow = 0;
          let added = 0;
          for (const asset of probed.assets) {
            if (!asset.exists || !asset.kind) {
              invalid += 1;
              continue;
            }
            if (existing.has(asset.path.toLowerCase())) {
              duplicates += 1;
              continue;
            }
            if (spec.mode === "ideogram" && asset.kind !== "image") {
              invalid += 1;
              continue;
            }
            if (spec.mode === "ideogram" && nextRefs.length >= 3) {
              overflow += 1;
              continue;
            }
            existing.add(asset.path.toLowerCase());
            const ref: Spec["refs"][number] = {
              id: `r${nextRefs.length + 1}`,
              kind: asset.kind,
              path: asset.path,
            };
            if (defaultSizeExpr && asset.kind === "image") ref.sizeExpr = defaultSizeExpr;
            nextRefs.push(ref);
            added += 1;
          }
          if (added === 0) {
            if (duplicates > 0) {
              toast.info("没有新增素材", `已跳过 ${duplicates} 个已在素材槽中的文件。`);
            } else if (overflow > 0) {
              toast.warn("参考图已达上限", "Ideogram 最多 3 张参考图。");
            } else if (invalid > 0 && spec.mode === "ideogram") {
              toast.warn("Ideogram 参考图只接受图片", "请选择 0–3 张图片作为参考。");
            } else {
              toast.warn("没有可添加的素材", "拖入的文件不是图片、视频或音频。");
            }
            return false;
          }
          onChange({
            ...latest,
            refs: nextRefs.map((ref, index) => ({ ...ref, id: `r${index + 1}` })),
          });
          if (duplicates > 0) {
            toast.info(`已跳过 ${duplicates} 个已在素材槽中的文件`);
          }
          if (invalid > 0) {
            toast.warn(`已跳过 ${invalid} 个不支持的文件`);
          }
          if (overflow > 0) {
            toast.warn(`Ideogram 最多 3 张参考图，已跳过 ${overflow} 张`);
          }
          return true;
        }

        const images = probed.assets.filter(
          (asset) => asset.exists && asset.kind === "image",
        );
        if (images.length === 0) {
          toast.warn("首尾帧只接受图片", "请拖入 PNG / JPEG / WebP 等图片文件。");
          return false;
        }
        const latest = getLatest() ?? spec;
        let firstFrame = latest.firstFrame;
        let lastFrame = latest.lastFrame;
        if (target.kind === "frame") {
          if (target.which === "firstFrame") firstFrame = images[0].path;
          else lastFrame = images[0].path;
          if (images.length > 1) {
            toast.info("首尾帧只使用一张图片", `已忽略 ${images.length - 1} 张。`);
          }
        } else {
          const emptySlots: ("firstFrame" | "lastFrame")[] = [];
          if (showFirst && !firstFrame) emptySlots.push("firstFrame");
          if (showLast && !lastFrame) emptySlots.push("lastFrame");
          if (emptySlots.length === 0) {
            toast.info("首帧和尾帧都已填写", "请拖到具体的首帧 / 尾帧卡片上替换。");
            return false;
          }
          const used = Math.min(emptySlots.length, images.length);
          for (let index = 0; index < used; index += 1) {
            if (emptySlots[index] === "firstFrame") firstFrame = images[index].path;
            else lastFrame = images[index].path;
          }
          if (images.length > used) {
            toast.info(`已添加 ${used} 张`, `已忽略 ${images.length - used} 张。`);
          }
        }
        onChange({ ...latest, firstFrame, lastFrame });
        return true;
      } catch (error) {
        toast.error("无法添加素材", error instanceof ApiError ? error.message : String(error));
        return false;
      } finally {
        busyRef.current = false;
        setBusy(false);
      }
    },
    [defaultSizeExpr, disabled, getLatest, onChange, showFirst, showLast, spec],
  );

  const pick = useCallback(
    async (kind: "media" | "image") => {
      try {
        const result = await api.pick({
          kind: "file",
          title: pickTitle ?? (kind === "media" ? "添加参考素材" : "选择图片"),
          filters: kind === "media" ? ANY_MEDIA : IMAGE_FILTERS,
        });
        if (result.paths.length === 0) return;
        await insertPaths(result.paths, { kind: "refs" });
      } catch (error) {
        toast.error("无法添加素材", error instanceof ApiError ? error.message : String(error));
      }
    },
    [insertPaths, pickTitle],
  );

  const addFromLibrary = useCallback(
    (items: LibraryItem[]) => {
      const latest = getLatest() ?? spec;
      const existing = new Set(latest.refs.map((ref) => ref.path.toLowerCase()));
      const additions: { item: LibraryItem; kind: "image" | "video" | "audio" }[] = [];
      let invalid = 0;
      let overflow = 0;
      for (const item of items) {
        if (item.kind !== "image" && item.kind !== "video" && item.kind !== "audio") continue;
        if (!item.exists || existing.has(item.path.toLowerCase())) continue;
        if (spec.mode === "ideogram" && item.kind !== "image") {
          invalid += 1;
          continue;
        }
        if (spec.mode === "ideogram" && latest.refs.length + additions.length >= 3) {
          overflow += 1;
          continue;
        }
        existing.add(item.path.toLowerCase());
        additions.push({ item, kind: item.kind });
      }
      if (additions.length === 0) {
        if (overflow > 0) {
          toast.warn("参考图已达上限", "Ideogram 最多 3 张参考图。");
        } else if (invalid > 0 && spec.mode === "ideogram") {
          toast.warn("Ideogram 参考图只接受图片", "请选择 0–3 张图片作为参考。");
        } else {
          toast.info("没有可添加的作品", "已选作品可能已在素材槽里，或文件已被移动 / 删除。");
        }
        return;
      }
      // Seed the probe cache from the library row so the new rows show
      // dimensions immediately instead of flashing 读取中….
      setProbes((current) => {
        const next = { ...current };
        for (const { item, kind } of additions) {
          next[item.path] = {
            path: item.path,
            exists: item.exists,
            kind,
            name: item.name,
            sizeBytes: item.sizeBytes,
            width: item.width,
            height: item.height,
            durationS: item.durationS,
            error: "",
          };
        }
        return next;
      });
      const nextRefs = [...latest.refs];
      for (const { item, kind } of additions) {
        const ref: Spec["refs"][number] = { id: `r${nextRefs.length + 1}`, kind, path: item.path };
        if (defaultSizeExpr && kind === "image") ref.sizeExpr = defaultSizeExpr;
        nextRefs.push(ref);
      }
      onChange({ ...latest, refs: nextRefs.map((ref, index) => ({ ...ref, id: `r${index + 1}` })) });
      toast.success(`已从作品库添加 ${additions.length} 项素材`, "顺序即参考编号顺序");
      if (invalid > 0) {
        toast.warn(`已跳过 ${invalid} 个非图片素材`);
      }
      if (overflow > 0) {
        toast.warn(`Ideogram 最多 3 张参考图，已跳过 ${overflow} 张`);
      }
    },
    [defaultSizeExpr, getLatest, onChange, spec],
  );

  const pickFrame = useCallback(
    async (which: "firstFrame" | "lastFrame") => {
      try {
        const result = await api.pick({
          kind: "file",
          title: which === "firstFrame" ? "选择首帧" : "选择尾帧",
          filters: IMAGE_FILTERS,
        });
        if (result.paths.length === 0) return;
        await insertPaths([result.paths[0]], { kind: "frame", which });
      } catch (error) {
        toast.error("无法选择首尾帧", error instanceof ApiError ? error.message : String(error));
      }
    },
    [insertPaths],
  );

  useDropZone(refsZone, (paths) => insertPaths(paths, { kind: "refs" }));
  useDropZone(firstZone, (paths) =>
    insertPaths(paths, { kind: "frame", which: "firstFrame" }),
  );
  useDropZone(lastZone, (paths) =>
    insertPaths(paths, { kind: "frame", which: "lastFrame" }),
  );
  useDropZone(framesZone, (paths) => insertPaths(paths, { kind: "frames" }));

  const flashInserted = (key: string) => {
    setInsertedKey(key);
    if (insertedTimer.current !== undefined) window.clearTimeout(insertedTimer.current);
    insertedTimer.current = window.setTimeout(() => setInsertedKey(null), 600);
  };

  const insertLabel = (label: string, key: string) => {
    if (!insertIntoActivePrompt(label)) {
      toast.info("先点击提示词输入框", "把光标放到要插入的位置，再点击素材。");
      return;
    }
    flashInserted(key);
  };

  const tryRowInsert = (
    event: React.MouseEvent<HTMLElement>,
    label: string,
    key: string,
  ) => {
    if (!canInsert) return;
    if (event.button !== 0 || event.detail > 1) return;
    const target = event.target;
    if (target instanceof Element && target.closest("button, input, label, a, select, textarea")) return;
    if (window.getSelection()?.toString()) return;
    insertLabel(label, key);
  };

  const removeRef = (index: number) => {
    const latest = getLatest() ?? spec;
    const next = latest.refs.filter((_, position) => position !== index);
    onChange({ ...latest, refs: next.map((ref, position) => ({ ...ref, id: `r${position + 1}` })) });
  };

  const move = (index: number, delta: number) => {
    const target = index + delta;
    const latest = getLatest() ?? spec;
    if (target < 0 || target >= latest.refs.length) return;
    const next = [...latest.refs];
    [next[index], next[target]] = [next[target], next[index]];
    onChange({ ...latest, refs: next.map((ref, position) => ({ ...ref, id: `r${position + 1}` })) });
  };

  const setSizeExpr = (index: number, value: string) => {
    const latest = getLatest() ?? spec;
    const next = latest.refs.map((ref, position) =>
      position === index ? { ...ref, sizeExpr: value.trim() || undefined } : ref,
    );
    onChange({ ...latest, refs: next });
  };

  const setPromptOnly = (index: number, value: boolean) => {
    const latest = getLatest() ?? spec;
    const next = latest.refs.map((ref, position) => {
      if (position !== index) return ref;
      if (!value) {
        const copy = { ...ref };
        delete copy.promptOnly;
        return copy;
      }
      return { ...ref, promptOnly: true };
    });
    onChange({ ...latest, refs: next });
  };

  const clearFrame = (which: "firstFrame" | "lastFrame") => {
    const latest = getLatest() ?? spec;
    onChange({ ...latest, [which]: "" });
  };

  const renderThumb = (path: string, kind: "image" | "video" | "audio") => {
    const probe = probes[path];
    if (kind === "image" && probe?.exists) {
      return <img className="asset-thumb" src={api.mediaUrl(path)} alt="" loading="lazy" />;
    }
    return (
      <span className={clsx("asset-thumb is-icon", kind === "audio" && "is-audio")}>
        {kind === "video" ? <Film size={18} /> : kind === "audio" ? <FileAudio size={18} /> : <ImageIcon size={18} />}
      </span>
    );
  };

  const slotLabelFor = (index: number) => refLabel(refs, index);

  const renderMeta = (path: string) => {
    const probe = probes[path];
    return (
      <>
        {probe ? (
          <>
            {probe.width && probe.height ? <span>{probe.width}×{probe.height}</span> : null}
            {probe.sizeBytes > 0 ? <span>{bytes(probe.sizeBytes)}</span> : null}
            {probe.durationS ? <span>{probe.durationS.toFixed(1)}s</span> : null}
            {probe.error ? (
              <Tooltip content={probe.error}>
                <span className="warn-text row gap-1">
                  <TriangleAlert size={11} /> {probe.error}
                </span>
              </Tooltip>
            ) : null}
          </>
        ) : (
          <span className="muted">读取中…</span>
        )}
      </>
    );
  };

  // Prompt-only modes (t2v / pi-H3 / long video / storyboard / quantize) have
  // nothing to pick, so the whole card goes away instead of showing an empty
  // shell. If material is left over from another mode, keep the card so the
  // notice below can offer to clear it.
  if (!showRefs && !showFirst && !showLast && hiddenRefs === 0 && hiddenFrames === 0) return null;

  const subtitle = !showRefs
    ? "首帧 / 尾帧作为关键帧约束"
    : !showFrames
      ? "顺序即 <Picture 1..N> / <Video 1> / <Audio 1>"
      : "参考素材，或首帧 / 尾帧关键帧";

  const refLabels = refs.map((_, index) => fullLabel(refs, index));
  const firstFrameLabel = fullFrameLabel(spec, "firstFrame");
  const lastFrameLabel = fullFrameLabel(spec, "lastFrame");
  const refsDropActive = dropState.activeZone === refsZone;
  const firstDropActive = dropState.activeZone === firstZone;
  const lastDropActive = dropState.activeZone === lastZone;
  const framesDropActive = dropState.activeZone === framesZone;
  const dropCount = dropState.fileCount;
  const insertHint = (label: string) =>
    activePromptLabel
      ? `点击插入 ${label} 到「${activePromptLabel}」`
      : canInsert
        ? `点击插入 ${label} 到提示词`
        : undefined;

  const content = (
    <>
      <div className="row gap-2 wrap">
        {showRefs && (
          <>
            <Button variant="secondary" size="sm" icon={<Plus size={14} />} loading={busy} onClick={() => void pick("media")} disabled={disabled}>
              添加素材
            </Button>
            {/* Same source as 添加素材, but the files are picked from the
                works that already exist in the library (including the ones
                rendered this session). */}
            <Button
              variant="secondary"
              size="sm"
              icon={<LibraryBig size={14} />}
              onClick={() => setLibraryOpen(true)}
              disabled={disabled || busy}
            >
              从作品库选
            </Button>
          </>
        )}
        {showFrames && (
          <>
            {showFirst && (
              <Button variant="ghost" size="sm" icon={<ImageIcon size={14} />} onClick={() => void pickFrame("firstFrame")} disabled={disabled || busy}>
                首帧
              </Button>
            )}
            {showLast && (
              <Button variant="ghost" size="sm" icon={<ImageIcon size={14} />} onClick={() => void pickFrame("lastFrame")} disabled={disabled || busy}>
                尾帧
              </Button>
            )}
          </>
        )}
        <span className="spacer" />
        {showRefs && (
          <span className="muted small">
            图片 {pictureCount} · 视频 {videoCount} · 提示词引用 {referenced.length > 0 ? referenced.join(", ") : "—"}
          </span>
        )}
      </div>

      {(hiddenRefs > 0 || hiddenFrames > 0) && (
        <div className="asset-empty">
          <TriangleAlert size={16} />
          <span>
            {modeLabel || "当前模式"}不使用素材槽，已保留的
            {hiddenRefs > 0 ? ` ${hiddenRefs} 项参考素材` : ""}
            {hiddenRefs > 0 && hiddenFrames > 0 ? "、" : ""}
            {hiddenFrames > 0 ? ` ${hiddenFrames} 个首尾帧` : ""}
            仍会随命令提交。切回原模式可继续使用，或在此清空。
          </span>
          <Button
            variant="ghost"
            size="sm"
            icon={<Trash2 size={13} />}
            disabled={disabled}
            onClick={() => {
              const latest = getLatest() ?? spec;
              onChange({ ...latest, refs: [], firstFrame: "", lastFrame: "" });
            }}
          >
            清空
          </Button>
        </div>
      )}

      {showFrames && (
        <div
          className={clsx("frame-row", cards && "is-cards", framesDropActive && "is-drop-active")}
          data-drop-zone={framesZone}
        >
          {(["firstFrame", "lastFrame"] as const).map((which) => {
            const visible = which === "firstFrame" ? showFirst : showLast;
            if (!visible) return null;
            const active = which === "firstFrame" ? firstDropActive : lastDropActive;
            const label = which === "firstFrame" ? firstFrameLabel : lastFrameLabel;
            const key = `frame:${which}`;
            if (spec[which]) {
              return (
                <div
                  key={which}
                  className={clsx(
                    "frame-chip",
                    active && "is-drop-active",
                    insertedKey === key && "is-inserted",
                    canInsert && label && "is-insertable",
                  )}
                  data-drop-zone={which === "firstFrame" ? firstZone : lastZone}
                  title={label ? insertHint(label) : undefined}
                  onClick={
                    canInsert && label
                      ? (event) => tryRowInsert(event, label, key)
                      : undefined
                  }
                >
                  {renderThumb(spec[which], "image")}
                  <span className="frame-chip-text">
                    <span className="frame-chip-label">{which === "firstFrame" ? "首帧" : "尾帧"}</span>
                    <span className="truncate small mono">{spec[which].split(/[\\/]/).pop()}</span>
                  </span>
                  {canInsert && label && (
                    <IconButton
                      className="asset-insert-btn"
                      label={`插入 ${label} 到提示词`}
                      onClick={(event) => {
                        event.stopPropagation();
                        if (event.detail > 1) return;
                        insertLabel(label, key);
                      }}
                    >
                      <AtSign size={13} />
                    </IconButton>
                  )}
                  <IconButton label={`移除${which === "firstFrame" ? "首帧" : "尾帧"}`} onClick={() => clearFrame(which)}>
                    <X size={13} />
                  </IconButton>
                </div>
              );
            }
            return (
              <button
                key={which}
                type="button"
                className={clsx("frame-drop-card", cards && "is-cards", active && "is-drop-active")}
                data-drop-zone={which === "firstFrame" ? firstZone : lastZone}
                onClick={() => void pickFrame(which)}
                disabled={disabled || busy}
              >
                <ImagePlus size={18} />
                <span className="frame-drop-title">{which === "firstFrame" ? "首帧" : "尾帧"}</span>
                <span className="muted small">拖入图片或点击选择</span>
              </button>
            );
          })}
        </div>
      )}

      {showFrames && framesDropActive && (
        <div className="asset-drop-hint" data-drop-zone={framesZone}>
          <UploadCloud size={16} />
          <span>松开以按「首帧 → 尾帧」顺序填充</span>
        </div>
      )}

      {showRefs && (
        refs.length === 0 ? (
          <div
            className={clsx("asset-empty", refsDropActive && "is-drop-active")}
            data-drop-zone={refsZone}
          >
            <ImageIcon size={16} />
            <span>
              {emptyHint ??
                (inputs?.includes("frames")
                  ? "还没有参考素材。也可以只填首帧 / 尾帧。"
                  : "把图片 / 视频 / 音频拖到这里，或点击「添加素材」。")}
            </span>
            {/* Mode-specific guidance lives inside the empty state, not next
                to the filled list: it explains what to drop in, so it is
                noise once there is something to look at. */}
            {!emptyHint && MODE_EMPTY_HINT[spec.mode] && (
              <span className="muted small">{MODE_EMPTY_HINT[spec.mode]}</span>
            )}
          </div>
        ) : cards ? (
          <ul
            className={clsx("asset-card-grid", refsDropActive && "is-drop-active")}
            data-drop-zone={refsZone}
          >
            {refs.map((ref, index) => (
              <li
                key={`${ref.path}-${index}`}
                className={clsx(
                  "asset-card",
                  canInsert && "is-insertable",
                  insertedKey === `ref:${index}` && "is-inserted",
                )}
                data-field={`refs.${index}`}
                title={insertHint(refLabels[index])}
                onClick={
                  canInsert
                    ? (event) => tryRowInsert(event, refLabels[index], `ref:${index}`)
                    : undefined
                }
              >
                {renderThumb(ref.path, ref.kind)}
                <span className="asset-card-overlay">
                  <span className="asset-card-top">
                    <span className={clsx("asset-card-slot", refKindClass(ref.kind))}>
                      {slotLabelFor(index)}
                    </span>
                    <span className="asset-card-kind badge badge-neutral">{ref.kind}</span>
                  </span>
                  <span className="asset-card-bottom">
                    <span className="asset-name truncate" title={ref.path}>
                      {ref.path.split(/[\\/]/).pop()}
                    </span>
                    <span className="asset-meta">{renderMeta(ref.path)}</span>
                    <span className="asset-card-actions">
                      {canInsert && (
                        <IconButton
                          label={`插入 ${refLabels[index]} 到提示词`}
                          onClick={(event) => {
                            event.stopPropagation();
                            if (event.detail > 1) return;
                            insertLabel(refLabels[index], `ref:${index}`);
                          }}
                        >
                          <AtSign size={13} />
                        </IconButton>
                      )}
                      <IconButton label="上移" onClick={() => move(index, -1)} disabled={index === 0}>
                        <ArrowUp size={13} />
                      </IconButton>
                      <IconButton label="下移" onClick={() => move(index, 1)} disabled={index === refs.length - 1}>
                        <ArrowDown size={13} />
                      </IconButton>
                      <IconButton label="移除" tone="danger" onClick={() => removeRef(index)} disabled={disabled}>
                        <Trash2 size={13} />
                      </IconButton>
                    </span>
                  </span>
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <ol
            className={clsx("asset-list", refsDropActive && "is-drop-active")}
            data-drop-zone={refsZone}
          >
            {refs.map((ref, index) => (
              <li
                key={`${ref.path}-${index}`}
                className={clsx(
                  "asset-row",
                  canInsert && "is-insertable",
                  insertedKey === `ref:${index}` && "is-inserted",
                )}
                data-field={`refs.${index}`}
                title={insertHint(refLabels[index])}
                onClick={
                  canInsert
                    ? (event) => tryRowInsert(event, refLabels[index], `ref:${index}`)
                    : undefined
                }
              >
                <span className={clsx("asset-slot-no", refKindClass(ref.kind))}>
                  {slotLabelFor(index)}
                </span>
                {renderThumb(ref.path, ref.kind)}
                <span className="asset-main">
                  <span className="asset-name truncate">{ref.path.split(/[\\/]/).pop()}</span>
                  <span className="asset-meta">
                    <span className="badge badge-neutral">{ref.kind}</span>
                    {renderMeta(ref.path)}
                  </span>
                </span>
                {promptOnlyVisible && promptRefs && ref.kind !== "audio" && (
                  <label
                    className={clsx("asset-prompt-only", ref.promptOnly && "is-on")}
                    title="只送进提示词编码器，跳过 VAE / DiT 参考行：省显存、防抄图，但模型看不到这张图的像素。"
                  >
                    <input
                      type="checkbox"
                      checked={Boolean(ref.promptOnly)}
                      onChange={(event) => setPromptOnly(index, event.target.checked)}
                      disabled={disabled || ref.pinnedIndex !== undefined}
                      aria-label="仅提示词参考"
                    />
                    仅提示词
                  </label>
                )}
                {sizeInputVisible && ref.kind === "image" && (
                  <Input
                    className="input compact asset-size-input"
                    placeholder="尺寸修饰"
                    defaultValue={ref.sizeExpr ?? ""}
                    onBlur={(event) => setSizeExpr(index, event.target.value)}
                    disabled={disabled}
                    aria-label="尺寸修饰"
                  />
                )}
                <span className="asset-actions">
                  {canInsert && (
                    <IconButton
                      className="asset-insert-btn"
                      label={`插入 ${refLabels[index]} 到提示词`}
                      onClick={(event) => {
                        event.stopPropagation();
                        if (event.detail > 1) return;
                        insertLabel(refLabels[index], `ref:${index}`);
                      }}
                    >
                      <AtSign size={13} />
                    </IconButton>
                  )}
                  <IconButton label="上移" onClick={() => move(index, -1)} disabled={index === 0}>
                    <ArrowUp size={13} />
                  </IconButton>
                  <IconButton label="下移" onClick={() => move(index, 1)} disabled={index === refs.length - 1}>
                    <ArrowDown size={13} />
                  </IconButton>
                  <IconButton label="移除" tone="danger" onClick={() => removeRef(index)} disabled={disabled}>
                    <Trash2 size={13} />
                  </IconButton>
                </span>
              </li>
            ))}
          </ol>
        )
      )}

      {showRefs && refsDropActive && (
        <div className="asset-drop-hint" data-drop-zone={refsZone}>
          <UploadCloud size={16} />
          <span>松开以添加 {dropCount > 0 ? `${dropCount} 个素材` : "素材"}</span>
        </div>
      )}

      {showRefs && visualCount > 0 && referenced.some((index) => index > visualCount) && (
        <p className="warn-text small row gap-1">
          <TriangleAlert size={12} />
          提示词引用了超出 {visualCount} 个槽位的编号，校验会阻断。
        </p>
      )}

      {note && <span className="field-hint">{note}</span>}

      {showRefs && (
        <LibraryPickerDialog
          open={libraryOpen}
          onOpenChange={setLibraryOpen}
          existingPaths={refs.map((ref) => ref.path)}
          onPick={addFromLibrary}
        />
      )}
    </>
  );

  if (variant === "block") {
    return (
      <section className="form-block" aria-label={title}>
        <div className="form-block-head">
          <h4>{title}</h4>
          <span className="muted small">{modeLabel ? `${modeLabel} · ${subtitle}` : subtitle}</span>
        </div>
        {content}
      </section>
    );
  }

  return (
    <section className="wb-card" aria-label="参考素材">
      <header className="wb-card-head">
        <ImageIcon size={15} />
        <h3>{title}</h3>
        <span className="muted small">{modeLabel ? `${modeLabel} · ${subtitle}` : subtitle}</span>
      </header>
      <div className="wb-card-body">{content}</div>
    </section>
  );
}
