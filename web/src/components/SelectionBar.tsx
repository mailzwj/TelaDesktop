import { Check, Trash2, X } from "lucide-react";
import { Button } from "./ui";

/**
 * Toolbar shown above a list while batch selection is active.
 *
 * Kept independent of any one page: the queue and the library both need the
 * same count / select-all / delete / exit controls, and only differ in the
 * delete label and the helper text.
 */
export function SelectionBar({
  count,
  allSelected,
  canSelectAll,
  onToggleAll,
  onDelete,
  onExit,
  deleting = false,
  deleteLabel = "删除选中",
  hint,
}: {
  count: number;
  allSelected: boolean;
  canSelectAll: boolean;
  onToggleAll: () => void;
  onDelete: () => void;
  onExit: () => void;
  deleting?: boolean;
  deleteLabel?: string;
  hint?: string;
}) {
  return (
    <div className="selection-bar" role="region" aria-label="批量操作">
      <span className="selection-count">
        已选 <strong>{count}</strong> 项
      </span>
      <Button
        variant="ghost"
        size="sm"
        icon={<Check size={13} />}
        onClick={onToggleAll}
        disabled={!canSelectAll || deleting}
      >
        {allSelected ? "取消全选" : "全选"}
      </Button>
      <Button
        variant="danger"
        size="sm"
        icon={<Trash2 size={13} />}
        onClick={onDelete}
        disabled={count === 0}
        loading={deleting}
      >
        {deleteLabel}
      </Button>
      <span className="spacer" />
      {hint && <span className="selection-hint muted small">{hint}</span>}
      <Button
        variant="ghost"
        size="sm"
        icon={<X size={13} />}
        onClick={onExit}
        disabled={deleting}
      >
        退出批量
      </Button>
    </div>
  );
}
