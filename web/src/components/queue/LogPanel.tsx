import { AlertTriangle, ChevronDown, ChevronRight, Copy, Download, Play, Terminal } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../../lib/api";
import { exportCommandScript } from "../../lib/exportCommand";
import type { JobLogLine } from "../../lib/types";
import { Badge, Button, CopyButton, Spinner } from "../ui";
import { bytes } from "../../lib/format";

const MAX_LINES = 5000;

export function LogPanel({
  lines,
  loading,
  autoScroll = true,
}: {
  lines: JobLogLine[];
  loading: boolean;
  autoScroll?: boolean;
}) {
  const [paused, setPaused] = useState(false);
  const [filter, setFilter] = useState<"all" | "error" | "warn">("all");
  const [query, setQuery] = useState("");
  const boxRef = useRef<HTMLPreElement | null>(null);

  const visible = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return lines
      .slice(-MAX_LINES)
      .filter((item) => {
        if (filter === "error" && item.level !== "error") return false;
        if (filter === "warn" && item.level !== "warn" && item.level !== "error") return false;
        if (needle && !item.line.toLowerCase().includes(needle)) return false;
        return true;
      });
  }, [filter, lines, query]);

  useEffect(() => {
    if (paused || !autoScroll) return;
    const box = boxRef.current;
    if (box) box.scrollTop = box.scrollHeight;
  }, [autoScroll, paused, visible.length]);

  const text = visible.map((item) => item.line).join("\n");

  return (
    <div className="log-panel">
      <div className="log-toolbar">
        <div className="segmented" role="tablist" aria-label="日志级别">
          {(
            [
              ["all", "全部"],
              ["warn", "警告以上"],
              ["error", "仅错误"],
            ] as const
          ).map(([value, label]) => (
            <button
              key={value}
              type="button"
              role="tab"
              aria-selected={filter === value}
              className={filter === value ? "is-active" : ""}
              onClick={() => setFilter(value)}
            >
              {label}
            </button>
          ))}
        </div>
        <input
          className="input log-search"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="搜索日志…"
          spellCheck={false}
          aria-label="搜索日志"
        />
        <span className="spacer" />
        <Button
          variant="ghost"
          size="sm"
          onClick={() => setPaused((value) => !value)}
          aria-pressed={paused}
        >
          {paused ? "继续滚动" : "暂停滚动"}
        </Button>
        <CopyButton value={text} label="复制" />
      </div>

      {loading && lines.length === 0 ? (
        <div className="cmd-loading">
          <Spinner size={14} /> 正在读取日志…
        </div>
      ) : visible.length === 0 ? (
        <div className="cmd-loading muted">{lines.length === 0 ? "还没有输出" : "没有匹配的行"}</div>
      ) : (
        <pre className="log-view" ref={boxRef} tabIndex={0} aria-label="任务日志">
          {visible.map((item) => (
            <span key={item.seq} className={`log-line is-${item.level}`}>
              <span className="log-seq">{item.seq}</span>
              {item.line}
              {"\n"}
            </span>
          ))}
        </pre>
      )}

      <div className="log-foot muted small">
        共 {lines.length} 行{lines.length > MAX_LINES ? `（仅显示最近 ${MAX_LINES} 行）` : ""}
        {paused ? " · 已暂停自动滚动" : ""}
      </div>
    </div>
  );
}

