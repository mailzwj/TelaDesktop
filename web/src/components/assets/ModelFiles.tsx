import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ExternalLink, FolderOpen, HardDrive, MoveRight, RefreshCw, Trash2, Upload } from "lucide-react";
import { useState } from "react";
import { api, ApiError } from "../../lib/api";
import { bytes as fmtBytes } from "../../lib/format";
import type { CacheOverview, ModelEntry } from "../../lib/types";
import { toast } from "../../stores/toasts";
import {
  Button,
  Card,
  CardBody,
  CardFooter,
  CardHeader,
  ConfirmDialog,
  EmptyState,
  InlineAlert,
  Kbd,
  Modal,
  Select,
  Spinner,
} from "../ui";

const ROLE_ORDER = ["diffusion", "text_encoder", "vae", "lora", "refmod"];
const ROLE_LABELS: Record<string, string> = {
  diffusion: "DiT / Checkpoint",
  text_encoder: "文本编码器",
  vae: "VAE",
  lora: "LoRA",
  refmod: "RefMod",
};
/** Files the engine opens by fixed name; importing into these roles is pointless. */
const FIXED_NAME_ROLES = new Set(["text_encoder", "vae"]);

/** Official model bundles shared by the tela maintainers on Quark Drive. */
const MODEL_DOWNLOAD_LINKS = [
  { label: "tela 官方", url: "https://pan.quark.cn/s/1fd797694789" },
  { label: "MiniMax H3 基础模型", url: "https://pan.quark.cn/s/e2067ef4d1fa" },
];

function errorText(error: unknown): string {
  return error instanceof ApiError ? error.message : String(error);
}

/** Import / move / delete controls for one role's table. */
export function ModelActions({
  role,
  entry,
  roles,
  onChanged,
}: {
  role: string;
  entry: ModelEntry;
  roles: string[];
  onChanged: (catalog: unknown) => void;
}) {
  const queryClient = useQueryClient();
  const [moveOpen, setMoveOpen] = useState(false);
  const [target, setTarget] = useState(role);
  const [deleteOpen, setDeleteOpen] = useState(false);

  const writable = entry.isPrimary;

  const move = useMutation({
    mutationFn: () => api.moveModel({ path: entry.path, role: target }),
    onSuccess: (result) => {
      toast.success("已移动", `${result.moved.name} → ${result.moved.role}`);
      setMoveOpen(false);
      onChanged(result.models);
      void queryClient.invalidateQueries({ queryKey: ["doctor"] });
      void queryClient.invalidateQueries({ queryKey: ["validate"] });
    },
    onError: (error) => toast.error("移动失败", errorText(error)),
  });

  const remove = useMutation({
    mutationFn: () => api.deleteModel(entry.path),
    onSuccess: (result) => {
      toast.success("已移入回收站", `${result.deleted.name} · 可在资源管理器还原`);
      setDeleteOpen(false);
      onChanged(result.models);
      void queryClient.invalidateQueries({ queryKey: ["doctor"] });
      void queryClient.invalidateQueries({ queryKey: ["validate"] });
    },
    onError: (error) => toast.error("删除失败", errorText(error)),
  });

  const reveal = useMutation({
    mutationFn: () => api.reveal(entry.path),
    onError: (error) => toast.error("无法定位文件", errorText(error)),
  });

  return (
    <span className="row gap-1">
      <Button
        variant="ghost"
        size="sm"
        icon={<FolderOpen size={12} />}
        onClick={() => reveal.mutate()}
        aria-label={`定位 ${entry.name}`}
      >
        定位
      </Button>
      {writable && (
        <>
          <Button
            variant="ghost"
            size="sm"
            icon={<MoveRight size={12} />}
            onClick={() => {
              setTarget(ROLE_ORDER.includes(role) ? role : ROLE_ORDER[0]);
              setMoveOpen(true);
            }}
            aria-label={`移动 ${entry.name}`}
            disabled={FIXED_NAME_ROLES.has(role)}
            title={
              FIXED_NAME_ROLES.has(role)
                ? "引擎按固定文件名读取这一类；换目录后引擎就找不到了"
                : "移动到另一个角色目录"
            }
          >
            移动
          </Button>
          <Button
            variant="danger"
            size="sm"
            icon={<Trash2 size={12} />}
            onClick={() => setDeleteOpen(true)}
            aria-label={`删除 ${entry.name}`}
          >
            删除
          </Button>
        </>
      )}

      <Modal
        open={moveOpen}
        onOpenChange={setMoveOpen}
        title={`移动 ${entry.name}`}
        description="只移动当前模型根内的文件；目标目录已存在同名文件时不会覆盖。"
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setMoveOpen(false)}>
              取消
            </Button>
            <Button
              variant="primary"
              loading={move.isPending}
              disabled={target === role}
              onClick={() => move.mutate()}
            >
              移动
            </Button>
          </>
        }
      >
        <label className="field">
          <span className="field-label">目标角色</span>
          <Select value={target} onChange={(event) => setTarget(event.target.value)}>
            {(roles.length ? roles : ROLE_ORDER).map((item) => (
              <option key={item} value={item} disabled={item === role}>
                {ROLE_LABELS[item] ?? item}
                {item === role ? "（当前）" : ""}
              </option>
            ))}
          </Select>
        </label>
        <p className="muted small">
          移动后需要重新扫描；正在引用该文件的工作台草稿也会失效，引擎在下次生成时会报找不到文件。
        </p>
      </Modal>

      <ConfirmDialog
        open={deleteOpen}
        onOpenChange={setDeleteOpen}
        title="移到回收站？"
        description={`「${entry.name}」会进入 Windows 回收站，可从资源管理器还原。生成工作台里引用它的草稿会失效。`}
        confirmLabel="移到回收站"
        tone="danger"
        loading={remove.isPending}
        onConfirm={() => remove.mutate()}
      />
    </span>
  );
}

