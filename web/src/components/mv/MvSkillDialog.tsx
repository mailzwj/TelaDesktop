import { useCallback, useEffect, useState } from "react";
import { FileDown, Plus, Save, Trash2 } from "lucide-react";
import { api, ApiError } from "../../lib/api";
import type { MvSkill, MvSkillSummary } from "../../lib/types";
import { Button, ConfirmDialog, Input, Modal, Spinner } from "../ui";
import { toast } from "../../stores/toasts";

const TEMPLATE = `# 我的 MV 分镜规范

## 适用范围
（写清这份规范补充什么：镜头节奏、转场、文案与字幕口径、品牌露出等）

## 规则
- 每个分镜控制在 2–3 秒，情绪高潮处可放宽到 5 秒。
- 全片最多两个空镜，其余必须有歌手出镜或明确主体动作。
- 全片不出现任何文字，首镜只用纯画面渐显开场。

## 禁止
- 不要在提示词里写剪辑指令、转场名或时间码。
- 不要指定具体模型、分辨率或采样参数（这些由渲染设置控制）。
`;

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.detail ? `${error.message}（${error.detail}）` : error.message;
  return error instanceof Error ? error.message : "操作失败";
}

function bytes(size: number): string {
  if (!size) return "—";
  if (size < 1024) return `${size} B`;
  return `${(size / 1024).toFixed(1)} KB`;
}

/**
 * Manager for user-authored MV storyboard specs. Specs layer *on top of* the
 * bundled `h3-mv-spec-v2` guide, so this dialog only ever edits the additive
 * part; the built-in entry is listed but read-only.
 */
