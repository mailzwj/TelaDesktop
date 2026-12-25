import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Check,
  Folder,
  FolderOpen,
  List,
  Search,
  Star,
  Tag,
} from "lucide-react";
import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { api, ApiError } from "../../lib/api";
import { bytes } from "../../lib/format";
import { resolveCurrent, type ModelOption } from "../../lib/modelOptions";
import {
  classifyModels,
  groupByFolder,
  matchesTokens,
  searchTokens,
  sortModels,
  sortTags,
  type ClassifiedModel,
  type ModelSort,
  type ModelTag,
  type ModelTagGroup,
} from "../../lib/modelTags";
import type { ModelPrefs } from "../../lib/types";
import { toast } from "../../stores/toasts";
import {
  Badge,
  Button,
  EmptyState,
  Input,
  Modal,
  Select,
  Spinner,
  cn,
  type BadgeTone,
} from "../ui";

const PAGE_SIZE = 200;

type Category = { kind: "all" | "favorites" | "folder" | "tag"; id?: string };
type SourceFilter = "" | "primary" | "external";

const TAG_TONES: Record<ModelTagGroup, BadgeTone> = {
  mode: "info",
  steps: "accent",
  acceleration: "accent",
  precision: "neutral",
};

const favoriteKey = (path: string) => path.toLowerCase();

/**
 * Shared checkpoint / LoRA picker.
 *
 * The search, folder categories and filename tags are derived from the
 * catalogue on every open; only favourites are persisted (server-side, so a
 * random dev port or a second window cannot lose them).  The caller passes the
 * already-built options and handles the picked value, keeping the engine-value
 * rules in one place (`lib/modelOptions.ts`).
 */
