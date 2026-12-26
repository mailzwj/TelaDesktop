import clsx from "clsx";
import {
  AudioLines,
  AudioWaveform,
  Bookmark,
  Boxes,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  CirclePlay,
  Cpu,
  Film,
  Images,
  LayoutDashboard,
  ListVideo,
  Mic,
  Server,
  Settings,
  Sparkles,
  WandSparkles,
  Wrench,
} from "lucide-react";
import { useState, type ReactNode } from "react";
import type { Bootstrap } from "../lib/types";
import type { Route } from "../lib/router";
import {
  AUDIO_ASR_HASH,
  AUDIO_CLONE_HASH,
  MINIMAL_HASH,
  MV_HASH,
  WORKBENCH_HASH,
  settingsHash,
} from "../lib/router";
import { gb } from "../lib/format";
import { useUiStore } from "../stores/ui";
import { BrandMark } from "./Logo";
import { Tooltip } from "./ui";

interface NavEntry {
  key: string;
  label: string;
  icon: ReactNode;
  href: string;
  badge?: string;
  /** Rendered as a second-level item under the 生成 group. */
  sub?: boolean;
}

/** Second-level pages under the non-clickable 生成 group. */
const generateChildren: NavEntry[] = [
  { key: "minimal", label: "极简生成", icon: <WandSparkles size={15} />, href: MINIMAL_HASH, sub: true },
  { key: "generate", label: "工作台", icon: <Sparkles size={15} />, href: WORKBENCH_HASH, sub: true },
  { key: "mv", label: "MV 制作", icon: <Film size={15} />, href: MV_HASH, sub: true },
];

/** Second-level pages under the non-clickable 音频 group. */
const audioChildren: NavEntry[] = [
  { key: "audio-asr", label: "语音识别", icon: <Mic size={15} />, href: AUDIO_ASR_HASH, sub: true },
  { key: "audio-clone", label: "音色克隆", icon: <AudioWaveform size={15} />, href: AUDIO_CLONE_HASH, sub: true },
];

const workspaceNav: NavEntry[] = [
  { key: "queue", label: "队列", icon: <ListVideo size={17} />, href: "#/queue" },
  { key: "library", label: "作品库", icon: <Images size={17} />, href: "#/library" },
  { key: "assets", label: "资产", icon: <Boxes size={17} />, href: "#/assets" },
  { key: "presets", label: "配方", icon: <Bookmark size={17} />, href: "#/presets" },
  { key: "tools", label: "工具", icon: <Wrench size={17} />, href: "#/tools" },
];

const systemNav: NavEntry[] = [
  { key: "serve", label: "服务", icon: <Server size={17} />, href: "#/serve" },
  { key: "settings", label: "设置", icon: <Settings size={17} />, href: settingsHash("general") },
  { key: "tutorials", label: "使用教程", icon: <CirclePlay size={17} />, href: "#/tutorials" },
];

