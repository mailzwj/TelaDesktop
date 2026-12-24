import { useMutation } from "@tanstack/react-query";
import { AudioWaveform, Play, Sparkles, UserRound } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "../lib/api";
import { useAudioStatus, useJob } from "../lib/queries";
import { basename } from "../lib/format";
import type { AudioModelStatus } from "../lib/types";
import { PathPicker } from "../components/PathPicker";
import { AudioJobPanel } from "../components/audio/AudioJobPanel";
import { AudioStatusCard } from "../components/audio/AudioStatusCard";
import {
  Button,
  Card,
  CardBody,
  CardHeader,
  InlineAlert,
  Input,
  Select,
  usePageMeta,
} from "../components/ui";
import { toast } from "../stores/toasts";

const MAX_TEXT = 1000;
const MAX_REFERENCE_TEXT = 1000;
const DEFAULT_TTS_MODEL = "IndexTTS2.5-GGUF";
const FALLBACK_LANGUAGES = ["zh", "en", "ja", "es", "ar"];

const LANGUAGE_LABELS: Record<string, string> = {
  auto: "自动判断",
  zh: "中文",
  en: "English",
  yue: "粤语",
  ja: "日本語",
  ko: "한국어",
  fr: "Français",
  de: "Deutsch",
  es: "Español",
  it: "Italiano",
  pt: "Português",
  ru: "Русский",
  ar: "العربية",
};

function modelLabel(model: AudioModelStatus): string {
  const title = model.displayName || model.directory;
  const directory = title !== model.directory ? `（${model.directory}）` : "";
  const family = model.family ? ` · ${model.family}` : "";
  return `${title}${directory}${family}`;
}

