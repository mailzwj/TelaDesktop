import clsx from "clsx";
import { Check, ChevronDown, ImageIcon, Layers, Sparkles, Video } from "lucide-react";
import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { SpecModeMeta } from "../../lib/types";
import { Spinner } from "../ui";

// Grouping mirrors how often each mode is used, not the mode id order in
// app/spec.py. Editing these ids means touching that tuple's docs too.
//
// `storyboard` is deliberately absent: the workbench can only edit the global
// prompt, not the per-shot list, so rule 30 always blocked the start button and
// the user had no way forward. The mode is still supported by the backend and
// is edited on its own page (`#/tools/storyboard`), which is the intended entry
// point. Do not add it back here without also giving the workbench a shot editor.
//
// `refmod` is absent for the same reason: a build needs `refmod.outName` and the
// other build fields, and the workbench has no editor for them. The dedicated
// wizard lives at `#/tools/refmod`; adding the card back would only produce a
// blocked submit.
//
// `inpaint` is absent for the same reason: it needs a canvas/mask editor (large
// preview, frame grabbing, mask overlay, before/after compare) that the
// two-column workbench cannot host. It lives at `#/tools/inpaint`.
const GROUPS: { title: string; ids: string[] }[] = [
  { title: "核心模式", ids: ["t2v", "i2v", "fl2va-keyframes", "ref2va-multi", "image-16mp", "image-4-8mp", "ideogram"] },
  { title: "扩展视频", ids: ["ref2va-swap", "long-video", "pih3-fast"] },
  { title: "专业工具", ids: ["viggle-remake", "quantize"] },
];

type ModeOption = { id: string; meta: SpecModeMeta; index: number };

type MenuPosition = {
  left: number;
  width: number;
  top?: number;
  bottom?: number;
  maxHeight: number;
};

