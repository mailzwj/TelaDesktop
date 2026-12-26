import { api } from "./api";
import { useWorkbench } from "../stores/workbench";

export type ApplyPromptResult =
  | { ok: true }
  | { ok: false; reason: "no-draft" | "ideogram" };

/**
 * Write a generated H3 prompt into the main workbench draft without touching its
 * mode, references or negative prompt. Ideogram drafts are refused: their
 * prompts are plain natural language and must not be replaced by H3 prose.
 */
export async function applyPromptToWorkbench(text: string): Promise<ApplyPromptResult> {
  const state = useWorkbench.getState();
  if (state.spec) {
    if (state.spec.mode === "ideogram") return { ok: false, reason: "ideogram" };
    state.setSpec({ ...state.spec, prompt: { ...state.spec.prompt, text } });
    return { ok: true };
  }
  try {
    const { draft } = await api.draft("main");
    if (draft.spec.mode === "ideogram") return { ok: false, reason: "ideogram" };
    const patched = { ...draft.spec, prompt: { ...draft.spec.prompt, text } };
    state.loadDraft({ ...draft, spec: draft.spec });
    useWorkbench.getState().setSpec(patched);
    return { ok: true };
  } catch {
    return { ok: false, reason: "no-draft" };
  }
}
