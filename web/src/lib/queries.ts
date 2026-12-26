import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./api";
import { fetchJobPreservingProgress } from "./useEvents";
import { specKey } from "./spec";
import type { Spec } from "./types";

export function useBootstrap() {
  return useQuery({
    queryKey: ["bootstrap"],
    queryFn: api.bootstrap,
    staleTime: 30_000,
    retry: 1,
  });
}

export function useEngine() {
  return useQuery({
    queryKey: ["engine"],
    queryFn: api.engine,
    staleTime: 5_000,
    refetchInterval: (query) => (query.state.data?.install?.busy ? 2000 : false),
  });
}

/**
 * Desktop-client update state. The download runs in the backend; poll while it
 * is active so the dialog and top-bar pill stay live even if SSE drops.
 */
export function useAppUpdate() {
  return useQuery({
    queryKey: ["app-update"],
    queryFn: api.appUpdate,
    staleTime: 5_000,
    refetchInterval: (query) => {
      const state = query.state.data?.update.state;
      return state === "running" || state === "installing" ? 1_000 : false;
    },
  });
}

export function useDeps(enabled = true) {
  return useQuery({
    queryKey: ["deps"],
    queryFn: () => api.deps(false, true),
    staleTime: 15_000,
    enabled,
    refetchInterval: (query) => (query.state.data?.install?.busy ? 1500 : false),
  });
}

/**
 * ``tela serve`` state. The manager publishes ``serve.state`` over SSE, so this
 * poll is only a safety net (and what keeps the uptime counter moving).
 */
export function useAudioStatus(enabled = true) {
  return useQuery({
    queryKey: ["audio-status"],
    queryFn: api.audioStatus,
    staleTime: 5_000,
    enabled,
    refetchInterval: (query) => (query.state.data?.renderBusy ? 3_000 : 15_000),
  });
}

export function useServe(enabled = true) {
  return useQuery({
    queryKey: ["serve"],
    queryFn: api.serve,
    staleTime: 5_000,
    enabled,
    refetchInterval: (query) => {
      const state = query.state.data?.serve.state;
      return state === "starting" || state === "ready" || state === "degraded" || state === "stopping"
        ? 3_000
        : false;
    },
  });
}

/** Engine stdout/stderr tail; only polled while a process exists. */
export function useServeLog(enabled: boolean) {
  return useQuery({
    queryKey: ["serve-log"],
    queryFn: () => api.serveLog(400),
    enabled,
    staleTime: 1_000,
    refetchInterval: enabled ? 2_000 : false,
  });
}

export function useLlmStatus(enabled = true) {
  return useQuery({
    queryKey: ["llm"],
    queryFn: api.llm,
    // Model selection lives in settings and can change between visits; a cached
    // label from five minutes ago is exactly the bug this query used to show.
    staleTime: 0,
    refetchOnMount: "always",
    enabled,
    refetchInterval: (query) => {
      const state = query.state.data?.local.state;
      return state === "starting" || state === "ready" ? 3000 : false;
    },
  });
}

export function useDoctor(enabled = false) {
  const query = useQuery({
    queryKey: ["doctor"],
    queryFn: () => api.doctor(true),
    enabled,
    staleTime: 30_000,
  });
  return query;
}

export function useSettings() {
  return useQuery({ queryKey: ["settings"], queryFn: api.settings, staleTime: 10_000 });
}

export function useHardware(enabled = true) {
  return useQuery({
    queryKey: ["hardware"],
    queryFn: () => api.hardware(false),
    enabled,
    staleTime: 15_000,
  });
}

/* ------------------------------------------------------------------ */
/* workbench (M1-B)                                                    */
/* ------------------------------------------------------------------ */
export function useModes() {
  return useQuery({ queryKey: ["modes"], queryFn: api.modes, staleTime: Infinity });
}

export function useModels(enabled = true) {
  return useQuery({ queryKey: ["models"], queryFn: api.models, staleTime: 10_000, enabled });
}

export function useDrafts() {
  return useQuery({ queryKey: ["drafts"], queryFn: api.drafts, staleTime: 5_000 });
}

export function useValidation(
  spec: Spec | null,
  options: { keepPrevious?: boolean } = {},
) {
  return useQuery({
    queryKey: ["validate", specKey(spec)],
    queryFn: () => api.validate(spec as Spec),
    enabled: Boolean(spec),
    staleTime: 10_000,
    retry: 0,
    // No placeholderData by default: showing the previous spec's verdict while
    // the new one loads makes the summary footer describe the wrong spec, and
    // callers that adopt `data.spec` would revert the change they just made.
    // Display-only pages (the dub page) opt in so the issue list and badge do
    // not blink to "empty" on every keystroke.
    placeholderData: options.keepPrevious ? keepPreviousData : undefined,
  });
}

export function useCommandPreview(
  spec: Spec | null,
  enabled = true,
  options: { keepPrevious?: boolean } = {},
) {
  return useQuery({
    queryKey: ["preview", specKey(spec)],
    queryFn: () => api.preview(spec as Spec),
    enabled: Boolean(spec) && enabled,
    staleTime: 10_000,
    retry: 0,
    // Same reasoning as useValidation: the workbench keeps the default (its
    // export path reads the preview), the dub page keeps the last command on
    // screen instead of flashing "（准备中）" between keystrokes.
    placeholderData: options.keepPrevious ? keepPreviousData : undefined,
  });
}