export function ModePicker({
  modes,
  current,
  onSelect,
  pending = null,
  disabled = false,
}: {
  modes: SpecModeMeta[];
  current: string;
  onSelect?: (mode: string) => void;
  pending?: string | null;
  disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);
  const [position, setPosition] = useState<MenuPosition | null>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const listId = useId();

  const { groups, options, currentMeta, currentGroupTitle } = useMemo(() => {
    const byId = new Map(modes.map((mode) => [mode.id, mode]));
    let nextIndex = 0;
    const nextGroups = GROUPS.map((group) => {
      const items: ModeOption[] = [];
      for (const id of group.ids) {
        const meta = byId.get(id);
        if (!meta) continue;
        items.push({ id, meta, index: nextIndex++ });
      }
      return { title: group.title, items };
    }).filter((group) => group.items.length > 0);
    return {
      groups: nextGroups,
      options: nextGroups.flatMap((group) => group.items),
      currentMeta: byId.get(current) ?? null,
      currentGroupTitle: GROUPS.find((group) => group.ids.includes(current))?.title ?? null,
    };
  }, [modes, current]);

  const closeMenu = useCallback((restoreFocus = false) => {
    setOpen(false);
    if (restoreFocus) triggerRef.current?.focus();
  }, []);

  const openMenu = useCallback(
    (startIndex?: number) => {
      if (disabled) return;
      const currentIndex = options.findIndex((option) => option.id === current);
      setActiveIndex(startIndex ?? (currentIndex >= 0 ? currentIndex : 0));
      setOpen(true);
    },
    [current, disabled, options],
  );

  const pick = useCallback(
    (index: number) => {
      const option = options[index];
      setOpen(false);
      if (!option || option.id === current) return;
      onSelect?.(option.id);
    },
    [current, onSelect, options],
  );

  const placeMenu = useCallback(() => {
    const trigger = triggerRef.current;
    if (!trigger) return;
    const rect = trigger.getBoundingClientRect();
    const viewportWidth = window.innerWidth;
    const viewportHeight = window.innerHeight;
    const width = Math.min(Math.max(rect.width, 320), Math.max(280, viewportWidth - 16));
    const left = Math.min(Math.max(8, rect.left), Math.max(8, viewportWidth - width - 8));
    const gap = 6;
    const below = viewportHeight - rect.bottom - gap - 8;
    const above = rect.top - gap - 8;
    const openBelow = below >= 260 || below >= above;
    const maxHeight = Math.max(120, Math.min(420, openBelow ? below : above));
    if (openBelow) {
      setPosition({ left, width, top: rect.bottom + gap, maxHeight });
    } else {
      setPosition({ left, width, bottom: viewportHeight - rect.top + gap, maxHeight });
    }
  }, []);

  useLayoutEffect(() => {
    if (!open) return;
    placeMenu();
  }, [open, placeMenu]);

  useEffect(() => {
    if (!open) return;
    const handleViewportChange = () => placeMenu();
    window.addEventListener("resize", handleViewportChange);
    window.addEventListener("scroll", handleViewportChange, true);
    return () => {
      window.removeEventListener("resize", handleViewportChange);
      window.removeEventListener("scroll", handleViewportChange, true);
    };
  }, [open, placeMenu]);

  useEffect(() => {
    if (!open) return;
    const handlePointerDown = (event: PointerEvent) => {
      const target = event.target as Node | null;
      if (!target) return;
      if (triggerRef.current?.contains(target) || menuRef.current?.contains(target)) return;
      setOpen(false);
    };
    document.addEventListener("pointerdown", handlePointerDown, true);
    return () => document.removeEventListener("pointerdown", handlePointerDown, true);
  }, [open]);

  useEffect(() => {
    if (!open || activeIndex < 0) return;
    menuRef.current
      ?.querySelector<HTMLElement>(`[data-index="${activeIndex}"]`)
      ?.scrollIntoView({ block: "nearest" });
  }, [activeIndex, open]);

  const handleTriggerKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>) => {
    if (disabled) return;
    if (!open) {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        openMenu(event.key === "ArrowUp" ? options.length - 1 : undefined);
      } else if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        openMenu();
      }
      return;
    }
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActiveIndex((index) => Math.min(index + 1, options.length - 1));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActiveIndex((index) => Math.max(index - 1, 0));
    } else if (event.key === "Home") {
      event.preventDefault();
      setActiveIndex(0);
    } else if (event.key === "End") {
      event.preventDefault();
      setActiveIndex(options.length - 1);
    } else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      pick(activeIndex);
    } else if (event.key === "Escape") {
      event.preventDefault();
      closeMenu(true);
    } else if (event.key === "Tab") {
      setOpen(false);
    }
  };

  const currentGroup = currentGroupTitle ? <span className="mode-select-group-tag">{currentGroupTitle}</span> : null;
  const currentIcon = currentMeta?.output === "png" ? <ImageIcon size={14} /> : <Video size={14} />;

  return (
    <section className="wb-card" aria-label="生成模式">
      <header className="wb-card-head">
        <Layers size={15} />
        <h3>生成模式</h3>
        <span className="muted small">
          {pending ? "正在切换…" : "切换会套用该模式的推荐默认值"}
        </span>
      </header>
      <div className="mode-select">
        <button
          ref={triggerRef}
          type="button"
          className={clsx("mode-select-trigger", open && "is-open")}
          onClick={() => {
            if (open) setOpen(false);
            else openMenu();
          }}
          onKeyDown={handleTriggerKeyDown}
          disabled={disabled}
          role="combobox"
          aria-haspopup="listbox"
          aria-expanded={open}
          aria-controls={open ? listId : undefined}
          aria-activedescendant={open && activeIndex >= 0 ? `${listId}-opt-${activeIndex}` : undefined}
        >
          <span className="mode-select-value">
            <span className="mode-card-top">
              {pending ? <Spinner size={14} /> : currentIcon}
              <span className="mode-card-label">{currentMeta?.label ?? current}</span>
              {currentGroup}
            </span>
            <span className="mode-card-desc">{currentMeta?.description ?? "未识别的模式"}</span>
          </span>
          <ChevronDown size={16} className="mode-select-chevron" aria-hidden />
        </button>
      </div>
      {open &&
        position &&
        createPortal(
          <div
            ref={menuRef}
            id={listId}
            className="mode-select-menu"
            role="listbox"
            aria-label="生成模式"
            style={{
              left: position.left,
              top: position.top,
              bottom: position.bottom,
              width: position.width,
              maxHeight: position.maxHeight,
            }}
          >
            {groups.map((group) => (
              <div key={group.title} className="mode-select-group" role="group" aria-label={group.title}>
                <div className="mode-group-title" aria-hidden="true">
                  {group.title}
                </div>
                {group.items.map((option) => {
                  const { id, meta, index } = option;
                  const active = current === id;
                  const busy = pending === id;
                  return (
                    <div
                      key={id}
                      id={`${listId}-opt-${index}`}
                      data-index={index}
                      role="option"
                      aria-selected={active}
                      className={clsx(
                        "mode-select-option",
                        active && "is-selected",
                        index === activeIndex && "is-active",
                      )}
                      onMouseDown={(event) => event.preventDefault()}
                      onMouseEnter={() => setActiveIndex(index)}
                      onClick={() => pick(index)}
                    >
                      <span className="mode-card-top">
                        {busy ? (
                          <Spinner size={14} />
                        ) : meta.output === "png" ? (
                          <ImageIcon size={14} />
                        ) : (
                          <Video size={14} />
                        )}
                        <span className="mode-card-label">{meta.label}</span>
                        {active && !busy && <Check size={14} className="mode-card-check" />}
                      </span>
                      <span className="mode-card-desc">{meta.description}</span>
                    </div>
                  );
                })}
              </div>
            ))}
          </div>,
          document.body,
        )}
      <div className="mode-hint">
        <Sparkles size={13} />
        <span>
          已填写的素材与提示词在切换模式时保留；该模式不用的素材槽会隐藏并提示清空。采样与输出参数回到该模式推荐值。
        </span>
      </div>
    </section>
  );
}
