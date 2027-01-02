import { useCallback, useEffect, useRef, useState } from "react";
import { Scissors, Square, Play } from "lucide-react";
import { api } from "../../lib/api";
import { Button, Modal } from "../ui";

const HANDLE_PX = 9;
const MIN_GAP = 0.05;

type DragTarget = "start" | "end" | null;

function fmtTime(t: number): string {
  if (!Number.isFinite(t) || t < 0) t = 0;
  const m = Math.floor(t / 60);
  const s = t - m * 60;
  return `${String(m).padStart(2, "0")}:${s.toFixed(1).padStart(4, "0")}`;
}

/**
 * Waveform cutter for a chosen audio file. Decodes the source in the browser,
 * lets the user drag a selection, audition just the slice, and then asks the
 * backend to ffmpeg-cut it into a WAV under the data root. The trimmed clip
 * path is handed back to the parent form.
 *
 * ``preserveQuality`` keeps the source sample rate and channels; callers that
 * feed a rendered soundtrack (MV) pass it so the song is not downsampled to the
 * 16 kHz mono speech format.
 */
export function AudioTrimDialog({
  open,
  sourcePath,
  onClose,
  onTrimmed,
  preserveQuality = false,
}: {
  open: boolean;
  sourcePath: string;
  onClose: () => void;
  onTrimmed: (path: string) => void;
  preserveQuality?: boolean;
}) {
  const [buffer, setBuffer] = useState<AudioBuffer | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [sel, setSel] = useState<[number, number]>([0, 0]);
  const [busy, setBusy] = useState(false);
  const [playing, setPlaying] = useState(false);

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const sourceRef = useRef<AudioBufferSourceNode | null>(null);
  const draggingRef = useRef<DragTarget>(null);
  const selRef = useRef<[number, number]>(sel);
  selRef.current = sel;

  const stopPlayback = useCallback(() => {
    const src = sourceRef.current;
    if (src) {
      try {
        src.onended = null;
        src.stop();
      } catch {
        /* already stopped */
      }
      sourceRef.current = null;
    }
    setPlaying(false);
  }, []);

  // Decode the source whenever the dialog opens with a fresh path.
  useEffect(() => {
    if (!open || !sourcePath) return;
    let cancelled = false;
    setLoading(true);
    setError("");
    setBuffer(null);
    setPlaying(false);

    const ctx = new AudioContext();
    fetch(api.mediaUrl(sourcePath))
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.arrayBuffer();
      })
      .then((ab) => ctx.decodeAudioData(ab))
      .then((buf) => {
        if (cancelled) {
          void ctx.close();
          return;
        }
        audioCtxRef.current = ctx;
        setBuffer(buf);
        setSel([0, buf.duration]);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : String(err));
        setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [open, sourcePath]);

  // Tear down the playing source and context on close/unmount.
  useEffect(() => {
    if (!open) {
      stopPlayback();
    }
  }, [open, stopPlayback]);

  useEffect(() => {
    return () => {
      void audioCtxRef.current?.close();
      audioCtxRef.current = null;
    };
  }, []);

  const draw = useCallback(() => {
    const canvas = canvasRef.current;
    const buf = buffer;
    if (!canvas || !buf) return;
    const dpr = window.devicePixelRatio || 1;
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (width === 0 || height === 0) return;
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    const g = canvas.getContext("2d");
    if (!g) return;
    g.scale(dpr, dpr);
    g.clearRect(0, 0, width, height);

    const channels: Float32Array[] = [];
    for (let c = 0; c < buf.numberOfChannels; c += 1) {
      channels.push(buf.getChannelData(c));
    }
    const buckets = Math.max(64, Math.floor(width / 3));
    const peaks = new Array<number>(buckets).fill(0);
    const perBucket = Math.max(1, Math.floor(buf.length / buckets));
    for (let b = 0; b < buckets; b += 1) {
      let peak = 0;
      const start = b * perBucket;
      const end = Math.min(buf.length, start + perBucket);
      for (let i = start; i < end; i += Math.max(1, Math.floor(perBucket / 64))) {
        for (const ch of channels) {
          const v = Math.abs(ch[i] || 0);
          if (v > peak) peak = v;
        }
      }
      peaks[b] = peak;
    }

    // Canvas 2D does not resolve CSS variables in fillStyle/strokeStyle, so
    // read the computed theme colours explicitly instead of passing `var(--…)`.
    const cs = getComputedStyle(canvas);
    const waveActive = cs.getPropertyValue("--trim-wave-active").trim() || "#5ce092";
    const waveIdle = cs.getPropertyValue("--trim-wave-idle").trim() || "#4f9e66";
    const selection = cs.getPropertyValue("--trim-selection").trim() || "rgba(92,224,146,0.1)";
    const handle = cs.getPropertyValue("--trim-handle").trim() || "#93ecb6";

    const [s, e] = selRef.current;
    const toX = (t: number) => (t / buf.duration) * width;
    const center = height / 2;
    const barW = Math.max(1, width / buckets - 1);

    for (let b = 0; b < buckets; b += 1) {
      const x = toX((b / buckets) * buf.duration);
      const barH = Math.max(2, peaks[b] * (height * 0.9));
      const inSel = x >= toX(s) && x <= toX(e);
      g.fillStyle = inSel ? waveActive : waveIdle;
      g.fillRect(x, center - barH / 2, barW, barH);
    }

    // Selection shading + handles.
    g.fillStyle = selection;
    g.fillRect(toX(s), 0, toX(e) - toX(s), height);
    g.strokeStyle = handle;
    g.lineWidth = 2;
    for (const t of [s, e]) {
      const x = toX(t);
      g.beginPath();
      g.moveTo(x, 0);
      g.lineTo(x, height);
      g.stroke();
    }
  }, [buffer]);

  useEffect(() => {
    draw();
  }, [draw, sel]);

  const timeToX = (t: number) => {
    if (!buffer) return 0;
    return (t / buffer.duration) * (canvasRef.current?.clientWidth || 0);
  };
  const xToTime = (x: number) => {
    if (!buffer) return 0;
    const w = canvasRef.current?.clientWidth || 1;
    return Math.min(buffer.duration, Math.max(0, (x / w) * buffer.duration));
  };

  const pickTarget = (x: number): DragTarget => {
    if (!buffer) return null;
    const xs = timeToX(sel[0]);
    const xe = timeToX(sel[1]);
    if (Math.abs(x - xs) <= HANDLE_PX) return "start";
    if (Math.abs(x - xe) <= HANDLE_PX) return "end";
    // Otherwise move the nearer handle.
    return Math.abs(x - xs) <= Math.abs(x - xe) ? "start" : "end";
  };

  const onPointerDown = (ev: React.PointerEvent<HTMLCanvasElement>) => {
    if (!buffer) return;
    const rect = ev.currentTarget.getBoundingClientRect();
    const x = ev.clientX - rect.left;
    draggingRef.current = pickTarget(x);
    ev.currentTarget.setPointerCapture(ev.pointerId);
  };

  const onPointerMove = (ev: React.PointerEvent<HTMLCanvasElement>) => {
    const drag = draggingRef.current;
    if (!drag || !buffer) return;
    const rect = ev.currentTarget.getBoundingClientRect();
    const t = xToTime(ev.clientX - rect.left);
    setSel(([s, e]) => {
      if (drag === "start") {
        const ns = Math.min(t, e - MIN_GAP);
        return [Math.max(0, ns), e];
      }
      const ne = Math.max(t, s + MIN_GAP);
      return [s, Math.min(buffer.duration, ne)];
    });
  };

  const onPointerUp = () => {
    draggingRef.current = null;
  };

  const audition = () => {
    const ctx = audioCtxRef.current;
    const buf = buffer;
    if (!ctx || !buf) return;
    void ctx.resume();
    stopPlayback();
    const [s, e] = sel;
    const src = ctx.createBufferSource();
    src.buffer = buf;
    src.connect(ctx.destination);
    src.onended = () => {
      setPlaying(false);
      sourceRef.current = null;
    };
    src.start(0, s, Math.max(0.05, e - s));
    sourceRef.current = src;
    setPlaying(true);
  };

  const confirmTrim = async () => {
    if (!buffer || busy) return;
    setBusy(true);
    setError("");
    try {
      const result = await api.audioTrim({
        sourcePath,
        startSec: sel[0],
        endSec: sel[1],
        preserveQuality,
      });
      onTrimmed(result.path);
      onClose();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const [s, e] = sel;

  return (
    <Modal
      open={open}
      onOpenChange={(next) => {
        if (!next && !busy) onClose();
      }}
      title={
        <span className="row gap-2">
          <Scissors size={18} /> 裁剪音频
        </span>
      }
      description="拖动两侧手柄选择保留区间，可先试听，确认后裁剪为新的音频片段。"
      size="lg"
      preventClose={busy}
      closeOnOverlayClick={false}
      footer={
        <>
          <span className="trim-range-label">
            选区 {fmtTime(s)} – {fmtTime(e)} · 时长 {(e - s).toFixed(1)} s
          </span>
          <span className="spacer" />
          <Button variant="secondary" onClick={onClose} disabled={busy}>
            取消
          </Button>
          <Button variant="primary" onClick={confirmTrim} loading={busy} disabled={!buffer}>
            裁剪并使用
          </Button>
        </>
      }
    >
      {loading && <div className="trim-status">正在解码音频…</div>}
      {error && !loading && <div className="trim-status trim-error">{error}</div>}
      {!loading && !error && (
        <>
          <canvas
            ref={canvasRef}
            className="trim-waveform"
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerCancel={onPointerUp}
          />
          <div className="trim-controls">
            <Button
              variant="secondary"
              size="sm"
              icon={playing ? <Square size={14} /> : <Play size={14} />}
              onClick={playing ? stopPlayback : audition}
              disabled={!buffer}
            >
              {playing ? "停止试听" : "试听选区"}
            </Button>
            <span className="trim-hint">点击波形或拖动手柄调整起止位置</span>
          </div>
        </>
      )}
    </Modal>
  );
}
