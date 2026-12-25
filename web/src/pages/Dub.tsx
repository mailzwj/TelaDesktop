import { useMutation } from "@tanstack/react-query";
import { Film, Mic, Play, Plus, Sparkles, Trash2, TriangleAlert, Wand2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api, ApiError } from "../lib/api";
import { diffusionOptions, roleOptions } from "../lib/modelOptions";
import { PathPicker } from "../components/PathPicker";
import { DubPromptDialog } from "../components/prompt/DubPromptDialog";
import {
  Badge,
  Button,
  Card,
  CardBody,
  IconButton,
  Input,
  Select,
  Spinner,
  usePageMeta,
} from "../components/ui";
import { useCommandPreview, useModels, useValidation } from "../lib/queries";
import { queueHash } from "../lib/router";
import { toast } from "../stores/toasts";
import type { Spec } from "../lib/types";

/**
 * Validation and the command preview are keyed by the whole spec, so without a
 * pause every keystroke would start a new query with no data and flash the
 * right rail back to "（准备中）". Debounce the backend round-trips and keep the
 * previous answer on screen while the next one is in flight.
 */
const PREVIEW_DEBOUNCE_MS = 300;

/**
 * `#/tools/dub` — regenerate only the audio track of an existing video.
 *
 * The engine is invoked with `--dub <source>` and *without* size/frames, so the
 * source video decides geometry and frame count; `-c:v copy` keeps the picture
 * untouched. The page is intentionally narrower than the workbench: one video,
 * a prompt, a checkpoint and the audio/output knobs that make sense.
 */
