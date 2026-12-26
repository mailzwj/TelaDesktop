import clsx from "clsx";
import { Braces, BookMarked, Columns3, FileText, Languages, Plus, Sparkles, TriangleAlert, Wand2, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type { Spec, SpecIssue, WindowPlan } from "../../lib/types";
import {
  BASE_SECTION_LABELS,
  BASE_SECTIONS,
  SECTION_LABELS,
  SIX_SECTIONS,
  countDialogueTags,
  detectFormat,
  hasDialogueIntent,
  joinBeats,
  joinH3Prompt,
  mergeH3Skeleton,
  splitBeats,
  splitH3Prompt,
  type H3Format,
  type H3Section,
} from "../../lib/spec";
import { countPromptTags, findDanglingRefTags, refKindClass } from "../../lib/assetRefs";
import { Badge, Button, Tooltip } from "../ui";
import { PromptOptimizeDialog } from "../prompt/PromptOptimizeDialog";
import { PromptLibraryDialog } from "../prompt/PromptLibraryDialog";
import { MentionTextarea } from "./MentionTextarea";
import { useWorkbench } from "../../stores/workbench";

type Mode = "text" | "sections" | "beats";

export function PromptEditor({
  spec,
  onChange,
  notice = null,
  windowPlan = null,
  getLatestSpec,
  showOptimize = true,
  showToolbar = true,
  showNegative = true,
  showMeta = true,
  mentions = true,
  rows = 14,
  onOptimize,
}: {
  spec: Spec;
  onChange: (spec: Spec) => void;
  /** 分窗渲染时提示词段数与窗口数不匹配（后端 V28），直接显示在编辑器里。 */
  notice?: SpecIssue | null;
  /** 后端算好的窗口规划；没有开窗时为 null。 */
  windowPlan?: WindowPlan | null;
  /**
   * Fresh read of the live spec while an edit is being emitted. The workbench
   * leaves this unset (it owns the global store); standalone pages pass their
   * own ref so typing here cannot resurrect another page's spec.
   */
  getLatestSpec?: () => Spec | undefined;
  /**
   * Hide the 「AI 优化」 entry for modes the prompt assistant does not accept
   * (currently `inpaint`). The library / skeleton / text editing stay available.
   */
  showOptimize?: boolean;
  /**
   * Hide the editing-mode tabs, 提示词库 and 插入骨架 to slim the card down on
   * tool pages that only need a plain prompt box (e.g. localized inpainting).
   */
  showToolbar?: boolean;
  /** Hide the negative-prompt block (极简生成 keeps only the positive box). */
  showNegative?: boolean;
  /** Hide the character/field statistics and dialogue warning. */
  showMeta?: boolean;
  /** Ideogram prompts are plain natural language: no `@` menu, no `<Picture N>` tags. */
  mentions?: boolean;
  /** Initial visible height of the plain-text prompt box. */
  rows?: number;
  /**
   * Custom rewrite entry. When set the 「AI 优化」 button calls this instead of
   * opening `PromptOptimizeDialog` (the inpaint page opens its own FaceFix
   * dialog because the backend mode is `inpaint`).
   */
  onOptimize?: () => void;
}) {
  const [mode, setMode] = useState<Mode>("text");
  const [negativeExpanded, setNegativeExpanded] = useState(false);
  const [optimizeOpen, setOptimizeOpen] = useState(false);
  const [libraryOpen, setLibraryOpen] = useState(false);

  const text = spec.prompt.text;
  const detected = useMemo(() => detectFormat(text), [text]);
  const format: H3Format =
    detected !== "unknown"
      ? detected
      : spec.mode.startsWith("ref2va") || spec.mode === "viggle-remake"
        ? "ref2va"
        : "base";
  const fields: readonly H3Section[] = format === "ref2va" ? SIX_SECTIONS : BASE_SECTIONS;
  const parsed = useMemo(() => splitH3Prompt(text), [text]);
  const present = useMemo(
    () => fields.filter((field) => Boolean(parsed.sections[field]?.trim())),
    [fields, parsed],
  );
  const tags = countPromptTags(text);
  const dangling = findDanglingRefTags(text, spec);
  const dialogueTags = countDialogueTags(text);
  const wantsDialogue = hasDialogueIntent(text);
  const negativeDisabled = !(spec.sampling.cfg > 1.0);

  // 分窗编辑只在真的分窗（≥2 个窗口）时有意义；模式切走或关窗后自动退回纯文本。
  const windows = windowPlan?.windows ?? 0;
  const canEditBeats = windows >= 2;
  // `mentions === false` (Ideogram) has no sections/beats editor at all: force
  // plain text so a tab selected on an H3 mode cannot survive the switch.
  const activeMode: Mode =
    !mentions || (mode === "beats" && !canEditBeats) ? "text" : mode;

  // Edit against the live spec, not this render's snapshot: a section edit while
  // a validation response is being adopted would otherwise resurrect old text.
  // Standalone pages pass their own reader; the workbench keeps the store.
  const latestSpec = () => getLatestSpec?.() ?? useWorkbench.getState().spec ?? spec;

  const setText = (value: string) => {
    const base = latestSpec();
    onChange({ ...base, prompt: { ...base.prompt, text: value } });
  };

  const setSection = (section: H3Section, value: string) => {
    const base = latestSpec();
    const current = splitH3Prompt(base.prompt.text);
    const next = { ...current.sections, [section]: value };
    onChange({
      ...base,
      prompt: {
        ...base.prompt,
        text: joinH3Prompt(current.preamble, next, format),
      },
    });
  };

  const insertSkeleton = () => {
    setText(mergeH3Skeleton(text, format));
    setMode("sections");
  };

  const insertSnippet = (value: string, insertMode: "append" | "replace") => {
    setText(insertMode === "replace" ? value : text.trim() ? `${text.trimEnd()}\n\n${value}` : value);
  };

  // 分窗槽位保留本地草稿，避免把某一段清空时后面的段整体前移、光标跳位。
  const [draftBeats, setDraftBeats] = useState<string[] | null>(null);
  const lastEmitted = useRef("");
  useEffect(() => {
    if (draftBeats !== null && text !== lastEmitted.current) setDraftBeats(null);
  }, [text, draftBeats]);

  const beats = useMemo(() => {
    if (draftBeats) return draftBeats;
    const existing = splitBeats(text);
    const slots = Math.max(windows, existing.length, 1);
    return Array.from({ length: slots }, (_, index) => existing[index] ?? "");
  }, [draftBeats, text, windows]);

  const writeBeats = (next: string[]) => {
    setDraftBeats(next);
    const joined = joinBeats(next);
    lastEmitted.current = joined;
    setText(joined);
  };

  /** 该窗口覆盖的时间区间（秒）；最后一窗按总时长裁切。 */
  const windowSpan = (index: number): string => {
    if (!windowPlan) return "";
    const start = (index * windowPlan.stepFrames) / 24;
    const end = Math.min((index * windowPlan.stepFrames + windowPlan.windowFrames) / 24, windowPlan.frames / 24);
    return `${start.toFixed(2)}–${end.toFixed(2)} s`;
  };

  return (
    <>
      <section className="wb-card" aria-label="提示词">
      <header className="wb-card-head">
        <FileText size={15} />
        <h3>提示词</h3>
        {showToolbar && (
          <div className="segmented" role="tablist" aria-label="提示词编辑方式">
            <button
              type="button"
              role="tab"
              aria-selected={activeMode === "text"}
              className={clsx(activeMode === "text" && "is-active")}
              onClick={() => setMode("text")}
            >
              纯文本
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeMode === "sections"}
              className={clsx(activeMode === "sections" && "is-active")}
              onClick={() => setMode("sections")}
            >
              {format === "ref2va" ? "六段式" : "H3 三字段"}
            </button>
            {canEditBeats && (
              <button
                type="button"
                role="tab"
                aria-selected={activeMode === "beats"}
                className={clsx(activeMode === "beats" && "is-active")}
                onClick={() => setMode("beats")}
                title="按窗口逐段编辑（用 || 拼成一条提示词）"
              >
                分窗 · {windows} 窗
              </button>
            )}
          </div>
        )}
        <span className="spacer" />
        {(showOptimize || onOptimize) && (
          <Button
            variant="secondary"
            size="sm"
            icon={<Sparkles size={13} />}
            onClick={() => (onOptimize ? onOptimize() : setOptimizeOpen(true))}
          >
            AI 优化
          </Button>
        )}
        {showToolbar && (
          <>
            <Button variant="ghost" size="sm" icon={<BookMarked size={13} />} onClick={() => setLibraryOpen(true)}>
              提示词库
            </Button>
            <Button variant="ghost" size="sm" icon={<Wand2 size={13} />} onClick={insertSkeleton}>
              插入{format === "ref2va" ? "六段" : "H3"}骨架
            </Button>
          </>
        )}
      </header>

      <div className="wb-card-body">
        {notice && (
          <p className="warn-text small row gap-1" data-field="prompt.text">
            <TriangleAlert size={12} />
            <span>
              {notice.message}。{notice.hint}
            </span>
          </p>
        )}
        {activeMode === "text" ? (
          mentions ? (
            <MentionTextarea
              spec={spec}
              value={text}
              onChangeText={(next) => setText(next)}
              targetLabel="纯文本提示词"
              className="input textarea prompt-textarea mono"
              data-field="prompt.text"
              placeholder="描述镜头、主体、动作、镜头语言与声音…"
              spellCheck={false}
              rows={rows}
            />
          ) : (
            <textarea
              value={text}
              onChange={(event) => setText(event.target.value)}
              className="input textarea prompt-textarea mono"
              data-field="prompt.text"
              placeholder="用英文自然语言描述画面…（不用 <Picture N> 标签，改用 first image / second image）"
              spellCheck={false}
              rows={rows}
            />
          )
        ) : activeMode === "beats" ? (
          <div className="beat-editor">
            <p className="muted small row gap-1">
              <Columns3 size={12} />
              每个窗口一段，保存时用 <code> || </code> 拼成一条提示词。窗口数与时间区间由「时长 / 窗口参数」决定。
            </p>
            {beats.map((beat, index) => {
              const isWindow = index < windows;
              const empty = !beat.trim();
              return (
                <div
                  key={index}
                  className={clsx("beat-row", isWindow && empty && "is-missing", !isWindow && "is-extra")}
                  data-field={isWindow ? `prompt.beat.${index}` : undefined}
                >
                  <div className="beat-row-head">
                    <span className="beat-row-title">
                      窗口 {index + 1}
                      <span className="muted small mono"> {windowSpan(index)}</span>
                    </span>
                    {isWindow ? (
                      empty ? <Badge tone="warn">空</Badge> : <Badge tone="success">{beat.trim().length} 字</Badge>
                    ) : (
                      <Badge tone="warn">多余，会被忽略</Badge>
                    )}
                    {beats.length > 1 && (
                      <button
                        type="button"
                        className="beat-row-remove"
                        aria-label={`删除窗口 ${index + 1} 提示`}
                        onClick={() => writeBeats(beats.filter((_, i) => i !== index))}
                      >
                        <X size={13} />
                      </button>
                    )}
                  </div>
                  <MentionTextarea
                    spec={spec}
                    value={beat}
                    onChangeText={(next) => {
                      const copy = [...beats];
                      copy[index] = next;
                      writeBeats(copy);
                    }}
                    targetLabel={`窗口 ${index + 1}`}
                    className="input textarea section-textarea"
                    placeholder={
                      isWindow
                        ? `窗口 ${index + 1} 发生什么（约 ${((windowPlan?.windowFrames ?? 0) / 24).toFixed(2)} 秒内容）…`
                        : ""
                    }
                    spellCheck={false}
                    rows={3}
                  />
                </div>
              );
            })}
            <div className="row gap-2">
              <Button variant="ghost" size="sm" icon={<Plus size={13} />} onClick={() => writeBeats([...beats, ""])}>
                追加一段
              </Button>
              <span className={clsx("small", windowPlan && windowPlan.beats !== windows && "warn-text")}>
                已写 {beats.filter((beat) => beat.trim()).length} 段 / 需要 {windows} 段
              </span>
            </div>
          </div>
        ) : (
          <>
            {parsed.preamble && (
              <div className="section-preamble">
                <div className="muted small">分区之前的自由文本（保留，不参与分段编辑）</div>
                <pre className="preformatted small">{parsed.preamble}</pre>
              </div>
            )}
            <div className="section-editor">
              {fields.map((section) => (
                <div
                  key={section}
                  className={clsx("section-row", !present.includes(section) && "is-missing")}
                  data-field={`prompt.text.${section}`}
                >
                  <label className="section-row-head" htmlFor={`sec-${section}`}>
                    <code>{section}</code>
                    <span className="muted small">{labelForSection(section)}</span>
                    {present.includes(section) ? <Badge tone="success">已写</Badge> : <Badge tone="warn">缺失</Badge>}
                  </label>
                  <MentionTextarea
                    spec={spec}
                    id={`sec-${section}`}
                    value={parsed.sections[section] ?? ""}
                    onChangeText={(next) => setSection(section, next)}
                    targetLabel={section}
                    className="input textarea section-textarea"
                    placeholder={`${labelForSection(section)}…`}
                    spellCheck={false}
                    rows={section === "detailed_description" || section === "integrated_multimodal_description" ? 6 : 2}
                  />
                </div>
              ))}
            </div>
          </>
        )}

        {showMeta && (
          <>
        <div className="prompt-meta">
          <span>{text.length} 字符</span>
          <span>{text.split(/\r?\n/).length} 行</span>
          <span className="row gap-1 prompt-ref-counts">
            <Braces size={12} />
            <span className={clsx("prompt-ref", refKindClass("image"))}>图片 {tags.picture}</span>
            <span className={clsx("prompt-ref", refKindClass("video"))}>视频 {tags.video}</span>
            <span className={clsx("prompt-ref", refKindClass("audio"))}>音频 {tags.audio}</span>
          </span>
          <span className={clsx("row gap-1", wantsDialogue && dialogueTags === 0 && "warn-text")}>
            <Languages size={12} />
            台词标签：{dialogueTags}
          </span>
          {present.length > 0 && (
            <span>
              {format === "ref2va" ? "六段" : "H3 三字段"}：{present.length}/{fields.length}
            </span>
          )}
          {hintFor(present.length, text, fields.length) && (
            <span className="muted row gap-1">
              <Sparkles size={12} />
              {hintFor(present.length, text, fields.length)}
            </span>
          )}
        </div>

        {wantsDialogue && dialogueTags === 0 && (
          <p className="warn-text small row gap-1">
            <TriangleAlert size={12} />
            描述中出现说话/唱歌，但没有 <code>&lt;d&gt;[English] …&lt;/d&gt;</code> 台词标签，音频可能生成乱码。
          </p>
        )}
          </>
        )}

        {dangling.length > 0 && (
          <p className="warn-text small row gap-1" data-field="prompt.text">
            <TriangleAlert size={12} />
            <span>
              {dangling
                .map((issue) => {
                  const kind = issue.kind === "picture" ? "图片 / 视频" : issue.kind === "video" ? "视频" : "音频";
                  return `${issue.tag} 超出当前 ${kind} 槽（${issue.max}）`;
                })
                .join("；")}
              。请补充素材或删除引用。
            </span>
          </p>
        )}

        {showNegative && (
        <div className="negative-block">
          <button
            type="button"
            className="negative-toggle"
            aria-expanded={negativeExpanded}
            onClick={() => setNegativeExpanded((value) => !value)}
          >
            负面提示词 {spec.prompt.negative ? "· 已填写" : "· 空"}
            <span className="muted small">{negativeDisabled ? "（cfg ≤ 1.0，不生效）" : ""}</span>
          </button>
          {negativeExpanded && (
            <Tooltip content={negativeDisabled ? "cfg ≤ 1.0 时负面提示词不生效" : ""}>
              <textarea
                className="input textarea"
                data-field="prompt.negative"
                value={spec.prompt.negative}
                onChange={(event) => {
                  const base = latestSpec();
                  onChange({ ...base, prompt: { ...base.prompt, negative: event.target.value } });
                }}
                placeholder="不想出现的元素…"
                spellCheck={false}
                rows={3}
                disabled={negativeDisabled}
              />
            </Tooltip>
          )}
        </div>
        )}
      </div>
      </section>
      {showToolbar && (
        <PromptLibraryDialog
          open={libraryOpen}
          onOpenChange={setLibraryOpen}
          currentText={text}
          onInsert={insertSnippet}
        />
      )}
      {showOptimize && !onOptimize && (
        <PromptOptimizeDialog
          open={optimizeOpen}
          spec={spec}
          onClose={() => setOptimizeOpen(false)}
          onApply={(text) => {
            setText(text);
            setOptimizeOpen(false);
          }}
          onOpenTool={() => {
            setOptimizeOpen(false);
            window.location.hash = "#/tools/prompt";
          }}
        />
      )}
    </>
  );
}

function labelForSection(section: H3Section): string {
  if (section in SECTION_LABELS) return SECTION_LABELS[section as keyof typeof SECTION_LABELS];
  return BASE_SECTION_LABELS[section as keyof typeof BASE_SECTION_LABELS];
}

function hintFor(presentCount: number, text: string, total: number): string {
  if (!text.trim()) return total === 6 ? "先写一句 summary，再补 detailed_description。" : "先写一句整合描述，再补声景与画外音乐。";
  if (presentCount === 0) return total === 6 ? "纯文本会在校验里被提醒补六段结构。" : "纯文本会在校验里被提醒补 H3 三字段。";
  if (presentCount < total) return `还差 ${total - presentCount} 个字段，可用“插入骨架”补齐。`;
  return "";
}

