import { AlertTriangle, Plus, RotateCcw, Trash2 } from "lucide-react";
import { useMemo, useState, type Dispatch, type SetStateAction } from "react";
import { roleOptions } from "../../lib/modelOptions";
import { useModels } from "../../lib/queries";
import type { LoraMode, Spec, SpecLora } from "../../lib/types";
import { ModelPickerButton } from "../models/ModelPickerButton";
import { ModelPickerDialog } from "../models/ModelPickerDialog";
import { Badge, Button, IconButton, Input, Select, Tooltip } from "../ui";

/**
 * The 模型 card of the storyboard editor.
 *
 * `MODE_META["storyboard"].requires` includes `"checkpoint"`, so without one the
 * preflight reports `V22_MODEL_MISSING` forever and 渲染整板 can never enable.
 * The editor therefore needs its own checkpoint control: the workbench's
 * ParamsPanel owns the `#/generate` spec, not this page's local one.
 *
 * Both controls write through the page's own `setSpec`, exactly like the global
 * frames input, so the preflight, the autosave signature and the saved board all
 * see the same state.
 */
export function ModelCard({
  spec,
  onChange,
  onNavigate,
  supportsUnpruned = true,
}: {
  spec: Spec;
  onChange: Dispatch<SetStateAction<Spec>>;
  onNavigate: (hash: string) => void;
  /** tela 0.5.21+ loads unpruned Comfy-Org checkpoints. */
  supportsUnpruned?: boolean;
}) {
  const modelsQuery = useModels();
  const catalog = modelsQuery.data?.models;
  const options = useMemo(() => roleOptions(catalog, "diffusion"), [catalog]);
  const loraOptions = useMemo(() => roleOptions(catalog, "lora"), [catalog]);
  const [checkpointOpen, setCheckpointOpen] = useState(false);
  const [loraPicker, setLoraPicker] = useState<{ index: number | null } | null>(null);
  const diffusion = catalog?.roles.diffusion ?? [];
  const loras = spec.model?.loras ?? [];
  const checkpoint = (spec.model?.checkpoint ?? "").trim();
  const selectedUnpruned =
    diffusion.find((item) => item.name === checkpoint || item.path === checkpoint)?.ditLayout ===
    "unpruned";
  const preset = (spec.model?.preset ?? "").trim();
  // A preset also satisfies the backend requirement (`missing_models` in
  // app/models.py), so the hint must not claim a hard block in that case.
  const missing = !checkpoint;

  const setCheckpoint = (value: string) =>
    onChange((prev) => ({
      ...prev,
      model: { ...(prev.model ?? {}), checkpoint: value } as unknown as Spec["model"],
    }));

  const setPreset = (value: string) =>
    onChange((prev) => ({
      ...prev,
      model: { ...(prev.model ?? {}), preset: value } as unknown as Spec["model"],
    }));

  /** Replace one LoRA row; `patch` of `null` removes it. */
  const setLora = (index: number, patch: Partial<SpecLora> | null) =>
    onChange((prev) => {
      const next = [...((prev.model?.loras ?? []) as SpecLora[])];
      if (patch === null) next.splice(index, 1);
      else next[index] = { ...next[index], ...patch };
      return { ...prev, model: { ...(prev.model ?? {}), loras: next } as unknown as Spec["model"] };
    });

  const loraDialogValue =
    loraPicker?.index == null ? "" : (spec.model?.loras?.[loraPicker.index]?.path ?? "");
  const loraDialogTitle = loraPicker?.index == null ? "添加 LoRA" : "选择 LoRA";

  return (
    <section className="form-block">
      <div className="form-block-head">
        <h4>模型</h4>
        <Tooltip content="重新扫描模型根">
          <IconButton label="刷新模型列表" onClick={() => void modelsQuery.refetch()}>
            <RotateCcw size={13} />
          </IconButton>
        </Tooltip>
      </div>

      <div className="field" data-field="model.checkpoint">
        <label className="field-label" htmlFor="storyboard-checkpoint">
          checkpoint
          {catalog && !catalog.exists && <Badge tone="warn">模型根不存在</Badge>}
        </label>
        <ModelPickerButton
          id="storyboard-checkpoint"
          role="diffusion"
          options={options}
          value={spec.model?.checkpoint ?? ""}
          onClick={() => setCheckpointOpen(true)}
          placeholder={options.length === 0 ? "（diffusion_models 里没有模型）" : "（未选择）"}
          disabled={
            !modelsQuery.isLoading &&
            options.length === 0 &&
            !(spec.model?.checkpoint ?? "").trim()
          }
          className="mono"
          ariaLabel="checkpoint"
          describedBy="storyboard-checkpoint-hint"
        />
        <span className="field-hint" id="storyboard-checkpoint-hint">
          {catalog
            ? `diffusion_models · ${diffusion.length} 个 · 根目录 ${catalog.root}` +
              (catalog.roots.length > 1 ? `（另含 ${catalog.roots.length - 1} 个只读目录）` : "")
            : modelsQuery.isError
              ? "模型扫描失败，可到设置里确认模型根。"
              : "扫描中…"}
          {selectedUnpruned && (
            <Badge tone={supportsUnpruned ? "neutral" : "warn"}>
              {supportsUnpruned ? "未剪枝 · 加载时投影 AdaLN" : "未剪枝需 tela 0.5.21+"}
            </Badge>
          )}
        </span>
      </div>
      <ModelPickerDialog
        open={checkpointOpen}
        onOpenChange={setCheckpointOpen}
        role="diffusion"
        title="选择 checkpoint"
        options={options}
        value={spec.model?.checkpoint ?? ""}
        onPick={setCheckpoint}
        supportsUnpruned={supportsUnpruned}
        allowClear
        loading={modelsQuery.isLoading}
        error={modelsQuery.isError ? "模型扫描失败，可到设置里确认模型根。" : null}
      />

      <label className="field" data-field="model.preset">
        <span className="field-label">preset（可空）</span>
        <Input
          value={spec.model?.preset ?? ""}
          onChange={(event) => setPreset(event.target.value)}
          placeholder="（可空）"
          spellCheck={false}
        />
      </label>

      <div className="field" data-field="model.loras">
        <div className="field-head">
          <span className="field-label">LoRA 与适配器</span>
          <Button
            variant="ghost"
            size="sm"
            icon={<Plus size={13} />}
            onClick={() => setLoraPicker({ index: null })}
            disabled={loraOptions.length === 0}
          >
            添加
          </Button>
        </div>
        {loras.length === 0 ? (
          <span className="field-hint">
            {loraOptions.length === 0
              ? "loras 目录里没有可用模型，先在设置里确认模型根。"
              : `未挂载 LoRA（loras 目录里 ${loraOptions.length} 个）。INT4 / NVFP4 checkpoint 会自动加 :branch。`}
          </span>
        ) : (
          <div className="lora-list">
            {loras.map((lora, index) => (
              <div key={index} className="lora-row" data-field={`model.loras.${index}.path`}>
                <ModelPickerButton
                  role="lora"
                  options={loraOptions}
                  value={lora.path}
                  onClick={() => setLoraPicker({ index })}
                  placeholder="选择 LoRA"
                  className="mono"
                  ariaLabel={`LoRA ${index + 1} 路径`}
                />
                <Input
                  type="number"
                  step="0.05"
                  value={lora.strength ?? 1}
                  onChange={(event) => {
                    const value = Number(event.target.value);
                    setLora(index, { strength: Number.isFinite(value) ? value : 1 });
                  }}
                  aria-label={`LoRA ${index + 1} 强度`}
                />
                <Select
                  value={lora.mode ?? ""}
                  onChange={(event) => {
                    const mode = event.target.value;
                    if (mode) setLora(index, { mode: mode as LoraMode });
                    else setLora(index, { mode: undefined });
                  }}
                  aria-label={`LoRA ${index + 1} 模式`}
                >
                  <option value="">默认</option>
                  <option value="fold">fold</option>
                  <option value="branch">branch</option>
                  <option value="ref">ref</option>
                  <option value="none">none</option>
                </Select>
                <IconButton label={`移除 LoRA ${index + 1}`} tone="danger" onClick={() => setLora(index, null)}>
                  <Trash2 size={13} />
                </IconButton>
              </div>
            ))}
          </div>
        )}
      </div>
      <ModelPickerDialog
        open={loraPicker !== null}
        onOpenChange={(next) => {
          if (!next) setLoraPicker(null);
        }}
        role="lora"
        title={loraDialogTitle}
        options={loraOptions}
        value={loraDialogValue}
        onPick={(picked) => {
          if (!loraPicker || !picked) return;
          if (loraPicker.index === null) {
            onChange((prev) => ({
              ...prev,
              model: {
                ...(prev.model ?? {}),
                loras: [
                  ...((prev.model?.loras ?? []) as SpecLora[]),
                  { path: picked, strength: 1 },
                ],
              } as unknown as Spec["model"],
            }));
          } else {
            setLora(loraPicker.index, { path: picked });
          }
        }}
        supportsUnpruned={supportsUnpruned}
        loading={modelsQuery.isLoading}
        error={modelsQuery.isError ? "模型扫描失败，可到设置里确认模型根。" : null}
      />

      {missing && (
        <p className="warn-text small row gap-1" role="status">
          <AlertTriangle size={12} />
          <span>
            {preset
              ? "没有选 checkpoint；后端只在你填了 preset 时才放行，多数情况下仍要选一个模型。"
              : "还没有选 checkpoint，校验会判为阻断、无法渲染整板。"}
            请从模型选择器里挑一个 diffusion 模型，或到设置里确认模型路径。
            <button type="button" className="link-btn" onClick={() => onNavigate("#/settings/paths")}>
              去设置模型路径
            </button>
          </span>
        </p>
      )}
    </section>
  );
}
