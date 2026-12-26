import { useCallback, useEffect, useState } from "react";

export type Route =
  | { name: "overview" }
  | { name: "generate" }
  /** 极简生成: fixed 8-step profile, no workbench surface. */
  | { name: "minimal" }
  /** 音频：语音识别。 */
  | { name: "audio-asr" }
  /** 音频：音色克隆。 */
  | { name: "audio-clone" }
  /** MV 工作台: song inputs → storyboard JSON → per-shot render → final MV. */
  | { name: "mv"; projectId: string }
  | { name: "queue"; jobId: string }
  | { name: "library"; itemId: string }
  /** Assets page; `key === "downloads"` opens with the download centre focused. */
  | { name: "assets"; key: string }
  /** Saved specs (presets): built-in examples plus user presets. */
  | { name: "presets" }
  | { name: "settings"; tab: string }
  /** 工具页：RefMod 构建器与故事板入口。 */
  | { name: "tools" }
  | { name: "refmod" }
  | { name: "dub" }
  | { name: "inpaint" }
  /** 故事板工具入口（二级页面）：新建 / 最近两个入口。 */
  | { name: "storyboard-home" }
  /** 最近的故事板列表（二级页面）。 */
  | { name: "storyboard-recent" }
  | { name: "storyboard"; id: string }
  | { name: "prompt-assistant" }
  /** 本地服务控制台（tela serve）。 */
  | { name: "serve" }
  /** 视频教程（内置二维码清单）。 */
  | { name: "tutorials" }
  | { name: "notfound"; hash: string };

