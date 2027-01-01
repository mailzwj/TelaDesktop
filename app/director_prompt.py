"""Director stage prompts, stage parsers and compile briefs.

Everything here is pure: no filesystem writes, no model calls.  The service
layer decides when to run a stage; this module owns the prompts, the JSON
contracts and the normalizers that turn model output into project data.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from . import paths
from .director import (
    DirectorError,
    apply_style_to_asset_prompt,
    asset_is_text_only,
    normalize_assets,
    shot_voice_assets,
    style_base_label,
    style_base_prompt,
)
from .prompt_h3 import labels_for, sanitize_asset_briefs

STAGES = ("outline", "script", "assets", "shots", "compile")

_JSON_ONLY = (
    "Return exactly ONE JSON object. No markdown fences, no prose, no comments. "
    "All keys and string values must be JSON-safe. Use the language requested by "
    "the project's g0.language for descriptive text (outline/script); all shot "
    "actions stay in English because H3 requires English body text."
)

_REFERENCE_FILES: dict[str, tuple[str, ...]] = {
    "outline": ("script-layer.md", "narrative-engine.md"),
    "script": ("script-layer.md", "dialogue-density.md"),
    "assets": ("asset-layer.md", "spatial-anchor-and-hold.md"),
    "shots": ("h3-shot-grammar.md", "camera-movement.md", "acting-recipes.md"),
    "compile": ("h3-format.md", "atmosphere-and-light.md", "h3-lexicon-cleanup.md", "h3-constraints-qc.md"),
}


class StageParseError(ValueError):
    def __init__(self, message: str, code: str = "DIRECTOR_STAGE_INVALID", field: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.field = field


def skill_text(stage: str, settings: dict[str, Any] | None = None) -> str:
    """Read the stage's reference files from the bundled skill within budget."""
    section = settings or {}
    custom = str(section.get("skillDir") or "").strip()
    root = Path(custom).expanduser() if custom else paths.director_skill_dir()
    budget = int(section.get("charBudget") or 8000)
    limit = int(section.get("refsPerStage") or 2)
    parts: list[str] = []
    for name in _REFERENCE_FILES.get(stage, ())[:limit]:
        path = root / "references" / name
        try:
            text = path.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if text:
            parts.append(text[:budget])
    if not parts:
        contract = root.parent / "director-contract" / "compact.md"
        try:
            return contract.read_text(encoding="utf-8").strip()[:budget]
        except OSError:
            return ""
    return "\n\n".join(parts)[:budget]


def _project(payload: dict[str, Any]) -> dict[str, Any]:
    project = payload.get("project")
    return project if isinstance(project, dict) else {}


def _style_contract(project: dict[str, Any]) -> str:
    """Binding style wording derived from the G0 style lock.

    The raw ``BASE_*`` code is not a visual description; models (especially
    small local ones) routinely ignore it and fall back to a photoreal look.
    Give them the same English phrase the asset and video builders enforce.
    """
    style = str((project.get("g0") or {}).get("styleBase") or "")
    clause = style_base_prompt(style)
    if not clause:
        return ""
    label = style_base_label(style)
    return (
        f"VISUAL STYLE LOCK: {label} ({style}). The whole production must look like "
        f"{clause}. Use this exact English style phrase at the start of every image "
        "prompt and at the start of the video's detailed_description; keep every "
        "character, scene, prop and shot in the same style. Do not drift to another "
        "rendering style."
    )


def _system(stage: str, payload: dict[str, Any]) -> str:
    contract = {
        "outline": (
            "You are the story editor of a vertical short-drama director workbench. "
            "Produce a logline, an episode card and a space-anchor proposal."
        ),
        "script": (
            "You are the screenwriter. Produce episodes with scenes containing playable dialogue "
            "(not just segment cut points) AND the segment cut points. Both episodes and segments "
            "are required; every segment must reference an existing episode/scene. Keep every "
            "scenes[].text compact: plain action and dialogue only, 1-3 dialogue lines, no scene "
            "headings or metadata brackets, and NEVER repeat or loop lines (at most 200 Chinese "
            "characters or 400 English characters per scene). Include exactly one episode "
            "entry for each episode in the outline (index 1..N); prefer 1 scene per episode "
            "and use a second scene only when N <= 4; at most 2 segments per scene. Prefer "
            "fewer, shorter scenes over a long screenplay. If the project has an existing "
            "script, audit it instead of rewriting the events."
        ),
        "assets": (
            "You are the asset supervisor. Extract three lists (characters, scenes, "
            "props) plus optional frame anchors, then emit the asset JSON. Keep the result "
            "compact: at most 12 items total, no duplicate names, no repeated blocks or "
            "looped text; each prompt/definition should be a single concise description."
        ),
        "shots": (
            "You are the shot planner. Cut the script into 4-15 second generation "
            "segments with cuts, dialogue and ambient/music layers."
        ),
    }.get(stage, "You are the H3 prompt compiler.")
    style = _style_contract(_project(payload)) if stage in {"assets", "shots", "compile"} else ""
    return "\n\n".join(
        part
        for part in (_JSON_ONLY, contract, style, skill_text(stage, payload.get("settings")))
        if part
    )