/** Import panel above the role tables. */
export function ModelImport({ roles, onChanged }: { roles: string[]; onChanged: (catalog: unknown) => void }) {
  const queryClient = useQueryClient();
  const [role, setRole] = useState("diffusion");

  const pickAndImport = useMutation({
    mutationFn: async () => {
      const picked = await api.pick({ kind: "file", title: `选择要导入 ${ROLE_LABELS[role] ?? role} 的文件` });
      if (!picked.paths.length) return null;
      return api.importModels({ role, paths: picked.paths });
    },
    onSuccess: (result) => {
      if (!result) return;
      toast.success("导入完成", `${result.import.count} 个文件 → ${ROLE_LABELS[role] ?? role}`);
      onChanged(result.models);
      void queryClient.invalidateQueries({ queryKey: ["doctor"] });
      void queryClient.invalidateQueries({ queryKey: ["validate"] });
    },
    onError: (error) => toast.error("导入失败", errorText(error)),
  });

  return (
    <Card>
      <CardHeader
        title="导入模型文件"
        subtitle="从任意位置复制到你当前的模型根"
        icon={<Upload size={18} />}
      />
      <CardBody>
        <div className="row gap-2 wrap align-end">
          <label className="field">
            <span className="field-label">目标角色</span>
            <Select value={role} onChange={(event) => setRole(event.target.value)} className="role-select">
              {(roles.length ? roles : ROLE_ORDER).map((item) => (
                <option key={item} value={item}>
                  {ROLE_LABELS[item] ?? item}
                </option>
              ))}
            </Select>
          </label>
          <Button
            variant="primary"
            icon={<Upload size={14} />}
            loading={pickAndImport.isPending}
            onClick={() => pickAndImport.mutate()}
          >
            选择文件并导入
          </Button>
        </div>
        <div className="model-import-links">
          <span className="field-label">模型网盘下载</span>
          <div className="row gap-2 wrap">
            {MODEL_DOWNLOAD_LINKS.map((item) => (
              <Button
                key={item.url}
                variant="secondary"
                size="sm"
                icon={<ExternalLink size={13} />}
                onClick={() => {
                  void api.openExternal(item.url).catch(() => {
                    toast.error("无法打开链接", item.label);
                  });
                }}
              >
                {item.label}
              </Button>
            ))}
          </div>
          <span className="muted small">
            在浏览器打开夸克网盘，下载并解压后，用上方「选择文件并导入」放进对应角色目录。
          </span>
        </div>
        <div className="model-import-links">
          <span className="field-label">Ideogram 4.6（gated Hugging Face）</span>
          <div className="row gap-2 wrap">
            <Button
              variant="secondary"
              size="sm"
              icon={<ExternalLink size={13} />}
              onClick={() => {
                void api.openExternal("https://huggingface.co/ideogram-ai/Ideogram-4.6-dev-Comfy").catch(() => {
                  toast.error("无法打开链接", "Ideogram 4.6（gated Hugging Face）");
                });
              }}
            >
              打开 Hugging Face 仓库
            </Button>
          </div>
          <span className="muted small">
            三个权重位于 gated 仓库 <code className="mono">ideogram-ai/Ideogram-4.6-dev-Comfy</code>：需先在仓库页接受许可并运行{" "}
            <code className="mono">huggingface-cli login</code>，再下载到模型根的对应目录：
          </span>
          <span className="muted small">
            <code className="mono">diffusion_models/ideogram_4.6_int8_convrot.safetensors</code>（或同目录{" "}
            <code className="mono">ideogram_4.6_bf16.safetensors</code>）
            <br />
            <code className="mono">text_encoders/qwen3vl_8b_int8_convrot.safetensors</code>（或同目录{" "}
            <code className="mono">qwen3vl_8b_bf16.safetensors</code>）
            <br />
            <code className="mono">vae/flux2-vae.safetensors</code>
          </span>
          <span className="muted small">
            下载中心不代下 gated 权重，也不会自动下载；请手动放置后用上方「选择文件并导入」。
          </span>
        </div>
        <p className="muted small">
          只接受 .safetensors / .gguf / .bin / .pt / .ckpt；.safetensors 会先校验文件头，损坏或半截的下载会被拒绝。
          同名文件不会覆盖。
          {FIXED_NAME_ROLES.has(role) && (
            <>
              {" "}
              文本编码器与 VAE 必须使用引擎写死的文件名，导入后若文件名不对，引擎仍然找不到。
            </>
          )}
        </p>
      </CardBody>
    </Card>
  );
}