export function Sidebar({
  route,
  bootstrap,
  onNavigate,
}: {
  route: Route;
  bootstrap: Bootstrap;
  onNavigate: (hash: string) => void;
}) {
  const collapsed = useUiStore((state) => state.sidebarCollapsed);
  const toggle = useUiStore((state) => state.toggleSidebar);
  const [generateOpen, setGenerateOpen] = useState(true);
  const [audioOpen, setAudioOpen] = useState(true);
  const engine = bootstrap.engine.active;
  const readiness = bootstrap.hardware.readiness;
  const generateActive = route.name === "generate" || route.name === "minimal" || route.name === "mv";
  const audioActive = route.name === "audio-asr" || route.name === "audio-clone";

  const renderItem = (item: NavEntry) => {
    // Workspace entries are either their own route name (generate / queue /
    // library / assets / presets / tools / serve) or the storyboard editor,
    // which lives under the tools entry.
    // `settings` is matched separately because its key lives in `systemNav`.
    const active =
      route.name === item.key ||
      (item.key === "tools" &&
        (route.name === "tools" ||
          route.name === "storyboard" ||
          route.name === "storyboard-home" ||
          route.name === "storyboard-recent")) ||
      (item.key === "settings" && route.name === "settings") ||
      (item.key === "overview" && route.name === "overview");
    const content = (
      <button
        key={item.key}
        type="button"
        className={clsx(
          "nav-item",
          active && "is-active",
          item.sub && "is-sub",
          collapsed && "is-icon-only",
        )}
        onClick={() => onNavigate(item.href)}
        aria-current={active ? "page" : undefined}
      >
        <span className="nav-icon">{item.icon}</span>
        {!collapsed && <span className="nav-label">{item.label}</span>}
        {!collapsed && item.badge && <span className="nav-badge">{item.badge}</span>}
      </button>
    );
    return collapsed ? (
      <Tooltip key={item.key} content={`${item.label}${item.badge ? ` · ${item.badge}` : ""}`} side="right">
        {content}
      </Tooltip>
    ) : (
      content
    );
  };

  return (
    <aside className={clsx("sidebar", collapsed && "is-collapsed")}>
      <div className="sidebar-head">
        <button type="button" className="brand" onClick={() => onNavigate("#/")} aria-label="回到总览">
          <BrandMark />
          {!collapsed && (
            <span className="brand-text">
              <span className="brand-name">Tela Desktop</span>
              <span className="brand-sub">Local H3 Workbench</span>
            </span>
          )}
        </button>
      </div>

      <nav className="sidebar-nav" aria-label="主导航">
        <div className="nav-group">
          {!collapsed && <div className="nav-group-title">工作区</div>}
          <button
            type="button"
            className={clsx("nav-item", route.name === "overview" && "is-active", collapsed && "is-icon-only")}
            onClick={() => onNavigate("#/")}
            aria-current={route.name === "overview" ? "page" : undefined}
          >
            <span className="nav-icon">
              <LayoutDashboard size={17} />
            </span>
            {!collapsed && <span className="nav-label">总览</span>}
            {!collapsed && <span className="nav-badge is-dot" aria-hidden />}
          </button>

          <div className={clsx("nav-parent-group", generateActive && "is-active-group")}>
            <button
              type="button"
              className={clsx(
                "nav-item nav-parent",
                collapsed && "is-icon-only",
                generateActive && "is-parent-active",
              )}
              onClick={() => {
                if (collapsed) toggle();
                else setGenerateOpen((value) => !value);
              }}
              aria-expanded={collapsed ? true : generateOpen}
              aria-label="视频生成"
            >
              <span className="nav-icon">
                <Sparkles size={17} />
              </span>
              {!collapsed && <span className="nav-label">视频生成</span>}
              {!collapsed && (
                <ChevronDown
                  size={14}
                  className={clsx("nav-chevron", !generateOpen && "is-closed")}
                  aria-hidden
                />
              )}
            </button>
            {(generateOpen || collapsed) && (
              <div className="nav-children">{generateChildren.map(renderItem)}</div>
            )}
          </div>

          <div className={clsx("nav-parent-group", audioActive && "is-active-group")}>
            <button
              type="button"
              className={clsx(
                "nav-item nav-parent",
                collapsed && "is-icon-only",
                audioActive && "is-parent-active",
              )}
              onClick={() => {
                if (collapsed) toggle();
                else setAudioOpen((value) => !value);
              }}
              aria-expanded={collapsed ? true : audioOpen}
              aria-label="音频"
            >
              <span className="nav-icon">
                <AudioLines size={17} />
              </span>
              {!collapsed && <span className="nav-label">音频</span>}
              {!collapsed && (
                <ChevronDown
                  size={14}
                  className={clsx("nav-chevron", !audioOpen && "is-closed")}
                  aria-hidden
                />
              )}
            </button>
            {(audioOpen || collapsed) && (
              <div className="nav-children">{audioChildren.map(renderItem)}</div>
            )}
          </div>

          {workspaceNav.map(renderItem)}
        </div>
        <div className="nav-group">
          {!collapsed && <div className="nav-group-title">系统</div>}
          {systemNav.map(renderItem)}
        </div>
      </nav>

      <div className="sidebar-foot">
        {!collapsed ? (
          <>
            <button type="button" className="sidebar-status" onClick={() => onNavigate(settingsHash("engine"))}>
              <span className="sidebar-status-row">
                <Cpu size={14} />
                <span className="truncate">{bootstrap.hardware.gpu.name || "未检测到 GPU"}</span>
              </span>
              <span className="sidebar-status-meta">
                {bootstrap.hardware.gpu.smArch || "—"} · {gb(bootstrap.hardware.gpu.memoryMb)}
              </span>
            </button>
            <button type="button" className="sidebar-status" onClick={() => onNavigate(settingsHash("engine"))}>
              <span className="sidebar-status-row">
                <span className={clsx("status-dot", readiness.level === "ok" ? "is-ok" : readiness.level === "warn" ? "is-warn" : "is-error")} />
                <span className="truncate">{engine ? `tela ${engine.version}` : "未安装引擎"}</span>
              </span>
              <span className="sidebar-status-meta">
                {engine ? (bootstrap.engine.external ? "外部链接" : "版本管理已启用") : "前往设置安装"}
              </span>
            </button>
          </>
        ) : (
          <div className="sidebar-foot-dots">
            <span className={clsx("status-dot", readiness.level === "ok" ? "is-ok" : readiness.level === "warn" ? "is-warn" : "is-error")} />
            <span className={clsx("status-dot", engine ? "is-ok" : "is-error")} />
          </div>
        )}
        <button
          type="button"
          className="collapse-btn"
          onClick={toggle}
          aria-label={collapsed ? "展开侧边栏" : "折叠侧边栏"}
        >
          {collapsed ? <ChevronRight size={15} /> : <ChevronLeft size={15} />}
          {!collapsed && <span>折叠</span>}
        </button>
      </div>
    </aside>
  );
}