def build_stage_messages(stage: str, payload: dict[str, Any]) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": _system(stage, payload)},
        {"role": "user", "content": _user_for_stage(stage, payload)},
    ]


def _asset_brief_for_llm(project: dict[str, Any]) -> list[dict[str, Any]]:
    items = (project.get("assets") or {}).get("items") or []
    return [
        {
            "id": item.get("id"),
            "slot": item.get("slot"),
            "role": item.get("role"),
            "name": item.get("name"),
            "definition": item.get("definition"),
        }
        for item in items
        if isinstance(item, dict)
    ]


def _user_for_stage(stage: str, payload: dict[str, Any]) -> str:
    project = _project(payload)
    g0 = project.get("g0") or {}
    voice_lines = [
        f"- {item.get('name')}: {((item.get('voice') or {}).get('name') or (item.get('voice') or {}).get('path') or '')}"
        for item in ((project.get("assets") or {}).get("items") or [])
        if isinstance(item, dict)
        and str(item.get("role") or "") == "character"
        and str((item.get("voice") or {}).get("path") or "").strip()
    ]
    lines = [
        "PROJECT",
        f"title: {project.get('title') or ''}",
        f"entry: {project.get('entry') or ''}",
        f"g0: {json.dumps(g0, ensure_ascii=False)}",
    ]
    style_clause = style_base_prompt(g0.get("styleBase"))
    if style_clause and stage in {"assets", "shots", "compile"}:
        lines.append(
            f"visual_style_lock: {style_base_label(g0.get('styleBase'))} — {style_clause}"
        )
    if voice_lines:
        lines.append("character_voices (a character with a voice reference is set up for an <Audio N> label at compile):")
        lines.extend(voice_lines)
    space = project.get("space") or {}
    if space:
        lines.append(f"space: {json.dumps(space, ensure_ascii=False)}")
    if stage == "outline":
        if project.get("outline"):
            lines.append("existing_outline: " + json.dumps(project["outline"], ensure_ascii=False))
        inputs = project.get("inputs") or {}
        if inputs.get("idea"):
            lines.append("idea: " + str(inputs["idea"]))
        if inputs.get("script"):
            lines.append("script: " + str(inputs["script"])[:12000])
        lines.append(
            "Outline fields: logline, episodes[{index,function,opening3s,hooks[],paywall,endState,synopsis}], "
            "spaceProposal{furniture[],positions[{who,where}],directions[],doors[{name,state}]}."
        )
    elif stage == "script":
        lines.append("outline: " + json.dumps(project.get("outline"), ensure_ascii=False))
        inputs = project.get("inputs") or {}
        if inputs.get("script"):
            lines.append("source_script:\n" + str(inputs["script"])[:20000])
            lines.append("audit_fields: check{ok,issues[{code,message,scene}]}")
        lines.append(
            "Script fields (both arrays required): "
            "episodes[{index,scenes[{index,slug,conflict,text}]}], "
            "segments[{index,episode,scene,function,durationS,hook}]. "
            "At least one episode with at least one scene and one 4-15s segment; "
            "every segment's episode/scene must reference an existing scene. "
            "Limits: include one episode per outline episode (index 1..N); prefer 1 scene "
            "per episode and use a second only when the outline has at most 4 episodes; each "
            "scenes[].text is plain action+dialogue with 1-3 dialogue lines and at most "
            "200 Chinese chars / 400 English chars; no scene headings, no metadata blocks, "
            "never repeat or loop lines; at most 2 segments per scene."
        )
    elif stage == "assets":
        lines.append("script: " + json.dumps(project.get("script"), ensure_ascii=False)[:20000])
        lines.append(
            "Asset JSON: {\"items\": [{role,name,seed,aspect,megapixels,prompt,definition,usage,anchor}]}. "
            "Use ONE items array only; do not return separate characters/scenes/props arrays. "
            "role in character/scene/prop/frame; at most 9 image slots by priority: frame anchors 1-2, "
            "lead character 3-view, core scene, other characters, props as one board. Overflow entries "
            "must use slot null and textOnly true (no prompt needed). character requires seed; "
            "definition is English visible traits only. At most 12 items total, no duplicate "
            "names, and never repeat a prompt block or sentence; keep each prompt concise. "
            "Every image prompt must start with the exact visual_style_lock phrase and stay "
            "inside that locked style; all asset images must share it."
        )
    elif stage == "shots":
        lines.append("script: " + json.dumps(project.get("script"), ensure_ascii=False)[:20000])
        lines.append("assets: " + json.dumps(_asset_brief_for_llm(project), ensure_ascii=False))
        lines.append(
            "Shot JSON: shots[{index,title,durationS,subjectIds,anchorIds,cuts[{n,at,framing,angle,camera,"
            "action,dialogue[{speaker,text}]}],ambient,music,seam}]. "
            "durationS 4-15; cut at strictly increasing and < durationS; first cut at 0; "
            "subjectIds are asset ids; actions in English; dialogue text in the script language; "
            "music is N/A when there is none; no <Picture N> labels."
        )
    return "\n".join(lines)