export function DubPage({ onNavigate }: { onNavigate: (hash: string) => void }) {
  usePageMeta("配音", "保留画面，只重新生成声音");
  const [spec, setSpec] = useState<Spec | null>(null);
  const [error, setError] = useState("");
  const [aiOpen, setAiOpen] = useState(false);
  const modelsQuery = useModels();
  const [debounced, setDebounced] = useState<Spec | null>(null);
  const validation = useValidation(debounced, { keepPrevious: true });
  const preview = useCommandPreview(debounced, Boolean(debounced), { keepPrevious: true });

  useEffect(() => {
    if (!spec) {
      setDebounced(null);
      return;
    }
    const timer = window.setTimeout(() => setDebounced(spec), PREVIEW_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [spec]);

  useEffect(() => {
    let cancelled = false;
    api
      .defaults("dub")
      .then((result) => {
        if (!cancelled) setSpec(result.spec);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof ApiError ? err.message : String(err));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const options = useMemo(() => diffusionOptions(modelsQuery.data?.models), [modelsQuery.data]);
  const loraOptions = useMemo(() => roleOptions(modelsQuery.data?.models, "lora"), [modelsQuery.data]);
  const blocks = validation.data?.summary.block ?? 0;

  const patch = (fn: (draft: Spec) => void) => {
    if (!spec) return;
    setSpec((current) => {
      if (!current) return current;
      const draft = structuredClone(current);
      fn(draft);
      return draft;
    });
  };

  const pickSource = async () => {
    try {
      const result = await api.pick({
        kind: "file",
        title: "选择要配音的视频",
        filters: [{ label: "视频", pattern: "*.mp4;*.mov;*.mkv;*.webm" }],
      });
      const path = result.paths[0];
      if (!path) return;
      patch((draft) => {
        draft.dub = { source: path };
      });
    } catch (err) {
      toast.error("无法选择源视频", err instanceof ApiError ? err.message : String(err));
    }
  };

  const submit = useMutation({
    mutationFn: () => api.createJob(spec!, `配音 · ${spec?.dub?.source.split(/[\\/]/).pop() || "source"}`),
    onSuccess: (result) => {
      toast.success("配音任务已入队", "只重生成音频，画面会直接流复制");
      onNavigate(queueHash(result.job.id));
    },
    onError: (err) => toast.error("无法开始配音", err instanceof ApiError ? err.message : String(err)),
  });

  if (error) {
    return (
      <div className="page">
        <Card>
          <CardBody>
            <p className="warn-text">{error}</p>
          </CardBody>
        </Card>
      </div>
    );
  }
  if (!spec) {
    return (
      <div className="page page-loading">
        <Spinner />
        <span className="muted">正在准备配音任务…</span>
      </div>
    );
  }

  const issues = validation.data?.issues ?? [];
  const sourceName = spec.dub?.source.split(/[\\/]/).pop() || "";

  return (
    <div className="page dub-page">
      <div className="dub-head">
        <div className="dub-head-title">
          <h2>
            <Mic size={18} /> 配音
          </h2>
          <p className="muted small">输入一段视频和提示词，只重新生成音频并重封装；画面帧数与尺寸由源视频决定。</p>
        </div>
        <div className="dub-head-actions">
          <Button variant="ghost" onClick={() => onNavigate("#/tools")}>
            返回工具
          </Button>
          <Button
            variant="primary"
            icon={<Play size={14} />}
            loading={submit.isPending}
            disabled={blocks > 0 || !spec.dub?.source}
            onClick={() => submit.mutate()}
          >
            开始配音
          </Button>
        </div>
      </div>

      <div className="dub-grid">
        <Card>
          <CardBody>
            <div className="field">
              <span className="field-label">源视频</span>
              <div className="row gap-2">
                <Input
                  value={spec.dub?.source ?? ""}
                  onChange={(event) =>
                    patch((draft) => {
                      draft.dub = { source: event.target.value };
                    })
                  }
                  placeholder="选择一段 mp4 / mov / mkv / webm"
                  spellCheck={false}
                />
                <Button variant="secondary" icon={<Film size={13} />} onClick={() => void pickSource()}>
                  选择
                </Button>
              </div>
              {sourceName && <span className="field-hint">将保留 {sourceName} 的画面，只替换音轨。</span>}
            </div>

            <label className="field">
              <span className="field-label">checkpoint</span>
              <Select
                value={spec.model.checkpoint}
                onChange={(event) =>
                  patch((draft) => {
                    draft.model.checkpoint = event.target.value;
                    draft.model.preset = "";
                  })
                }
              >
                <option value="">选择扩散模型…</option>
                {options.map((option) => (
                  <option key={option.value} value={option.value} disabled={option.broken}>
                    {option.label}
                  </option>
                ))}
                {spec.model.checkpoint && !options.some((option) => option.value === spec.model.checkpoint) && (
                  <option value={spec.model.checkpoint}>{spec.model.checkpoint}（未在模型目录中）</option>
                )}
              </Select>
            </label>

            <div className="field" data-field="model.loras">
              <div className="field-head">
                <span className="field-label">LoRA 与适配器</span>
                <Button
                  variant="ghost"
                  size="sm"
                  icon={<Plus size={12} />}
                  disabled={loraOptions.length === 0}
                  onClick={() =>
                    patch((draft) => {
                      draft.model.loras.push({ path: loraOptions[0]?.value ?? "", strength: 1 });
                    })
                  }
                >
                  添加 LoRA
                </Button>
              </div>
              {spec.model.loras.length === 0 ? (
                <p className="muted small">
                  {loraOptions.length === 0
                    ? "loras 目录里没有可用模型，先在设置里确认模型根。"
                    : "未挂载 LoRA；添加后会随配音命令一起传给引擎。"}
                </p>
              ) : (
                <div className="lora-list">
                  {spec.model.loras.map((lora, index) => (
                    <div key={index} className="lora-row">
                      <Select
                        className="mono"
                        value={lora.path}
                        onChange={(event) =>
                          patch((draft) => {
                            draft.model.loras[index].path = event.target.value;
                          })
                        }
                        aria-label={`LoRA ${index + 1} 路径`}
                      >
                        <option value="">（未选择）</option>
                        {loraOptions.map((option) => (
                          <option key={option.value} value={option.value}>
                            {option.label}
                          </option>
                        ))}
                        {lora.path && !loraOptions.some((option) => option.value === lora.path) && (
                          <option value={lora.path}>{lora.path}（未在模型目录中）</option>
                        )}
                      </Select>
                      <Input
                        className="input-sm"
                        type="number"
                        step="0.05"
                        value={lora.strength ?? 1}
                        onChange={(event) =>
                          patch((draft) => {
                            draft.model.loras[index].strength = Number(event.target.value);
                          })
                        }
                        aria-label={`LoRA ${index + 1} 强度`}
                      />
                      <Select
                        value={lora.mode ?? ""}
                        onChange={(event) =>
                          patch((draft) => {
                            const mode = event.target.value;
                            if (mode) draft.model.loras[index].mode = mode as NonNullable<typeof lora.mode>;
                            else delete draft.model.loras[index].mode;
                          })
                        }
                        aria-label={`LoRA ${index + 1} 模式`}
                      >
                        <option value="">默认</option>
                        <option value="fold">fold</option>
                        <option value="branch">branch</option>
                        <option value="ref">ref</option>
                        <option value="none">none</option>
                      </Select>
                      <IconButton
                        label="移除 LoRA"
                        tone="danger"
                        onClick={() =>
                          patch((draft) => {
                            draft.model.loras.splice(index, 1);
                          })
                        }
                      >
                        <Trash2 size={13} />
                      </IconButton>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="field">
              <div className="field-head">
                <label className="field-label" htmlFor="dub-prompt-text">
                  提示词
                </label>
                <Button
                  variant="ghost"
                  size="sm"
                  icon={<Wand2 size={12} />}
                  onClick={() => setAiOpen(true)}
                >
                  AI 优化
                </Button>
              </div>
              <textarea
                id="dub-prompt-text"
                className="input textarea"
                rows={7}
                value={spec.prompt.text}
                onChange={(event) =>
                  patch((draft) => {
                    draft.prompt.text = event.target.value;
                  })
                }
                placeholder="描述这段画面应该出现的声音、台词、环境声与音乐…"
              />
              <span className="field-hint">
                只写声音层；台词用 <code className="mono">&lt;d&gt;[语言] … &lt;/d&gt;</code>，按源视频时长
                2–3 个词/秒。画面由源视频锁定，不重绘。
              </span>
            </div>

            <div className="form-grid-2">
              <label className="field">
                <span className="field-label">采样步数</span>
                <Input
                  type="number"
                  min={1}
                  max={100}
                  value={spec.sampling.steps}
                  onChange={(event) =>
                    patch((draft) => {
                      draft.sampling.steps = Number(event.target.value);
                    })
                  }
                />
              </label>
              <label className="field">
                <span className="field-label">CFG</span>
                <Input
                  type="number"
                  step="0.1"
                  min={0}
                  value={spec.sampling.cfg}
                  onChange={(event) =>
                    patch((draft) => {
                      draft.sampling.cfg = Number(event.target.value);
                    })
                  }
                />
              </label>
            </div>

            <div className="form-grid-2">
              <label className="field">
                <span className="field-label">输出格式</span>
                <Select
                  value={spec.output.format ?? "mp4"}
                  onChange={(event) =>
                    patch((draft) => {
                      draft.output.format = event.target.value as Spec["output"]["format"];
                    })
                  }
                >
                  <option value="mp4">mp4（保留画面 + 新音轨）</option>
                  <option value="wav">wav（只要音频）</option>
                  <option value="flac">flac（只要音频）</option>
                  <option value="mp3">mp3（只要音频）</option>
                </Select>
              </label>
              <label className="field">
                <span className="field-label">文件名</span>
                <Input
                  value={spec.output.name}
                  onChange={(event) =>
                    patch((draft) => {
                      draft.output.name = event.target.value;
                    })
                  }
                  placeholder="留空自动命名"
                  spellCheck={false}
                />
              </label>
            </div>

            <div className="field">
              <span className="field-label">输出目录</span>
              <PathPicker
                value={spec.output.dir}
                onChange={(value) =>
                  patch((draft) => {
                    draft.output.dir = value;
                  })
                }
                hint="留空使用设置里的默认输出目录"
              />
            </div>
          </CardBody>
        </Card>

        <Card>
          <CardBody>
            <div className="row gap-2 wrap">
              <Badge tone="neutral">
                <Sparkles size={11} /> 画面不重绘
              </Badge>
              <Badge tone={blocks > 0 ? "danger" : "success"}>
                {blocks > 0 ? `${blocks} 个阻断` : "可以开始"}
              </Badge>
            </div>
            <p className="muted small">
              引擎使用 <code className="mono">--dub</code>，不会写 <code className="mono">--frames</code> /{' '}
              <code className="mono">--width</code> / <code className="mono">--height</code>；mp4 输出直接流复制视频轨。
            </p>

            {issues.length > 0 && (
              <ul className="dub-issues">
                {issues.map((issue) => (
                  <li key={`${issue.code}-${issue.field ?? ""}`} className={issue.level === "block" ? "warn-text" : "muted"}>
                    {issue.level === "block" ? <TriangleAlert size={12} /> : null} {issue.message}
                  </li>
                ))}
              </ul>
            )}

            <span className="field-label">命令预览</span>
            <pre className="command-preview mono small">
              {preview.data?.preview.display || preview.data?.preview.argv.join(" ") || "（准备中）"}
            </pre>
          </CardBody>
        </Card>
      </div>

      {aiOpen && (
        <DubPromptDialog
          spec={spec}
          onClose={() => setAiOpen(false)}
          onApply={(text) => {
            patch((draft) => {
              draft.prompt.text = text;
            });
            setAiOpen(false);
            toast.success("已应用优化后的配音提示词", "可继续修改或直接开始配音");
          }}
        />
      )}
    </div>
  );
}
