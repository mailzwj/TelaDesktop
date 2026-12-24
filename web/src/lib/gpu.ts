import type { GpuInfo } from "./types";

/**
 * Turing (sm_75): RTX 20, GTX 16, Quadro RTX and T4.
 *
 * Official tela releases do not ship an sm_75 fatbin, so these cards need a
 * self-compiled engine. Check the architecture rather than the marketing name:
 * GTX 16 / Quadro RTX / T4 share the same missing-kernel problem as RTX 20.
 */
export function needsSm75Kernel(gpu: GpuInfo | null | undefined): boolean {
  return gpu?.smArch === "sm_75";
}
