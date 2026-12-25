import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FolderOpen, Play, RefreshCw, Search, Star, Trash2, Wand2, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api, ApiError } from "../lib/api";
import type { LibraryItem, LibrarySort } from "../lib/types";
import { useWorkbench } from "../stores/workbench";
import { toast } from "../stores/toasts";
import {
  Badge,
  Button,
  Card,
  CardBody,
  ConfirmDialog,
  EmptyState,
  Input,
  Select,
  Spinner,
  Tooltip,
  usePageMeta,
} from "../components/ui";
import { LibraryCard, MediaPreview } from "../components/library/LibraryCard";
import { SelectionBar } from "../components/SelectionBar";
import { bytes, dateTime } from "../lib/format";

const PAGE_SIZE = 48;

/**
 * One automatic scan per app session, not per mount.
 *
 * The server indexes on startup, but that pass can predate files this session
 * rendered, so opening the library with a stale index looks broken. Rescanning
 * on *every* mount is what the list query deliberately avoids — it would
 * immediately re-add an item the user just removed from the grid. A single
 * session-scoped pass gets the fresh files without that surprise; 重新扫描
 * remains the manual escape hatch.
 */
let autoScanned = false;

export function LibraryPage({
  initialItemId,
  onNavigate,
}: {
  initialItemId: string;
  onNavigate: (hash: string) => void;
}) {
  usePageMeta("作品库", "浏览、预览与复现已生成的产物");
  const queryClient = useQueryClient();

  const [query, setQuery] = useState("");
  const [debounced, setDebounced] = useState("");
  const [kind, setKind] = useState("");
  const [mode, setMode] = useState("");
  const [favorite, setFavorite] = useState(false);
  const [sort, setSort] = useState<LibrarySort>("newest");
  const [limit, setLimit] = useState(PAGE_SIZE);
  const [selectedId, setSelectedId] = useState(initialItemId || "");
  const [confirmDelete, setConfirmDelete] = useState<{ item: LibraryItem; deleteFile: boolean } | null>(null);
  const [batchMode, setBatchMode] = useState(false);
  const [picked, setPicked] = useState<Set<string>>(() => new Set());
  const [confirmBatchRemove, setConfirmBatchRemove] = useState(false);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(query), 250);
    return () => window.clearTimeout(timer);
  }, [query]);

  useEffect(() => {
    setLimit(PAGE_SIZE);
  }, [debounced, kind, mode, favorite, sort]);

  const listQuery = useQuery({
    queryKey: ["library", { query: debounced, kind, mode, favorite, sort, limit }],
    // No per-request rescan: the server indexes on startup, and a rescan here
    // would immediately re-add an item the user just removed.
    queryFn: () =>
      api.library({
        query: debounced,
        kind,
        mode,
        favorite: favorite ? true : undefined,
        sort,
        limit,
      }),
    staleTime: 5_000,
  });

  const items = listQuery.data?.items ?? [];
  const total = listQuery.data?.total ?? 0;
  const modes = listQuery.data?.modes ?? [];
  const batchIds = useMemo(
    () => items.filter((item) => picked.has(item.id)).map((item) => item.id),
    [items, picked],
  );
  const allSelected = items.length > 0 && items.every((item) => picked.has(item.id));

  // Batch selection is scoped to the loaded grid: a new filter starts clean;
  // "load more" keeps the old selection (and does not auto-select new rows).
  useEffect(() => {
    setPicked(new Set());
  }, [debounced, kind, mode, favorite, sort]);

  useEffect(() => {
    // No data yet (first load / load-more / filter change): keep the selection;
    // only a loaded list can prove an id is gone.
    if (!listQuery.data) return;
    setPicked((current) => {
      if (current.size === 0) return current;
      const allowed = new Set(items.map((item) => item.id));
      const next = new Set([...current].filter((id) => allowed.has(id)));
      return next.size === current.size ? current : next;
    });
  }, [items, listQuery.data]);

  const enterBatch = () => {
    setPicked(new Set());
    setBatchMode(true);
  };

  const exitBatch = () => {
    setPicked(new Set());
    setBatchMode(false);
    setConfirmBatchRemove(false);
  };

  const togglePick = (id: string) => {
    setPicked((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const toggleAll = () => {
    setPicked(allSelected ? new Set() : new Set(items.map((item) => item.id)));
  };

  const selected = useMemo(() => {
    if (!selectedId) return items[0] ?? null;
    return items.find((item) => item.id === selectedId) ?? null;
  }, [items, selectedId]);

  const detailQuery = useQuery({
    queryKey: ["library-item", selected?.id],
    queryFn: () => api.libraryItem(selected!.id),
    enabled: Boolean(selected?.id),
    staleTime: 5_000,
  });
  const detail = detailQuery.data?.item ?? selected;

  const rescan = useMutation({
    mutationFn: () => api.libraryScan(),
    onSuccess: (result) => {
      toast.success(
        "扫描完成",
        `新增 ${result.scan.added} · 更新 ${result.scan.updated} · 跳过 ${result.scan.skipped}`,
      );
      void queryClient.invalidateQueries({ queryKey: ["library"] });
    },
    onError: (error) => toast.error("扫描失败", error instanceof ApiError ? error.message : String(error)),
  });

  // First time the library is opened this session: index whatever is on disk so
  // files from earlier runs show up without the user clicking 重新扫描. The
  // toast is suppressed (a background pass must not pop up on navigation) and a
  // failure is silent — the list still renders, and 重新扫描 is right there.
  useEffect(() => {
    if (autoScanned) return;
    autoScanned = true;
    void api
      .libraryScan()
      .then(() => queryClient.invalidateQueries({ queryKey: ["library"] }))
      .catch(() => undefined);
  }, [queryClient]);

  const toggleFavorite = useMutation({
    mutationFn: (item: LibraryItem) => api.libraryUpdate(item.id, { favorite: !item.favorite }),
    onSuccess: (result) => {
      toast.success(result.item.favorite ? "已收藏" : "已取消收藏", result.item.name);
      void queryClient.invalidateQueries({ queryKey: ["library"] });
      void queryClient.invalidateQueries({ queryKey: ["library-item"] });
    },
    onError: (error) => toast.error("操作失败", error instanceof ApiError ? error.message : String(error)),
  });

  const saveTags = useMutation({
    mutationFn: (payload: { item: LibraryItem; tags: string[] }) =>
      api.libraryUpdate(payload.item.id, { tags: payload.tags }),
    // Paint the new chip immediately; the server returns tags sorted and
    // de-duplicated, which the refetch will settle.
    onMutate: ({ item, tags }) => {
      queryClient.setQueryData<{ item: LibraryItem } | undefined>(["library-item", item.id], (old) =>
        old ? { ...old, item: { ...old.item, tags } } : old,
      );
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["library"] });
      void queryClient.invalidateQueries({ queryKey: ["library-item"] });
    },
    onError: (error) => {
      toast.error("标签保存失败", error instanceof ApiError ? error.message : String(error));
      void queryClient.invalidateQueries({ queryKey: ["library-item"] });
    },
  });

  const remove = useMutation({
    mutationFn: (payload: { item: LibraryItem; deleteFile: boolean }) =>
      api.libraryDelete(payload.item.id, payload.deleteFile),
    onSuccess: (result) => {
      toast.success("已从作品库移除", result.fileDeleted ? "产物文件也已删除" : "产物文件保留在磁盘");
      setConfirmDelete(null);
      setSelectedId("");
      void queryClient.invalidateQueries({ queryKey: ["library"] });
    },
    onError: (error) => toast.error("删除失败", error instanceof ApiError ? error.message : String(error)),
  });

  const removeMany = useMutation({
    mutationFn: (ids: string[]) => api.batchDeleteLibrary(ids),
    onSuccess: async (result) => {
      for (const id of result.deleted) {
        queryClient.removeQueries({ queryKey: ["library-item", id] });
      }
      await queryClient.invalidateQueries({ queryKey: ["library"] });
      setConfirmBatchRemove(false);
      if (selectedId && result.deleted.includes(selectedId)) setSelectedId("");
      if (result.failed.length === 0) {
        setPicked(new Set());
        setBatchMode(false);
        toast.success(
          "已从作品库移除",
          `共 ${result.deletedCount} 件作品；磁盘文件保留`,
        );
      } else {
        setPicked(new Set(result.failed.map((item) => item.id)));
        const reasons = [...new Set(result.failed.map((item) => item.message).filter(Boolean))]
          .slice(0, 2)
          .join("；");
        toast.warn(
          `已移除 ${result.deletedCount} 件作品，${result.failed.length} 件失败`,
          reasons || "未移除的项目已保留",
        );
      }
    },
    onError: (error) => {
      setConfirmBatchRemove(false);
      toast.error(
        "批量移除失败",
        error instanceof ApiError ? error.message : String(error),
      );
    },
  });

  const reproduce = useMutation({
    mutationFn: (item: LibraryItem) => api.librarySpec(item.id),
    onSuccess: async (result, item) => {
      const title = `复现 · ${item.name}`;
      const stamp = new Date().toISOString();
      useWorkbench.getState().loadDraft({
        id: "main",
        title,
        spec: result.spec,
        createdAt: stamp,
        updatedAt: stamp,
      });
      try {
        await api.saveDraft("main", result.spec, title);
      } catch {
        // The workbench still holds the spec in memory; autosave will retry.
      }
      toast.success("已载入工作台", "参数已还原，可直接再次生成");
      onNavigate("#/generate");
    },
    onError: (error) => toast.error("无法复现", error instanceof ApiError ? error.message : String(error)),
  });

  const loadEmbedded = useMutation({
    mutationFn: (item: LibraryItem) => api.libraryRenderspec(item.id),
    onSuccess: async (result, item) => {
      const title = `载入 · ${item.name}`;
      const stamp = new Date().toISOString();
      useWorkbench.getState().loadDraft({
        id: "main",
        title,
        spec: result.spec,
        createdAt: stamp,
        updatedAt: stamp,
      });
      try {
        await api.saveDraft("main", result.spec, title);
      } catch {
        // Autosave will retry; the in-memory draft is already usable.
      }
      toast.success("已载入内嵌参数", "来自成品里的 RenderSpec，可直接修改后重跑");
      onNavigate("#/generate");
    },
    onError: (error) => toast.error("无法读取内嵌参数", error instanceof ApiError ? error.message : String(error)),
  });

  const replay = useMutation({
    mutationFn: (item: LibraryItem) => api.libraryReplay(item.id),
    onSuccess: (result) => {
      toast.success("已提交 1:1 回放", "引擎会用成品里的 RenderSpec 直接重跑");
      onNavigate(`#/queue/${result.job.id}`);
    },
    onError: (error) => toast.error("无法回放", error instanceof ApiError ? error.message : String(error)),
  });

  const reveal = useMutation({
    mutationFn: (item: LibraryItem) => api.revealJob(item.jobId || ""),
    onError: () => toast.info("该作品没有关联任务", "可在详情里复制文件路径"),
  });

  return (
    <div className="page library-page">
      <div className="library-head">
        <div>
          <h2>作品库</h2>
          <p className="muted small">
            {listQuery.isLoading ? "正在扫描输出目录…" : `共 ${total} 件作品 · 自动索引输出目录与任务产物`}
          </p>
        </div>
        <div className="row gap-2 wrap">
          <div className="library-search">
            <Search size={14} />
            <Input
              value={query}
              placeholder="搜索提示词、路径或模型"
              onChange={(event) => setQuery(event.target.value)}
              aria-label="搜索作品"
            />
          </div>
          {!batchMode && (
            <Button
              variant="secondary"
              icon={<Trash2 size={14} />}
              onClick={enterBatch}
              disabled={items.length === 0}
            >
              批量移除
            </Button>
          )}
          <Tooltip content="重新扫描输出目录">
            <Button
              variant="ghost"
              icon={rescan.isPending ? <Spinner size={14} /> : <RefreshCw size={14} />}
              onClick={() => rescan.mutate()}
              loading={rescan.isPending}
            >
              重新扫描
            </Button>
          </Tooltip>
        </div>
      </div>

      <div className="library-filters row gap-2 wrap">
        <Select value={kind} onChange={(event) => setKind(event.target.value)} aria-label="类型">
          <option value="">全部类型</option>
          <option value="image">图片</option>
          <option value="video">视频</option>
          <option value="audio">音频</option>
        </Select>
        <Select value={mode} onChange={(event) => setMode(event.target.value)} aria-label="模式">
          <option value="">全部模式</option>
          {modes.map((item) => (
            <option key={item} value={item}>
              {item}
            </option>
          ))}
        </Select>
        <Select value={sort} onChange={(event) => setSort(event.target.value as LibrarySort)} aria-label="排序">
          <option value="newest">最新优先</option>
          <option value="oldest">最早优先</option>
          <option value="largest">体积最大</option>
          <option value="name">按文件名</option>
        </Select>
        <Button
          variant={favorite ? "primary" : "ghost"}
          size="sm"
          icon={<Star size={13} />}
          onClick={() => setFavorite((value) => !value)}
        >
          只看收藏
        </Button>
      </div>

      <div className="library-layout">
        <div className="library-grid-wrap">
          {batchMode && (
            <SelectionBar
              count={batchIds.length}
              allSelected={allSelected}
              canSelectAll={items.length > 0}
              onToggleAll={toggleAll}
              onDelete={() => setConfirmBatchRemove(true)}
              onExit={exitBatch}
              deleting={removeMany.isPending}
              deleteLabel="移除选中"
              hint="仅从作品库移除，磁盘文件保留"
            />
          )}
          {listQuery.isLoading ? (
            <div className="library-loading">
              <Spinner size={16} /> 正在建立索引…
            </div>
          ) : items.length === 0 ? (
            <EmptyState
              icon={<Wand2 size={26} />}
              title={debounced || kind || mode || favorite ? "没有匹配的作品" : "作品库还是空的"}
              description={
                debounced || kind || mode || favorite
                  ? "换个关键词或清空过滤条件试试。"
                  : "生成成功后产物会自动入库；也可以把输出目录里的文件放进来后重新扫描。"
              }
              actions={
                debounced || kind || mode || favorite ? (
                  <Button
                    variant="secondary"
                    onClick={() => {
                      setQuery("");
                      setKind("");
                      setMode("");
                      setFavorite(false);
                    }}
                  >
                    清空过滤
                  </Button>
                ) : (
                  <Button variant="primary" onClick={() => onNavigate("#/generate")}>
                    去生成
                  </Button>
                )
              }
            />
          ) : (
            <>
              <div className="library-grid">
                {items.map((item) => (
                  <LibraryCard
                    key={item.id}
                    item={item}
                    active={selected?.id === item.id}
                    onSelect={() => setSelectedId(item.id)}
                    selectable={batchMode}
                    selected={batchMode && picked.has(item.id)}
                    onToggle={() => togglePick(item.id)}
                  />
                ))}
              </div>
              {items.length < total && (
                <div className="library-more">
                  <Button variant="secondary" onClick={() => setLimit((value) => value + PAGE_SIZE)} loading={listQuery.isFetching}>
                    加载更多（{items.length}/{total}）
                  </Button>
                </div>
              )}
            </>
          )}
        </div>

        <aside className="library-detail">
          {!detail ? (
            <Card>
              <CardBody>
                <p className="muted small">选择左侧任意作品查看详情。</p>
              </CardBody>
            </Card>
          ) : (
            <Card>
              <div className="library-detail-media">
                <MediaPreview key={detail.id} item={detail} />
              </div>
              <CardBody>
                <div className="row gap-2 wrap">
                  <h3 className="library-detail-name" title={detail.path}>
                    {detail.name}
                  </h3>
                  {detail.mode && <Badge tone="accent">{detail.mode}</Badge>}
                  <Badge tone="neutral">{detail.kind}</Badge>
                  {!detail.exists && <Badge tone="warn">文件缺失</Badge>}
                </div>

                <dl className="library-meta">
                  <div>
                    <dt>尺寸</dt>
                    <dd>{detail.width && detail.height ? `${detail.width}×${detail.height}` : "—"}</dd>
                  </div>
                  <div>
                    <dt>时长</dt>
                    <dd>{detail.durationS ? `${detail.durationS.toFixed(2)}s` : "—"}</dd>
                  </div>
                  <div>
                    <dt>体积</dt>
                    <dd>{bytes(detail.sizeBytes)}</dd>
                  </div>
                  <div>
                    <dt>seed</dt>
                    <dd className="mono">{detail.seed ?? "—"}</dd>
                  </div>
                  <div>
                    <dt>模型</dt>
                    <dd className="truncate" title={detail.model}>
                      {detail.model || "—"}
                    </dd>
                  </div>
                  <div>
                    <dt>创建</dt>
                    <dd>{detail.createdAt ? dateTime(detail.createdAt) : "—"}</dd>
                  </div>
                  <div>
                    <dt>引擎</dt>
                    <dd>{detail.engine || "—"}</dd>
                  </div>
                  <div>
                    <dt>耗时</dt>
                    <dd>{detail.elapsedS ? `${detail.elapsedS.toFixed(1)}s` : "—"}</dd>
                  </div>
                </dl>

                {detail.prompt && (
                  <div className="library-prompt">
                    <span className="muted small">提示词</span>
                    <p>{detail.prompt}</p>
                  </div>
                )}

                <TagEditor
                  key={detail.id}
                  tags={detail.tags}
                  pending={saveTags.isPending}
                  onChange={(tags) => saveTags.mutate({ item: detail, tags })}
                />

                <p className="muted small mono truncate" title={detail.path}>
                  {detail.path}
                </p>

                <div className="row gap-2 wrap library-actions">
                  <Button
                    variant="primary"
                    size="sm"
                    icon={<Wand2 size={13} />}
                    onClick={() => reproduce.mutate(detail)}
                    loading={reproduce.isPending}
                  >
                    一键复现
                  </Button>
                  <Button
                    variant="secondary"
                    size="sm"
                    icon={<Wand2 size={13} />}
                    onClick={() => loadEmbedded.mutate(detail)}
                    loading={loadEmbedded.isPending}
                    disabled={replay.isPending}
                  >
                    载入内嵌参数
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    icon={<Play size={13} />}
                    onClick={() => replay.mutate(detail)}
                    loading={replay.isPending}
                    disabled={loadEmbedded.isPending}
                  >
                    1:1 回放
                  </Button>
                  <Button
                    variant="secondary"
                    size="sm"
                    icon={<Star size={13} />}
                    onClick={() => toggleFavorite.mutate(detail)}
                    loading={toggleFavorite.isPending}
                  >
                    {detail.favorite ? "取消收藏" : "收藏"}
                  </Button>
                  {detail.jobId && (
                    <Button variant="ghost" size="sm" icon={<FolderOpen size={13} />} onClick={() => reveal.mutate(detail)}>
                      定位产物
                    </Button>
                  )}
                  <Button
                    variant="ghost"
                    size="sm"
                    icon={<Trash2 size={13} />}
                    onClick={() => setConfirmDelete({ item: detail, deleteFile: false })}
                  >
                    移除
                  </Button>
                </div>
              </CardBody>
            </Card>
          )}
        </aside>
      </div>

      <ConfirmDialog
        open={confirmDelete !== null}
        onOpenChange={(open) => !open && setConfirmDelete(null)}
        title="从作品库移除"
        description={
          confirmDelete
            ? `「${confirmDelete.item.name}」将从索引中移除，磁盘文件默认保留。`
            : ""
        }
        confirmLabel="移除"
        tone="danger"
        loading={remove.isPending}
        onConfirm={() => confirmDelete && remove.mutate(confirmDelete)}
      />

      <ConfirmDialog
        open={confirmBatchRemove}
        onOpenChange={setConfirmBatchRemove}
        title="从作品库移除选中的作品"
        description={`将已选 ${batchIds.length} 件作品从作品库索引中移除；磁盘上的产物文件会保留。`}
        confirmLabel={`移除 ${batchIds.length} 件`}
        tone="danger"
        loading={removeMany.isPending}
        onConfirm={() => {
          if (batchIds.length > 0) removeMany.mutate(batchIds);
        }}
      />
    </div>
  );
}

