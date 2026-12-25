import clsx from "clsx";
import { Download, Play, ImageOff } from "lucide-react";
import { useState } from "react";
import { api, ApiError } from "../../lib/api";
import { bytes } from "../../lib/format";
import type { LibraryItem } from "../../lib/types";
import { toast } from "../../stores/toasts";
import { Badge, Button } from "../ui";

/** Image or video preview that degrades to a hint when the codec is missing. */
export function MediaPreview({ item, compact = false }: { item: LibraryItem; compact?: boolean }) {
  const [broken, setBroken] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [playFailed, setPlayFailed] = useState(false);
  const isVideo = item.kind === "video";
  const isImage = item.kind === "image";
  const isAudio =
    item.kind === "audio" || /\.(wav|mp3|flac|m4a|aac|ogg|opus)$/i.test(item.name);

  // WebView2 does not fire <a download> reliably. Use the native save dialog
  // and let the backend copy the indexed file, like the audio-job export.
  const exportItem = async () => {
    if (exporting) return;
    setExporting(true);
    try {
      const ext = (item.name.match(/\.[^.]+$/) || [""])[0];
      const picked = await api.pick({
        kind: "save",
        title: `导出 ${item.name}`,
        defaultName: item.name,
        filters: ext
          ? [{ label: `${ext.slice(1).toUpperCase()} 文件`, pattern: `*${ext}` }]
          : undefined,
      });
      const path = picked.paths[0] ?? "";
      if (!path) return;
      const result = await api.libraryExport(item.id, path);
      toast.success("已导出", `${result.path} · ${bytes(result.sizeBytes)}`);
    } catch (error) {
      toast.error("导出失败", error instanceof ApiError ? error.message : String(error));
    } finally {
      setExporting(false);
    }
  };

  if (!item.exists) {
    return (
      <div className="media-preview is-missing">
        <ImageOff size={20} />
        <span className="muted small">文件已不存在</span>
      </div>
    );
  }

  if (broken) {
    return (
      <div className="media-preview is-missing">
        <Play size={20} />
        <span className="muted small">无法在应用内预览，请用系统播放器打开</span>
      </div>
    );
  }

  if (isImage) {
    return (
      <img
        className={compact ? "media-thumb" : "media-full"}
        src={api.fileStreamUrl(item.path)}
        alt={item.name}
        loading="lazy"
        onError={() => setBroken(true)}
      />
    );
  }

  if (isVideo) {
    return (
      <video
        className={compact ? "media-thumb" : "media-full"}
        src={api.fileStreamUrl(item.path)}
        // Same cached frame as the grid; ignored by the browser when ffmpeg is
        // unavailable (the endpoint then answers 415) so playback still works.
        poster={api.fileThumbUrl(item.path, 512)}
        controls={!compact}
        // The work is already on disk; hide the native menu's 「下载」 so the
        // player cannot quietly save a second copy through the WebView.
        controlsList="nodownload"
        muted={compact}
        preload={compact ? "metadata" : "metadata"}
        onError={() => setBroken(true)}
      >
        <track kind="captions" />
      </video>
    );
  }

  return (
    <div className="media-preview is-missing">
      <Badge tone="neutral">{item.kind || "文件"}</Badge>
      <span className="muted small">
        {isAudio
          ? "点击「播放」在应用内试听，或导出文件"
          : "该类型没有内置预览"}
      </span>
      <div className="media-preview-actions">
        {isAudio && (
          <Button
            variant="ghost"
            size="sm"
            icon={<Play size={13} />}
            onClick={() => {
              setPlayFailed(false);
              setPlaying((current) => !current);
            }}
          >
            {playing ? "收起" : "播放"}
          </Button>
        )}
        <Button
          variant="ghost"
          size="sm"
          icon={<Download size={13} />}
          loading={exporting}
          onClick={() => void exportItem()}
        >
          导出
        </Button>
      </div>
      {isAudio && playing && !playFailed && (
        <audio
          className="media-preview-audio"
          controls
          autoPlay
          controlsList="nodownload"
          preload="metadata"
          src={api.fileStreamUrl(item.path)}
          onError={() => {
            setPlaying(false);
            setPlayFailed(true);
          }}
        >
          无法在应用内播放，请用系统播放器打开。
        </audio>
      )}
      {isAudio && playFailed && (
        <span className="muted small">
          无法在应用内播放，请用系统播放器打开；仍可导出。
        </span>
      )}
    </div>
  );
}

/** Grid card used by the library page. */
export function LibraryCard({
  item,
  active,
  onSelect,
  selectable = false,
  selected = false,
  onToggle,
}: {
  item: LibraryItem;
  active: boolean;
  onSelect: () => void;
  /** Batch mode: the card toggles selection instead of opening the detail. */
  selectable?: boolean;
  selected?: boolean;
  onToggle?: () => void;
}) {
  const meta = [
    item.width && item.height ? `${item.width}×${item.height}` : "",
    item.durationS ? `${item.durationS.toFixed(1)}s` : "",
  ]
    .filter(Boolean)
    .join(" · ");
  const isVideo = item.kind === "video";
  // Images always have a GDI+ thumbnail; videos only do when ffmpeg is
  // available. A 415 (or any decode failure) falls back to the placeholder
  // instead of leaving a blank tile.
  const wantsThumb = item.kind === "image" || isVideo;
  const [thumbFailed, setThumbFailed] = useState(false);

  const card = (
    <button
      type="button"
      className={clsx(
        "library-card",
        selectable ? selected && "is-picked" : active && "is-active",
      )}
      onClick={selectable ? () => onToggle?.() : onSelect}
      aria-pressed={selectable ? selected : active}
    >
      <span className="library-card-media">
        {wantsThumb && !thumbFailed ? (
          <img
            src={api.fileThumbUrl(item.path, 512)}
            alt={item.name}
            loading="lazy"
            onError={() => setThumbFailed(true)}
          />
        ) : (
          <span className="library-card-video">
            {item.kind === "image" ? <ImageOff size={20} /> : <Play size={22} />}
          </span>
        )}
        {isVideo && wantsThumb && !thumbFailed && (
          <span className="library-card-play" aria-hidden="true">
            <Play size={12} />
          </span>
        )}
        {item.favorite && <span className="library-card-fav">★</span>}
      </span>
      <span className="library-card-body">
        <span className="library-card-name" title={item.path}>
          {item.name}
        </span>
        <span className="library-card-meta muted small">{meta || item.kind}</span>
        {item.prompt && <span className="library-card-prompt">{item.prompt}</span>}
      </span>
    </button>
  );

  if (!selectable) return card;

  return (
    <div className={clsx("library-card-wrap", selected && "is-picked")}>
      {card}
      <label className="library-card-pick" title={`选择 ${item.name}`}>
        <input
          type="checkbox"
          checked={selected}
          onChange={() => onToggle?.()}
          aria-label={`选择 ${item.name}`}
        />
      </label>
    </div>
  );
}
