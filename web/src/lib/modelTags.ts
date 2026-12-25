import type { ModelEntry } from "./types";
import type { ModelOption } from "./modelOptions";

/**
 * Derived classification for the model picker.
 *
 * Nothing here is persisted or written into a Spec: folder + tags are a view of
 * the catalogue.  The rules intentionally only read the filename / scan fields
 * and stay conservative; the auto-tag label in the UI tells the user they are
 * heuristics, never a compatibility verdict.
 */

export type ModelTagGroup = "mode" | "steps" | "acceleration" | "precision";

export interface ModelTag {
  id: string;
  label: string;
  group: ModelTagGroup;
  keywords: string[];
}

export interface ClassifiedModel {
  option: ModelOption;
  entry: ModelEntry;
  /** First directory under the role dir; "" for files directly in it. */
  folder: string;
  folderLabel: string;
  /** Path below the top-level folder (used only when it adds depth). */
  subPath: string;
  tags: ModelTag[];
  source: "primary" | "external";
  /** Lower-cased haystack for the AND-token search. */
  searchText: string;
}

export interface ModelGroup {
  key: string;
  label: string;
  models: ClassifiedModel[];
}

export type ModelSort = "name" | "modified" | "size";

export const ROOT_FOLDER_LABEL = "根目录";

const TAG_GROUP_ORDER: ModelTagGroup[] = ["mode", "steps", "acceleration", "precision"];
const collator = new Intl.Collator(undefined, { sensitivity: "base", numeric: true });

const MODE_LABELS: Record<string, string> = {
  t2va: "T2VA",
  i2va: "I2VA",
  fl2va: "FL2VA",
  l2va: "L2VA",
  ref2va: "Ref2VA",
};
const MODE_ORDER = ["t2va", "i2va", "fl2va", "l2va", "ref2va"] as const;
const MODE_RE = /(^|[^a-z0-9])(t2va|i2va|fl2va|l2va|ref2va)(?![a-z0-9])/gi;
const STEPS_RE = /(^|[^0-9])(\d{1,3})[-_ ]?(?:steps?(?![a-z])|步)/gi;
const ACCELERATION_RE =
  /(^|[^a-z0-9])(?:turbo|lightx2v|anyflow|distill|lightning|lcm|hyper)(?![a-z0-9])/i;
const ACCELERATION_KEYWORDS = [
  "加速",
  "turbo",
  "lightx2v",
  "anyflow",
  "distill",
  "lightning",
  "lcm",
  "hyper",
];

function autoTags(entry: ModelEntry): ModelTag[] {
  const name = entry.name;
  const tags: ModelTag[] = [];

  const modes = new Set<string>();
  for (const match of name.matchAll(MODE_RE)) {
    const mode = (match[2] || "").toLowerCase();
    if (mode) modes.add(mode);
  }
  for (const mode of MODE_ORDER) {
    if (!modes.has(mode)) continue;
    tags.push({
      id: `mode:${mode}`,
      label: MODE_LABELS[mode],
      group: "mode",
      keywords: [mode],
    });
  }

  const steps = new Set<number>();
  for (const match of name.matchAll(STEPS_RE)) {
    const value = Number(match[2]);
    if (Number.isFinite(value)) steps.add(value);
  }
  for (const value of [...steps].sort((left, right) => left - right)) {
    tags.push({
      id: `steps:${value}`,
      label: `${value} 步`,
      group: "steps",
      keywords: [
        `${value}步`,
        `${value}step`,
        `${value}steps`,
        `${value}-step`,
        `${value}_step`,
        `${value} step`,
        `${value} steps`,
      ],
    });
  }

  if (ACCELERATION_RE.test(name)) {
    tags.push({
      id: "acceleration",
      label: "加速",
      group: "acceleration",
      keywords: ACCELERATION_KEYWORDS,
    });
  }

  const precision = (entry.precision || "").trim().toLowerCase();
  if (precision) {
    tags.push({
      id: `precision:${precision}`,
      label: precision.toUpperCase(),
      group: "precision",
      keywords: [precision, precision.toUpperCase()],
    });
  }

  return tags;
}

export function sortTags(tags: ModelTag[]): ModelTag[] {
  return [...tags].sort((left, right) => {
    const group =
      TAG_GROUP_ORDER.indexOf(left.group) - TAG_GROUP_ORDER.indexOf(right.group);
    if (group !== 0) return group;
    return collator.compare(left.label, right.label);
  });
}

function classifyModel(option: ModelOption): ClassifiedModel | null {
  const entry = option.entry;
  if (!entry || option.synthetic) return null;

  const parts = entry.relPath.split("/");
  const afterRole = parts.length > 1 ? parts.slice(1) : [entry.name];
  const dirs = afterRole.slice(0, -1);
  const folder = dirs[0] ?? "";
  const subPath = afterRole.slice(1).join("/");
  const tags = autoTags(entry);
  const source = option.external ? "external" : "primary";
  const searchText = [
    entry.name,
    entry.relPath,
    afterRole.join("/"),
    folder,
    folder ? "" : ROOT_FOLDER_LABEL,
    source === "external" ? "外部目录 external" : "主目录 primary",
    option.unpruned ? "未剪枝 unpruned" : "",
    option.broken ? "引擎无法加载" : "",
    entry.precision,
    ...tags.flatMap((tag) => [tag.label, ...tag.keywords]),
  ]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();

  return {
    option,
    entry,
    folder,
    folderLabel: folder || ROOT_FOLDER_LABEL,
    subPath,
    tags,
    source,
    searchText,
  };
}

export function classifyModels(options: ModelOption[]): ClassifiedModel[] {
  const result: ClassifiedModel[] = [];
  for (const option of options) {
    const model = classifyModel(option);
    if (model) result.push(model);
  }
  return result;
}

export function searchTokens(query: string): string[] {
  return query
    .trim()
    .toLowerCase()
    .split(/\s+/)
    .filter(Boolean);
}

export function matchesTokens(model: ClassifiedModel, tokens: string[]): boolean {
  return tokens.every((token) => model.searchText.includes(token));
}

export function sortModels(
  models: ClassifiedModel[],
  sort: ModelSort,
): ClassifiedModel[] {
  const result = [...models];
  result.sort((left, right) => {
    if (sort === "modified") {
      const byDate = right.entry.modifiedAt.localeCompare(left.entry.modifiedAt);
      if (byDate !== 0) return byDate;
    } else if (sort === "size") {
      const bySize = right.entry.sizeBytes - left.entry.sizeBytes;
      if (bySize !== 0) return bySize;
    }
    return collator.compare(left.entry.name, right.entry.name);
  });
  return result;
}

export function groupByFolder(models: ClassifiedModel[]): ModelGroup[] {
  const groups = new Map<string, ClassifiedModel[]>();
  for (const model of models) {
    const existing = groups.get(model.folder);
    if (existing) existing.push(model);
    else groups.set(model.folder, [model]);
  }
  const keys = [...groups.keys()].sort((left, right) => {
    if (left === "" && right !== "") return -1;
    if (right === "" && left !== "") return 1;
    return collator.compare(left, right);
  });
  return keys.map((key) => ({
    key,
    label: key || ROOT_FOLDER_LABEL,
    models: groups.get(key) ?? [],
  }));
}
