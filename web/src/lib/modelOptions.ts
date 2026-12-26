import type { ModelCatalog, ModelEntry } from "./types";

/**
 * One row of a model selector.
 *
 * `value` is the exact string written into the Spec: a bare filename is only
 * valid for a file in the top level of the primary root's role directory;
 * everything else must be the absolute path (the engine does not recurse or
 * search borrowed roots). Keep this rule in one place so the workbench, the
 * storyboard editor and the remaining native selects cannot drift apart.
 *
 * `label`/`broken` stay compatible with the old select-only callers
 * (Dub / Inpaint / Storyboard seeding). The picker uses `entry` plus the flags.
 */
export interface ModelOption {
  value: string;
  label: string;
  broken: boolean;
  entry?: ModelEntry;
  unpruned: boolean;
  external: boolean;
  /** Synthetic "current value" row; never a real catalogue entry. */
  synthetic: boolean;
}

export interface CurrentModel {
  option: ModelOption | null;
  missing: boolean;
  label: string;
}

export interface ModelOptionFlags {
  /**
   * Undefined keeps the old capability-neutral wording ("未剪枝"); the
   * workbench/picker can pass the active engine's capability to show whether
   * the file needs a newer tela or is projected at load time.
   */
  supportsUnpruned?: boolean;
}

export function roleOptions(
  catalog: ModelCatalog | undefined,
  role: string,
  flags: ModelOptionFlags = {},
): ModelOption[] {
  if (!catalog) return [];
  const primaryRoot = catalog.root ?? "";
  return (catalog.roles[role] ?? []).map((entry: ModelEntry) => {
    const sameRoot = !primaryRoot || entry.root === primaryRoot;
    const cut = entry.relPath.indexOf("/");
    const inner = cut >= 0 ? entry.relPath.slice(cut + 1) : entry.name;
    const bareName = sameRoot && inner === entry.name;
    const value = bareName ? entry.name : entry.path;
    const where = sameRoot ? "" : " · 外部目录";
    const unpruned = entry.role === "diffusion" && entry.ditLayout === "unpruned";
    const broken = entry.role === "diffusion" && entry.engineLoadable === false;
    const ideogram = entry.role === "diffusion" && entry.modelFamily === "ideogram4";
    const warn = broken
      ? " · 引擎无法加载"
      : ideogram
        ? " · Ideogram 4.6"
        : unpruned
          ? flags.supportsUnpruned === undefined
            ? " · 未剪枝"
            : flags.supportsUnpruned
              ? " · 未剪枝（加载时投影）"
              : " · 未剪枝（需 tela 0.5.21+）"
          : "";
    const label = bareName
      ? `${entry.name}${where}${warn}`
      : `${inner}${where}${warn}`;
    return {
      value,
      label,
      broken,
      entry,
      unpruned,
      external: !sameRoot,
      synthetic: false,
    };
  });
}

export function diffusionOptions(
  catalog: ModelCatalog | undefined,
  flags: ModelOptionFlags = {},
): ModelOption[] {
  return roleOptions(catalog, "diffusion", flags);
}

/**
 * Keep a selected value visible even when the scan no longer returns it (file
 * moved, draft predates the current roots). The engine cannot resolve such a
 * stale value, so the label says so instead of silently showing the first row.
 */
export function withCurrent<
  T extends { value: string; label: string; broken?: boolean },
>(options: T[], current: string): (T & { broken: boolean })[] {
  const value = (current || "").trim();
  if (!value || options.some((item) => item.value === value)) {
    return options.map((item) => ({ ...item, broken: item.broken ?? false }));
  }
  const stem = value.split(/[\\/]/).pop() ?? value;
  const sameFile = options.find((item) => item.value.split(/[\\/]/).pop() === stem);
  const label = sameFile
    ? `${sameFile.label}（旧值，请重选）`
    : `${value}（未在模型目录中）`;
  const synthetic = {
    value,
    label,
    broken: sameFile?.broken ?? false,
  } as T & { broken: boolean };
  return [synthetic, ...options.map((item) => ({ ...item, broken: item.broken ?? false }))];
}

/**
 * Describe the currently selected value for the picker's trigger/warning strip.
 * `role === "lora"` and value `none` is a legacy "do not mount" marker, not a
 * missing file; the old select rendered it as a dedicated option.
 */
export function resolveCurrent(
  options: ModelOption[],
  current: string,
  role = "",
): CurrentModel {
  const value = (current || "").trim();
  if (!value) return { option: null, missing: false, label: "" };
  if (role === "lora" && value === "none") {
    return { option: null, missing: false, label: "none（不挂载）" };
  }
  const exact = options.find((item) => item.value === value);
  if (exact) return { option: exact, missing: false, label: exact.label };
  const stem = value.split(/[\\/]/).pop() ?? value;
  const sameFile = options.find((item) => item.value.split(/[\\/]/).pop() === stem);
  if (sameFile) {
    return {
      option: null,
      missing: true,
      label: `${sameFile.label}（旧值，请重选）`,
    };
  }
  return {
    option: null,
    missing: true,
    label: `${value}（未在模型目录中）`,
  };
}