export function ErrorCard({
  error,
  exitCode,
  rawTail,
}: {
  error: { code: string; message: string; detail: string; hint: string };
  exitCode: number | null;
  rawTail: string;
}) {
  const [expanded, setExpanded] = useState(false);
  return (
    <div className="job-error">
      <div className="job-error-head">
        <AlertTriangle size={15} />
        <span className="job-error-message">{error.message}</span>
        <Badge tone="danger">{error.code}</Badge>
        {exitCode !== null && <span className="muted small">退出码 {exitCode}</span>}
      </div>
      {error.hint && <p className="job-error-hint">{error.hint}</p>}
      {(error.detail || rawTail) && (
        <>
          <button type="button" className="job-error-toggle" onClick={() => setExpanded((value) => !value)} aria-expanded={expanded}>
            {expanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
            {expanded ? "收起原始输出" : "展开原始输出"}
          </button>
          {expanded && (
            <pre className="job-error-detail">{error.detail || rawTail}</pre>
          )}
        </>
      )}
    </div>
  );
}

export function ArtifactList({
  artifacts,
  onReveal,
}: {
  artifacts: { path: string; sizeBytes: number; kind: string }[];
  onReveal?: () => void;
}) {
  const [broken, setBroken] = useState<Record<string, boolean>>({});
  const [audition, setAudition] = useState<string | null>(null);
  if (artifacts.length === 0) return <p className="muted small">没有产物文件。</p>;
  return (
    <ul className="artifact-list">
      {artifacts.map((item) => {
        const isImage = item.kind === "image" || /\.(png|jpe?g|webp|gif|bmp)$/i.test(item.path);
        const isVideo = !isImage && /\.(mp4|webm|mov|m4v|mkv)$/i.test(item.path);
        const isAudio =
          !isImage &&
          !isVideo &&
          (item.kind.toLowerCase() === "audio" ||
            /\.(wav|mp3|flac|m4a|aac|ogg|opus)$/i.test(item.path));
        const auditioning = isAudio && audition === item.path;
        return (
          <li key={item.path} className="artifact-row">
            <span className="badge badge-neutral">{item.kind}</span>
            <span className="mono truncate artifact-path" title={item.path}>
              {item.path}
            </span>
            <span className="muted small">{bytes(item.sizeBytes)}</span>
            <CopyButton value={item.path} label="路径" />
            {isAudio && !broken[item.path] && (
              <Button
                variant="ghost"
                size="sm"
                icon={<Play size={12} />}
                onClick={() => setAudition(auditioning ? null : item.path)}
              >
                {auditioning ? "收起" : "试听"}
              </Button>
            )}
            {onReveal && (
              <Button variant="ghost" size="sm" onClick={onReveal}>
                定位
              </Button>
            )}
            {(isImage || isVideo) && !broken[item.path] && (
              <div className="artifact-preview">
                {isImage ? (
                  <img
                    src={api.thumbUrl(item.path)}
                    alt={item.path}
                    loading="lazy"
                    onError={() => setBroken((prev) => ({ ...prev, [item.path]: true }))}
                  />
                ) : (
                  <video
                    src={api.mediaUrl(item.path)}
                    controls
                    // The native Chromium menu's 「下载」 entry is hidden: the
                    // artefact already lives on this machine, and the shell's
                    // own actions (定位 / 打开) are the supported paths. The
                    // browser download bubble would otherwise write a second
                    // copy into the WebView download folder.
                    controlsList="nodownload"
                    preload="metadata"
                    onError={() => setBroken((prev) => ({ ...prev, [item.path]: true }))}
                  >
                    无法在应用内播放，请用系统播放器打开。
                  </video>
                )}
              </div>
            )}
            {auditioning && !broken[item.path] && (
              <div className="artifact-preview artifact-preview-audio">
                <audio
                  controls
                  autoPlay
                  controlsList="nodownload"
                  preload="metadata"
                  src={api.mediaUrl(item.path)}
                  onError={() => {
                    setBroken((prev) => ({ ...prev, [item.path]: true }));
                    setAudition(null);
                  }}
                >
                  无法在应用内试听，请用系统播放器打开。
                </audio>
              </div>
            )}
            {broken[item.path] && (
              <p className="muted small">
                {isAudio ? "无法在应用内试听" : "无法在应用内预览"}，请用系统播放器打开。
              </p>
            )}
          </li>
        );
      })}
    </ul>
  );
}

export function CommandBlock({ argv, display, jobId }: { argv: string[]; display: string; jobId?: string }) {
  const [exporting, setExporting] = useState<"ps1" | "bat" | null>(null);

  const runExport = async (format: "ps1" | "bat") => {
    if (!jobId) return;
    setExporting(format);
    try {
      await exportCommandScript({ jobId, format });
    } finally {
      setExporting(null);
    }
  };

  return (
    <div className="cmd-block-wrap">
      <div className="row gap-2">
        <Terminal size={13} />
        <span className="muted small">{argv.length} 项参数</span>
        <span className="spacer" />
        <CopyButton value={display} label="复制命令" />
        {jobId && (
          <>
            <Button
              variant="ghost"
              size="sm"
              icon={<Download size={13} />}
              onClick={() => void runExport("ps1")}
              loading={exporting === "ps1"}
              disabled={exporting !== null}
            >
              导出 .ps1
            </Button>
            <Button
              variant="ghost"
              size="sm"
              icon={<Download size={13} />}
              onClick={() => void runExport("bat")}
              loading={exporting === "bat"}
              disabled={exporting !== null}
            >
              导出 .bat
            </Button>
          </>
        )}
      </div>
      <pre className="cmd-block mono">{display}</pre>
    </div>
  );
}

export function CopyIcon() {
  return <Copy size={13} />;
}