/** `#/audio/clone` — read target text in the timbre of a reference recording. */
export function AudioClonePage({ onNavigate }: { onNavigate: (hash: string) => void }) {
  usePageMeta("音色克隆", "用参考音色朗读目标文本，输出 WAV");
  const statusQuery = useAudioStatus();
  const status = statusQuery.data;
  const [referencePath, setReferencePath] = useState("");
  const [referenceText, setReferenceText] = useState("");
  const [referenceTextAuto, setReferenceTextAuto] = useState(false);
  const [extractJobId, setExtractJobId] = useState<string | null>(null);
  const extractHandled = useRef<string | null>(null);
  const [text, setText] = useState("");
  const [language, setLanguage] = useState("auto");
  const [seed, setSeed] = useState("");
  const [model, setModel] = useState("");
  const [jobId, setJobId] = useState<string | null>(null);

  const clones = status?.models.clones ?? [];
  const selectedModel = clones.find((item) => item.directory === model);
  const requiresReferenceText = selectedModel?.requiresReferenceText ?? false;
  // ``null`` means an older checkpoint did not describe its request options.
  const modelUsesReferenceText = selectedModel
    ? (selectedModel.requestOptions?.includes("reference_text") ?? null)
    : null;
  const supportsLanguage = selectedModel?.supportsLanguage ?? true;
  const supportsSeed = selectedModel?.supportsSeed ?? true;
  const languageCodes = selectedModel?.languages.length ? selectedModel.languages : FALLBACK_LANGUAGES;
  const languages = supportsLanguage
    ? [
        { value: "auto", label: LANGUAGE_LABELS.auto },
        ...languageCodes
          .filter((code) => code !== "auto")
          .map((code) => ({ value: code, label: LANGUAGE_LABELS[code] ?? code })),
      ]
    : [{ value: "auto", label: "自动判断（模型自行识别）" }];

  // A model can disappear (folder removed, rescan) or first appear after the
  // page opens; keep the selection valid and prefer the original IndexTTS2.5
  // checkpoint when several TTS models are installed.
  useEffect(() => {
    if (!status) return;
    const available = status.models.clones;
    if (!available.length) {
      setModel("");
      return;
    }
    setModel((current) => {
      if (available.some((item) => item.directory === current)) return current;
      const preferred =
        available.find((item) => item.directory === DEFAULT_TTS_MODEL) ?? available[0];
      return preferred.directory;
    });
  }, [status]);

  // Switching to a model with a narrower language set must not send a
  // language the new model does not advertise.  CosyVoice3, for example,
  // detects the language itself and rejects a `--language` request option.
  useEffect(() => {
    const allowed = new Set(supportsLanguage ? ["auto", ...languageCodes] : ["auto"]);
    if (!allowed.has(language)) setLanguage("auto");
  }, [languageCodes, language, supportsLanguage]);

  const depOk = status?.dependency.state === "ok";
  const asrOk = Boolean(status?.models.asr.installed);
  const cloneOk = Boolean(selectedModel?.installed);
  const charCount = Array.from(text).length;
  const overLimit = charCount > MAX_TEXT;
  const referenceChars = Array.from(referenceText).length;
  const referenceOverLimit = referenceChars > MAX_REFERENCE_TEXT;
  const referenceTextOk = !requiresReferenceText || referenceText.trim().length > 0;
  const serveBlocked = Boolean(status?.serveRunning);
  const canSubmit =
    depOk &&
    cloneOk &&
    referencePath.trim().length > 0 &&
    text.trim().length > 0 &&
    referenceTextOk &&
    !overLimit &&
    !referenceOverLimit &&
    !serveBlocked;

  const submit = useMutation({
    mutationFn: () =>
      api.audioClone({
        referencePath: referencePath.trim(),
        text,
        language,
        seed:
          !supportsSeed || seed.trim() === "" || Number.isNaN(Number(seed))
            ? null
            : Math.max(0, Math.trunc(Number(seed))),
        title: "音色克隆",
        model,
        referenceText: referenceText.trim(),
      }),
    onSuccess: (result) => {
      setJobId(result.job.id);
      toast.success("音色克隆任务已入队", "长文本会自动分段，完成时间取决于文本长度");
    },
    onError: (err) => toast.error("无法开始音色克隆", err instanceof ApiError ? err.message : String(err)),
  });

  // Reference extraction reuses the normal ASR job pipeline: it is serialized
  // with renders, visible in the queue, and cancellable there.  The small
  // helper below only reads the finished transcript back into the field.
  const extract = useMutation({
    mutationFn: () =>
      api.audioAsr({
        sourcePath: referencePath.trim(),
        language: "auto",
        outputFormat: "text",
        title: `提取参考内容 · ${basename(referencePath)}`,
      }),
    onSuccess: (result) => {
      extractHandled.current = null;
      setExtractJobId(result.job.id);
    },
    onError: (err) => toast.error("无法提取参考内容", err instanceof ApiError ? err.message : String(err)),
  });

  const extractJobQuery = useJob(extractJobId);
  const extractJob = extractJobQuery.data;
  const extractStatus = extractJob?.status;
  const extractError = extractJob?.error;
  const extractBusy = extract.isPending || extractJobId !== null;
  const canExtract = Boolean(referencePath.trim()) && depOk && asrOk && !serveBlocked && !extractBusy;

  useEffect(() => {
    if (!extractJobId || !extractStatus || extractHandled.current === extractJobId) return;
    if (extractStatus === "succeeded") {
      const id = extractJobId;
      let cancelled = false;
      void (async () => {
        try {
          const response = await fetch(api.audioFileUrl(id, "transcript.txt"), {
            credentials: "same-origin",
          });
          if (!response.ok) throw new Error(`HTTP ${response.status}`);
          const value = (await response.text()).replace(/^\uFEFF/, "").trim();
          if (cancelled) return;
          // Mark only after the fetch finishes: React StrictMode runs the
          // effect twice in development, and an early mark would let the
          // cleanup cancel the only fetch while blocking its replacement.
          extractHandled.current = id;
          setReferenceText(value);
          setReferenceTextAuto(true);
          toast.success(
            "已提取参考内容",
            value ? "可手动核对或修改后再开始克隆" : "参考音频里没有识别到文字，请手动填写",
          );
        } catch (err) {
          if (!cancelled) {
            toast.error("读取参考内容失败", err instanceof Error ? err.message : String(err));
          }
        } finally {
          if (!cancelled) setExtractJobId(null);
        }
      })();
      return () => {
        cancelled = true;
      };
    }
    if (extractStatus === "failed" || extractStatus === "cancelled" || extractStatus === "interrupted") {
      extractHandled.current = extractJobId;
      if (extractStatus === "failed") {
        toast.error("提取参考内容失败", extractError?.message || extractError?.detail || "请查看队列详情");
      } else {
        toast.info("参考内容提取已中止", extractStatus === "cancelled" ? "任务已取消" : "任务被中断");
      }
      setExtractJobId(null);
    }
  }, [extractError?.detail, extractError?.message, extractJobId, extractStatus]);

  const changeReference = (next: string) => {
    if (next.trim() !== referencePath.trim()) {
      // The transcript belongs to the previous recording; drop an automatic
      // one, but keep text the user typed themselves.
      setExtractJobId(null);
      extractHandled.current = null;
      if (referenceTextAuto) {
        setReferenceText("");
        setReferenceTextAuto(false);
      }
    }
    setReferencePath(next);
  };

  const referenceHint = extractBusy
    ? "正在提取参考音频里的文字内容，完成后会自动填入。"
    : referenceTextAuto
      ? "已从当前参考音色提取，可手动核对或修改。"
      : !referencePath.trim()
        ? "选择参考音色后可一键提取其中的语音内容。"
        : !asrOk
          ? "未检测到 Qwen3-ASR 模型，无法自动提取；请手动填写参考内容。"
          : requiresReferenceText && !referenceText.trim()
            ? "当前模型必须填写参考内容，才能正确克隆音色。"
            : modelUsesReferenceText === false
              ? "当前模型不使用参考内容，可留空；内容仍会随任务保存。"
              : "参考音频里说的文字；部分模型（如 F5-TTS / Qwen3 TTS / CosyVoice3）用它提升克隆还原度。";

  return (
    <div className="page audio-page">
      <div className="dub-head">
        <div className="dub-head-title">
          <h2>
            <AudioWaveform size={18} /> 音色克隆
          </h2>
          <p className="muted small">
            上传参考音色、参考内容与目标文本（最多 {MAX_TEXT} 字），使用 audio.cpp 的 TTS 模型以参考音色朗读，输出 WAV 到输出目录的 audio/clone 下。
          </p>
        </div>
        <div className="dub-head-actions">
          <Button
            variant="primary"
            icon={<Play size={14} />}
            loading={submit.isPending}
            disabled={!canSubmit || extractBusy}
            title={extractBusy ? "正在提取参考内容，完成后可开始克隆" : undefined}
            onClick={() => submit.mutate()}
          >
            开始克隆
          </Button>
        </div>
      </div>

      {serveBlocked && (
        <InlineAlert tone="warn" title="tela serve 正在运行">
          音频推理与 tela serve 共用同一块 GPU；请先到「服务」页停止 serve 再开始克隆。
        </InlineAlert>
      )}

      <div className="audio-grid">
        <div className="audio-main">
          <Card>
            <CardHeader
              title="参考音色与文本"
              subtitle="建议参考音色 5–15 秒、单人、无背景音乐"
              icon={<UserRound size={18} />}
            />
            <CardBody>
              <label className="field">
                <span className="field-label">克隆模型</span>
                <Select value={model} onChange={(event) => setModel(event.target.value)} disabled={!clones.length}>
                  {clones.map((item) => (
                    <option key={item.directory} value={item.directory}>
                      {modelLabel(item)}
                    </option>
                  ))}
                </Select>
                <span className="field-hint">
                  {selectedModel
                    ? `audio.cpp 家族：${selectedModel.family || "自动识别"}；从 ${status?.models.ttsRoot || "audio_models/tts"} 检测到 ${clones.length} 个可用模型。`
                    : `未检测到可用模型。请把 TTS 模型目录放到 ${status?.models.ttsRoot || "audio_models/tts"}（每个模型一个子目录，内含 GGUF 权重）。`}
                </span>
              </label>

              <label className="field">
                <span className="field-label">参考音色</span>
                <PathPicker
                  value={referencePath}
                  onChange={changeReference}
                  kind="file"
                  title="选择参考音色音频"
                  filters={[{ label: "音频", pattern: "*.wav;*.mp3;*.flac;*.m4a;*.aac;*.ogg;*.opus" }]}
                  hint="上传后会统一转为 16 kHz 单声道 WAV 再交给 audio.cpp。"
                />
              </label>

              <div className="field">
                <div className="field-head">
                  <span className="field-label">参考内容</span>
                  <Button
                    variant="ghost"
                    size="sm"
                    icon={<Sparkles size={13} />}
                    loading={extractBusy}
                    disabled={!canExtract}
                    onClick={() => extract.mutate()}
                    title={!referencePath.trim() ? "先选择参考音色音频" : undefined}
                  >
                    提取音频内容
                  </Button>
                </div>
                <textarea
                  className="input textarea"
                  rows={2}
                  value={referenceText}
                  onChange={(event) => {
                    setReferenceText(event.target.value);
                    setReferenceTextAuto(false);
                  }}
                  placeholder="参考音频里说的文字内容（可选，最多 1000 字）"
                />
                <span className={`field-hint ${referenceOverLimit ? "warn-text" : ""}`}>
                  {referenceHint}
                  {referenceChars > 0
                    ? ` ${referenceChars} / ${MAX_REFERENCE_TEXT} 字${referenceOverLimit ? "，已超出上限" : ""}`
                    : ""}
                </span>
              </div>

              <label className="field">
                <span className="field-label">目标文本</span>
                <textarea
                  className="input textarea"
                  rows={8}
                  value={text}
                  onChange={(event) => setText(event.target.value)}
                  placeholder="输入要让参考音色朗读的文本（最多 1000 字）"
                />
                <span className={`field-hint ${overLimit ? "warn-text" : ""}`}>
                  {charCount} / {MAX_TEXT} 字
                  {overLimit ? "，已超出上限" : "；长文本会自动分段合成，稳定优先"}
                </span>
              </label>

              <div className="audio-form-row">
                <label className="field">
                  <span className="field-label">语言</span>
                  <Select
                    value={language}
                    onChange={(event) => setLanguage(event.target.value)}
                    disabled={!supportsLanguage}
                  >
                    {languages.map((item) => (
                      <option key={item.value} value={item.value}>
                        {item.label}
                      </option>
                    ))}
                  </Select>
                  {!supportsLanguage && (
                    <span className="field-hint">当前模型不接收语言参数，由模型根据文本自行识别。</span>
                  )}
                </label>
                <label className="field">
                  <span className="field-label">随机种子（可选）</span>
                  <Input
                    value={seed}
                    onChange={(event) => setSeed(event.target.value)}
                    placeholder={supportsSeed ? "留空随机" : "当前模型不支持"}
                    inputMode="numeric"
                    disabled={!supportsSeed}
                  />
                  <span className="field-hint">
                    {supportsSeed ? "填写后便于复现；留空每次随机。" : "当前模型不接收随机种子参数。"}
                  </span>
                </label>
              </div>
            </CardBody>
          </Card>

          <AudioJobPanel jobId={jobId} kind="clone" onNavigate={onNavigate} />
        </div>

        <aside className="audio-side">
          <AudioStatusCard status={status} loading={statusQuery.isLoading} models={["clone"]} onNavigate={onNavigate} />
        </aside>
      </div>
    </div>
  );
}
