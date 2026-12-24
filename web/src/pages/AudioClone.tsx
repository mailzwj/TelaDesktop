import { useMutation } from "@tanstack/react-query";
import { AudioWaveform, Play, UserRound } from "lucide-react";
import { useEffect, useState } from "react";
import { api, ApiError } from "../lib/api";
import { useAudioStatus } from "../lib/queries";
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
  const [text, setText] = useState("");
  const [language, setLanguage] = useState("auto");
  const [seed, setSeed] = useState("");
  const [model, setModel] = useState("");
  const [jobId, setJobId] = useState<string | null>(null);

  const clones = status?.models.clones ?? [];
  const selectedModel = clones.find((item) => item.directory === model);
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
  const cloneOk = Boolean(selectedModel?.installed);
  const charCount = Array.from(text).length;
  const overLimit = charCount > MAX_TEXT;
  const serveBlocked = Boolean(status?.serveRunning);
  const canSubmit =
    depOk &&
    cloneOk &&
    referencePath.trim().length > 0 &&
    text.trim().length > 0 &&
    !overLimit &&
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
      }),
    onSuccess: (result) => {
      setJobId(result.job.id);
      toast.success("音色克隆任务已入队", "长文本会自动分段，完成时间取决于文本长度");
    },
    onError: (err) => toast.error("无法开始音色克隆", err instanceof ApiError ? err.message : String(err)),
  });

  return (
    <div className="page audio-page">
      <div className="dub-head">
        <div className="dub-head-title">
          <h2>
            <AudioWaveform size={18} /> 音色克隆
          </h2>
          <p className="muted small">
            上传参考音色并填写目标文本（最多 {MAX_TEXT} 字），使用 audio.cpp 的 TTS 模型以参考音色朗读，输出 WAV 到输出目录的 audio/clone 下。
          </p>
        </div>
        <div className="dub-head-actions">
          <Button
            variant="primary"
            icon={<Play size={14} />}
            loading={submit.isPending}
            disabled={!canSubmit}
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
                  onChange={setReferencePath}
                  kind="file"
                  title="选择参考音色音频"
                  filters={[{ label: "音频", pattern: "*.wav;*.mp3;*.flac;*.m4a;*.aac;*.ogg;*.opus" }]}
                  hint="上传后会统一转为 16 kHz 单声道 WAV 再交给 audio.cpp。"
                />
              </label>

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