export function parseHash(hash: string): Route {
  const clean = hash.replace(/^#/, "") || "/";
  const parts = clean.split("/").filter(Boolean);
  if (parts.length === 0) return { name: "overview" };
  if (parts[0] === "audio") {
    if (parts[1] === "clone") return { name: "audio-clone" };
    // `#/audio` and unknown audio subpaths land on speech recognition; the
    // group header itself is not a route.
    return { name: "audio-asr" };
  }
  if (parts[0] === "generate") {
    // The workbench and 极简生成 are two second-level pages under the 生成
    // group. `#/generate` and `#/generate/workbench` both open the workbench so
    // old bookmarks keep working; the group header itself is not a route.
    if (parts[1] === "minimal") return { name: "minimal" };
    if (parts[1] === "mv") return { name: "mv", projectId: parts[2] || "" };
    return { name: "generate" };
  }
  if (parts[0] === "queue") return { name: "queue", jobId: parts[1] || "" };
  if (parts[0] === "library") return { name: "library", itemId: parts[1] || "" };
  if (parts[0] === "assets") return { name: "assets", key: parts[1] || "" };
  if (parts[0] === "presets") return { name: "presets" };
  if (parts[0] === "tools") {
    if (parts[1] === "storyboard") {
      // `new` and `recent` are the two second-level pages under the storyboard
      // tool. Any other third segment is a board id.
      const page = parts[2] || "";
      if (page === "new") return { name: "storyboard", id: "" };
      if (page === "recent") return { name: "storyboard-recent" };
      if (page) return { name: "storyboard", id: page };
      return { name: "storyboard-home" };
    }
    if (parts[1] === "prompt") return { name: "prompt-assistant" };
    if (parts[1] === "refmod") return { name: "refmod" };
    if (parts[1] === "dub") return { name: "dub" };
    if (parts[1] === "inpaint") return { name: "inpaint" };
    return { name: "tools" };
  }
  if (parts[0] === "settings") return { name: "settings", tab: parts[1] || "general" };
  if (parts[0] === "serve") return { name: "serve" };
  if (parts[0] === "tutorials") return { name: "tutorials" };
  // The tools/serve placeholders were replaced by real pages; old links must
  // not 404. Any other `#/soon/<key>` now lands on the service console.
  if (parts[0] === "soon" && parts[1] === "tools") return { name: "tools" };
  if (parts[0] === "soon") return { name: "serve" };
  return { name: "notfound", hash: clean };
}

export function queueHash(jobId = ""): string {
  return jobId ? `#/queue/${jobId}` : "#/queue";
}

/** 极简生成 page (second-level under the 生成 group). */
export const MINIMAL_HASH = "#/generate/minimal";

/** MV 工作台 page (second-level under the 生成 group). */
export const MV_HASH = "#/generate/mv";

export function mvHash(projectId = ""): string {
  return projectId ? `${MV_HASH}/${projectId}` : MV_HASH;
}

/** Canonical workbench hash; `#/generate` remains a legacy alias. */
export const WORKBENCH_HASH = "#/generate/workbench";

/** Audio speech recognition page (second-level under the 音频 group). */
export const AUDIO_ASR_HASH = "#/audio/asr";

/** Audio voice cloning page (second-level under the 音频 group). */
export const AUDIO_CLONE_HASH = "#/audio/clone";

/** Storyboard tool entry (second-level hub page under 工具). */
export const STORYBOARD_HOME_HASH = "#/tools/storyboard";

/** Recent storyboards list (second-level page under the storyboard tool). */
export const STORYBOARD_RECENT_HASH = "#/tools/storyboard/recent";

/** Storyboard editor hash; `id` empty opens a brand-new board. */
export function storyboardHash(id = ""): string {
  return id ? `#/tools/storyboard/${id}` : "#/tools/storyboard/new";
}

/** Localized inpaint / FaceFix tool. */
export function inpaintHash(): string {
  return "#/tools/inpaint";
}

export function useRoute(): { route: Route; navigate: (hash: string) => void } {
  const [route, setRoute] = useState<Route>(() => parseHash(window.location.hash));

  useEffect(() => {
    const onChange = () => setRoute(parseHash(window.location.hash));
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);

  const navigate = useCallback((hash: string) => {
    if (window.location.hash === hash) {
      setRoute(parseHash(hash));
      return;
    }
    window.location.hash = hash;
  }, []);

  return { route, navigate };
}

export function settingsHash(tab: string): string {
  return tab === "general" ? "#/settings" : `#/settings/${tab}`;
}

/** Assets page with the download centre focused (`#/assets/downloads`). */
export const ASSETS_DOWNLOADS_HASH = "#/assets/downloads";

/**
 * Ctrl+1 … Ctrl+8 page order. Keep this next to the route parser: the numbers
 * are a UI affordance for the same destinations, not a second routing table.
 */
export const NUMBERED_PAGES: { key: string; label: string; hash: string }[] = [
  { key: "overview", label: "总览", hash: "#/" },
  { key: "generate", label: "工作台", hash: WORKBENCH_HASH },
  { key: "queue", label: "队列", hash: "#/queue" },
  { key: "library", label: "作品库", hash: "#/library" },
  { key: "assets", label: "资产", hash: "#/assets" },
  { key: "presets", label: "配方", hash: "#/presets" },
  { key: "tools", label: "工具", hash: "#/tools" },
  { key: "settings", label: "设置", hash: settingsHash("general") },
];

/** Highest Ctrl+N index in `NUMBERED_PAGES` (the number shown in the UI hint). */
export const NUMBERED_PAGE_MAX = NUMBERED_PAGES.length;

/* ------------------------------------------------------------------ */
/* last visited page (ui.startPage === "last")                        */
/* ------------------------------------------------------------------ */
const LAST_PAGE_KEY = "tela.lastPage";

/**
 * Page-level hash to remember. Detail ids are deliberately dropped: a job or
 * library item can be deleted between launches, while the page itself still
 * makes sense. Transient pages (notfound) are never remembered.
 */
export function rememberableHash(route: Route): string | null {
  switch (route.name) {
    case "generate":
      return WORKBENCH_HASH;
    case "minimal":
      return MINIMAL_HASH;
    case "mv":
      return MV_HASH;
    case "audio-asr":
      return AUDIO_ASR_HASH;
    case "audio-clone":
      return AUDIO_CLONE_HASH;
    case "queue":
      return "#/queue";
    case "library":
      return "#/library";
    case "assets":
      return "#/assets";
    case "tools":
      return "#/tools";
    case "presets":
      return "#/presets";
    case "serve":
      return "#/serve";
    case "tutorials":
      return "#/tutorials";
    case "settings":
      return settingsHash(route.tab || "general");
    default:
      return null;
  }
}

export function rememberLastPage(hash: string): void {
  const stable = rememberableHash(parseHash(hash));
  if (!stable) return;
  try {
    window.localStorage.setItem(LAST_PAGE_KEY, stable);
  } catch {
    // Private mode / disabled storage: remembering is best effort.
  }
}

export function lastPageHash(): string | null {
  let stored: string | null = null;
  try {
    stored = window.localStorage.getItem(LAST_PAGE_KEY);
  } catch {
    return null;
  }
  if (!stored) return null;
  return rememberableHash(parseHash(stored));
}