export function MvSkillDialog({
  open,
  onOpenChange,
  skills,
  selectedId,
  onChanged,
  onSelect,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  skills: MvSkillSummary[];
  selectedId: string;
  onChanged: () => Promise<void> | void;
  onSelect: (id: string) => void;
}) {
  const [editing, setEditing] = useState<MvSkill | null>(null);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [pendingDelete, setPendingDelete] = useState<MvSkillSummary | null>(null);

  const resetForm = useCallback(() => {
    setEditing(null);
    setTitle("");
    setDescription("");
    setText("");
    setError("");
  }, []);

  useEffect(() => {
    if (!open) {
      resetForm();
      setPendingDelete(null);
    }
  }, [open, resetForm]);

  const startNew = () => {
    setEditing(null);
    setTitle("");
    setDescription("");
    setText(TEMPLATE);
    setError("");
  };

  const startEdit = async (id: string) => {
    setError("");
    try {
      const result = await api.mvSkill(id);
      setEditing(result.skill);
      setTitle(result.skill.title);
      setDescription(result.skill.description || "");
      setText(result.skill.text);
    } catch (err) {
      setError(errorText(err));
    }
  };

  const save = async () => {
    if (busy) return;
    const wasEditing = Boolean(editing);
    setBusy(true);
    setError("");
    try {
      const result = await api.mvSkillSave({
        id: editing?.id ?? null,
        title: title.trim(),
        description,
        text,
      });
      await onChanged();
      onSelect(result.skill.id);
      toast.success(wasEditing ? "已保存修改" : "分镜规范已保存", result.skill.title);
      if (wasEditing) {
        // Keep the editor filled with what was actually written (the body's H1
        // may be rewritten), so the change is visible instead of a blank form.
        setEditing(result.skill);
        setTitle(result.skill.title);
        setDescription(result.skill.description || "");
        setText(result.skill.text);
      } else {
        resetForm();
        void startEdit(result.skill.id);
      }
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const importFile = async () => {
    setError("");
    try {
      const picked = await api.pick({
        kind: "file",
        title: "导入分镜规范 Markdown",
        filters: [{ label: "Markdown", pattern: "*.md;*.markdown;*.txt" }],
      });
      const path = picked.paths[0];
      if (!path) return;
      setBusy(true);
      const result = await api.mvSkillImport(path);
      await onChanged();
      onSelect(result.skill.id);
      toast.success("已导入分镜规范", result.skill.title);
      await startEdit(result.skill.id);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    const target = pendingDelete;
    if (!target || busy) return;
    setBusy(true);
    setError("");
    try {
      await api.mvSkillDelete(target.id);
      await onChanged();
      if (selectedId === target.id) onSelect("");
      if (editing?.id === target.id) resetForm();
      toast.success("已删除分镜规范", target.title);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
      setPendingDelete(null);
    }
  };

  const userSkills = skills.filter((item) => !item.builtin);

  return (
    <>
      <Modal
        open={open}
        onOpenChange={onOpenChange}
        title="分镜规范管理"
        description="自定义规范会叠加在内置规范之后；两者冲突时以你的规则为准，但 JSON 契约始终优先。"
        size="xl"
        closeOnOverlayClick={false}
        footer={
          <>
            <span className="spacer" />
            <Button variant="secondary" onClick={() => onOpenChange(false)}>
              关闭
            </Button>
          </>
        }
      >
        {error && <div className="trim-status trim-error">{error}</div>}

        <div className="mv-skill-grid">
          <div className="mv-skill-list">
            <div className="row gap-2" style={{ marginBottom: 8 }}>
              <Button variant="secondary" size="sm" icon={<Plus size={14} />} onClick={startNew}>
                新建
              </Button>
              <Button
                variant="secondary"
                size="sm"
                icon={<FileDown size={14} />}
                onClick={() => void importFile()}
                loading={busy}
              >
                导入 .md
              </Button>
            </div>

            {skills.map((item) => (
              <div
                key={item.id}
                className={`mv-skill-item${selectedId === item.id ? " is-active" : ""}`}
              >
                <div className="mv-skill-item-main">
                  <strong>{item.title}</strong>
                  <span className="muted small">
                    {item.builtin ? "内置 · 只读" : `自定义 · ${bytes(item.sizeBytes)}`}
                  </span>
                </div>
                <div className="mv-skill-item-actions">
                  {item.builtin ? (
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => onSelect(selectedId === item.id ? "" : item.id)}
                    >
                      {selectedId === item.id ? "取消选用" : "选用"}
                    </Button>
                  ) : (
                    <>
                      <Button variant="ghost" size="sm" onClick={() => void startEdit(item.id)}>
                        编辑
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        icon={<Trash2 size={13} />}
                        onClick={() => setPendingDelete(item)}
                      >
                        删除
                      </Button>
                    </>
                  )}
                </div>
              </div>
            ))}
            {userSkills.length === 0 && (
              <p className="muted small">还没有自定义规范；点「新建」写一份，或导入现成的 .md。</p>
            )}
          </div>

          <div className="mv-skill-editor">
            {busy && !text && <Spinner />}
            <label className="field">
              <span className="field-label">标题</span>
              <Input
                value={title}
                onChange={(event) => setTitle(event.target.value)}
                placeholder="如：品牌露出分镜规范"
              />
            </label>
            <label className="field">
              <span className="field-label">说明（选填）</span>
              <Input
                value={description}
                onChange={(event) => setDescription(event.target.value)}
                placeholder="一句话说明这份规范补什么"
              />
            </label>
            <label className="field">
              <span className="field-label">规范正文（Markdown）</span>
              <textarea
                className="input textarea mv-skill-textarea"
                value={text}
                onChange={(event) => setText(event.target.value)}
                placeholder="写规则即可，不要写剪辑指令或渲染参数"
              />
            </label>
            <div className="row gap-2">
              <Button
                variant="primary"
                size="sm"
                icon={<Save size={14} />}
                onClick={() => void save()}
                loading={busy}
                disabled={!title.trim() || !text.trim()}
              >
                {editing ? "保存修改" : "保存为新规范"}
              </Button>
              {editing && (
                <Button variant="ghost" size="sm" onClick={resetForm}>
                  取消编辑
                </Button>
              )}
              <span className="muted small">{(text.length / 1024).toFixed(1)} K 字符 · 上限 64 K</span>
            </div>
          </div>
        </div>
      </Modal>

      <ConfirmDialog
        open={Boolean(pendingDelete)}
        onOpenChange={(next) => {
          if (!next) setPendingDelete(null);
        }}
        title="删除分镜规范？"
        description={`「${pendingDelete?.title || ""}」将从本地删除，已生成的分镜不受影响。`}
        confirmLabel="删除"
        tone="danger"
        onConfirm={() => void remove()}
      />
    </>
  );
}