/* ------------------------------------------------------------------ */
/* jobs (M1-C)                                                        */
/* ------------------------------------------------------------------ */
export function useJobs(status = "") {
  return useQuery({
    queryKey: ["jobs", status],
    queryFn: () => api.jobs(status),
    staleTime: 2_000,
    // Poll faster while something is queued or running so progress feels live.
    refetchInterval: (query) => {
      const jobs = query.state.data?.jobs ?? [];
      return jobs.some((job) => job.status === "running" || job.status === "queued") ? 2_000 : 10_000;
    },
  });
}

export function useJob(id: string | null) {
  const queryClient = useQueryClient();
  return useQuery({
    queryKey: ["job", id],
    // Polling must not overwrite progress that a newer SSE event already wrote.
    queryFn: () => fetchJobPreservingProgress(queryClient, id as string),
    enabled: Boolean(id),
    staleTime: 1_000,
    retry: 0,
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      // SSE patches are the primary update path; the poll is a safety net for
      // dropped events, so it can be slower than the 2 s queue list.
      return status === "running" || status === "queued" ? 3_000 : false;
    },
  });
}

/* ------------------------------------------------------------------ */
/* downloads (M3)                                                     */
/* ------------------------------------------------------------------ */
export function useDownloads() {
  return useQuery({
    queryKey: ["downloads"],
    queryFn: api.downloads,
    staleTime: 1_000,
    // SSE patches progress, but a dropped event must not pin a bar: poll while
    // anything is queued or running.
    refetchInterval: (query) => ((query.state.data?.downloads.active ?? []).length ? 2_500 : 20_000),
  });
}

export function useJobLogs(id: string | null, after = 0) {
  return useQuery({
    queryKey: ["job-logs", id, after],
    queryFn: () => api.jobLogs(id as string, after, 500),
    enabled: Boolean(id),
    staleTime: 1_000,
    retry: 0,
    refetchInterval: after === 0 ? 2_000 : false,
  });
}

/* ------------------------------------------------------------------ */
/* presets (M4)                                                       */
/* ------------------------------------------------------------------ */
/** Prompt snippets: built-ins plus the user's `config/prompts` library. */
export function usePromptLibrary(enabled = true) {
  return useQuery({
    queryKey: ["prompt-library"],
    queryFn: () => api.prompts(),
    staleTime: 10_000,
    enabled,
  });
}

export function usePresets() {
  return useQuery({
    queryKey: ["presets"],
    queryFn: () => api.presets().then((data) => data.presets),
  });
}

/** Bundled video tutorials; static for the lifetime of the process. */
export function useTutorials() {
  return useQuery({
    queryKey: ["tutorials"],
    queryFn: () => api.tutorials().then((data) => data.tutorials),
    staleTime: Infinity,
    retry: 0,
  });
}

/* ------------------------------------------------------------------ */
/* storyboards (M5)                                                   */
/* ------------------------------------------------------------------ */
export function useStoryboards() {
  return useQuery({
    queryKey: ["storyboards"],
    queryFn: () => api.storyboards().then((data) => data.storyboards),
    staleTime: 5_000,
  });
}

export function useStoryboard(id: string | null) {
  return useQuery({
    queryKey: ["storyboard", id],
    queryFn: () => api.storyboard(id as string).then((data) => data.storyboard),
    enabled: Boolean(id),
    retry: 0,
  });
}

export function useStoryboardPreflight(spec: Spec | null) {
  return useQuery({
    queryKey: ["storyboard-preflight", specKey(spec)],
    queryFn: () => api.storyboardPreflight(spec as Spec),
    enabled: Boolean(spec),
    staleTime: 10_000,
    retry: 0,
  });
}

/**
 * Shot ceiling and default frame count, read from the backend so the editor
 * never keeps a private copy of `MAX_STORYBOARD_SHOTS` / the mode default.
 * `Infinity` is deliberate: these are build-time constants.
 */
export function useStoryboardLimits() {
  return useQuery({
    queryKey: ["storyboard-limits"],
    queryFn: () => api.storyboardLimits().then((data) => data.limits),
    staleTime: Infinity,
    retry: 0,
  });
}

export function useRefMods() {
  return useQuery({
    queryKey: ["refmods"],
    queryFn: api.refmods,
    staleTime: 5_000,
  });
}

export function useRefModLimits() {
  return useQuery({
    queryKey: ["refmod-limits"],
    queryFn: () => api.refmodLimits().then((data) => data.limits),
    staleTime: Infinity,
    retry: 0,
  });
}

export function useRefModPreflight(spec: Spec | null, overwrite = false) {
  return useQuery({
    queryKey: ["refmod-preflight", specKey(spec), overwrite],
    queryFn: () => api.refmodPreflight(spec as Spec, overwrite),
    enabled: Boolean(spec),
    staleTime: 10_000,
    retry: 0,
  });
}
