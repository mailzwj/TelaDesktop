import { create } from "zustand";
import { api, ApiError } from "../lib/api";
import type {
  AssetProbe,
  MvInputs,
  MvProject,
  MvPromptValidation,
  MvRenderSettings,
  MvStoryboardResponse,
} from "../lib/types";
import { toast } from "./toasts";

/** Pre-project steps; an opened saved project is shown by the `#/generate/mv/<id>` route. */
export type MvStage = "home" | "input" | "storyboard";

type MvSettings = Partial<MvRenderSettings>;
type Updater<T> = T | ((current: T) => T);

function resolve<T>(value: Updater<T>, current: T): T {
  return typeof value === "function" ? (value as (current: T) => T)(current) : value;
}

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.detail ? `${error.message}（${error.detail}）` : error.message;
  return error instanceof Error ? error.message : "操作失败";
}

/**
 * MV workbench state that must survive route switches. `App.tsx` renders
 * `MvPage` only for the MV route (and keys it by the project id), so leaving the
 * page unmounts it. Keeping the step, the song inputs, the storyboard draft and
 * the storyboard busy flag here means an in-flight `POST /api/mv/storyboard`
 * finishes after the page is gone (the request is not aborted) and shows up again
 * when the user returns.
 */
interface MvState {
  stage: MvStage;
  inputs: MvInputs;
  audioProbe: AssetProbe | null;
  imageProbe: AssetProbe | null;
  draft: MvStoryboardResponse | null;
  settings: MvSettings;
  /** True while `POST /api/mv/storyboard` is in flight, even if the page unmounted. */
  storyboardBusy: boolean;
  error: string;
  /** The opened saved project; null on the song-input / draft steps. */
  project: MvProject | null;
  promptValidations: Record<string, MvPromptValidation | null>;
  touchedShots: Set<string>;
  songNameTouched: boolean;
  setStage: (value: MvStage) => void;
  setInputs: (value: Updater<MvInputs>) => void;
  setAudioProbe: (value: AssetProbe | null) => void;
  setImageProbe: (value: AssetProbe | null) => void;
  setDraft: (value: Updater<MvStoryboardResponse | null>) => void;
  setSettings: (value: Updater<MvSettings>) => void;
  setError: (value: string) => void;
  setProject: (value: MvProject | null) => void;
  setPromptValidations: (
    value: Updater<Record<string, MvPromptValidation | null>>,
  ) => void;
  setTouchedShots: (value: Updater<Set<string>>) => void;
  setSongNameTouched: (value: boolean) => void;
  /** Ask `POST /api/mv/storyboard`; the result is written back after reloads too. */
  generateStoryboard: () => Promise<void>;
  /** Drop the draft after it was saved as a project, or the form is reset. */
  clearDraft: () => void;
  startNew: () => void;
}

const EMPTY_INPUTS: MvInputs = {
  audioPath: "",
  imagePath: "",
  songName: "",
  singerName: "网络歌手",
  style: "",
  lyrics: "",
  durationS: 0,
};

const INITIAL_SETTINGS: MvSettings = {
  checkpoint: "",
  quantDit: "int8",
  aspect: "16:9",
  megapixels: 0.5,
  sampler: "euler",
  steps: 8,
  selfLift: { enabled: true, stage1Steps: 5, scale: 2.0 },
};

export const useMvStore = create<MvState>((set, get) => ({
  stage: "home",
  inputs: EMPTY_INPUTS,
  audioProbe: null,
  imageProbe: null,
  draft: null,
  settings: INITIAL_SETTINGS,
  storyboardBusy: false,
  error: "",
  project: null,
  promptValidations: {},
  touchedShots: new Set<string>(),
  songNameTouched: false,
  setStage: (value) => set({ stage: value }),
  setInputs: (value) => set((state) => ({ inputs: resolve(value, state.inputs) })),
  setAudioProbe: (value) => set({ audioProbe: value }),
  setImageProbe: (value) => set({ imageProbe: value }),
  setDraft: (value) => set((state) => ({ draft: resolve(value, state.draft) })),
  setSettings: (value) => set((state) => ({ settings: resolve(value, state.settings) })),
  setError: (value) => set({ error: value }),
  setProject: (value) => set({ project: value }),
  setPromptValidations: (value) =>
    set((state) => ({ promptValidations: resolve(value, state.promptValidations) })),
  setTouchedShots: (value) =>
    set((state) => ({ touchedShots: resolve(value, state.touchedShots) })),
  setSongNameTouched: (value) => set({ songNameTouched: value }),

  generateStoryboard: async () => {
    const state = get();
    if (state.storyboardBusy) return;
    state.setError("");
    const { inputs } = state;
    if (!inputs.audioPath) return state.setError("请选择歌曲音频文件");
    if (!inputs.imagePath) return state.setError("请选择歌手形象参考图");
    if (!inputs.songName.trim()) return state.setError("歌名不能为空");
    if (!inputs.durationS) return state.setError("无法读取歌曲时长");
    set({ storyboardBusy: true });
    try {
      const result = await api.mvStoryboard({
        audioPath: inputs.audioPath,
        imagePath: inputs.imagePath,
        songName: inputs.songName.trim(),
        singerName: inputs.singerName.trim() || "网络歌手",
        style: inputs.style,
        lyrics: inputs.lyrics,
        skillId: inputs.skillId || "",
      });
      // If the user is sitting on the recent list, leave them there; the home
      // card then offers “继续编辑” for this draft. Anywhere else the finished
      // storyboard is exactly what they were waiting for.
      set((current) => ({
        draft: result,
        stage: current.stage === "home" ? "home" : "storyboard",
        promptValidations: {},
        touchedShots: new Set<string>(),
      }));
      toast.success("分镜已生成", `共 ${result.shotCount} 个镜头`);
    } catch (err) {
      set({ error: errorText(err) });
    } finally {
      set({ storyboardBusy: false });
    }
  },

  clearDraft: () =>
    set({ draft: null, promptValidations: {}, touchedShots: new Set<string>() }),

  startNew: () => {
    if (get().storyboardBusy) {
      // Never swallow an in-flight generation: show the step that owns its
      // progress instead of resetting the inputs underneath it.
      toast.info("分镜正在生成", "先等待完成或取消生成，再新建 MV");
      set({ stage: "input", error: "" });
      return;
    }
    set((state) => ({
      stage: "input",
      inputs: EMPTY_INPUTS,
      audioProbe: null,
      imageProbe: null,
      draft: null,
      project: null,
      error: "",
      songNameTouched: false,
      settings: { ...state.settings, locked: false },
      promptValidations: {},
      touchedShots: new Set<string>(),
      storyboardBusy: false,
    }));
  },
}));
