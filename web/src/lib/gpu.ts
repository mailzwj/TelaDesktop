import type { GpuInfo } from "./types";

// RTX 20 系（Turing、sm_75）：RTX 2050 / 2060 / 2070 / 2080 及 SUPER / Ti 变体。
const RTX20 = /RTX\s*20\d0/i;

/**
 * Detected card is an RTX 20-series GPU.
 *
 * Used to gate the "official tela build has no sm_75 kernel, compile your own"
 * reminders: they must only show up for 20-series users, never for 30/40/50
 * owners (nor for GTX 16-series, which shares sm_75 but is not RTX 20).
 */
export function isRtx20(gpu: GpuInfo | null | undefined): boolean {
  if (!gpu) return false;
  return gpu.smArch === "sm_75" && RTX20.test(gpu.name ?? "");
}