export function ModelPickerDialog({
  open,
  onOpenChange,
  role,
  title,
  options,
  value,
  onPick,
  supportsUnpruned,
  allowClear = false,
  loading = false,
  error = null,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  role: string;
  title: string;
  options: ModelOption[];
  value: string;
  onPick: (value: string) => void;
  supportsUnpruned?: boolean;
  allowClear?: boolean;
  loading?: boolean;
  error?: string | null;
}) {
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState<Category>({ kind: "all" });
  const [source, setSource] = useState<SourceFilter>("");
  const [sort, setSort] = useState<ModelSort>("name");
  const [showBroken, setShowBroken] = useState(false);
  const [limit, setLimit] = useState(PAGE_SIZE);
  const [highlight, setHighlight] = useState<number | null>(null);
  const listId = useId();
  const searchRef = useRef<HTMLInputElement>(null);
  const queryClient = useQueryClient();

  const current = useMemo(() => resolveCurrent(options, value, role), [options, value, role]);
  const currentValue = value.trim();

  const favoritesQuery = useQuery({
    queryKey: ["model-prefs"],
    queryFn: api.modelPrefs,
    enabled: open,
    staleTime: 0,
  });
  const favoriteKeys = useMemo(
    () => new Set((favoritesQuery.data?.favorites ?? []).map(favoriteKey)),
    [favoritesQuery.data],
  );
  const favoriteReady = favoritesQuery.isSuccess;

  const favoriteMutation = useMutation({
    mutationFn: (variables: { path: string; favorite: boolean }) =>
      api.setModelFavorite(variables),
    onMutate: async (variables) => {
      await queryClient.cancelQueries({ queryKey: ["model-prefs"] });
      const previous = queryClient.getQueryData<ModelPrefs>(["model-prefs"]);
      const currentFavorites = previous?.favorites ?? [];
      const key = favoriteKey(variables.path);
      const next = variables.favorite
        ? currentFavorites.some((item) => favoriteKey(item) === key)
          ? currentFavorites
          : [...currentFavorites, variables.path]
        : currentFavorites.filter((item) => favoriteKey(item) !== key);
      queryClient.setQueryData<ModelPrefs>(["model-prefs"], { favorites: next });
      return { previous };
    },
    onError: (mutationError, _variables, context) => {
      if (context?.previous) {
        queryClient.setQueryData(["model-prefs"], context.previous);
      }
      const detail =
        mutationError instanceof ApiError
          ? [mutationError.message, mutationError.detail].filter(Boolean).join("：")
          : String(mutationError);
      toast.error("收藏失败", detail);
    },
    onSuccess: (data) => {
      queryClient.setQueryData<ModelPrefs>(["model-prefs"], data);
    },
  });

  const classified = useMemo(() => classifyModels(options), [options]);
  const brokenCount = useMemo(
    () => classified.filter((model) => model.option.broken).length,
    [classified],
  );
  const base = useMemo(
    () =>
      classified.filter((model) => {
        if (!showBroken && model.option.broken) return false;
        if (source && model.source !== source) return false;
        return true;
      }),
    [classified, showBroken, source],
  );

  const folderEntries = useMemo(() => {
    const map = new Map<string, { label: string; count: number }>();
    for (const model of classified) {
      if (!map.has(model.folder)) {
        map.set(model.folder, { label: model.folderLabel, count: 0 });
      }
    }
    for (const model of base) {
      const entry = map.get(model.folder);
      if (entry) entry.count += 1;
    }
    return [...map.entries()]
      .sort(([left], [right]) => {
        if (left === "" && right !== "") return -1;
        if (right === "" && left !== "") return 1;
        return left.localeCompare(right);
      })
      .map(([key, entry]) => ({ key, ...entry }));
  }, [classified, base]);

  const tagEntries = useMemo(() => {
    const map = new Map<string, { tag: ModelTag; count: number }>();
    for (const model of classified) {
      for (const tag of model.tags) {
        if (!map.has(tag.id)) map.set(tag.id, { tag, count: 0 });
      }
    }
    for (const model of base) {
      for (const tag of model.tags) {
        const entry = map.get(tag.id);
        if (entry) entry.count += 1;
      }
    }
    return sortTags([...map.values()].map((entry) => entry.tag)).map((tag) => ({
      tag,
      count: map.get(tag.id)?.count ?? 0,
    }));
  }, [classified, base]);

  const favoriteCount = useMemo(
    () =>
      base.filter((model) => favoriteKeys.has(favoriteKey(model.entry.path))).length,
    [base, favoriteKeys],
  );

  const ordered = useMemo(() => {
    const tokens = searchTokens(query);
    const result = base.filter((model) => {
      if (
        category.kind === "favorites" &&
        !favoriteKeys.has(favoriteKey(model.entry.path))
      ) {
        return false;
      }
      if (category.kind === "folder" && model.folder !== (category.id ?? "")) {
        return false;
      }
      if (category.kind === "tag" && !model.tags.some((tag) => tag.id === category.id)) {
        return false;
      }
      return matchesTokens(model, tokens);
    });
    return sortModels(result, sort);
  }, [base, category, favoriteKeys, query, sort]);

  const visible = useMemo(() => ordered.slice(0, limit), [limit, ordered]);
  const grouped = category.kind === "all" || category.kind === "favorites";

  type RenderItem =
    | { kind: "group"; key: string; label: string }
    | { kind: "row"; model: ClassifiedModel; index: number };
  const renderItems = useMemo<RenderItem[]>(() => {
    if (grouped) {
      const items: RenderItem[] = [];
      let index = 0;
      for (const group of groupByFolder(visible)) {
        items.push({ kind: "group", key: group.key, label: group.label });
        for (const model of group.models) {
          items.push({ kind: "row", model, index });
          index += 1;
        }
      }
      return items;
    }
    return visible.map((model, index) => ({ kind: "row", model, index }));
  }, [grouped, visible]);
  const flatRows = useMemo(
    () => renderItems.flatMap((item) => (item.kind === "row" ? [item.model] : [])),
    [renderItems],
  );

  useEffect(() => {
    if (!open) return;
    setQuery("");
    setCategory({ kind: "all" });
    setSource("");
    setSort("name");
    setShowBroken(false);
    setLimit(PAGE_SIZE);
    setHighlight(null);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    setLimit(PAGE_SIZE);
    setHighlight(null);
  }, [open, query, category, source, sort, showBroken]);

  useEffect(() => {
    if (!open) return;
    const timer = window.setTimeout(() => searchRef.current?.focus(), 0);
    return () => window.clearTimeout(timer);
  }, [open]);

  useEffect(() => {
    if (highlight === null) return;
    if (flatRows.length === 0) setHighlight(null);
    else if (highlight >= flatRows.length) setHighlight(flatRows.length - 1);
  }, [flatRows.length, highlight]);

  useEffect(() => {
    if (highlight === null) return;
    document
      .getElementById(`${listId}-opt-${highlight}`)
      ?.scrollIntoView({ block: "nearest" });
  }, [highlight, listId]);

  const choose = (next: string) => {
    onPick(next);
    onOpenChange(false);
  };

  const clearFilters = () => {
    setQuery("");
    setCategory({ kind: "all" });
    setSource("");
    setShowBroken(false);
  };

  const toggleFavorite = (model: ClassifiedModel) => {
    if (!favoriteReady || favoriteMutation.isPending) return;
    const path = model.entry.path;
    favoriteMutation.mutate({
      path,
      favorite: !favoriteKeys.has(favoriteKey(path)),
    });
  };

  const handleSearchKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (flatRows.length === 0) return;
      setHighlight((row) =>
        row === null ? 0 : Math.min(row + 1, flatRows.length - 1),
      );
      return;
    }
    if (event.key === "ArrowUp") {
      event.preventDefault();
      if (flatRows.length === 0) return;
      setHighlight((row) =>
        row === null ? flatRows.length - 1 : Math.max(row - 1, 0),
      );
      return;
    }
    if (event.key === "Home") {
      event.preventDefault();
      if (flatRows.length > 0) setHighlight(0);
      return;
    }
    if (event.key === "End") {
      event.preventDefault();
      if (flatRows.length > 0) setHighlight(flatRows.length - 1);
      return;
    }
    if (event.key === "Enter") {
      const selected =
        highlight !== null
          ? flatRows[highlight]
          : flatRows.length === 1
            ? flatRows[0]
            : null;
      if (selected) {
        event.preventDefault();
        choose(selected.option.value);
      }
    }
  };

  const isNavActive = (kind: Category["kind"], id = "") =>
    category.kind === kind && (category.id ?? "") === id;

  const roleLabel =
    role === "diffusion" ? "diffusion_models" : role === "lora" ? "loras" : role;
  const description = `${roleLabel} · 共 ${options.length} 个${loading ? " · 扫描中…" : ""}`;

  const renderRow = (model: ClassifiedModel, index: number) => {
    const isCurrent = model.option.value === currentValue;
    const isHighlighted = highlight === index;
    const isFavorite = favoriteKeys.has(favoriteKey(model.entry.path));
    const starLabel = `${isFavorite ? "取消收藏" : "收藏"} ${model.entry.name}`;
    const unprunedLabel =
      supportsUnpruned === false
        ? "未剪枝（需 tela 0.5.21+）"
        : supportsUnpruned === true
          ? "未剪枝（加载时投影）"
          : "未剪枝";
    return (
      <div
        key={`row:${model.option.value}`}
        id={`${listId}-opt-${index}`}
        className={cn(
          "model-picker-row",
          isHighlighted && "is-highlighted",
          isCurrent && "is-current",
        )}
      >
        <button
          type="button"
          className="model-picker-star"
          aria-label={starLabel}
          aria-pressed={isFavorite}
          disabled={!favoriteReady || favoriteMutation.isPending}
          onClick={() => toggleFavorite(model)}
          title={starLabel}
        >
          <Star size={13} fill={isFavorite ? "currentColor" : "none"} aria-hidden />
        </button>
        <button
          type="button"
          className="model-picker-row-main"
          onClick={() => choose(model.option.value)}
          aria-current={isCurrent ? "true" : undefined}
          title={`${model.entry.path}${model.entry.modifiedAt ? `\n修改：${model.entry.modifiedAt}` : ""}`}
        >
          <span className="model-picker-row-title">
            <span className="model-picker-row-name">{model.entry.name}</span>
            <span className="model-picker-row-badges">
              {model.tags.map((tag) => (
                <Badge key={tag.id} tone={TAG_TONES[tag.group]}>
                  {tag.label}
                </Badge>
              ))}
              {model.option.unpruned && (
                <Badge tone={supportsUnpruned === false ? "warn" : "neutral"}>
                  {unprunedLabel}
                </Badge>
              )}
              {model.option.external && <Badge tone="neutral">外部目录</Badge>}
              {model.option.broken && <Badge tone="danger">引擎无法加载</Badge>}
            </span>
          </span>
          <span className="model-picker-row-meta">
            {model.subPath && model.subPath !== model.entry.name && (
              <span className="model-picker-row-path">{model.subPath}</span>
            )}
            <span>{bytes(model.entry.sizeBytes)}</span>
            {isCurrent && (
              <span className="model-picker-current-mark">
                <Check size={11} aria-hidden /> 当前
              </span>
            )}
          </span>
        </button>
      </div>
    );
  };

  let content: ReactNode;
  if (loading && classified.length === 0) {
    content = (
      <div className="model-picker-loading">
        <Spinner size={16} /> 正在扫描模型…
      </div>
    );
  } else if (error && classified.length === 0) {
    content = (
      <EmptyState
        compact
        icon={<AlertTriangle size={24} />}
        title="模型扫描失败"
        description={error}
      />
    );
  } else if (classified.length === 0) {
    content = (
      <EmptyState
        compact
        icon={<Folder size={24} />}
        title="没有可选的模型"
        description={
          role === "diffusion"
            ? "diffusion_models 里没有模型，先在设置里确认模型根。"
            : "loras 目录里没有可用模型，先在设置里确认模型根。"
        }
      />
    );
  } else if (ordered.length === 0) {
    content = (
      <EmptyState
        compact
        icon={<Search size={24} />}
        title="没有匹配的模型"
        description="换个关键词，或清空分类与筛选条件试试。"
        actions={
          <Button variant="secondary" size="sm" onClick={clearFilters}>
            清空筛选
          </Button>
        }
      />
    );
  } else {
    content = (
      <>
        <div className="model-picker-list" id={listId}>
          {renderItems.map((item) =>
            item.kind === "group" ? (
              <div key={`group:${item.key}`} className="model-picker-group-title">
                {item.label}
              </div>
            ) : (
              renderRow(item.model, item.index)
            ),
          )}
        </div>
        {ordered.length > limit && (
          <div className="model-picker-more">
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setLimit((currentLimit) => currentLimit + PAGE_SIZE)}
            >
              显示更多（还有 {ordered.length - limit} 个）
            </Button>
          </div>
        )}
      </>
    );
  }

  return (
    <Modal
      open={open}
      onOpenChange={onOpenChange}
      title={title}
      description={description}
      size="xl"
      footer={
        <>
          <span className="model-picker-current-note muted small">
            {current.label ? `当前：${current.label}` : "当前：未选择"}
          </span>
          <span className="spacer" />
          {allowClear && value.trim() && (
            <Button variant="ghost" size="sm" onClick={() => choose("")}>
              清除选择
            </Button>
          )}
          <Button variant="secondary" size="sm" onClick={() => onOpenChange(false)}>
            关闭
          </Button>
        </>
      }
    >
      <div className="model-picker">
        <div className="model-picker-toolbar">
          <div className="model-picker-search">
            <Search size={14} aria-hidden />
            <Input
              ref={searchRef}
              autoFocus
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              onKeyDown={handleSearchKeyDown}
              placeholder="搜索文件名、文件夹或标签…"
              aria-label={role === "diffusion" ? "搜索 checkpoint" : "搜索 LoRA"}
              spellCheck={false}
            />
          </div>
          <Select
            value={source}
            onChange={(event) => setSource(event.target.value as SourceFilter)}
            aria-label="来源"
          >
            <option value="">全部来源</option>
            <option value="primary">主目录</option>
            <option value="external">外部目录</option>
          </Select>
          <Select
            value={sort}
            onChange={(event) => setSort(event.target.value as ModelSort)}
            aria-label="排序"
          >
            <option value="name">按名称</option>
            <option value="modified">最近修改</option>
            <option value="size">体积最大</option>
          </Select>
          {brokenCount > 0 && (
            <Button
              variant={showBroken ? "primary" : "ghost"}
              size="sm"
              icon={<AlertTriangle size={13} />}
              aria-pressed={showBroken}
              onClick={() => setShowBroken((currentValue) => !currentValue)}
            >
              显示 tela 无法加载的 ({brokenCount})
            </Button>
          )}
          <span className="spacer" />
          <span className="muted small">
            {loading ? "正在扫描…" : `共 ${ordered.length} 个`}
          </span>
        </div>

        {current.missing && (
          <div className="model-picker-warning" role="status">
            <AlertTriangle size={14} aria-hidden />
            <span>当前：{current.label}</span>
          </div>
        )}

        <div className="model-picker-layout">
          <nav className="model-picker-nav" aria-label="模型分类">
            <button
              type="button"
              className={cn(
                "model-picker-nav-item",
                isNavActive("favorites") && "is-active",
              )}
              aria-pressed={isNavActive("favorites")}
              onClick={() => setCategory({ kind: "favorites" })}
            >
              <Star size={12} aria-hidden />
              <span className="label">收藏</span>
              <span className="count">{favoriteCount}</span>
            </button>
            <button
              type="button"
              className={cn("model-picker-nav-item", isNavActive("all") && "is-active")}
              aria-pressed={isNavActive("all")}
              onClick={() => setCategory({ kind: "all" })}
            >
              <List size={12} aria-hidden />
              <span className="label">全部</span>
              <span className="count">{base.length}</span>
            </button>

            <div className="model-picker-nav-title">文件夹</div>
            {folderEntries.map((folder) => (
              <button
                key={`folder:${folder.key}`}
                type="button"
                className={cn(
                  "model-picker-nav-item",
                  isNavActive("folder", folder.key) && "is-active",
                )}
                aria-pressed={isNavActive("folder", folder.key)}
                onClick={() => setCategory({ kind: "folder", id: folder.key })}
                title={folder.label}
              >
                {folder.key === "" ? (
                  <FolderOpen size={12} aria-hidden />
                ) : (
                  <Folder size={12} aria-hidden />
                )}
                <span className="label">{folder.label}</span>
                <span className="count">{folder.count}</span>
              </button>
            ))}

            <div className="model-picker-nav-title">自动标签</div>
            {tagEntries.length === 0 ? (
              <div className="model-picker-nav-empty">没有识别出标签</div>
            ) : (
              tagEntries.map(({ tag, count }) => (
                <button
                  key={`tag:${tag.id}`}
                  type="button"
                  className={cn(
                    "model-picker-nav-item",
                    isNavActive("tag", tag.id) && "is-active",
                  )}
                  aria-pressed={isNavActive("tag", tag.id)}
                  onClick={() => setCategory({ kind: "tag", id: tag.id })}
                  title={`${tag.label}（自动标签）`}
                >
                  <Tag size={12} aria-hidden />
                  <span className="label">{tag.label}</span>
                  <span className="count">{count}</span>
                </button>
              ))
            )}
          </nav>
          <div className="model-picker-content">{content}</div>
        </div>
      </div>
    </Modal>
  );
}