/** Cache size + disk overview with a guarded clean action. */
export function CachePanel({ onNavigate }: { onNavigate: (hash: string) => void }) {
  const queryClient = useQueryClient();
  const [confirm, setConfirm] = useState(false);
  const overview = useQuery<CacheOverview>({
    queryKey: ["cache"],
    queryFn: api.cache,
    staleTime: 15_000,
    retry: 0,
  });

  const clean = useMutation({
    mutationFn: api.cleanCache,
    onSuccess: (result) => {
      toast.success("缓存已清理", `释放 ${fmtBytes(result.clean.freedBytes)}`);
      setConfirm(false);
      void queryClient.invalidateQueries({ queryKey: ["cache"] });
    },
    onError: (error) => toast.error("清理失败", errorText(error)),
  });

  const data = overview.data;
  const cache = data?.cache;

  return (
    <Card>
      <CardHeader
        title="缓存与磁盘"
        subtitle="预编码缓存可重新生成；清理会先移入回收站"
        icon={<HardDrive size={18} />}
        actions={
          <Button
            variant="ghost"
            size="sm"
            icon={overview.isFetching ? <Spinner size={12} /> : <RefreshCw size={12} />}
            onClick={() => void overview.refetch()}
            aria-label="刷新缓存占用"
          >
            刷新
          </Button>
        }
      />
      <CardBody>
        {overview.isLoading ? (
          <p className="muted small">正在统计…</p>
        ) : overview.isError ? (
          <InlineAlert tone="warn" title="无法读取缓存占用">
            {errorText(overview.error)}
          </InlineAlert>
        ) : cache ? (
          <div className="form-stack">
            <div className="cache-grid">
              <div className="cache-stat">
                <span className="muted small">缓存目录</span>
                <span className="mono small truncate" title={cache.path}>
                  {cache.path}
                </span>
              </div>
              <div className="cache-stat">
                <span className="muted small">文件 / 体积</span>
                <strong>
                  {cache.files} 个 · {fmtBytes(cache.bytes)}
                </strong>
              </div>
              <div className="cache-stat">
                <span className="muted small">最近写入</span>
                <span className="small">{cache.modifiedAt || "—"}</span>
              </div>
            </div>

            <div className="disk-rows">
              {(
                [
                  ["cache", "缓存（TELA_CACHE）"],
                  ["models", "模型根"],
                  ["output", "输出目录"],
                ] as const
              ).map(([key, label]) => {
                const disk = data?.disks?.[key];
                if (!disk || !disk.totalBytes) return null;
                const usedPct = Math.min(100, Math.round((disk.usedBytes / disk.totalBytes) * 100));
                return (
                  <div key={key} className="disk-row">
                    <span className="muted small">{label}</span>
                    <span className="disk-bar" aria-hidden="true">
                      <span className="disk-bar-fill" style={{ width: `${usedPct}%` }} />
                    </span>
                    <span className="muted small mono">
                      {fmtBytes(disk.freeBytes)} 可用 / {fmtBytes(disk.totalBytes)}
                    </span>
                  </div>
                );
              })}
            </div>

            {!cache.exists ? (
              <InlineAlert tone="info" title="缓存目录还不存在">
                第一次生成时会创建，只存放可重新生成的预编码数据。
              </InlineAlert>
            ) : cache.files === 0 ? (
              <p className="muted small">缓存是空的。</p>
            ) : (
              <div className="row gap-2">
                <Button
                  variant="secondary"
                  icon={<Trash2 size={13} />}
                  onClick={() => setConfirm(true)}
                  disabled={clean.isPending}
                >
                  清理缓存（{fmtBytes(cache.bytes)}）
                </Button>
                <span className="muted small">
                  清理后首次生成会重新建立缓存，耗时增加，但不会删除模型或作品。
                </span>
              </div>
            )}

            <div className="row gap-2 wrap">
              <Button variant="ghost" size="sm" onClick={() => onNavigate("#/settings/paths")}>
                修改缓存路径
              </Button>
              <Button variant="ghost" size="sm" onClick={() => cache && api.reveal(cache.path)}>
                打开缓存目录
              </Button>
            </div>
          </div>
        ) : (
          <EmptyState icon={<HardDrive size={22} />} title="没有缓存目录" description="设置一个缓存路径后这里会显示占用。" />
        )}
      </CardBody>
      <CardFooter>
        <Kbd>回收站</Kbd>
        <span className="muted small">清理与删除都走回收站，误操作可以从资源管理器还原。</span>
      </CardFooter>

      <ConfirmDialog
        open={confirm}
        onOpenChange={setConfirm}
        title="清理缓存？"
        description={`将把 ${cache?.path ?? "缓存目录"} 整个移入回收站并重建空目录，释放 ${fmtBytes(cache?.bytes ?? 0)}。模型与作品不受影响。`}
        confirmLabel="清理"
        tone="danger"
        loading={clean.isPending}
        onConfirm={() => clean.mutate()}
      />
    </Card>
  );
}
