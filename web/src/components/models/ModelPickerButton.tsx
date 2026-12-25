import { AlertTriangle } from "lucide-react";
import { useMemo } from "react";
import { resolveCurrent, type ModelOption } from "../../lib/modelOptions";
import { Badge, cn } from "../ui";

/**
 * The control that replaced the checkpoint / LoRA `<select>`.
 *
 * It keeps the `.select` look (including the dropdown chevron from CSS) but
 * opens the model picker dialog.  The displayed name is the filename; the full
 * path, old-value warning and capability flags are available via title/badges.
 */
export function ModelPickerButton({
  role,
  options,
  value,
  onClick,
  placeholder = "",
  className,
  ariaLabel,
  id,
  describedBy,
  disabled = false,
}: {
  role: string;
  options: ModelOption[];
  value: string;
  onClick: () => void;
  placeholder?: string;
  className?: string;
  ariaLabel?: string;
  id?: string;
  describedBy?: string;
  disabled?: boolean;
}) {
  const current = useMemo(() => resolveCurrent(options, value, role), [options, value, role]);
  const option = current.option;
  const trimmed = value.trim();
  const noneLora = role === "lora" && trimmed === "none";

  let display: string;
  if (!trimmed) display = placeholder;
  else if (noneLora) display = "none（不挂载）";
  else if (option?.entry) display = option.entry.name;
  else display = current.label;

  const missing = current.missing;
  return (
    <button
      type="button"
      id={id}
      className={cn("select model-picker-trigger", className)}
      onClick={onClick}
      aria-haspopup="dialog"
      aria-label={ariaLabel}
      aria-describedby={describedBy}
      disabled={disabled}
      title={option?.entry?.path ?? (current.label || undefined)}
    >
      <span className={cn("model-picker-current", !trimmed && "is-placeholder", missing && "is-missing")}>
        {missing && <AlertTriangle size={12} aria-hidden />}
        {display}
      </span>
      {option?.unpruned && <Badge tone="neutral">未剪枝</Badge>}
      {option?.external && <Badge tone="neutral">外部目录</Badge>}
      {option?.broken && (
        <Badge tone="danger">
          <AlertTriangle size={10} aria-hidden /> 引擎无法加载
        </Badge>
      )}
    </button>
  );
}