def parse_stage(stage: str, content: str, payload: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse one stage answer into normalized data plus defects/warnings."""
    raw = _extract_json(content)
    if raw is None:
        raise StageParseError("模型返回的不是 JSON", "DIRECTOR_STAGE_NOT_JSON")
    project = _project(payload)
    if stage == "outline":
        return _normalize_outline(raw), [], []
    if stage == "script":
        data, defects = _normalize_script(raw, project)
        return data, defects, []
    if stage == "assets":
        data, defects = _normalize_assets_stage(raw, project)
        return data, defects, []
    if stage == "shots":
        data, defects, warnings = _normalize_shots_stage(raw, project)
        return data, defects, warnings
    raise StageParseError(f"未知阶段：{stage}", "DIRECTOR_STAGE_INVALID")


def parse_script_check(content: str) -> dict[str, Any]:
    """Parse the chain-2 audit answer into ``{ok, issues[]}``."""
    raw = _extract_json(content)
    if raw is None:
        raise StageParseError("模型返回的不是 JSON", "DIRECTOR_STAGE_NOT_JSON")
    check = raw.get("check") if isinstance(raw, dict) else None
    if not isinstance(check, dict):
        return {"ok": True, "issues": []}
    return {
        "ok": bool(check.get("ok", True)),
        "issues": [
            {"code": str(item.get("code") or ""), "message": str(item.get("message") or ""), "scene": int(item.get("scene") or 0)}
            for item in (check.get("issues") or [])
            if isinstance(item, dict)
        ],
    }


def _extract_json(content: str) -> Any:
    text = str(content or "").strip()
    fence = re.search(r"```(?:json)?\s*(.+?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    start = min((idx for idx in (text.find("{"), text.find("[")) if idx >= 0), default=-1)
    if start < 0:
        return None
    for end in range(len(text), start, -1):
        chunk = text[start:end]
        try:
            return json.loads(chunk)
        except json.JSONDecodeError:
            continue
    return None


def _normalize_outline(raw: Any) -> dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    episodes = []
    for index, item in enumerate(data.get("episodes") or [], start=1):
        if not isinstance(item, dict):
            continue
        episodes.append(
            {
                "index": int(item.get("index") or index),
                "function": str(item.get("function") or ""),
                "opening3s": str(item.get("opening3s") or ""),
                "hooks": [str(h) for h in (item.get("hooks") or []) if str(h).strip()],
                "paywall": str(item.get("paywall") or ""),
                "endState": str(item.get("endState") or ""),
                "synopsis": str(item.get("synopsis") or ""),
            }
        )
    space = data.get("spaceProposal") if isinstance(data.get("spaceProposal"), dict) else {}
    return {
        "logline": str(data.get("logline") or ""),
        "episodes": episodes,
        "spaceProposal": {
            "furniture": [str(x) for x in (space.get("furniture") or [])],
            "positions": [p for p in (space.get("positions") or []) if isinstance(p, dict)],
            "directions": [str(x) for x in (space.get("directions") or [])],
            "doors": [d for d in (space.get("doors") or []) if isinstance(d, dict)],
        },
    }


def _normalize_script(raw: Any, project: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    data = raw if isinstance(raw, dict) else {}
    defects: list[dict[str, Any]] = []
    episodes = []
    for index, item in enumerate(data.get("episodes") or [], start=1):
        if not isinstance(item, dict):
            continue
        scenes = []
        for scene_index, scene in enumerate(item.get("scenes") or [], start=1):
            if not isinstance(scene, dict):
                continue
            scenes.append(
                {
                    "index": int(scene.get("index") or scene_index),
                    "slug": str(scene.get("slug") or ""),
                    "conflict": str(scene.get("conflict") or ""),
                    "text": str(scene.get("text") or ""),
                }
            )
        episodes.append({"index": int(item.get("index") or index), "scenes": scenes})
    segments = []
    for index, item in enumerate(data.get("segments") or [], start=1):
        if not isinstance(item, dict):
            continue
        try:
            duration = float(item.get("durationS") or 0)
        except (TypeError, ValueError, OverflowError):
            duration = 0.0
        segments.append(
            {
                "index": int(item.get("index") or index),
                "episode": int(item.get("episode") or 1),
                "scene": int(item.get("scene") or 1),
                "function": str(item.get("function") or ""),
                "durationS": round(duration, 3),
                "hook": str(item.get("hook") or ""),
            }
        )
    if not episodes:
        defects.append({"code": "DIRECTOR_SCRIPT_EPISODES_EMPTY", "message": "剧本没有分集场次", "field": "episodes"})
    scene_indexes: set[tuple[int, int]] = set()
    for episode in episodes:
        if not episode["scenes"]:
            defects.append(
                {
                    "code": "DIRECTOR_SCRIPT_EPISODE_SCENES_EMPTY",
                    "message": f"第 {episode['index']} 集没有场次",
                    "field": "episodes",
                }
            )
        for scene in episode["scenes"]:
            scene_indexes.add((episode["index"], scene["index"]))
            if not scene["text"].strip():
                defects.append(
                    {
                        "code": "DIRECTOR_SCRIPT_SCENE_TEXT_EMPTY",
                        "message": f"第 {episode['index']} 集第 {scene['index']} 场缺少剧本正文",
                        "field": "episodes",
                    }
                )
    if not segments:
        defects.append({"code": "DIRECTOR_SCRIPT_SEGMENTS_EMPTY", "message": "剧本没有可拍摄的分镜段", "field": "segments"})
    for segment in segments:
        if not 4 <= segment["durationS"] <= 15:
            defects.append(
                {
                    "code": "DIRECTOR_SCRIPT_SEGMENT_DURATION",
                    "message": f"分镜段 {segment['index']} 时长需在 4–15 秒之间",
                    "field": "segments",
                }
            )
        if (segment["episode"], segment["scene"]) not in scene_indexes:
            defects.append(
                {
                    "code": "DIRECTOR_SCRIPT_SEGMENT_SCENE_MISSING",
                    "message": (
                        f"分镜段 {segment['index']} 引用了不存在的场次 "
                        f"{segment['episode']}-{segment['scene']}"
                    ),
                    "field": "segments",
                }
            )
    if not episodes and not segments:
        defects.append({"code": "DIRECTOR_SCRIPT_EMPTY", "message": "剧本没有有效场次", "field": "episodes"})
    check = data.get("check")
    out: dict[str, Any] = {"episodes": episodes, "segments": segments}
    if isinstance(check, dict):
        out["check"] = {
            "ok": bool(check.get("ok", True)),
            "issues": [
                {"code": str(item.get("code") or ""), "message": str(item.get("message") or ""), "scene": int(item.get("scene") or 0)}
                for item in (check.get("issues") or [])
                if isinstance(item, dict)
            ],
        }
    return out, defects


def _normalize_assets_stage(raw: Any, project: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if isinstance(raw, list):
        # A bare JSON array is the same asset list without the wrapper object.
        data: dict[str, Any] = {"items": raw}
    else:
        data = raw if isinstance(raw, dict) else {}
    items = data.get("items") if isinstance(data.get("items"), list) else []
    if not items:
        # Models sometimes split the asset list by role instead of using the
        # single ``items`` array; accept that shape by merging the buckets.
        for key, role in (("characters", "character"), ("scenes", "scene"), ("props", "prop"), ("frames", "frame")):
            bucket = data.get(key)
            if not isinstance(bucket, list):
                continue
            for entry in bucket:
                if isinstance(entry, dict):
                    items.append({**entry, "role": str(entry.get("role") or role)})
    aspect = str((project.get("g0") or {}).get("aspect") or "9:16")
    defects: list[dict[str, Any]] = []
    if not items:
        defects.append({"code": "DIRECTOR_ASSETS_EMPTY", "message": "模型没有给出任何资产", "field": "items"})
    for position, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            defects.append({"code": "DIRECTOR_ASSET_INVALID", "message": f"第 {position} 个资产不是对象", "field": "items"})
            continue
        text_only = asset_is_text_only(item)
        if str(item.get("role") or "") == "character" and not text_only and item.get("seed") in (None, ""):
            defects.append({"code": "DIRECTOR_ASSET_SEED_REQUIRED", "message": f"角色资产缺少 seed：{item.get('name')}", "field": "seed"})
        if not str(item.get("name") or "").strip():
            defects.append({"code": "DIRECTOR_ASSET_NAME_EMPTY", "message": f"第 {position} 个资产缺少名称", "field": "name"})
        if not text_only and not str(item.get("prompt") or "").strip():
            defects.append({"code": "DIRECTOR_ASSET_PROMPT_EMPTY", "message": f"资产缺少出图提示词：{item.get('name')}", "field": "prompt"})
        if not str(item.get("definition") or "").strip():
            defects.append({"code": "DIRECTOR_ASSET_DEFINITION_EMPTY", "message": f"资产缺少 H3 定义：{item.get('name')}", "field": "definition"})
    prepared = [
        {**item, "textOnly": True}
        if isinstance(item, dict) and asset_is_text_only(item) and not item.get("textOnly")
        else item
        for item in items
    ]
    try:
        normalized = normalize_assets(prepared, aspect=aspect)
    except DirectorError as exc:
        defects.append({"code": exc.code, "message": exc.message, "field": "items"})
        normalized = {"items": [], "budget": 9, "warnings": []}
    style = str((project.get("g0") or {}).get("styleBase") or "")
    if style:
        for item in normalized.get("items") or []:
            if isinstance(item, dict) and str(item.get("prompt") or "").strip():
                item["prompt"] = apply_style_to_asset_prompt(item.get("prompt"), style)
    if defects:
        return normalized, defects
    return normalized, []


def _normalize_shots_stage(raw: Any, project: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    if isinstance(raw, list):
        data: dict[str, Any] = {"shots": raw}
    else:
        data = raw if isinstance(raw, dict) else {}
    source = data.get("shots") if isinstance(data.get("shots"), list) else []
    items = [i for i in ((project.get("assets") or {}).get("items") or []) if isinstance(i, dict)]
    asset_ids = {str(item.get("id")) for item in items}
    asset_names = {
        str(item.get("name") or "").strip(): str(item.get("id"))
        for item in items
        if str(item.get("id") or "") and str(item.get("name") or "").strip()
    }
    anchor_ids = {str(item.get("id")) for item in items if str(item.get("role") or "") == "frame"}
    defects: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    shots: list[dict[str, Any]] = []
    for index, item in enumerate(source, start=1):
        if not isinstance(item, dict):
            defects.append({"code": "DIRECTOR_SHOT_INVALID", "message": f"第 {index} 段不是对象", "field": "shots"})
            continue
        shot = _normalize_shot(item, index, asset_ids, anchor_ids, asset_names, defects)
        if shot is not None:
            shots.append(shot)
    if not shots:
        defects.append({"code": "DIRECTOR_SHOTS_EMPTY", "message": "没有有效的分镜段", "field": "shots"})
    return {"shots": shots}, defects, warnings


def _normalize_shot(
    item: dict[str, Any],
    default_index: int,
    asset_ids: set[str],
    anchor_ids: set[str],
    asset_names: dict[str, str],
    defects: list[dict[str, Any]],
) -> dict[str, Any] | None:
    try:
        duration = float(item.get("durationS") or 0)
    except (TypeError, ValueError, OverflowError):
        defects.append({"code": "DIRECTOR_SHOT_DURATION_INVALID", "message": f"第 {default_index} 段时长不合法", "field": "durationS"})
        return None
    if not 4.0 <= duration <= 15.0:
        defects.append({"code": "DIRECTOR_SHOT_DURATION", "message": f"第 {default_index} 段时长 {duration}s 不在 4–15 s", "field": "durationS"})
    subjects = [
        asset_names.get(str(x).strip(), str(x))
        for x in (item.get("subjectIds") or [])
        if str(x).strip()
    ]
    for subject in subjects:
        if subject not in asset_ids:
            defects.append({"code": "DIRECTOR_SHOT_SUBJECT_UNKNOWN", "message": f"第 {default_index} 段引用了不存在的资产：{subject}", "field": "subjectIds"})
    anchors = [
        asset_names.get(str(x).strip(), str(x))
        for x in (item.get("anchorIds") or [])
        if str(x).strip()
    ]
    if len(anchors) > 2:
        defects.append({"code": "DIRECTOR_SHOT_ANCHOR_LIMIT", "message": f"第 {default_index} 段帧锚最多 2 张", "field": "anchorIds"})
    for anchor in anchors:
        if anchor not in anchor_ids:
            defects.append({"code": "DIRECTOR_SHOT_ANCHOR_INVALID", "message": f"第 {default_index} 段的帧锚不是 frame 资产：{anchor}", "field": "anchorIds"})
    cuts: list[dict[str, Any]] = []
    previous_at = -1.0
    for cut_index, raw_cut in enumerate(item.get("cuts") or [], start=1):
        if not isinstance(raw_cut, dict):
            continue
        try:
            at = float(raw_cut.get("at") or 0)
        except (TypeError, ValueError, OverflowError):
            at = 0.0
        if at <= previous_at or at >= duration:
            defects.append({"code": "DIRECTOR_SHOT_CUT_ORDER", "message": f"第 {default_index} 段第 {cut_index} 镜的 at 必须递增且小于段时长", "field": "cuts"})
        previous_at = at
        dialogue = []
        for line in raw_cut.get("dialogue") or []:
            if not isinstance(line, dict):
                continue
            speaker = str(line.get("speaker") or "").strip()
            speaker = asset_names.get(speaker, speaker)
            if speaker and speaker not in asset_ids:
                defects.append({"code": "DIRECTOR_SHOT_SPEAKER_UNKNOWN", "message": f"第 {default_index} 段台词说话人未知：{speaker}", "field": "dialogue"})
            dialogue.append({"speaker": speaker, "text": str(line.get("text") or "")})
        cuts.append(
            {
                "n": int(raw_cut.get("n") or cut_index),
                "at": at,
                "framing": str(raw_cut.get("framing") or ""),
                "angle": str(raw_cut.get("angle") or ""),
                "camera": str(raw_cut.get("camera") or ""),
                "action": str(raw_cut.get("action") or ""),
                "dialogue": dialogue,
            }
        )
    if cuts and cuts[0]["at"] != 0.0:
        defects.append({"code": "DIRECTOR_SHOT_FIRST_AT_ZERO", "message": f"第 {default_index} 段首镜必须 at=0", "field": "cuts"})
    if not cuts:
        defects.append({"code": "DIRECTOR_SHOT_CUTS_EMPTY", "message": f"第 {default_index} 段没有镜头", "field": "cuts"})
    return {
        "index": int(item.get("index") or default_index),
        "title": str(item.get("title") or f"段{default_index}"),
        "durationS": duration,
        "subjectIds": subjects,
        "anchorIds": anchors,
        "cuts": cuts,
        "ambient": str(item.get("ambient") or ""),
        "music": str(item.get("music") or "N/A"),
        "seam": str(item.get("seam") or "hard-cut"),
        "status": "pending",
        "prompt": {"text": "", "defects": [], "warnings": [], "charCount": 0, "stale": False},
        "attempts": 0,
        "jobId": "",
        "rawPath": "",
        "videoPath": "",
        "keepFrames": 0,
        "generationFrames": 0,
        "error": "",
    }


def repair_instruction(defects: list[Any], *, json_only: bool = True) -> str:
    lines = ["Your previous answer had these defects:"]
    for item in defects:
        if isinstance(item, dict):
            lines.append(f"- {item.get('message') or item.get('code')}")
        else:
            lines.append(f"- {item}")
    tail = (
        "Return the complete corrected JSON only. Keep the same keys and structure; do not add commentary or markdown fences."
        if json_only
        else "Rewrite the COMPLETE prompt, keep the same content, fix only these defects, and return prompt text only with the exact English field headers."
    )
    lines.extend(["", tail])
    return "\n".join(lines)


def compact_retry_instruction(stage: str, *, reason: str = "") -> str:
    """Replacement instruction when an answer was unparseable or truncated.

    The old repair flow appended the whole broken assistant answer back into
    the conversation. A local model that had already looped until the token
    limit then kept looping with an even longer prompt, so discard that answer
    and ask for a shorter complete one instead.
    """
    noun = {"outline": "大纲", "script": "剧本", "assets": "资产", "shots": "分镜"}.get(stage, "阶段")
    if reason == "length":
        return (
            f"上一次{noun}输出达到长度上限并被截断。请忽略上一次内容，重新输出一份完整但更短、"
            "更紧凑的 JSON：减少场次和台词，不要重复任何句子或段落，不要重复结构，"
            "不要输出解释、代码围栏或多余字段；只输出 JSON。"
        )
    return (
        f"上一次输出不是可解析的 JSON。请重新输出完整但更短、更紧凑的{noun} JSON："
        "不要重复任何句子或段落，不要输出解释或代码围栏；只输出 JSON。"
    )


# -- compile ----------------------------------------------------------

DIRECTOR_CONTRACT = """DIRECTOR CONTRACT (spatial anchor and H3 discipline)
- The space anchors below are binding: furniture, standing positions, door state and visible directions must not move between shots. Repeat them in the shot lines, never change which side a door is on.
- Never cross the axis: keep the same screen left/right for each character across consecutive shots in this segment.
- Camera: use framing + angle + camera-move words only (e.g. medium shot, side-45, slow push-in). Do not use negative words, meta words (the prompt, the scene, this shot) or abstract adjectives.
- Atmosphere layers: light direction, light quality, air medium, three-colour palette, foreground + depth, material highlight. Write them in the first shot's line.
- Each shot line is at most 70 words. End each shot line with a positive hold sentence. The first line starts with [Shot 1] and no timestamp; later lines start with At MM:SS.mmm,.
- Body text is English only. Dialogue stays inside <d>[Chinese] ... </d>; speaker identity and tone go outside the tag.
- When voices are listed in the brief and Audio labels are available, name the matching <Audio N> for each speaking character in the shot line (for example "in a warm, low voice matching <Audio 1>") and in overall_soundscape/retention_analysis; never assign a character's audio label to another speaker.
- Six sections, exact order: subject_definitions, summary, retention_analysis, detailed_description, overall_soundscape, non_diegetic_music.
- Reference definitions: one line per picture label (Subject N is the ... in Picture N: visible traits only). Picture N is the slot number; never invent labels.
- Audio labels: an <Audio N> reference is a character's voice sample. Mention it only as a voice/timbre reference for the matching speaker; it carries no visual information and must not appear in subject_definitions as a picture."""


def format_compile_brief(project: dict[str, Any], shot: dict[str, Any]) -> str:
    g0 = project.get("g0") or {}
    space = project.get("space") or {}
    items = [item for item in ((project.get("assets") or {}).get("items") or []) if isinstance(item, dict)]
    assets = {str(item.get("id")): item for item in items}
    lines = [
        f"SEGMENT {shot.get('index')} — {shot.get('title') or ''}",
        f"duration_s: {float(shot.get('durationS') or 0):.2f}",
        f"aspect: {g0.get('aspect') or ''}",
        f"style_base: {g0.get('styleBase') or ''} ({style_base_label(g0.get('styleBase'))})",
        f"visual_style_lock: {style_base_prompt(g0.get('styleBase'))}",
        f"seam: {shot.get('seam') or g0.get('seam') or 'hard-cut'}",
        "space: " + json.dumps(space, ensure_ascii=False),
        "subjects: " + json.dumps([assets.get(str(s), {"id": s, "name": str(s)}) for s in (shot.get("subjectIds") or [])], ensure_ascii=False),
    ]
    voices = shot_voice_assets(project, shot)
    if voices:
        lines.append(
            "voices: "
            + json.dumps(
                [{"name": str(item.get("name") or ""), "audio": str((item.get("voice") or {}).get("name") or "")} for item in voices],
                ensure_ascii=False,
            )
        )
    anchors = [assets.get(str(s)) for s in (shot.get("anchorIds") or [])]
    anchors = [item for item in anchors if isinstance(item, dict)]
    if anchors:
        lines.append("frame_anchors: " + json.dumps(anchors, ensure_ascii=False))
    lines.append("cuts:")
    for cut in shot.get("cuts") or []:
        if not isinstance(cut, dict):
            continue
        bits = [
            f"[Shot {cut.get('n')}] at {float(cut.get('at') or 0):.2f}s",
            str(cut.get("framing") or ""),
            str(cut.get("angle") or ""),
            str(cut.get("camera") or ""),
        ]
        action = str(cut.get("action") or "").strip()
        lines.append("  " + " | ".join(bit for bit in bits if bit) + " | " + action)
        for line in cut.get("dialogue") or []:
            speaker = assets.get(str(line.get("speaker")), {}).get("name") if isinstance(line, dict) else ""
            if isinstance(line, dict) and str(line.get("text") or "").strip():
                lines.append(f"    dialogue ({speaker}): {line.get('text')}")
    lines.append(f"ambient: {shot.get('ambient') or 'N/A'}")
    lines.append(f"music: {shot.get('music') or 'N/A'}")
    return "\n".join(lines)


def _text_only_block(items: list[dict[str, str]]) -> str:
    if not items:
        return ""
    lines = ["", "TEXT-ONLY ASSETS (no picture slot; write them as Subject definitions only)"]
    for item in items:
        lines.append(f"- {item['name']}: {item['text']}")
    return "\n".join(lines)


def compile_plan(payload: dict[str, Any], settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build messages/labels for one compile call (reuses prompt_h3)."""
    from . import prompt_h3

    project = _project(payload)
    shot = payload.get("shot") if isinstance(payload.get("shot"), dict) else {}
    items = [item for item in ((project.get("assets") or {}).get("items") or []) if isinstance(item, dict)]
    with_slot = sorted([item for item in items if item.get("slot")], key=lambda item: int(item["slot"]))
    refs = [
        {
            "kind": "image",
            "path": str((item.get("image") or {}).get("path") or f"{int(item['slot']):02d}_{item.get('role')}.png"),
            "name": str(item.get("name") or ""),
        }
        for item in with_slot
    ]
    voices = shot_voice_assets(project, shot)
    for item in voices:
        refs.append(
            {
                "kind": "audio",
                "path": str((item.get("voice") or {}).get("path") or ""),
                # The label note is the character name so the compile brief and
                # the Audio N slot map back to the same person.
                "name": str(item.get("name") or ""),
            }
        )
    spec = {"mode": "ref2va-multi", "refs": refs}
    labels = labels_for(spec, "Ref2VA")
    audio_labels = {
        str((item.get("name") or "")): next(
            (label["label"] for label in labels if label["kind"] == "audio" and label["note"] == str((item.get("name") or ""))),
            "",
        )
        for item in voices
    }
    asset_briefs = [
        {
            "label": f"<Picture {int(item['slot'])}>",
            "kind": "image",
            "name": str(item.get("name") or ""),
            "text": str(item.get("definition") or ""),
        }
        for item in with_slot
        if str(item.get("definition") or "").strip()
    ]
    for item in voices:
        label = audio_labels.get(str(item.get("name") or ""), "")
        if label:
            asset_briefs.append(
                {
                    "label": label,
                    "kind": "audio",
                    "name": str(item.get("name") or ""),
                    "text": f"Voice reference for {item.get('name') or 'this character'}: use this timbre and speech delivery only when this character speaks; it is not a visual reference and must not change the character's appearance.",
                }
            )
    asset_briefs, _truncated = sanitize_asset_briefs(asset_briefs, labels)
    text_only = [
        {
            "label": str(item.get("name") or item.get("id")),
            "kind": "text",
            "name": str(item.get("name") or ""),
            "text": str(item.get("definition") or ""),
        }
        for item in items
        if item.get("textOnly") and str(item.get("definition") or "").strip()
    ]
    brief = format_compile_brief(project, shot) + _text_only_block(text_only)
    seconds = float(shot.get("durationS") or 0)
    cuts = [cut for cut in (shot.get("cuts") or []) if isinstance(cut, dict)]
    shots = len(cuts) or 1
    extra = "\n\n".join(
        part for part in (DIRECTOR_CONTRACT, _style_contract(project)) if part
    )
    more = skill_text("compile", settings)
    if more:
        extra = f"{extra}\n\n{more}" if extra else more
    messages = prompt_h3.build_messages(
        "Ref2VA",
        spec,
        brief,
        "draft",
        seconds=seconds,
        shots=shots,
        compact=bool(payload.get("compact")),
        labels=labels,
        asset_briefs=asset_briefs,
        output_language="en",
        extra_system=extra,
    )
    return {
        "messages": messages,
        "labels": labels,
        "audioLabels": [str(label["label"]) for label in labels if label.get("kind") == "audio"],
        "seconds": seconds,
        "shots": shots,
        "assetBriefsTruncated": _truncated,
    }


def format_asset_briefs_for_compile(project: dict[str, Any]) -> list[dict[str, str]]:
    """All image-slot asset definitions as H3 asset briefs (unfiltered)."""
    items = (project.get("assets") or {}).get("items") or []
    return [
        {
            "label": f"<Picture {int(item['slot'])}>",
            "kind": "image",
            "name": str(item.get("name") or ""),
            "text": str(item.get("definition") or ""),
        }
        for item in items
        if isinstance(item, dict) and item.get("slot") and str(item.get("definition") or "").strip()
    ]


# -- feed package -----------------------------------------------------

_SECTION_NAMES = {
    "subject_definitions",
    "summary",
    "retention_analysis",
    "detailed_description",
    "overall_soundscape",
    "non_diegetic_music",
}


def _plain_sections(text: str) -> str:
    """Strip markdown wrappers so the six headers survive as plain lines."""
    out: list[str] = []
    in_fence = False
    for line in str(text or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if stripped.startswith("#"):
            stripped = stripped.lstrip("#").strip()
        if stripped.startswith("- ") and ":" in stripped:
            head, _, rest = stripped[2:].partition(":")
            if head.strip() in _SECTION_NAMES:
                stripped = f"{head.strip()}:{rest}"
        out.append(stripped)
    return "\n".join(out).strip() + "\n"


def _safe_title(title: str) -> str:
    from .substitute import safe_output_name

    raw = str(title or "段").strip() or "段"
    try:
        name = safe_output_name(raw, suffix="")
    except ValueError:
        return "段"
    return name or "段"


def _feed_resolution(project: dict[str, Any]) -> str:
    """Actual output WxH after SelfLift, so the feed manifest is not a guess."""
    from .spec import dimensions_for

    render = project.get("render") or {}
    g0 = project.get("g0") or {}
    dims = dimensions_for(render.get("aspect") or g0.get("aspect"), render.get("megapixels") or 0.5)
    if not dims:
        return str(render.get("resolutionLabel") or "")
    scale = 1.0
    self_lift = render.get("selfLift") or {}
    if isinstance(self_lift, dict) and self_lift.get("enabled", True):
        try:
            scale = float(self_lift.get("scale") or 1.0)
        except (TypeError, ValueError):
            scale = 1.0
    return f"{int(round(dims[0] * scale))}x{int(round(dims[1] * scale))}"


def format_feed_package(project: dict[str, Any]) -> list[tuple[str, str]]:
    """Return ``[(filename, text)]`` for the feed-package files."""
    shots = [shot for shot in (project.get("shots") or []) if isinstance(shot, dict)]
    items = [item for item in ((project.get("assets") or {}).get("items") or []) if isinstance(item, dict)]
    with_slot = sorted([item for item in items if item.get("slot")], key=lambda item: int(item["slot"]))
    g0 = project.get("g0") or {}
    aspect = str(g0.get("aspect") or "9:16")
    resolution = _feed_resolution(project)
    segments: list[tuple[str, str]] = []
    manifest: list[dict[str, Any]] = []
    for position, shot in enumerate(shots, start=1):
        seconds = int(round(float(shot.get("durationS") or 4)))
        title = _safe_title(str(shot.get("title") or f"段{position:02d}"))
        filename = f"段{position:02d}_{seconds}s_{title}.txt"
        text = _plain_sections(str((shot.get("prompt") or {}).get("text") or ""))
        segments.append((filename, text))
        manifest.append(
            {
                "name": f"段{position:02d}_{seconds}s_{title}",
                "file": filename,
                "duration": seconds,
                "aspect": aspect,
                "resolution": resolution,
                "images": [f"{int(item['slot']):02d}_{item.get('role')}.png" for item in with_slot],
            }
        )
    table_rows = [
        f"| Picture {int(item['slot'])} | {int(item['slot']):02d}_{item.get('role')}.png | {item.get('name')} | {item.get('usage') or item.get('role')} |"
        for item in with_slot
    ]
    table = "\n".join(
        [
            "# 图槽表",
            "",
            "| 槽位 | 文件 | 名称 | 用途 |",
            "|---|---|---|---|",
            *table_rows,
            "",
            "全片图片槽位固定，每段都挂同一组图；不用的角色也不要省图。",
        ]
    )
    files: list[tuple[str, str]] = [
        *segments,
        ("图槽表.md", table),
        ("清单.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"),
    ]
    return files