/** Add/remove tags on one artwork. Remounted per item id so the draft resets. */
function TagEditor({
  tags,
  pending,
  onChange,
}: {
  tags: string[];
  pending: boolean;
  onChange: (tags: string[]) => void;
}) {
  const [draft, setDraft] = useState("");

  const add = () => {
    // The backend stores tags comma-separated, so a comma inside one would
    // silently split it into two. Fold it into a space instead.
    const value = draft.trim().replace(/[,，]/g, " ").replace(/\s+/g, " ").trim();
    setDraft("");
    if (!value || tags.includes(value)) return;
    onChange([...tags, value]);
  };

  return (
    <div className="library-tags">
      <span className="muted small">标签</span>
      <div className="tag-list" role="group" aria-label="作品标签">
        {tags.length === 0 ? (
          <span className="muted small">还没有标签，输入后回车即可添加</span>
        ) : (
          tags.map((tag) => (
            <span key={tag} className="tag-chip">
              <span>{tag}</span>
              <button
                type="button"
                disabled={pending}
                aria-label={`移除标签 ${tag}`}
                title={`移除标签 ${tag}`}
                onClick={() => onChange(tags.filter((value) => value !== tag))}
              >
                <X size={11} />
              </button>
            </span>
          ))
        )}
      </div>
      <form
        className="tag-form"
        onSubmit={(event) => {
          event.preventDefault();
          add();
        }}
      >
        <Input
          className="tag-input"
          value={draft}
          maxLength={32}
          placeholder="添加标签（回车）"
          aria-label="添加标签"
          onChange={(event) => setDraft(event.target.value)}
        />
      </form>
    </div>
  );
}
